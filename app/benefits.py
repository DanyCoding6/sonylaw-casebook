"""Spot disability and carer's benefits in the documents on a family visa file.

If the sponsor (the partner in the UK) receives one of the benefits listed in Appendix FM (E-ECP.3.3, E-LTRP.3.3,
and E-ECC.2.3 / E-LTRC.2.3 for children), the minimum income requirement doesn't apply and the application is
made under the adequate maintenance test instead. Bank statements often show it ("DWP PIP") when nobody has
mentioned it, so every document that arrives on a family visa file is read for these words. No AI is used:
it is a plain word search, so it is free, instant and works with AI switched off.

Each benefit is flagged once per matter (later sightings are added to the same flag) and goes on the to-do list
of the person running the case. Staff mark it checked or not relevant.
"""
import datetime
import json
import re

from . import db

# Matter types where Appendix FM's financial requirement can matter.
FM_TYPES = {"Spouse / partner visa", "Family visa (child or parent)", "Visa extension", "Indefinite leave to remain",
            "Human rights claim", "Human rights appeal", "Upper Tribunal appeal", "Other immigration"}
FM_WORDS = re.compile(r"spouse|partner|fianc|wife|husband|civil partner|appendix fm|flr\s*\(?m|set\s*\(?m|family visa|parent visa|child visa",
                      re.I)

# key, name, words to look for (abbreviations only in capitals, as banks print them), kind
# kind "listed": named in E-ECP.3.3 / E-LTRP.3.3. "hint": suggests one of them is paid.
BENEFITS = [
    ("pip", "Personal Independence Payment (PIP)", r"personal\s+independence\s+pay|(?-i:\bPIP\b)", "listed"),
    ("dla", "Disability Living Allowance (DLA)", r"disability\s+living\s+allow|(?-i:\bDLA\b)", "listed"),
    ("aa", "Attendance Allowance", r"\battendance\s+allow|(?-i:\bDWP\s*AA\b|\bAA\s*DWP\b)", "listed"),
    ("ca", "Carer's Allowance", r"\bcarer'?s?\s+allow|(?-i:\bDWP\s*CA\b|\bCA\s*DWP\b)", "listed"),
    ("sda", "Severe Disablement Allowance", r"severe\s+disablement|(?-i:\bDWP\s*SDA\b)", "listed"),
    ("iidb", "Industrial Injuries Disablement Benefit", r"industrial\s+injur(?:y|ies)\s+disablement|(?-i:\bIIDB\b)", "listed"),
    ("afip", "Armed Forces Independence Payment", r"armed\s+forces\s+independence|(?-i:\bAFIP\b)", "listed"),
    ("gip", "Guaranteed Income Payment (Armed Forces Compensation Scheme)", r"guaranteed\s+income\s+payment|(?-i:\bAFCS\b)", "listed"),
    ("wps", "a War Pensions Scheme payment (War Disablement Pension, Constant Attendance Allowance or Mobility Supplement)",
     r"war\s+disablement\s+pension|war\s+pensions?\s+scheme|constant\s+attendance\s+allow|mobility\s+supplement", "listed"),
    ("pol", "Police Injury Pension", r"police\s+injury\s+pension", "listed"),
    ("adp", "Adult Disability Payment (Scotland)", r"adult\s+disability\s+payment|(?-i:\bADP\b\s*(?:SSS|SOC\s*SEC))|(?-i:\bSSS\s*ADP\b)", "listed"),
    ("cdp", "Child Disability Payment (Scotland)", r"child\s+disability\s+payment", "listed"),
    ("padp", "Pension Age Disability Payment (Scotland)", r"pension\s+age\s+disability", "listed"),
    ("csp", "Carer Support Payment (Scotland)", r"carer'?s?\s+support\s+payment", "listed"),
    ("sadla", "Scottish Adult Disability Living Allowance", r"scottish\s+adult\s+disability", "listed"),
    ("sss", "a payment from Social Security Scotland", r"social\s+security\s+scot", "hint"),
    ("mot", "Motability payments", r"\bmotability\b", "hint"),
]
PATTERNS = [(k, name, re.compile(rx, re.I), kind) for k, name, rx, kind in BENEFITS]

RULE_TEXT = ("If the sponsor (the partner in the UK) receives it, the minimum income requirement (the £29,000 rule) "
             "does not apply. The application can go in under adequate maintenance instead: the household's income after "
             "housing costs must be at least what a British family of the same size would get on Income Support "
             "(Appendix FM E-ECP.3.3 and E-LTRP.3.3; for children E-ECC.2.3 and E-LTRC.2.3). Evidence: the letter from DWP, "
             "Social Security Scotland or Veterans UK confirming entitlement and amount, and a bank statement from the 12 months "
             "before the application showing it paid. It doesn't help on the 10-year route, and if the sponsor stops "
             "receiving it the income rule applies again at the next application. If it is the applicant who receives it, "
             "check their visa conditions: it is a public fund.")
HINT_TEXT = {
    "sss": "Social Security Scotland pays Adult Disability Payment, Child Disability Payment, Pension Age Disability Payment "
           "and Carer Support Payment, which all count, but also payments that don't. Check what this payment is. ",
    "mot": "Motability is usually paid for from the mobility part of PIP or DLA (or Armed Forces Independence Payment, or "
           "the War Pensions Mobility Supplement). Ask who gets the benefit behind it. ",
}


def init():
    with db.tx() as c:
        c.execute("""CREATE TABLE IF NOT EXISTS matter_flags (
            id INTEGER PRIMARY KEY, matter_id INTEGER NOT NULL, kind TEXT NOT NULL, key TEXT NOT NULL,
            title TEXT NOT NULL, detail TEXT, sources TEXT DEFAULT '[]', status TEXT DEFAULT 'open',
            created_at TEXT DEFAULT CURRENT_TIMESTAMP, closed_by TEXT, closed_at TEXT, task_id INTEGER,
            UNIQUE(matter_id, kind, key))""")


def applies(m: dict) -> bool:
    if not m or m.get("area") != "immigration" or m.get("status") == "Closed":
        return False
    if m.get("matter_type") in ("Spouse / partner visa", "Family visa (child or parent)"):
        return True
    return m.get("matter_type") in FM_TYPES and bool(FM_WORDS.search(f"{m.get('title') or ''} {m.get('notes') or ''}")) \
        or (not m.get("matter_type") and bool(FM_WORDS.search(m.get("title") or "")))


def find(text: str) -> list[dict]:
    """[{key, name, kind, lines: [the lines it was seen on]}]"""
    found = {}
    lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip()]
    for ln in lines:
        for key, name, rx, kind in PATTERNS:
            if rx.search(ln):
                f = found.setdefault(key, {"key": key, "name": name, "kind": kind, "lines": []})
                if len(f["lines"]) < 3:
                    f["lines"].append(re.sub(r"\s+", " ", ln)[:160])
    # a Social Security Scotland line that names the benefit is covered by that benefit, and Motability by PIP or DLA
    if "sss" in found and any(k in found for k in ("adp", "cdp", "padp", "csp")):
        del found["sss"]
    if "mot" in found and any(k in found for k in ("pip", "dla", "afip", "wps", "adp", "cdp")):
        del found["mot"]
    return list(found.values())


def scan(doc_id: int, text: str | None = None) -> list[int]:
    """Look for listed benefits in one document; returns the ids of new flags."""
    d = db.one("SELECT * FROM documents WHERE id=?", doc_id)
    if not d or d.get("deleted_at"):
        return []
    by = d.get("uploaded_by") or ""
    if "(AI draft)" in by or "(Assistant)" in by:
        return []
    m = db.one("SELECT * FROM matters WHERE id=?", d["matter_id"])
    if not applies(m):
        return []
    if text is None:
        from . import search
        text = search.extract_text(d)
    new = []
    for f in find(text):
        src = {"doc_id": doc_id, "filename": d["filename"], "lines": f["lines"]}
        if f["key"] in ("mot", "sss") and db.one("SELECT 1 FROM matter_flags WHERE matter_id=? AND kind='benefit' AND key IN "
                                                 "('pip','dla','afip','wps','adp','cdp','padp','csp')", m["id"]):
            continue      # the benefit itself is already flagged
        row = db.one("SELECT * FROM matter_flags WHERE matter_id=? AND kind='benefit' AND key=?", m["id"], f["key"])
        if row:
            sources = json.loads(row["sources"] or "[]")
            if not any(s["doc_id"] == doc_id for s in sources) and len(sources) < 8:
                sources.append(src)
                db.run("UPDATE matter_flags SET sources=? WHERE id=?", json.dumps(sources), row["id"])
            continue
        listed = f["kind"] == "listed"
        title = (f"{f['name']} is on the file" if listed else f"{f['name'][0].upper() + f['name'][1:]} on the file")
        detail = (HINT_TEXT.get(f["key"], "") + RULE_TEXT)
        fid = db.run("INSERT INTO matter_flags(matter_id, kind, key, title, detail, sources) VALUES (?,?,?,?,?,?)",
                     m["id"], "benefit", f["key"], title, detail, json.dumps([src]))
        short = {"pip": "PIP", "dla": "DLA", "ca": "Carer's Allowance", "aa": "Attendance Allowance"}.get(f["key"], f["name"])
        from . import deadlines
        tid = db.run("""INSERT INTO tasks(matter_id, title, due_date, assigned_to, created_by, source_doc_id, auto, urgent, source_quote)
                        VALUES (?,?,?,?,?,?,?,?,?)""", m["id"],
                     f"Check who receives the {short}: the £29,000 income rule may not apply"[:180],
                     datetime.date.today().isoformat(), deadlines.owner(m), "Vellum (found in a document)", doc_id, 1, 0,
                     " / ".join(f["lines"])[:900])
        db.run("UPDATE matter_flags SET task_id=? WHERE id=?", tid, fid)
        db.audit("Vellum", "benefit_spotted", m["id"], f"{f['name']} in {d['filename']}")
        new.append(fid)
    return new


def flags(mid: int, open_only: bool = True) -> list[dict]:
    rows = db.rows("SELECT * FROM matter_flags WHERE matter_id=?" + (" AND status='open'" if open_only else "") + " ORDER BY id", mid)
    for r in rows:
        r["sources"] = json.loads(r["sources"] or "[]")
    return rows


def close(fid: int, status: str, who: str) -> dict:
    if status not in ("checked", "not_relevant", "open"):
        raise ValueError("Choose checked or not relevant")
    f = db.one("SELECT * FROM matter_flags WHERE id=?", fid)
    if not f:
        raise LookupError("Not found")
    now = datetime.datetime.now().isoformat(timespec="seconds")
    db.run("UPDATE matter_flags SET status=?, closed_by=?, closed_at=? WHERE id=?", status,
           None if status == "open" else who, None if status == "open" else now, fid)
    if f.get("task_id") and status != "open":
        db.run("UPDATE tasks SET done=1 WHERE id=? AND done=0", f["task_id"])
    db.audit(who, "flag_" + status, f["matter_id"], f["title"])
    return {"ok": True}
