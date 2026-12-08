"""How we work: the firm's own instructions that every AI job reads.

Admins write it once in plain English (Settings > How we work): how the firm writes,
how it runs each kind of matter, and examples of its best work. Claude follows it, so
drafts come out in the firm's style and only need checking.
"""
from . import db

SECTIONS = [
    ("firm", "About the firm",
     "Who we are, who does what, and anything the AI should know about the firm.",
     "Sony Law is a small firm in St Albans practising family, immigration, asylum and human rights law.\n"
     "The principal solicitor supervises all work. Letters go out in the name of the fee earner on the matter."),
    ("style", "How we write",
     "Tone, spelling, layout and sign-off for everything we write.",
     "Plain British English. Short sentences. Explain legal terms the first time they are used.\n"
     "Dates as 8 December 2026. Money as £1,250.00.\n"
     "Letters: our reference and the client's Home Office or court reference at the top, a heading line in bold, "
     "numbered paragraphs for anything over a page, and 'Yours sincerely' when we name the person, "
     "'Yours faithfully' when we don't."),
    ("letters", "Letters and emails to clients",
     "What clients should always be told, and how.",
     "Always end with what happens next, what we need from the client and by when.\n"
     "Many clients don't have English as a first language: keep it simple and offer a call to explain.\n"
     "Never promise an outcome."),
    ("immigration", "How we run immigration and asylum matters",
     "Our usual steps, checks and documents for immigration work.",
     "Check every refusal against the Immigration Rules and the Home Office guidance in force on the date of decision.\n"
     "Diarise appeal deadlines the day the decision arrives.\n"
     "Witness statements in the client's own words, in the first person, with numbered paragraphs and a statement of truth."),
    ("family", "How we run family matters",
     "Our usual steps, checks and documents for family work.",
     "Record time on every family matter.\n"
     "Follow the Family Procedure Rules and practice directions; bundles under PD27A.\n"
     "Safeguarding and domestic abuse issues are raised with the solicitor straight away."),
    ("never", "Things the AI must never do",
     "Hard rules.",
     "Never invent facts, dates, case law or document contents.\n"
     "Never send anything: everything is a draft for a person to check.\n"
     "Never give a client advice in the firm's name without saying it needs the solicitor's approval."),
]
KINDS = ["Letter to client", "Letter to Home Office", "Letter to court or tribunal", "Witness statement",
         "Grounds of appeal", "Skeleton argument", "Attendance note", "Email", "Other"]

SCHEMA = """
CREATE TABLE IF NOT EXISTS firm_examples (
  id INTEGER PRIMARY KEY, title TEXT NOT NULL, kind TEXT, text TEXT NOT NULL, added_by TEXT,
  created_at TEXT DEFAULT CURRENT_TIMESTAMP
);
"""


def init():
    with db.tx() as c:
        c.executescript(SCHEMA)
        for key, _, _, default in SECTIONS:
            c.execute("INSERT OR IGNORE INTO settings(key, value) VALUES (?, ?)", ("howwework." + key, default))


def get_all():
    out = []
    for key, title, hint, _ in SECTIONS:
        out.append({"key": key, "title": title, "hint": hint, "text": db.setting("howwework." + key)})
    types = {r["key"][len("howwework.type:"):]: r["value"]
             for r in db.rows("SELECT key, value FROM settings WHERE key LIKE 'howwework.type:%'")}
    return {"sections": out, "types": types,
            "examples": db.rows("SELECT id, title, kind, length(text) AS size, added_by, created_at FROM firm_examples ORDER BY kind, title"),
            "kinds": KINDS}


def save(key, text):
    if key not in {k for k, *_ in SECTIONS} and not key.startswith("type:"):
        raise ValueError("Unknown section")
    db.run("INSERT OR REPLACE INTO settings(key, value) VALUES (?, ?)", "howwework." + key, text.strip()[:20000])


def text_for(area: str | None = None, matter_type: str | None = None, with_examples: bool = True) -> str:
    """The block appended to every AI request's instructions."""
    parts = []
    for key, title, _, _ in SECTIONS:
        if key in ("immigration", "family") and area and area != key:
            continue
        t = db.setting("howwework." + key).strip()
        if t:
            parts.append(f"## {title}\n{t}")
    if matter_type:
        t = db.setting("howwework.type:" + matter_type).strip()
        if t:
            parts.append(f"## {matter_type} matters\n{t}")
    if with_examples:
        ex = db.rows("SELECT id, title, kind FROM firm_examples ORDER BY kind, title")
        if ex:
            parts.append("## Examples of our work (use read_example to see one, and copy its style)\n"
                         + "\n".join(f"- example id={e['id']}: {e['kind']}: {e['title']}" for e in ex))
    if not parts:
        return ""
    return ("\n\n<how_we_work>\nThe firm's own instructions. Follow them; where they conflict with a general habit of "
            "yours, the firm's instructions win (but never break the rules about accuracy and citations).\n\n"
            + "\n\n".join(parts) + "\n</how_we_work>")


def example_excerpts(kind_words: str, limit_chars: int = 12000) -> str:
    """For one-shot AI jobs: the firm's examples of this kind of document, as a style guide."""
    if not kind_words:
        return ""
    rows = db.rows("SELECT title, kind, text FROM firm_examples WHERE kind LIKE ? ORDER BY id DESC LIMIT 3", f"%{kind_words}%")
    out, used = [], 0
    for r in rows:
        t = r["text"][: max(0, limit_chars - used)]
        if not t:
            break
        used += len(t)
        out.append(f"<example title=\"{r['title']}\" kind=\"{r['kind']}\">\n{t}\n</example>")
    return ("\n\nExamples of how this firm writes this kind of document (copy the style and layout, not the facts):\n"
            + "\n".join(out)) if out else ""


# ---------- the firm's own saved jobs for Claude ----------
# Stored as JSON in settings: [{"id", "title", "text", "matter": bool}]. Shown on Ask Claude, on every matter's
# Ask Claude menu, and in Claude under + > Vellum.

def jobs() -> list[dict]:
    import json
    try:
        out = json.loads(db.setting("claude_jobs") or "[]")
    except ValueError:
        out = []
    return [j for j in out if isinstance(j, dict) and j.get("title") and j.get("text")]


def save_job(title: str, text: str, matter: bool, job_id: int | None = None) -> dict:
    import json
    title, text = (title or "").strip()[:80], (text or "").strip()[:6000]
    if not title or not text:
        raise ValueError("Give the job a name and say what Claude should do.")
    js = jobs()
    if job_id:
        j = next((x for x in js if x["id"] == job_id), None)
        if not j:
            raise ValueError("No such job")
        j.update(title=title, text=text, matter=bool(matter))
    else:
        j = {"id": max([x["id"] for x in js] + [0]) + 1, "title": title, "text": text, "matter": bool(matter)}
        js.append(j)
    db.run("INSERT INTO settings(key, value) VALUES ('claude_jobs', ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", json.dumps(js))
    return j


def delete_job(job_id: int):
    import json
    js = [x for x in jobs() if x["id"] != job_id]
    db.run("INSERT INTO settings(key, value) VALUES ('claude_jobs', ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", json.dumps(js))
