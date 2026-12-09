"""The Today page: what needs attention first, what's coming up, alerts on the matters
someone works on (or follows), and the firm feed for administrators."""
from datetime import date, datetime, timedelta, timezone

from . import db, workspace

SCHEMA = """
CREATE TABLE IF NOT EXISTS matter_follows (user_id INTEGER, matter_id INTEGER, since TEXT DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (user_id, matter_id));
CREATE TABLE IF NOT EXISTS alerts_seen (user_id INTEGER PRIMARY KEY, seen_at TEXT);
"""

# What appears in alerts and the firm feed, in plain words. Anything not listed is left out (views, searches, sign-ins).
WORDS = {
    "matter_created": ("New matter", "opened a new matter"),
    "access_changed": ("Who can see it", "changed who can see the matter"),
    "restricted_opened": ("Restricted matter", "opened the restricted matter"),
    "portal_set_up": ("Client portal", "set up the client portal"),
    "portal_new_pin": ("Client portal", "gave the client a new portal PIN"),
    "portal_turned_off": ("Client portal", "turned off the client portal"),
    "portal_locked": ("Client portal locked", "locked the client portal"),
    "portal_signed_in": ("Client portal", "opened the client portal"),
    "portal_uploaded": ("From the client", "sent"),
    "portal_message": ("Message from the client", "wrote:"),
    "portal_signed": ("Signed by the client", "signed"),
    "portal_declined": ("Client didn't sign", "declined to sign"),
    "signature_requested": ("Sent for signing", "asked the client to sign"),
    "signature_cancelled": ("Signing cancelled", "cancelled signing of"),
    "document_shared": ("Shared with the client", "shared with the client:"),
    "deadline_worked_out": ("Deadline added", "worked out a deadline"),
    "matter_closed": ("File closed", "closed the file"),
    "matter_reopened": ("File reopened", "reopened the file"),
    "matter_updated": ("Matter details changed", "changed the matter details"),
    "stage_changed": ("Moved to a new stage", "moved the matter to"),
    "document_uploaded": ("Document added", "added"),
    "document_new_version": ("New version saved", "saved a new version of"),
    "document_deleted": ("Document deleted", "deleted"),
    "email_filed": ("Email filed", "filed an email"),
    "whatsapp_imported": ("WhatsApp chat filed", "filed a WhatsApp chat"),
    "note_added": ("Note added", "added a note"),
    "task_added": ("To-do added", "added a to-do"),
    "deadlines_added": ("Deadlines diarised", "diarised deadlines for the hearing on"),
    "invoice_created": ("Bill made", "made bill"),
    "letter_created": ("Letter made", "made a letter"),
    "email_drafted": ("Email drafted", "drafted an email"),
    "client_update_sent": ("Client updated", "sent the client an update by"),
    "client_chaser_sent": ("Client chased for documents", "chased the client by"),
    "client_review_sent": ("Review requested", "asked the client for a review by"),
    "id_checked": ("Client ID checked", "checked the client's ID"),
    "undertaking_given": ("Undertaking recorded", "recorded an undertaking"),
    "undertaking_discharged": ("Undertaking discharged", "discharged an undertaking"),
    "complaint_logged": ("Complaint logged", "logged a complaint"),
    "file_reviewed": ("File reviewed", "reviewed the file"),
    "matter_exported": ("Whole file downloaded", "downloaded the whole file"),
    "enquiry_added": ("New enquiry", "logged an enquiry from"),
    "quote_made": ("Quote made", "made a quote for"),
    "quote_emailed": ("Quote emailed", "emailed a quote to"),
    "staff_added": ("Staff added", "added a member of staff"),
    "staff_removed": ("Staff removed", "removed a member of staff"),
    "settings_changed": ("Settings changed", "changed the firm's settings"),
    "export_everything": ("Everything exported", "exported everything"),
    "export_downloaded": ("Export downloaded", "downloaded the export of everything"),
    "reconciliation_signed_off": ("Reconciliation signed off", "signed off the client account reconciliation"),
    "login_failed": ("Failed sign-in", "failed to sign in"),
    "login_failed_code": ("Failed sign-in", "entered a wrong 6-digit code"),
    "ask_action": ("Done with Ask Vellum", "asked Vellum to"),
    "meeting_note_saved": ("Meeting note filed", "filed"),
}
ALERT_ACTIONS = {k for k in WORDS if k not in ("login_failed", "login_failed_code", "settings_changed", "staff_added",
                                               "staff_removed", "export_everything", "export_downloaded", "portal_signed_in")}


def _utcnow():
    """Audit times are stored in UTC (SQLite CURRENT_TIMESTAMP)."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def init():
    with db.tx() as c:
        c.executescript(SCHEMA)


def _d(iso):
    x = date.fromisoformat(iso[:10])
    return f"{x.day} {x:%b}" + ("" if x.year == date.today().year else f" {x.year}")


def _names():
    return {r["username"]: r["name"] for r in db.rows("SELECT username, name FROM users")}


def my_matter_ids(u) -> set[int]:
    n = u["name"]
    ids = {r["id"] for r in db.rows("""SELECT id FROM matters WHERE status='Open' AND (person_responsible=? OR person_acting=?
                                        OR person_assisting=? OR fee_earner=?)""", n, n, n, n)}
    ids |= {r["matter_id"] for r in db.rows("SELECT matter_id FROM matter_follows WHERE user_id=?", u["id"])}
    from . import access
    return ids - access.hidden(u)


def following(uid: int, mid: int) -> bool:
    return bool(db.one("SELECT 1 FROM matter_follows WHERE user_id=? AND matter_id=?", uid, mid))


def follow(uid: int, mid: int, on: bool):
    if on:
        db.run("INSERT OR IGNORE INTO matter_follows(user_id, matter_id) VALUES (?,?)", uid, mid)
    else:
        db.run("DELETE FROM matter_follows WHERE user_id=? AND matter_id=?", uid, mid)


# ---------- priorities ----------

def by_name(created_by, me):
    """Who gave someone a to-do, in words: blank when they added it themselves."""
    if not created_by or created_by.startswith(me):
        return ""
    names = _names()
    if created_by in names:
        return "" if names[created_by] == me else names[created_by]
    return created_by.replace(" (Assistant)", " via the AI").replace(" (Ask Vellum)", " via Ask Vellum")

def priorities(u, check_count: int = 0) -> dict:
    """Top priority: overdue, due today, urgent within 5 days, hearings and bookings in the next 2 hours, and work waiting
    to be checked. Upcoming: the rest of this week."""
    n = u["name"]
    t0 = date.today()
    today_s, wk = t0.isoformat(), (t0 + timedelta(days=7)).isoformat()
    soon5 = (t0 + timedelta(days=5)).isoformat()
    tasks = db.rows("""SELECT t.*, m.ref, m.title AS matter_title, c.name AS client, d.filename AS source_name
                       FROM tasks t LEFT JOIN matters m ON m.id=t.matter_id LEFT JOIN clients c ON c.id=m.client_id
                       LEFT JOIN documents d ON d.id=t.source_doc_id
                       WHERE t.done=0 AND COALESCE(t.dismissed,0)=0 AND (t.assigned_to=? OR ((t.assigned_to IS NULL OR t.assigned_to='')
                         AND (m.person_responsible=? OR m.person_acting=? OR m.person_assisting=? OR m.fee_earner=?)))""", n, n, n, n, n)
    top, upcoming = [], []
    for t in tasks:
        due = t["due_date"] or ""
        item = {"kind": "deadline" if t["kind"] in ("deadline", "hearing") else "task", "task_id": t["id"], "title": t["title"],
                "detail": (f"Found in {t['source_name']}" + (f": “{t['source_quote'][:140]}”" if t.get("source_quote") else "")) if t["auto"] and t["source_name"] else "",
                "due": due or None, "urgent": bool(t["urgent"]), "matter_id": t["matter_id"], "ref": t["ref"], "client": t["client"],
                "matter_title": t["matter_title"], "by": by_name(t["created_by"], n)}
        if due and due < today_s:
            item["late"] = (t0 - date.fromisoformat(due[:10])).days
            top.append(item)
        elif due == today_s or (t["urgent"] and (not due or due <= soon5)):
            top.append(item)
        elif due and due <= wk:
            upcoming.append(item)
    # key dates on the matters this person runs (hearings, filing deadlines recorded on the matter)
    for m in db.rows("""SELECT m.id, m.ref, m.title, m.next_date, m.next_date_note, c.name AS client FROM matters m JOIN clients c ON c.id=m.client_id
                        WHERE m.status='Open' AND m.next_date IS NOT NULL AND m.next_date <= ?
                          AND (m.person_responsible=? OR m.person_acting=? OR m.fee_earner=?)""", wk, n, n, n):
        item = {"kind": "keydate", "title": m["next_date_note"] or "Key date", "due": m["next_date"], "urgent": True,
                "matter_id": m["id"], "ref": m["ref"], "client": m["client"], "matter_title": m["title"], "detail": ""}
        if m["next_date"] < today_s:
            item["late"] = (t0 - date.fromisoformat(m["next_date"][:10])).days
        (top if m["next_date"] <= today_s else upcoming).append(item)
    # admins also see key dates that have passed on everyone else's matters, so nothing is missed
    if u.get("role") == "admin":
        for m in db.rows("""SELECT m.id, m.ref, m.title, m.next_date, m.next_date_note, c.name AS client,
                            COALESCE(NULLIF(m.person_acting,''), NULLIF(m.person_responsible,''), NULLIF(m.fee_earner,'')) AS owner
                            FROM matters m JOIN clients c ON c.id=m.client_id
                            WHERE m.status='Open' AND m.next_date IS NOT NULL AND m.next_date < ?
                              AND COALESCE(m.person_responsible,'')!=? AND COALESCE(m.person_acting,'')!=? AND COALESCE(m.fee_earner,'')!=?""",
                         today_s, n, n, n):
            top.append({"kind": "keydate", "title": m["next_date_note"] or "Key date", "due": m["next_date"], "urgent": True,
                        "matter_id": m["id"], "ref": m["ref"], "client": m["client"], "matter_title": m["title"],
                        "late": (t0 - date.fromisoformat(m["next_date"][:10])).days,
                        "detail": f"{m['owner']}'s matter" if m["owner"] else "Nobody is named on this matter"})
    # the firm's bookings today: within 2 hours is top priority, later today is upcoming
    now = datetime.now()
    for b in workspace.bookings(today_s, today_s):
        tm = b.get("time") or ""
        item = {"kind": "booking", "title": b["title"], "due": today_s, "time": tm, "detail": b.get("where") or "", "urgent": False}
        try:
            start = datetime.combine(t0, datetime.strptime(tm, "%H:%M").time()) if tm else None
        except ValueError:
            start = None
        if start and start < now - timedelta(hours=1):
            continue
        (top if start and start <= now + timedelta(hours=2) else upcoming).append(item)
    if check_count:
        top.append({"kind": "check", "title": f"{check_count} draft{'s' if check_count != 1 else ''} waiting for you to check",
                    "detail": "Letters, notes and forms the AI made. Nothing goes out until a person approves it.", "due": today_s, "urgent": False})
    from . import meetings
    for mt in meetings.waiting_for(u):
        label = {"ready": "Meeting note ready for you to check", "failed": "A meeting note couldn't be written",
                 "transcribing": "Meeting note being typed out", "writing": "Meeting note being written"}[mt["status"]]
        top.append({"kind": "meeting", "title": label + (f": {mt['title']}" if mt["title"] else ""), "href": f"#/meeting/{mt['id']}",
                    "detail": "Nothing goes on the file until you check it and press Save.", "due": today_s, "urgent": False,
                    "time": (mt["started_local"] or "")[11:16]})
    if u.get("role") == "admin":
        from . import ai
        if ai.available() and ai.budget_used_up():
            b = ai.budget()
            top.append({"kind": "notice", "title": f"{db.setting('firm_name') or 'The firm'}'s AI budget for this month is used up "
                                                   f"(about £{b['this_month']:.2f} of £{b['budget']:.0f})",
                        "detail": "The AI jobs that run by themselves are paused until the 1st: updating case summaries, finding dates in "
                                  "new documents (whoever runs the file gets a to-do to check each one instead), checking payslips "
                                  "and statements, and summarising voice notes. Anything someone asks the AI for still runs. "
                                  "To carry on now, raise the budget in Settings › AI.",
                        "href": "#/staff/ai", "due": today_s, "urgent": False})
    top.sort(key=lambda x: (-(x.get("late") or 0), x["kind"] != "keydate", x.get("due") or "9999", x.get("time") or "", not x["urgent"]))
    upcoming.sort(key=lambda x: (x.get("due") or "9999", x.get("time") or ""))
    from . import access
    return {"top": access.visible(top, u), "upcoming": access.visible(upcoming, u)}


# ---------- alerts and the firm feed ----------

def _row(a, names, matters):
    head, verb = WORDS.get(a["action"], (a["action"].replace("_", " ").capitalize(), a["action"].replace("_", " ")))
    who = {"system": "Vellum", "assistant": "The AI", "client": "The client"}.get(a["username"]) or names.get(a["username"], a["username"])
    detail = "" if a["action"] in ("settings_changed", "staff_added", "staff_removed") else (a["detail"] or "").strip()
    if a["action"] in ("email_filed",) and detail:
        detail = detail.split(" (")[0].replace("in: ", "From the client or others: ").replace("out: ", "Sent: ")
    m = matters.get(a["matter_id"]) if a["matter_id"] else None
    return {"id": a["id"], "at": a["at"], "action": a["action"], "title": head, "who": who,
            "text": f"{who} {verb}" + (f" {detail}" if detail and a["action"] not in ("email_filed",) else ""),
            "detail": detail if a["action"] == "email_filed" else "",
            "matter_id": a["matter_id"], "ref": m["ref"] if m else None, "client": m["client"] if m else None,
            "matter_title": m["title"] if m else None}


def _matters_by_id(ids):
    ids = [i for i in ids if i]
    if not ids:
        return {}
    q = ",".join("?" * len(ids))
    return {r["id"]: r for r in db.rows(f"SELECT m.id, m.ref, m.title, c.name AS client FROM matters m JOIN clients c ON c.id=m.client_id WHERE m.id IN ({q})", *ids)}


def alerts(u, days: int = 14) -> dict:
    """What other people (and Vellum itself) did on the matters this person runs or follows, plus work given to them."""
    since = (_utcnow() - timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S")
    mids = my_matter_ids(u)
    names = _names()
    out = []
    if mids:
        q = ",".join("?" * len(mids))
        acts = ",".join("?" * len(ALERT_ACTIONS))
        rows = db.rows(f"""SELECT * FROM audit WHERE matter_id IN ({q}) AND username != ? AND at >= ? AND action IN ({acts})
                           ORDER BY id DESC LIMIT 60""", *mids, u["username"], since, *ALERT_ACTIONS)
        ms = _matters_by_id({r["matter_id"] for r in rows})
        out += [_row(r, names, ms) for r in rows]
    # to-dos someone else gave this person
    for t in db.rows("""SELECT t.id, t.title, t.due_date, t.created_by, t.created_at, t.matter_id, t.auto, m.ref, m.title AS matter_title, c.name AS client
                        FROM tasks t LEFT JOIN matters m ON m.id=t.matter_id LEFT JOIN clients c ON c.id=m.client_id
                        WHERE t.assigned_to=? AND t.done=0 AND t.created_at >= ? AND COALESCE(t.created_by,'') NOT LIKE ?""",
                     u["name"], since, u["name"] + "%"):
        by = "Vellum" if t["auto"] or not t["created_by"] else t["created_by"]
        out.append({"id": f"t{t['id']}", "at": t["created_at"], "action": "task_given", "title": t["title"], "who": by,
                    "text": f"{by} gave you a to-do" + (f", due {_d(t['due_date'])}" if t["due_date"] else ""), "detail": "",
                    "matter_id": t["matter_id"], "ref": t["ref"], "client": t["client"], "matter_title": t["matter_title"], "task_id": t["id"]})
    # a batch of to-dos added at once (a matter's usual list) is one alert, not one each
    groups: dict = {}
    for a in [x for x in out if x["action"] == "task_given"]:
        groups.setdefault((a["matter_id"], a["who"], (a["at"] or "")[:16]), []).append(a)
    for (mid, who, _), batch in groups.items():
        if len(batch) > 2:
            for a in batch:
                out.remove(a)
            first = batch[0]
            out.append({**first, "id": f"tg{first['task_id']}", "title": f"{len(batch)} to-dos added",
                        "text": f"{who} gave you {len(batch)} to-dos on this matter", "task_id": None})
    # enquiries handed to this person
    for e in db.rows("""SELECT id, name, matter_type, created_by, created_at FROM enquiries WHERE assigned_to=? AND status IN ('New','Quoted')
                        AND created_at >= ? AND COALESCE(created_by,'') != ?""", u["name"], since, u["name"]):
        out.append({"id": f"e{e['id']}", "at": e["created_at"], "action": "enquiry_given", "title": f"New enquiry: {e['name']}",
                    "who": e["created_by"] or "", "text": f"{e['created_by'] or 'Someone'} passed you an enquiry" + (f" about {e['matter_type'].lower()}" if e["matter_type"] else ""),
                    "detail": "", "matter_id": None, "enquiry_id": e["id"]})
    out.sort(key=lambda a: a["at"] or "", reverse=True)
    seen = (db.one("SELECT seen_at FROM alerts_seen WHERE user_id=?", u["id"]) or {}).get("seen_at") or ""
    for a in out:
        a["new"] = (a["at"] or "") > seen
    from . import access
    out = access.visible(out, u)
    return {"items": out[:60], "unread": sum(1 for a in out if a["new"])}


def mark_seen(uid: int):
    db.run("INSERT INTO alerts_seen(user_id, seen_at) VALUES (?, ?) ON CONFLICT(user_id) DO UPDATE SET seen_at=excluded.seen_at",
           uid, _utcnow().strftime("%Y-%m-%d %H:%M:%S"))


def feed(limit: int = 80) -> list[dict]:
    """Everything that happened in the firm lately, in plain words (administrators only)."""
    acts = ",".join("?" * len(WORDS))
    rows = db.rows(f"SELECT * FROM audit WHERE action IN ({acts}) ORDER BY id DESC LIMIT ?", *WORDS, limit)
    ms = _matters_by_id({r["matter_id"] for r in rows})
    return [_row(r, _names(), ms) for r in rows]
