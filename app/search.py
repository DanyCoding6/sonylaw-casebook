"""Find anything: matters, clients and documents (including the words inside them).

Handles everyday phrasing, typed or spoken, e.g.
  "find Amina's refusal letter"   "open the Sam Example matter"
  "PA/00001/2026"                 "documents mentioning internal relocation"
"""
import io
import re

from . import db, crypto

FILLER = {"find", "open", "show", "me", "get", "the", "a", "an", "for", "of", "please", "can", "you",
          "file", "files", "document", "documents", "doc", "docs", "matter", "matters", "case", "client",
          "go", "to", "take", "bring", "up", "pull", "with", "mentioning", "about", "where", "is", "my", "our",
          "in", "on", "that", "says", "say"}


def init():
    with db.tx() as c:
        c.execute("CREATE VIRTUAL TABLE IF NOT EXISTS doc_text USING fts5("
                  "document_id UNINDEXED, matter_id UNINDEXED, filename, body, tokenize='porter unicode61')")


def _docx_text(data: bytes) -> str:
    """A Word document's words in reading order, tables included (schedules, chronologies, evidence tables)."""
    import docx
    body = docx.Document(io.BytesIO(data)).element.body
    words = lambda el: "".join(t.text or "" for t in el.iter() if t.tag.endswith("}t"))
    out = []
    for el in body.iterchildren():
        tag = el.tag.rsplit("}", 1)[-1]
        if tag == "p":
            out.append(words(el))
        elif tag == "tbl":
            for tr in el.iter():
                if tr.tag.endswith("}tr"):
                    cells = [" ".join(words(p) for p in tc.iter() if p.tag.endswith("}p")).strip()
                             for tc in tr if tc.tag.endswith("}tc")]
                    out.append(" | ".join(cells))
    return "\n".join(out)


def extract_text(d: dict) -> str:
    try:
        if d.get("ocr_name"):
            data, name = crypto.load(d["ocr_name"]), "x.pdf"
        else:
            data, name = crypto.load(d["stored_name"]), d["filename"].lower()
        if name.endswith(".pdf"):
            from pypdf import PdfReader
            return "\n".join((p.extract_text() or "") for p in PdfReader(io.BytesIO(data)).pages)
        if name.endswith(".docx"):
            return _docx_text(data)
        if name.endswith((".txt", ".csv", ".md")):
            return data.decode("utf-8", "replace")
        if name.endswith((".eml", ".msg")):
            from . import emails
            e = emails.parse_msg(data) if name.endswith(".msg") else emails.parse_eml(data)
            return f"From: {e['from']}\nTo: {e['to']}\nDate: {e['date']}\nSubject: {e['subject']}\n\n{e['text']}"
    except Exception:
        pass
    return ""


def index_document(doc_id: int):
    d = db.one("SELECT * FROM documents WHERE id=?", doc_id)
    if not d:
        return
    body = extract_text(d)
    with db.tx() as c:
        c.execute("DELETE FROM doc_text WHERE document_id=?", (doc_id,))
        c.execute("INSERT INTO doc_text(document_id, matter_id, filename, body) VALUES (?,?,?,?)",
                  (doc_id, d["matter_id"], d["filename"], body[:2_000_000]))


def remove_document(doc_id: int):
    db.run("DELETE FROM doc_text WHERE document_id=?", doc_id)


def index_missing():
    for r in db.rows("SELECT id FROM documents WHERE deleted_at IS NULL AND id NOT IN (SELECT document_id FROM doc_text)"):
        index_document(r["id"])


def _words(q: str):
    q = q.lower().replace("’", "'")
    q = re.sub(r"'s\b", "", q)
    return [w for w in re.findall(r"[\w/\-]+", q) if w not in FILLER]


def search(q: str, limit: int = 12):
    words = _words(q)
    if not words:
        return []
    results = []

    # 1. exact references (matter ref, court ref, Home Office ref)
    for w in words:
        for m in db.rows("""SELECT m.id, m.ref, m.title, m.court_ref, c.name FROM matters m JOIN clients c ON c.id=m.client_id
                            WHERE lower(m.ref)=? OR lower(m.court_ref)=? OR lower(c.ho_ref)=?""", w, w, w):
            results.append({"type": "matter", "id": m["id"], "title": f"{m['name']} · {m['title']}",
                            "sub": f"{m['ref']} {m['court_ref'] or ''}", "score": 100})

    # 2. which clients does the query name?
    clients = db.rows("SELECT id, name FROM clients")
    named, rest = set(), []
    for w in words:
        hit = [c["id"] for c in clients if w in c["name"].lower().split()]
        if hit and len(w) > 2:
            named.update(hit)
        else:
            rest.append(w)
    matter_ids = [r["id"] for r in db.rows(
        f"SELECT id FROM matters WHERE client_id IN ({','.join('?' * len(named))})", *named)] if named else []

    # matters for the named client(s)
    for mid in matter_ids:
        m = db.one("SELECT m.*, c.name FROM matters m JOIN clients c ON c.id=m.client_id WHERE m.id=?", mid)
        s = 85 if not rest else (75 if all(w in m["title"].lower() for w in rest) else 40)
        results.append({"type": "matter", "id": mid, "title": f"{m['name']} · {m['title']}",
                        "sub": f"{m['ref']} · {m['status']}", "score": s})

    # matters by title words
    if rest and not named:
        like = " AND ".join(["(lower(m.title) LIKE ? OR lower(c.name) LIKE ?)"] * len(rest))
        args = [a for w in rest for a in (f"%{w}%", f"%{w}%")]
        for m in db.rows(f"SELECT m.id, m.ref, m.title, c.name FROM matters m JOIN clients c ON c.id=m.client_id WHERE {like} LIMIT 8", *args):
            results.append({"type": "matter", "id": m["id"], "title": f"{m['name']} · {m['title']}", "sub": m["ref"], "score": 50})

    # people and organisations on matters (the other side, their solicitor, counsel, a caseworker)
    ws = [w for w in words if len(w) > 2]
    if ws:
        like = " AND ".join(["(lower(k.name) LIKE ? OR lower(COALESCE(k.organisation,'')) LIKE ?)"] * len(ws))
        for r in db.rows(f"""SELECT mc.matter_id, mc.role, k.name AS card, k.organisation, m.ref, m.title, c.name
                             FROM cards k JOIN matter_cards mc ON mc.card_id=k.id JOIN matters m ON m.id=mc.matter_id
                             JOIN clients c ON c.id=m.client_id WHERE {like} ORDER BY m.created_at DESC LIMIT 8""",
                         *[a for w in ws for a in (f"%{w}%", f"%{w}%")]):
            who = r["card"] + (f", {r['organisation']}" if r["organisation"] and r["organisation"] != r["card"] else "")
            results.append({"type": "matter", "id": r["matter_id"], "title": f"{r['name']} · {r['title']}",
                            "sub": f"{r['ref']} · {r['role']}: {who}", "score": 60})

    # 3. documents: filename first, then the words inside
    if rest or matter_ids:
        scope = f"AND d.matter_id IN ({','.join('?' * len(matter_ids))})" if matter_ids else ""
        terms = rest or [""]
        like = " AND ".join(["lower(d.filename) LIKE ?"] * len(terms))
        for d in db.rows(f"""SELECT d.id, d.filename, d.matter_id, d.sensitive, c.name FROM documents d
                             JOIN matters m ON m.id=d.matter_id JOIN clients c ON c.id=m.client_id
                             WHERE {like} {scope} AND d.deleted_at IS NULL ORDER BY d.uploaded_at DESC LIMIT 15""",
                         *[f"%{w}%" for w in terms], *matter_ids):
            results.append({"type": "document", "id": d["id"], "matter_id": d["matter_id"], "title": d["filename"],
                            "sub": d["name"], "sensitive": d["sensitive"], "score": 80 if rest else 40})
        if rest:
            fts = " ".join(f'"{w}"*' if len(w) > 2 else f'"{w}"' for w in rest)
            try:
                rows = db.rows(f"""SELECT t.document_id, t.matter_id, snippet(doc_text, 3, '[', ']', '…', 12) AS snip,
                                   bm25(doc_text) AS rank FROM doc_text t WHERE doc_text MATCH ?
                                   {"AND t.matter_id IN (" + ",".join("?" * len(matter_ids)) + ")" if matter_ids else ""}
                                   ORDER BY rank LIMIT 15""", fts, *matter_ids)
            except Exception:
                rows = []
            for r in rows:
                d = db.one("""SELECT d.filename, d.sensitive, c.name FROM documents d JOIN matters m ON m.id=d.matter_id
                              JOIN clients c ON c.id=m.client_id WHERE d.id=?""", r["document_id"])
                if d:
                    results.append({"type": "document", "id": r["document_id"], "matter_id": r["matter_id"],
                                    "title": d["filename"], "sub": f"{d['name']} · “{r['snip']}”",
                                    "sensitive": d["sensitive"], "score": 55})

    # de-duplicate, keep best score
    best = {}
    for r in results:
        k = (r["type"], r["id"])
        if k not in best or r["score"] > best[k]["score"]:
            best[k] = r
    return sorted(best.values(), key=lambda r: -r["score"])[:limit]
