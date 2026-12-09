"""Vellum Assistant: a Claude chat that can look through the whole of Vellum.

It can find and read any matter's documents, filed emails, WhatsApp chats and notes,
draft new documents, fill in Word and PDF forms, add notes and tasks, and look up
official guidance and forms on GOV.UK. It cannot send anything to anyone, and it never
changes or deletes an existing document: every draft is saved as a new document.

Runs in the background; the browser polls for progress.
"""
import datetime
import io
import json
import re
import threading
import traceback
import urllib.parse
import urllib.request

from . import currency, lawupdates, db, crypto, ai, playbook, problems

SCHEMA = """
CREATE TABLE IF NOT EXISTS assistant_chats (
  id INTEGER PRIMARY KEY, user_id INTEGER, matter_id INTEGER, title TEXT, status TEXT DEFAULT 'idle',
  cost_gbp REAL DEFAULT 0, error TEXT, created_at TEXT DEFAULT CURRENT_TIMESTAMP, updated_at TEXT
);
CREATE TABLE IF NOT EXISTS assistant_msgs (
  id INTEGER PRIMARY KEY, chat_id INTEGER, role TEXT, content TEXT, shown TEXT, steps TEXT,
  created_at TEXT DEFAULT CURRENT_TIMESTAMP
);
"""

H = {}            # hooks from main: matter_record, payload, store_document, documents
PROGRESS = {}     # chat id -> list of step strings while working
MAX_ROUNDS = 40
OFFICIAL_HOSTS = ("gov.uk", "justice.gov.uk", "judiciary.uk", "legislation.gov.uk")

SYSTEM = ai.GROUND_RULES.split("- Personal details appear")[0] + """
You are the Vellum Assistant, built into Vellum, the firm's case management system.
Staff ask you to find things, read the file, and prepare work. Today is {today}.

How to work:
- Use the tools to look things up. Never guess what is in a document, email or WhatsApp chat: read it.
  Emails and WhatsApp chats are filed as documents on the matter (emails start "Email in" or "Email out").
- When asked to deal with an order, direction or letter: read it, list exactly what it requires, by whom and
  by when, then read everything relevant on the matter (matter_overview first, then the documents) and do the
  work. If a form must be completed: use the blank form on file if there is one (form_fields, then fill_form);
  otherwise find the official form on GOV.UK with web_search, save it with save_official_form, then fill it.
  If the form can't be filled automatically, write_document with every question of the form and its answer.
- For every answer you put in a form, know which document it came from. Never invent facts, dates, amounts or
  addresses. Leave a field blank and list it under "Still needed" if the file doesn't show it.
- Add a task for each deadline you find (add_task), unless the same task already exists.
- Finish with a short reply: what you did, the documents you created (by name), what is still needed from the
  client or the solicitor, and anything to [CHECK]. Keep it plain and brief; the solicitor reviews everything.
- Before relying on a rule, form, fee or threshold, check it is current on GOV.UK / legislation.gov.uk
  (web_search, web_fetch). For money in another currency, use convert_currency (OANDA rates) and show the rate.
- You cannot send emails or messages, file anything with a court or the Home Office, or delete anything.
"""

TOOLS = [
    {"name": "find", "description": "Search the whole of Vellum (clients, matters, documents, emails, WhatsApp chats) by words, names or references. Returns matters and documents with ids.",
     "input_schema": {"type": "object", "properties": {"query": {"type": "string"}, "matter_id": {"type": "integer", "description": "Only search this matter"}}, "required": ["query"]}},
    {"name": "list_matters", "description": "List matters, optionally only those whose client name, title or reference contains the text.",
     "input_schema": {"type": "object", "properties": {"text": {"type": "string"}}}},
    {"name": "matter_overview", "description": "The matter record (client, dates, status, notes, tasks, money, time) and a list of every document on it with id, date, folder and name.",
     "input_schema": {"type": "object", "properties": {"matter_id": {"type": "integer"}}, "required": ["matter_id"]}},
    {"name": "read_document", "description": "Read a document's text (Word, PDF, email, WhatsApp chat, note). Long documents come in parts; pass part=2, 3... for more. Scanned documents and photos are returned as images.",
     "input_schema": {"type": "object", "properties": {"document_id": {"type": "integer"}, "part": {"type": "integer"}}, "required": ["document_id"]}},
    {"name": "write_document", "description": "Save a new Word document on a matter (in Drafts). Write the content in simple Markdown: # headings, - bullets, **bold**, and | tables |.",
     "input_schema": {"type": "object", "properties": {"matter_id": {"type": "integer"}, "filename": {"type": "string", "description": "e.g. 'Draft witness statement.docx'"}, "content": {"type": "string"}}, "required": ["matter_id", "filename", "content"]}},
    {"name": "form_fields", "description": "List the fillable parts of a Word (.docx) or PDF form on file. PDFs: the form field names, types and options. Word: table cells and lines with keys like T0R2C1 or P14.",
     "input_schema": {"type": "object", "properties": {"document_id": {"type": "integer"}}, "required": ["document_id"]}},
    {"name": "fill_form", "description": "Fill a Word or PDF form and save the result as a NEW document (the original is untouched). values maps field keys from form_fields to text. For PDF tick boxes use the option value shown, e.g. '/Yes'.",
     "input_schema": {"type": "object", "properties": {"document_id": {"type": "integer"}, "values": {"type": "object", "additionalProperties": {"type": "string"}}, "filename": {"type": "string"}}, "required": ["document_id", "values"]}},
    {"name": "save_official_form", "description": "Download an official blank form or guidance file from a GOV.UK / justice.gov.uk / judiciary.uk address and save it on the matter, so it can be read or filled.",
     "input_schema": {"type": "object", "properties": {"matter_id": {"type": "integer"}, "url": {"type": "string"}, "filename": {"type": "string"}}, "required": ["matter_id", "url"]}},
    {"name": "read_example", "description": "Read one of the firm's examples of its own work (listed under 'Examples of our work'), to copy its style and layout.",
     "input_schema": {"type": "object", "properties": {"example_id": {"type": "integer"}}, "required": ["example_id"]}},
    {"name": "add_note", "description": "Add a file note to a matter.",
     "input_schema": {"type": "object", "properties": {"matter_id": {"type": "integer"}, "title": {"type": "string"}, "text": {"type": "string"}}, "required": ["matter_id", "title", "text"]}},
    {"name": "add_task", "description": "Add a task (with an optional due date, YYYY-MM-DD) to a matter.",
     "input_schema": {"type": "object", "properties": {"matter_id": {"type": "integer"}, "title": {"type": "string"}, "due_date": {"type": "string"}}, "required": ["matter_id", "title"]}},
    {"name": "convert_currency", "description": "Convert an amount in another currency to pounds at the OANDA rate (the rate the Home Office uses) for a date (YYYY-MM-DD; normally the date of application, else today). Returns the rate, its date and source.",
     "input_schema": {"type": "object", "properties": {"amount": {"type": "number"}, "currency": {"type": "string", "description": "3-letter code, e.g. BDT, PKR, USD"},
                                                       "date": {"type": "string"}}, "required": ["amount", "currency"]}},
    {"type": "web_search_20260318", "name": "web_search", "max_uses": 6,
     "allowed_domains": ["gov.uk", "justice.gov.uk", "judiciary.uk", "legislation.gov.uk",
                         "caselaw.nationalarchives.gov.uk", "tribunalsdecisions.service.gov.uk", "bailii.org"]},
    {"type": "web_fetch_20260318", "name": "web_fetch", "max_uses": 6,
     "allowed_domains": ["gov.uk", "justice.gov.uk", "judiciary.uk", "legislation.gov.uk",
                         "caselaw.nationalarchives.gov.uk", "tribunalsdecisions.service.gov.uk", "bailii.org"]},
]


def init():
    with db.tx() as c:
        c.executescript(SCHEMA)
        c.execute("UPDATE assistant_chats SET status='idle', error='Vellum restarted while working. Ask again.' WHERE status='working'")


# ---------- helpers ----------

def _matter(mid):
    m = db.one("SELECT m.*, c.name AS client FROM matters m JOIN clients c ON c.id=m.client_id WHERE m.id=?", mid)
    if not m:
        raise ValueError(f"There is no matter {mid}")
    return m


def _docrow(did):
    d = db.one("SELECT * FROM documents WHERE id=?", did)
    if not d:
        raise ValueError(f"There is no document {did}")
    return d


def md_to_docx(text: str) -> bytes:
    import docx
    from docx.shared import Pt
    doc = docx.Document()
    doc.styles["Normal"].font.name = "Arial"
    doc.styles["Normal"].font.size = Pt(11)
    table = None

    def runs(par, s):
        for i, part in enumerate(re.split(r"\*\*", s)):
            if part:
                par.add_run(part).bold = i % 2 == 1

    for line in text.splitlines():
        st = line.strip()
        if st.startswith("|") and st.endswith("|"):
            cells = [c.strip() for c in st.strip("|").split("|")]
            if all(re.fullmatch(r":?-{2,}:?", c) for c in cells):
                continue
            if table is None or len(table.columns) != len(cells):
                table = doc.add_table(rows=0, cols=len(cells))
                table.style = "Table Grid"
            row = table.add_row().cells
            for c, v in zip(row, cells):
                runs(c.paragraphs[0], v)
            continue
        table = None
        m = re.match(r"(#{1,4})\s+(.*)", st)
        if m:
            doc.add_heading(m.group(2).replace("**", ""), level=min(len(m.group(1)), 3))
        elif re.match(r"[-*•]\s+", st):
            runs(doc.add_paragraph(style="List Bullet"), re.sub(r"^[-*•]\s+", "", st))
        elif re.match(r"\d+[.)]\s+", st):
            runs(doc.add_paragraph(style="List Number"), re.sub(r"^\d+[.)]\s+", "", st))
        elif st:
            runs(doc.add_paragraph(), st)
        else:
            doc.add_paragraph()
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def _docx_fields(data):
    import docx
    d = docx.Document(io.BytesIO(data))
    out = []
    for ti, t in enumerate(d.tables):
        for ri, row in enumerate(t.rows):
            seen = set()
            for ci, cell in enumerate(row.cells):
                if id(cell._tc) in seen:
                    continue
                seen.add(id(cell._tc))
                out.append(f"T{ti}R{ri}C{ci}: {cell.text.strip()[:150]!r}")
    for pi, p in enumerate(d.paragraphs):
        if p.text.strip():
            out.append(f"P{pi}: {p.text.strip()[:200]!r}")
    return "\n".join(out[:1500])


def _set_text(par, value):
    if par.runs:
        par.runs[0].text = value
        for r in par.runs[1:]:
            r.text = ""
    else:
        par.add_run(value)


def _docx_fill(data, values):
    import docx
    d = docx.Document(io.BytesIO(data))
    done, bad = 0, []
    for key, value in values.items():
        m = re.fullmatch(r"T(\d+)R(\d+)C(\d+)", key)
        p = re.fullmatch(r"P(\d+)", key)
        try:
            if m:
                cell = d.tables[int(m.group(1))].rows[int(m.group(2))].cells[int(m.group(3))]
                _set_text(cell.paragraphs[0], value)
                for extra in cell.paragraphs[1:]:
                    _set_text(extra, "")
            elif p:
                _set_text(d.paragraphs[int(p.group(1))], value)
            else:
                bad.append(key)
                continue
            done += 1
        except (IndexError, ValueError):
            bad.append(key)
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue(), done, bad


def _pdf_fields(data):
    from pypdf import PdfReader
    r = PdfReader(io.BytesIO(data))
    fields = r.get_fields() or {}
    if not fields:
        return None
    out = []
    for name, f in fields.items():
        typ = {"/Tx": "text", "/Btn": "tick box", "/Ch": "choice"}.get(f.get("/FT"), "field")
        line = f"{name!r}: {typ}"
        if f.get("/TU"):
            line += f", label {str(f['/TU'])[:150]!r}"
        if f.get("/_States_"):
            line += f", options {[str(s) for s in f['/_States_'] if s != '/Off']}"
        elif f.get("/Opt"):
            line += f", options {[str(o) for o in f['/Opt']][:20]}"
        if f.get("/V"):
            line += f", now {str(f['/V'])[:60]!r}"
        out.append(line)
    return "\n".join(out[:1500])


def _pdf_fill(data, values):
    from pypdf import PdfReader, PdfWriter
    from pypdf.generic import NameObject, BooleanObject
    w = PdfWriter(clone_from=PdfReader(io.BytesIO(data)))
    known = set((w.get_fields() or {}).keys()) if hasattr(w, "get_fields") else set(PdfReader(io.BytesIO(data)).get_fields() or {})
    vals = {k: v for k, v in values.items() if k in known}
    for page in w.pages:
        w.update_page_form_field_values(page, vals, auto_regenerate=False)
    try:
        w._root_object["/AcroForm"][NameObject("/NeedAppearances")] = BooleanObject(True)
    except Exception:
        pass
    buf = io.BytesIO()
    w.write(buf)
    return buf.getvalue(), len(vals), [k for k in values if k not in known]


def _store(mid, filename, data, mime, who, folder):
    return H["store_document"](mid, filename, data, mime, who, "assistant", folder)


# ---------- tools ----------

def run_tool(name, inp, chat):
    who = chat["who"]
    hid = chat.get("hidden") or set()
    if hid and inp.get("matter_id") in hid:
        raise PermissionError("This matter is restricted to named people.")
    if name == "find":
        res = [r for r in H["search"](inp["query"]) if not (r["type"] == "matter" and r["id"] in hid) and r.get("matter_id") not in hid]
        if inp.get("matter_id"):
            res = [r for r in res if r.get("matter_id") == inp["matter_id"] or (r["type"] == "matter" and r["id"] == inp["matter_id"])]
        if not res:
            return "Nothing found. Try other words, or matter_overview to see every document on a matter."
        def when(r):
            if r["type"] != "document":
                return ""
            d = db.one("SELECT d.uploaded_at, m.ref FROM documents d JOIN matters m ON m.id=d.matter_id WHERE d.id=?", r["id"])
            return f" [on {d['ref']}, added {str(d['uploaded_at'])[:10]}]" if d else ""
        return "\n".join(f"{r['type']} id={r['id']}" + (f" matter_id={r['matter_id']}" if r.get("matter_id") else "")
                         + f": {r['title']} ({r.get('sub', '')}){when(r)}" for r in res[:20])
    if name == "list_matters":
        t = f"%{inp.get('text', '')}%"
        rs = db.rows("""SELECT m.id, m.ref, m.title, m.status, m.area, c.name FROM matters m JOIN clients c ON c.id=m.client_id
                        WHERE c.name LIKE ? OR m.title LIKE ? OR m.ref LIKE ? ORDER BY m.id DESC LIMIT 60""", t, t, t)
        rs = [r for r in rs if r["id"] not in hid]
        return "\n".join(f"matter id={r['id']} {r['ref']}: {r['name']} · {r['title']} ({r['area']}, {r['status']})" for r in rs) or "No matters match."
    if name == "matter_overview":
        m = _matter(inp["matter_id"])
        docs = db.rows("SELECT id, filename, category, uploaded_at, summary FROM documents WHERE matter_id=? AND deleted_at IS NULL ORDER BY uploaded_at", m["id"])
        cards = H.get("cards", lambda mid: [])(m["id"])
        lines = [f"Matter id={m['id']} {m['ref']}: {m['client']} · {m['title']}", H["matter_record"](m["id"]),
                 "People and organisations on the matter: " + ("; ".join(
                     f"{c['role']}: {c['name']}" + (f" ({c['organisation']})" if c.get('organisation') else "")
                     + (f", email {c['email']}" if c.get('email') else "") + (f", ref {c['matter_reference'] or c['reference']}" if (c.get('matter_reference') or c.get('reference')) else "")
                     for c in cards) or "none recorded"),
                 f"Documents ({len(docs)}):"]
        for d in docs:
            lines.append(f"- id={d['id']} {d['uploaded_at'][:10]} [{d['category'] or ''}] {d['filename']}"
                         + (f" — {d['summary'][:150]}" if d.get("summary") else ""))
        return "\n".join(lines)
    if name == "read_document":
        d = _docrow(inp["document_id"])
        if d.get("matter_id") in hid:
            raise PermissionError("This matter is restricted to named people.")
        p = H["payload"](d)
        head = f"Document id={d['id']} '{d['filename']}' on matter {d['matter_id']}, added {d['uploaded_at'][:10]}."
        if p.get("pdf") is not None:
            import base64
            if len(p["pdf"]) > 25_000_000:
                return head + " It is a very large scan that can't be read here."
            return [{"type": "text", "text": head + " Scanned PDF follows."},
                    {"type": "document", "source": {"type": "base64", "media_type": "application/pdf",
                                                    "data": base64.b64encode(p["pdf"]).decode()}}]
        if p.get("image"):
            import base64
            ready = ai.prepare_image(*p["image"])
            if not ready:
                return head + " It is a picture in a format that can't be shown."
            data, mime = ready
            return [{"type": "text", "text": head + " Picture follows."},
                    {"type": "image", "source": {"type": "base64", "media_type": mime, "data": base64.b64encode(data).decode()}}]
        text = p.get("text") or ""
        size, part = 60000, max(1, int(inp.get("part") or 1))
        chunk = text[(part - 1) * size: part * size]
        parts = max(1, -(-len(text) // size))
        return f"{head} Part {part} of {parts}.\n\n{chunk}" if chunk else head + " (no more text)"
    if name == "write_document":
        m = _matter(inp["matter_id"])
        fn = re.sub(r'[\\/:*?"<>|\r\n]+', " ", inp["filename"]).strip()[:120] or "Draft"
        if not fn.lower().endswith(".docx"):
            fn += ".docx"
        r = _store(m["id"], fn, md_to_docx(inp["content"]), "application/vnd.openxmlformats-officedocument.wordprocessingml.document", who, "Drafts")
        chat["made"].append({"id": r["id"], "filename": fn, "matter_id": m["id"]})
        return f"Saved as document id={r['id']} '{fn}' in Drafts on {m['ref']}."
    if name == "form_fields":
        d = _docrow(inp["document_id"])
        data = crypto.load(d["stored_name"])
        low = d["filename"].lower()
        if low.endswith(".pdf"):
            f = _pdf_fields(data)
            return f or "This PDF has no fillable fields. Write the answers with write_document instead."
        if low.endswith(".docx"):
            return _docx_fields(data)
        return "Only Word (.docx) and PDF forms can be filled. Write the answers with write_document instead."
    if name == "fill_form":
        d = _docrow(inp["document_id"])
        data = crypto.load(d["stored_name"])
        low = d["filename"].lower()
        stem = d["filename"].rsplit(".", 1)[0]
        if low.endswith(".pdf"):
            out, n, bad = _pdf_fill(data, inp["values"])
            ext, mime = ".pdf", "application/pdf"
        elif low.endswith(".docx"):
            out, n, bad = _docx_fill(data, inp["values"])
            ext, mime = ".docx", "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        else:
            return "Only Word (.docx) and PDF forms can be filled."
        fn = re.sub(r'[\\/:*?"<>|\r\n]+', " ", inp.get("filename") or f"{stem} - DRAFT completed").strip()[:120]
        if not fn.lower().endswith(ext):
            fn += ext
        r = _store(d["matter_id"], fn, out, mime, who, "Drafts")
        chat["made"].append({"id": r["id"], "filename": fn, "matter_id": d["matter_id"]})
        return f"Filled {n} field(s); saved as document id={r['id']} '{fn}'." + (f" These keys weren't found: {bad[:30]}" if bad else "")
    if name == "save_official_form":
        m = _matter(inp["matter_id"])
        url = inp["url"].strip()
        host = urllib.parse.urlparse(url).hostname or ""
        if not url.startswith("https://") or not any(host == h or host.endswith("." + h) for h in OFFICIAL_HOSTS):
            return "Only official GOV.UK, justice.gov.uk or judiciary.uk addresses can be saved."
        req = urllib.request.Request(url, headers={"User-Agent": "Vellum"})
        with urllib.request.urlopen(req, timeout=60) as resp:
            final = urllib.parse.urlparse(resp.geturl()).hostname or ""
            if not any(final == h or final.endswith("." + h) for h in OFFICIAL_HOSTS):
                return "That address redirected away from GOV.UK, so it wasn't saved."
            data = resp.read(30_000_000)
            ctype = (resp.headers.get("Content-Type") or "").split(";")[0]
        fn = inp.get("filename") or urllib.parse.unquote(url.rstrip("/").rsplit("/", 1)[-1]) or "Official form"
        fn = re.sub(r'[\\/:*?"<>|\r\n]+', " ", fn).strip()[:120]
        if "." not in fn[-6:]:
            fn += {"application/pdf": ".pdf", "text/html": ".html"}.get(ctype, "")
        r = _store(m["id"], fn, data, ctype or None, who, "Court and tribunal")
        return f"Saved as document id={r['id']} '{fn}' ({len(data) // 1024} KB)."
    if name == "read_example":
        e = db.one("SELECT * FROM firm_examples WHERE id=?", inp["example_id"])
        return f"Example ({e['kind']}): {e['title']}\n\n{e['text'][:60000]}" if e else "No such example."
    if name == "add_note":
        m = _matter(inp["matter_id"])
        nid = db.run("INSERT INTO notes(matter_id, kind, title, body, created_by) VALUES (?,?,?,?,?)",
                     m["id"], "note", inp["title"][:200], inp["text"], f"{who} (Assistant)")
        return f"Note {nid} added to {m['ref']}."
    if name == "add_task":
        m = _matter(inp["matter_id"])
        due = inp.get("due_date") or None
        if due and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", due):
            return "due_date must be YYYY-MM-DD"
        if db.one("SELECT id FROM tasks WHERE matter_id=? AND lower(title)=lower(?) AND done=0", m["id"], inp["title"]):
            return "That task already exists."
        tid = db.run("INSERT INTO tasks(matter_id, title, due_date, created_by) VALUES (?,?,?,?)",
                     m["id"], inp["title"][:200], due, f"{who} (Assistant)")
        return f"Task {tid} added to {m['ref']}."
    if name == "convert_currency":
        r = currency.convert(float(inp["amount"]), inp["currency"], inp.get("date") or None, who)
        if r.get("needed"):
            return (f"No OANDA rate is available automatically for {r['currency']} on {r['date']}. Write "
                    f"[CHECK: OANDA rate for {r['currency']} on {r['date']}] and tell the user to type the rate from {r['link']} "
                    "into Vellum (Matter > ⋯ > Currency rates), then ask again.")
        return r["text"]
    return f"Unknown tool {name}"


def _step_label(name, inp):
    return {"find": lambda: f"Searching for “{inp.get('query', '')}”",
            "list_matters": lambda: "Looking at the matters list",
            "matter_overview": lambda: f"Reading the matter record (matter {inp.get('matter_id')})",
            "read_document": lambda: f"Reading {(db.one('SELECT filename FROM documents WHERE id=?', inp.get('document_id')) or {}).get('filename', 'a document')}",
            "write_document": lambda: f"Writing {inp.get('filename', 'a document')}",
            "form_fields": lambda: "Looking at the form's boxes",
            "fill_form": lambda: "Filling in the form",
            "save_official_form": lambda: "Downloading the official form",
            "read_example": lambda: "Looking at one of the firm's examples",
            "add_note": lambda: f"Adding a note: {inp.get('title', '')}",
            "add_task": lambda: f"Adding a task: {inp.get('title', '')}",
            "web_search": lambda: f"Searching GOV.UK: {inp.get('query', '')}",
            "web_fetch": lambda: f"Opening {inp.get('url', '')}"}.get(name, lambda: name)()


# ---------- the loop ----------

def _dump(blocks):
    return [b.model_dump(exclude_none=True) if hasattr(b, "model_dump") else b for b in blocks]


def _with_cache(messages):
    """Mark the end of the conversation so each round re-reads the earlier part from cache (much cheaper)."""
    out = [dict(m) for m in messages]
    last = out[-1]
    content = last["content"] if isinstance(last["content"], list) else [{"type": "text", "text": last["content"]}]
    content = [dict(b) for b in content]
    content[-1]["cache_control"] = {"type": "ephemeral"}
    last["content"] = content
    return out


def history(chat_id):
    return [{"role": r["role"], "content": json.loads(r["content"])}
            for r in db.rows("SELECT role, content FROM assistant_msgs WHERE chat_id=? ORDER BY id", chat_id)]


def ask(chat_id, text, user):
    """Start working on a new message in the background."""
    c = db.one("SELECT * FROM assistant_chats WHERE id=?", chat_id)
    if c["status"] == "working":
        raise ValueError("Still working on the last question")
    prefix = ""
    if c["matter_id"] and not db.one("SELECT id FROM assistant_msgs WHERE chat_id=?", chat_id):
        m = _matter(c["matter_id"])
        prefix = f"(This chat is about matter id={m['id']}, {m['ref']}: {m['client']} · {m['title']}.)\n\n"
    db.run("INSERT INTO assistant_msgs(chat_id, role, content, shown) VALUES (?,?,?,?)", chat_id, "user",
           json.dumps([{"type": "text", "text": prefix + text}]), text)
    db.run("UPDATE assistant_chats SET status='working', error=NULL, updated_at=?, title=COALESCE(title, ?) WHERE id=?",
           datetime.datetime.now().isoformat(timespec="seconds"), text[:80], chat_id)
    PROGRESS[chat_id] = []
    threading.Thread(target=_work, args=(chat_id, user), daemon=True).start()


def _work(chat_id, user):
    import anthropic
    chat = {"who": user["name"], "made": []}
    steps = PROGRESS[chat_id]
    cost = 0.0
    try:
        client = anthropic.Anthropic()
        messages = history(chat_id)
        c = db.one("SELECT matter_id FROM assistant_chats WHERE id=?", chat_id)
        m = db.one("SELECT area, matter_type FROM matters WHERE id=?", c["matter_id"]) if c and c["matter_id"] else None
        system = SYSTEM.format(today=datetime.date.today().strftime("%A %d %B %Y")) + playbook.text_for(
            m["area"] if m else None, m["matter_type"] if m else None) + lawupdates.context(m["area"] if m else "")
        final_text = ""
        for _ in range(MAX_ROUNDS):
            msg = ai.stream(                 # someone is waiting in the Ask Vellum panel: fast speed where allowed
                    client, None,
                    model=ai.MODEL, max_tokens=32000, system=system, tools=TOOLS,
                    thinking={"type": "adaptive"}, output_config={"effort": "high"},
                    messages=_with_cache(messages),
                    betas=["server-side-fallback-2026-07-01"], fallbacks="default")
            u = msg.usage
            searches = getattr(getattr(u, "server_tool_use", None), "web_search_requests", 0) or 0
            cost += ai.cost_gbp(ai.MODEL, u, searches)
            content = _dump(msg.content)
            messages.append({"role": "assistant", "content": content})
            db.run("INSERT INTO assistant_msgs(chat_id, role, content) VALUES (?,?,?)", chat_id, "assistant", json.dumps(content))
            for b in msg.content:
                if b.type == "server_tool_use":
                    steps.append(_step_label(b.name, b.input or {}))
            if msg.stop_reason == "pause_turn":
                continue
            if msg.stop_reason == "refusal":
                final_text = "I can't help with that one. Please do it by hand."
                break
            uses = [b for b in msg.content if b.type == "tool_use"]
            if msg.stop_reason == "max_tokens" and uses:
                results = [{"type": "tool_result", "tool_use_id": b.id, "is_error": True,
                            "content": "Your answer was cut off before this tool call finished. Do it in smaller pieces."} for b in uses]
            elif not uses:
                final_text = "".join(b.text for b in msg.content if b.type == "text")
                break
            else:
                results = []
                for b in uses:
                    steps.append(_step_label(b.name, b.input or {}))
                    try:
                        out = run_tool(b.name, b.input or {}, chat)
                        results.append({"type": "tool_result", "tool_use_id": b.id, "content": out})
                    except Exception as e:
                        results.append({"type": "tool_result", "tool_use_id": b.id, "is_error": True,
                                        "content": f"{e.__class__.__name__}: {str(e)[:300]}"})
            messages.append({"role": "user", "content": results})
            db.run("INSERT INTO assistant_msgs(chat_id, role, content) VALUES (?,?,?)", chat_id, "user", json.dumps(results))
        else:
            final_text = "I stopped because this was taking too many steps. Ask me to carry on, or narrow it down."
        db.run("UPDATE assistant_msgs SET shown=?, steps=? WHERE id=(SELECT MAX(id) FROM assistant_msgs WHERE chat_id=? AND role='assistant')",
               final_text, json.dumps({"steps": steps, "made": chat["made"]}), chat_id)
        db.run("UPDATE assistant_chats SET status='idle', cost_gbp=cost_gbp+?, updated_at=? WHERE id=?",
               round(cost, 3), datetime.datetime.now().isoformat(timespec="seconds"), chat_id)
    except Exception as e:
        traceback.print_exc()
        db.run("UPDATE assistant_chats SET status='idle', error=?, cost_gbp=cost_gbp+? WHERE id=?",
               problems.background("Ask Vellum", e), round(cost, 3), chat_id)
        # keep the conversation valid: drop a trailing assistant turn that asked for tools we never answered
        last = db.one("SELECT id, role, content FROM assistant_msgs WHERE chat_id=? ORDER BY id DESC LIMIT 1", chat_id)
        if last and last["role"] == "assistant" and '"tool_use"' in last["content"]:
            db.run("DELETE FROM assistant_msgs WHERE id=?", last["id"])
    finally:
        db.audit(user["username"], "assistant", None, f"chat {chat_id}: {len(steps)} steps, £{cost:.2f}")
        PROGRESS.pop(chat_id, None)


def view(chat_id):
    c = db.one("SELECT * FROM assistant_chats WHERE id=?", chat_id)
    msgs = []
    for r in db.rows("SELECT id, role, shown, steps, created_at FROM assistant_msgs WHERE chat_id=? AND shown IS NOT NULL ORDER BY id", chat_id):
        extra = json.loads(r["steps"]) if r["steps"] else {}
        msgs.append({"role": r["role"], "text": r["shown"], "steps": extra.get("steps", []), "made": extra.get("made", []),
                     "at": r["created_at"]})
    return {**c, "messages": msgs, "progress": list(PROGRESS.get(chat_id, []))}
