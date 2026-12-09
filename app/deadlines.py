"""Spot deadlines, hearings and appointments in anything that arrives on an open matter (emails, their
attachments, letters, orders, scans, voice notes) and put them on the to-do list of the person running the
case. Uses the cheap fast model; only the text of the document is sent, with the client's details hidden.

Nothing is done for documents Vellum or the AI wrote itself, for closed matters, or for bulk imports.
"""
import datetime
import json
import re

from . import ai, db, search

SCHEMA_COLS = (("tasks", "source_doc_id", "INTEGER"), ("tasks", "auto", "INTEGER DEFAULT 0"),
               ("tasks", "urgent", "INTEGER DEFAULT 0"), ("tasks", "source_quote", "TEXT"),
               ("tasks", "kind", "TEXT"), ("tasks", "dismissed", "INTEGER DEFAULT 0"),
               ("documents", "dates_checked", "INTEGER DEFAULT 0"))

PROMPT = """Today is {today}. This document has just arrived on a {area} law matter at a UK law firm
(document: "{name}"). List every date by which the firm, the client or anyone else must do something, every
hearing, appointment or interview, and every deadline it sets (filing, serving, uploading documents, paying a
fee, replying, attending). Work out the actual date where it says e.g. "within 14 days of the date of this
letter" (give the date you calculated and say so in the quote). Ignore dates that are only history (dates of
birth, past events, dates letters were sent) and anything before today. If there's nothing to do by a date,
return an empty list. Mark urgent=true if it is due within 7 days, or the document says urgent/immediately.
The title must say what has to be done, briefly, e.g. "Upload all documents to the Home Office".

Also add these dates even though the letter may not spell them out (say "calculated" in the quote):
- A Home Office REFUSAL with a right of appeal: "Appeal deadline (First-tier Tribunal)" (kind deadline,
  urgent): 14 days after the date the decision was sent if the client is in the UK; 28 days after they
  received it if they are outside the UK. If you can't tell where they are, use 14 days.
- A GRANT of leave, visa, eVisa or BRP that expires: "Visa expires: client's leave ends" on the expiry date
  (kind deadline), AND "Start the extension / settlement application" 3 months before the expiry date
  (kind deadline). Ignore the 800-day limit for these two.
- A court order or tribunal direction with a time limit: the calculated date for each step.

Where a date is set by one of these rules, give its key as rule and the date the rule counts from as
counted_from (YYYY-MM-DD); Vellum then counts it exactly, skipping weekends and bank holidays where the rule
says so. Otherwise rule is "none" and counted_from is "".
{rules}"""

SCHEMA = {"type": "object", "additionalProperties": False, "required": ["items"], "properties": {"items": {
    "type": "array", "items": {"type": "object", "additionalProperties": False,
                               "required": ["title", "due_date", "kind", "urgent", "quote", "rule", "counted_from"],
                               "properties": {"title": {"type": "string"},
                                              "due_date": {"type": "string", "description": "YYYY-MM-DD"},
                                              "kind": {"type": "string", "enum": ["deadline", "hearing", "appointment"]},
                                              "urgent": {"type": "boolean"},
                                              "quote": {"type": "string", "description": "the words in the document that set this date"},
                                              "rule": {"type": "string", "description": "a rule key from the list, or none"},
                                              "counted_from": {"type": "string", "description": "YYYY-MM-DD the rule counts from, or empty"}}}}}}


def init():
    with db.tx() as c:
        for table, col, typ in SCHEMA_COLS:
            if col not in [r[1] for r in c.execute(f"PRAGMA table_info({table})")]:
                c.execute(f"ALTER TABLE {table} ADD COLUMN {col} {typ}")


def owner(m: dict) -> str | None:
    return m.get("person_acting") or m.get("person_responsible") or m.get("fee_earner")


def _similar(a: str, b: str) -> bool:
    wa, wb = set(re.findall(r"[a-z]{3,}", a.lower())), set(re.findall(r"[a-z]{3,}", b.lower()))
    return bool(wa and wb) and len(wa & wb) / min(len(wa), len(wb)) >= 0.5


def find(text: str, name: str, area: str, client: dict) -> tuple[list[dict], float]:
    import anthropic
    today = datetime.date.today()
    from . import workflows
    rules = "\n".join(f"- {r['key']}: {r['label']} (counts from: {r['start'].lower()})" for r in workflows.rules_for(area)
                      if not r["key"].startswith("custom") and not r.get("start2"))
    prompt = PROMPT.format(today=today.isoformat(), area=area or "", name=name, rules=rules)
    msg = anthropic.Anthropic().messages.create(
        model=ai.FAST_MODEL, max_tokens=4000,
        output_config={"effort": "low", "format": {"type": "json_schema", "schema": SCHEMA}},
        messages=[{"role": "user", "content": prompt + "\n\n<document>\n" + ai.redact(text[:60000], client) + "\n</document>"}])
    if msg.stop_reason == "refusal":
        return [], 0.0
    out = json.loads("".join(b.text for b in msg.content if getattr(b, "type", "") == "text") or "{}")
    items = []
    for it in out.get("items", []):
        rule, start = it.get("rule") or "none", (it.get("counted_from") or "")[:10]
        if rule in workflows.RULE and not rule.startswith("custom") and start:
            try:
                r = workflows.work_out(rule, start)
                it["due_date"] = r["due"]
                it["quote"] = (it.get("quote") or "") + " [Counted by Vellum: " + " ".join(r["steps"]) + f" {r['authority']}]"
            except ValueError:
                pass
        try:
            d = datetime.date.fromisoformat(it["due_date"][:10])
        except ValueError:
            continue
        if d < today or d > today + datetime.timedelta(days=4000):
            continue
        it["due_date"] = d.isoformat()
        it["urgent"] = bool(it.get("urgent")) or (d - today).days <= 7
        it["title"] = ai.restore(it["title"], client)[:180]
        it["quote"] = ai.restore(it.get("quote", ""), client)[:900]
        items.append(it)
    return items, ai.cost_gbp(ai.FAST_MODEL, msg.usage)


def scan(doc_id: int, text: str | None = None, auto: bool = True) -> list[int]:
    """Look for dates in one document; returns the ids of tasks added.
    auto: run by itself when the document arrived (waits while the monthly AI budget is used up), not by a person."""
    if not ai.available():
        return []
    d = db.one("SELECT * FROM documents WHERE id=?", doc_id)
    if not d or d.get("dates_checked") or d.get("deleted_at"):
        return []
    db.run("UPDATE documents SET dates_checked=1 WHERE id=?", doc_id)
    by = d.get("uploaded_by") or ""
    if ai.ai_made(by) or by.startswith(("Vellum", "Casebook")) and "voice note, AI" not in by:
        return []
    m = db.one("SELECT * FROM matters WHERE id=?", d["matter_id"])
    if not m or m["status"] == "Closed":
        return []
    text = text if text is not None else search.extract_text(d)
    if len((text or "").strip()) < 40:
        return []
    if auto and not ai.automatic_ok("Finding dates in a new document"):
        # nothing may be missed: the document stays unchecked (Find dates on it still works) and its owner is told
        db.run("UPDATE documents SET dates_checked=0 WHERE id=?", doc_id)
        if not db.one("SELECT 1 FROM tasks WHERE source_doc_id=? AND created_by='Vellum (budget used up)' AND done=0", doc_id):
            db.run("""INSERT INTO tasks(matter_id, title, due_date, assigned_to, created_by, source_doc_id, auto, urgent)
                      VALUES (?,?,?,?,?,?,1,0)""", m["id"],
                   f"Check “{d['filename']}” for deadlines yourself: the firm's AI budget for this month is used up, so Vellum didn't read it for dates",
                   datetime.date.today().isoformat(), owner(m), "Vellum (budget used up)", doc_id)
        return []
    client = db.one("SELECT * FROM clients WHERE id=?", m["client_id"]) or {}
    try:
        items, cost = find(text, d["filename"], m["area"], client)
    except Exception as e:
        # don't fail quietly: put the document back for another try, and tell the person by a to-do
        db.run("UPDATE documents SET dates_checked=0 WHERE id=?", doc_id)
        db.audit("Vellum", "dates_check_failed", m["id"], f"{d['filename']}: {e.__class__.__name__}")
        if not db.one("SELECT 1 FROM tasks WHERE source_doc_id=? AND created_by='Vellum (couldn''t check)' AND done=0", doc_id):
            db.run("""INSERT INTO tasks(matter_id, title, due_date, assigned_to, created_by, source_doc_id, auto, urgent)
                      VALUES (?,?,?,?,?,?,1,0)""", m["id"], f"Check “{d['filename']}” for deadlines yourself: Vellum couldn't read it for dates",
                   datetime.date.today().isoformat(), owner(m), "Vellum (couldn't check)", doc_id)
        return []
    who = owner(m)
    added = []
    for it in items:
        same = db.rows("SELECT id, title FROM tasks WHERE matter_id=? AND due_date=? AND done=0", m["id"], it["due_date"])
        if any(_similar(s["title"], it["title"]) for s in same):
            continue
        tid = db.run("""INSERT INTO tasks(matter_id, title, due_date, assigned_to, created_by, source_doc_id, auto, urgent,
                        source_quote, kind) VALUES (?,?,?,?,?,?,?,?,?,?)""",
                     m["id"], it["title"], it["due_date"], who, "Vellum (found in a document)", doc_id, 1,
                     1 if it["urgent"] else 0, it["quote"], it["kind"])
        added.append(tid)
        # a hearing earlier than the matter's next key date becomes the next key date
        if (it["kind"] == "hearing" or it["title"].lower().startswith("appeal deadline")) and (not m.get("next_date") or m["next_date"] < datetime.date.today().isoformat()
                                         or it["due_date"] < m["next_date"]):
            db.run("UPDATE matters SET next_date=?, next_date_note=? WHERE id=?", it["due_date"], it["title"][:120], m["id"])
            m["next_date"] = it["due_date"]
    db.audit("Vellum", "dates_checked", m["id"], f"{d['filename']}: {len(added)} new (£{cost:.3f})")
    return added
