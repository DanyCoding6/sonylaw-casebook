"""Review tables: put the same questions to many documents at once.

One row per document, one column per question. Vellum reads each document and answers every question with the
exact words it relied on and the page. It then looks for those words in the document itself: an answer whose quote
can't be found is marked so a person checks it first. Staff tick each answer as checked, or flag it red, amber or
green with a comment, ask questions of the whole table, and save it to the file as a spreadsheet.

Client details are swapped for placeholders before anything is sent to the AI (scanned pages without typed-out
text are sent as they are, as elsewhere in Vellum).
"""
import base64
import concurrent.futures
import csv
import datetime
import io
import json
import re
import threading
import traceback

from . import ai, crypto, db, problems

SCHEMA = """
CREATE TABLE IF NOT EXISTS review_tables (
  id INTEGER PRIMARY KEY, matter_id INTEGER NOT NULL, title TEXT NOT NULL, columns TEXT NOT NULL,
  status TEXT DEFAULT 'waiting', created_by TEXT, job_id INTEGER, cost_gbp REAL DEFAULT 0, error TEXT,
  created_at TEXT DEFAULT CURRENT_TIMESTAMP, updated_at TEXT
);
CREATE TABLE IF NOT EXISTS review_rows (
  id INTEGER PRIMARY KEY, table_id INTEGER NOT NULL, document_id INTEGER NOT NULL, status TEXT DEFAULT 'waiting', error TEXT
);
CREATE TABLE IF NOT EXISTS review_cells (
  id INTEGER PRIMARY KEY, table_id INTEGER NOT NULL, row_id INTEGER NOT NULL, col INTEGER NOT NULL,
  answer TEXT, quote TEXT, page TEXT, found TEXT, checked_by TEXT, checked_at TEXT, rag TEXT, comment TEXT,
  UNIQUE(row_id, col)
);
"""

H = {}          # hooks from main: payload(doc) -> {text | pdf | image}
WORKERS = 4
MAX_CHARS = 150_000

PRESETS = {
    "decisions": ("Decisions and refusals", ["immigration", "family"], [
        "Date of the decision", "Who made it", "What was decided", "The main reasons given", "Deadline or next step",
        "Appeal or review route"]),
    "correspondence": ("Letters and emails", ["*"], [
        "Date", "From", "To", "What it asks for", "Deadline", "Does it need a reply?"]),
    "bank": ("Bank statements", ["immigration", "family"], [
        "Account holder", "Bank and last 4 digits of the account", "Period covered", "Opening balance", "Closing balance",
        "Largest money in (date, amount, description)", "Cash paid in", "Anything unusual"]),
    "payslips": ("Payslips and pay", ["immigration", "family"], [
        "Employer", "Pay date", "Pay period", "Gross pay", "Net pay", "Tax code"]),
    "id": ("ID documents", ["*"], [
        "Type of document", "Full name as shown", "Date of birth", "Last 4 characters of the number", "Expiry date",
        "Problems (expired, name differs, unclear)"]),
    "witness": ("Witness statements", ["family", "immigration"], [
        "Whose statement", "Date signed", "Main facts they say happened", "Dates and places mentioned",
        "Anything to check against other evidence"]),
    "directions": ("Orders and directions", ["family", "immigration"], [
        "Date", "Court or tribunal", "What it orders", "Who must do it", "By when"]),
    "country": ("Country evidence", ["immigration"], [
        "Source and date", "What it says about the risk", "Which groups it covers", "Paragraph or page", "Helps or harms the claim?"]),
}


def init():
    with db.tx() as c:
        c.executescript(SCHEMA)
        c.execute("UPDATE review_tables SET status='stopped', error='Vellum restarted while filling this table. Press Fill the gaps.' WHERE status='working'")
        c.execute("UPDATE review_rows SET status='waiting' WHERE status='working'")


def presets_for(area: str | None) -> list[dict]:
    out = []
    for k, (label, areas, cols) in PRESETS.items():
        out.append({"key": k, "label": label, "columns": cols, "suggested": "*" in areas or (area or "") in areas})
    return sorted(out, key=lambda p: not p["suggested"])


def _cols(t) -> list[dict]:
    return json.loads(t["columns"])


# ---------- making and filling ----------

def create(matter_id: int, title: str, columns: list[str], document_ids: list[int], who: str, job_id: int | None = None) -> int:
    cols = [{"q": c.strip()[:300]} for c in columns if c and c.strip()][:20]
    if not cols:
        raise ValueError("Add at least one question")
    docs = [d for d in dict.fromkeys(int(x) for x in document_ids)
            if db.one("SELECT id FROM documents WHERE id=? AND matter_id=? AND deleted_at IS NULL", d, matter_id)][:200]
    if not docs:
        raise ValueError("Choose at least one document on this matter")
    tid = db.run("INSERT INTO review_tables(matter_id, title, columns, created_by, job_id, updated_at) VALUES (?,?,?,?,?,?)",
                 matter_id, (title or "Review table").strip()[:200], json.dumps(cols), who, job_id, _now())
    for d in docs:
        db.run("INSERT INTO review_rows(table_id, document_id) VALUES (?,?)", tid, d)
    return tid


def add_documents(tid: int, document_ids: list[int]):
    t = db.one("SELECT * FROM review_tables WHERE id=?", tid)
    have = {r["document_id"] for r in db.rows("SELECT document_id FROM review_rows WHERE table_id=?", tid)}
    for d in document_ids:
        d = int(d)
        if d not in have and db.one("SELECT id FROM documents WHERE id=? AND matter_id=? AND deleted_at IS NULL", d, t["matter_id"]):
            db.run("INSERT INTO review_rows(table_id, document_id) VALUES (?,?)", tid, d)


def add_column(tid: int, question: str):
    t = db.one("SELECT * FROM review_tables WHERE id=?", tid)
    cols = _cols(t)
    if len(cols) >= 20:
        raise ValueError("A table can have up to 20 questions")
    cols.append({"q": question.strip()[:300]})
    db.run("UPDATE review_tables SET columns=? WHERE id=?", json.dumps(cols), tid)
    # every finished row now has a gap: mark them to be filled again (only the missing answers are asked for)
    db.run("UPDATE review_rows SET status='waiting' WHERE table_id=? AND status='done'", tid)


def remove_column(tid: int, col: int):
    t = db.one("SELECT * FROM review_tables WHERE id=?", tid)
    cols = _cols(t)
    if not 0 <= col < len(cols):
        raise ValueError("No such question")
    cols.pop(col)
    db.run("DELETE FROM review_cells WHERE table_id=? AND col=?", tid, col)
    db.run("UPDATE review_cells SET col=col-1 WHERE table_id=? AND col>?", tid, col)
    db.run("UPDATE review_tables SET columns=? WHERE id=?", json.dumps(cols), tid)


def start(tid: int):
    """Fill the table in the background."""
    t = db.one("SELECT status FROM review_tables WHERE id=?", tid)
    if t["status"] == "working":
        return
    db.run("UPDATE review_tables SET status='working', error=NULL WHERE id=?", tid)
    threading.Thread(target=fill, args=(tid,), daemon=True).start()


def fill(tid: int) -> float:
    """Answer every missing cell. Returns the cost in pounds."""
    t = db.one("SELECT * FROM review_tables WHERE id=?", tid)
    db.run("UPDATE review_tables SET status='working', error=NULL WHERE id=?", tid)
    client, people = _who(t["matter_id"])
    rows = db.rows("SELECT * FROM review_rows WHERE table_id=? AND status IN ('waiting','failed')", tid)
    total = 0.0
    lock = threading.Lock()

    def one_row(r):
        nonlocal total
        db.run("UPDATE review_rows SET status='working', error=NULL WHERE id=?", r["id"])
        try:
            cost = _fill_row(t, r, client, people)
            with lock:
                total += cost
            db.run("UPDATE review_rows SET status='done' WHERE id=?", r["id"])
        except Exception as e:
            traceback.print_exc()
            db.run("UPDATE review_rows SET status='failed', error=? WHERE id=?", problems.background("Review table", e), r["id"])

    try:
        with concurrent.futures.ThreadPoolExecutor(WORKERS) as ex:
            list(ex.map(one_row, rows))
        bad = db.one("SELECT COUNT(*) AS n FROM review_rows WHERE table_id=? AND status='failed'", tid)["n"]
        db.run("UPDATE review_tables SET status=?, error=?, cost_gbp=cost_gbp+?, updated_at=? WHERE id=?",
               "done", f"{bad} document(s) couldn't be read. Press Fill the gaps to try again." if bad else None,
               round(total, 4), _now(), tid)
    except Exception as e:
        traceback.print_exc()
        db.run("UPDATE review_tables SET status='stopped', error=?, cost_gbp=cost_gbp+? WHERE id=?",
               problems.background("Review table", e), round(total, 4), tid)
    return total


def _who(mid):
    m = db.one("SELECT client_id FROM matters WHERE id=?", mid)
    c = dict(db.one("SELECT * FROM clients WHERE id=?", m["client_id"]) or {})
    people = [r["name"] for r in db.rows("""SELECT DISTINCT c.name FROM matter_cards mc JOIN cards c ON c.id=mc.card_id
                                            WHERE mc.matter_id=? AND COALESCE(c.kind,'person')='person' AND length(c.name) >= 4""", mid)]
    return c, people


def pairs(client: dict, people: list[str]) -> list[tuple[str, str]]:
    """What is swapped out before sending: the client's details and the other people named on the matter."""
    out = ai._pairs(client)
    if client.get("address") and len(client["address"].strip()) >= 8:
        out.insert(0, (client["address"].strip(), "[CLIENT_ADDRESS]"))
    for i, p in enumerate(people):
        if p.strip().lower() != (client.get("name") or "").strip().lower():
            out.insert(0, (p.strip(), f"[PERSON_{i + 1}]"))
    return out


def redact(text: str, prs) -> str:
    for real, tag in prs:
        text = re.sub(r"(?<!\w)" + re.escape(real) + r"(?!\w)", tag, text, flags=re.I)
    return text


def restore(text: str, prs) -> str:
    for real, tag in prs:
        text = text.replace(tag, real)
    return text


def doc_text(d: dict) -> tuple[str, bool]:
    """The document's text with [Page n] markers where pages are known. (text, is_typed_text)"""
    try:
        if d.get("ocr_name"):
            data, name = crypto.load(d["ocr_name"]), "x.pdf"
        else:
            data, name = crypto.load(d["stored_name"]), (d["filename"] or "").lower()
        if name.endswith(".pdf"):
            from pypdf import PdfReader
            pages = [(p.extract_text() or "") for p in PdfReader(io.BytesIO(data)).pages]
            if sum(len(p.strip()) for p in pages) >= 50:
                return "\n".join(f"[Page {i + 1}]\n{p}" for i, p in enumerate(pages)), True
            return "", False
    except Exception:
        pass
    p = H["payload"](d) if "payload" in H else {}
    if p.get("text"):
        return p["text"], True
    return "", False


def _norm(s: str) -> str:
    s = (s or "").lower().replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
    return " ".join(re.sub(r"[^0-9a-z£€$%]+", " ", s).split())


def quote_found(quote: str, text: str) -> str:
    """'yes' if the words are in the document, 'close' if nearly all are (in order), else 'no'."""
    q = _norm(quote)
    if not q:
        return ""
    t = _norm(text)
    if q in t:
        return "yes"
    w = q.split()
    if len(w) < 4:
        return "no"
    tw = t.split()
    grams = {" ".join(tw[i:i + 3]) for i in range(len(tw) - 2)}
    qg = [" ".join(w[i:i + 3]) for i in range(len(w) - 2)]
    hit = sum(1 for g in qg if g in grams) / max(1, len(qg))
    return "close" if hit >= 0.8 else "no"


SYSTEM = """You fill in a review table for a solicitor at a law firm in England, one document at a time.
For each question, answer from THIS document only. Be short: a few words, a figure or a date (3 March 2024).
Copy names, numbers, amounts and dates exactly. If the document doesn't answer the question, the answer is "-" and the quote is "".
For every answer, give the quote: the exact words from the document you relied on (copied character for character,
at most 40 words, no "..." joins), and the page (from the [Page n] markers, or "" if none).
Personal details appear as placeholders like [CLIENT_NAME] or [PERSON_1]. Keep them exactly as written.
Never guess. Never use anything you know from outside the document."""


def _fill_row(t, r, client, people) -> float:
    import anthropic
    d = db.one("SELECT * FROM documents WHERE id=?", r["document_id"])
    if not d or d.get("deleted_at"):
        raise ValueError("The document has been deleted")
    cols = _cols(t)
    have = {c["col"] for c in db.rows("SELECT col FROM review_cells WHERE row_id=? AND answer IS NOT NULL", r["id"])}
    todo = [i for i in range(len(cols)) if i not in have]
    if not todo:
        return 0.0
    prs = pairs(client, people)
    text, typed = doc_text(d)
    content = []
    if typed:
        body = text[:MAX_CHARS] + ("\n[The rest of this long document was left out.]" if len(text) > MAX_CHARS else "")
        content.append({"type": "text", "text": f"<document name=\"{redact(d['filename'], prs)}\">\n{redact(body, prs)}\n</document>"})
    else:
        p = H["payload"](d)
        if p.get("pdf") is not None:
            content.append({"type": "document", "title": "document", "source": {"type": "base64", "media_type": "application/pdf",
                                                                                "data": base64.b64encode(p["pdf"]).decode()}})
        elif p.get("image") and p["image"][1] in ("image/jpeg", "image/png", "image/gif", "image/webp"):
            data, mime = p["image"]
            content.append({"type": "image", "source": {"type": "base64", "media_type": mime, "data": base64.b64encode(data).decode()}})
        else:
            raise ValueError("This kind of file can't be read")
    qs = "\n".join(f"{i}. {cols[i]['q']}" for i in todo)
    content.append({"type": "text", "text": f"Questions (answer each, using its number as column):\n{qs}"})
    schema = {"type": "object", "additionalProperties": False, "required": ["answers"], "properties": {"answers": {
        "type": "array", "items": {"type": "object", "additionalProperties": False, "required": ["column", "answer", "quote", "page"],
                                   "properties": {"column": {"type": "integer"}, "answer": {"type": "string"},
                                                  "quote": {"type": "string"}, "page": {"type": "string"}}}}}}
    model = ai.STANDARD_MODEL
    msg = anthropic.Anthropic().messages.create(
        model=model, max_tokens=8000, system=SYSTEM,
        output_config={"effort": "low", "format": {"type": "json_schema", "schema": schema}},
        messages=[{"role": "user", "content": content}], **ai._extra(model))
    if msg.stop_reason == "refusal":
        raise RuntimeError("The AI declined to read this document")
    out = json.loads("".join(b.text for b in msg.content if getattr(b, "type", "") == "text"))
    for a in out.get("answers", []):
        col = a.get("column")
        if col not in todo:
            continue
        ans = restore((a.get("answer") or "").strip(), prs)[:2000]
        quote = restore((a.get("quote") or "").strip(), prs)[:1500]
        found = (quote_found(quote, text) if typed else "scan") if quote else ""
        db.run("""INSERT INTO review_cells(table_id, row_id, col, answer, quote, page, found) VALUES (?,?,?,?,?,?,?)
                  ON CONFLICT(row_id, col) DO UPDATE SET answer=excluded.answer, quote=excluded.quote, page=excluded.page,
                  found=excluded.found, checked_by=NULL, checked_at=NULL""",
               t["id"], r["id"], col, ans or "-", quote, (a.get("page") or "")[:20], found)
    return ai.cost_gbp(model, msg.usage)


# ---------- looking at it ----------

def view(tid: int) -> dict:
    t = dict(db.one("SELECT * FROM review_tables WHERE id=?", tid))
    t["columns"] = _cols(t)
    rows = db.rows("""SELECT r.*, d.filename, d.uploaded_at, d.sensitive FROM review_rows r JOIN documents d ON d.id=r.document_id
                      WHERE r.table_id=? ORDER BY d.uploaded_at, d.id""", tid)
    cells = {}
    for c in db.rows("SELECT * FROM review_cells WHERE table_id=?", tid):
        cells.setdefault(c["row_id"], {})[c["col"]] = c
    for r in rows:
        r["cells"] = [cells.get(r["id"], {}).get(i) for i in range(len(t["columns"]))]
    t["rows"] = rows
    allc = [c for r in rows for c in r["cells"] if c]
    t["counts"] = {"cells": len(allc), "checked": sum(1 for c in allc if c["checked_at"]),
                   "not_found": sum(1 for c in allc if c["found"] == "no"), "red": sum(1 for c in allc if c["rag"] == "red"),
                   "amber": sum(1 for c in allc if c["rag"] == "amber"),
                   "rows_done": sum(1 for r in rows if r["status"] == "done"), "rows": len(rows)}
    return t


def mark(cell_id: int, who: str, checked: bool | None = None, rag: str | None = None, comment: str | None = None,
         answer: str | None = None):
    c = db.one("SELECT * FROM review_cells WHERE id=?", cell_id)
    if not c:
        raise ValueError("No such answer")
    if answer is not None:
        db.run("UPDATE review_cells SET answer=?, quote='', found='edited', checked_by=?, checked_at=? WHERE id=?",
               answer.strip()[:2000] or "-", who, _now(), cell_id)
    if checked is not None:
        db.run("UPDATE review_cells SET checked_by=?, checked_at=? WHERE id=?", who if checked else None, _now() if checked else None, cell_id)
    if rag is not None:
        if rag not in ("", "red", "amber", "green"):
            raise ValueError("Flag must be red, amber or green")
        db.run("UPDATE review_cells SET rag=? WHERE id=?", rag or None, cell_id)
    if comment is not None:
        db.run("UPDATE review_cells SET comment=? WHERE id=?", comment.strip()[:1000] or None, cell_id)
    return db.one("SELECT * FROM review_cells WHERE id=?", cell_id)


def as_text(tid: int, limit: int = 60000) -> str:
    """The table as Markdown, for the AI or an agent."""
    t = view(tid)
    head = "| Document | " + " | ".join(c["q"] for c in t["columns"]) + " |"
    lines = [head, "|" + "---|" * (len(t["columns"]) + 1)]
    for r in t["rows"]:
        cells = []
        for c in r["cells"]:
            if not c:
                cells.append("(not filled)")
                continue
            v = (c["answer"] or "-").replace("|", "/").replace("\n", " ")
            if c["found"] == "no":
                v += " [quote not found in the document: check]"
            if c["rag"]:
                v += f" [{c['rag']}]"
            if c["comment"]:
                v += f" (note: {c['comment']})"
            cells.append(v)
        lines.append(f"| [{r['filename']}](#/doc/{r['document_id']}) | " + " | ".join(cells) + " |")
    return "\n".join(lines)[:limit]


def ask(tid: int, question: str) -> dict:
    """Answer a question about the whole table (e.g. 'which months are missing?')."""
    import anthropic
    t = db.one("SELECT * FROM review_tables WHERE id=?", tid)
    client, people = _who(t["matter_id"])
    prs = pairs(client, people)
    prompt = (f"This is a review table a solicitor's AI made from the documents on a matter: \"{t['title']}\".\n\n"
              + redact(as_text(tid), prs) + f"\n\nQuestion: {redact(question, prs)}\n\n"
              "Answer from the table only, briefly, naming the documents you rely on as the links shown in the table. "
              "If the table can't answer it, say what extra question or document would. Keep placeholders as written.")
    model = ai.STANDARD_MODEL
    msg = anthropic.Anthropic().messages.create(model=model, max_tokens=4000, output_config={"effort": "low"},
                                                messages=[{"role": "user", "content": prompt}], **ai._extra(model))
    text = restore("".join(b.text for b in msg.content if getattr(b, "type", "") == "text"), prs)
    cost = ai.cost_gbp(model, msg.usage)
    db.run("UPDATE review_tables SET cost_gbp=cost_gbp+? WHERE id=?", round(cost, 4), tid)
    return {"text": text, "cost_gbp": cost}


def csv_bytes(tid: int) -> bytes:
    t = view(tid)
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["Document"] + [c["q"] for c in t["columns"]] + ["Checked"])
    for r in t["rows"]:
        w.writerow([r["filename"]] + [(c["answer"] if c else "") + (f" [{c['rag']}]" if c and c["rag"] else "") for c in r["cells"]]
                   + [f"{sum(1 for c in r['cells'] if c and c['checked_at'])} of {len(r['cells'])}"])
    return ("﻿" + out.getvalue()).encode("utf-8")


def xlsx_bytes(tid: int) -> bytes:
    from openpyxl import Workbook
    from openpyxl.comments import Comment
    from openpyxl.styles import Alignment, Font, PatternFill
    t = view(tid)
    wb = Workbook()
    ws = wb.active
    ws.title = "Review"
    ws.append(["Document"] + [c["q"] for c in t["columns"]])
    for cell in ws[1]:
        cell.font = Font(bold=True)
    fills = {"red": "F4CCCC", "amber": "FCE5CD", "green": "D9EAD3"}
    for r in t["rows"]:
        ws.append([r["filename"]] + [(c["answer"] if c else "") for c in r["cells"]])
        row = ws.max_row
        for i, c in enumerate(r["cells"]):
            if not c:
                continue
            x = ws.cell(row=row, column=i + 2)
            x.alignment = Alignment(wrap_text=True, vertical="top")
            if c["rag"] in fills:
                x.fill = PatternFill("solid", fgColor=fills[c["rag"]])
            note = []
            if c["quote"]:
                note.append(f"Source{' p.' + c['page'] if c['page'] else ''}: \"{c['quote']}\"")
            if c["found"] == "no":
                note.append("These words weren't found in the document: check.")
            if c["checked_by"]:
                note.append(f"Checked by {c['checked_by']}")
            if c["comment"]:
                note.append(f"Note: {c['comment']}")
            if note:
                x.comment = Comment("\n".join(note)[:2000], "Vellum")
    ws.column_dimensions["A"].width = 38
    for i in range(len(t["columns"])):
        ws.column_dimensions[chr(ord("B") + i) if i < 25 else "Z"].width = 28
    ws.freeze_panes = "B2"
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _now():
    return datetime.datetime.now().isoformat(timespec="seconds")
