"""Practice features: cards (people and organisations on a matter), conflict checks,
the firm calendar (with an Outlook feed), suggested time entries, and reports."""
import datetime
import re
import secrets
import time

from . import db

ROLES = ["Other side", "Other side's solicitor", "Court or tribunal", "Home Office", "Counsel", "Interpreter",
         "Expert", "Sponsor", "Child", "Family member", "Referrer", "Other"]


# ---------- cards ----------

def card_rows(matter_id):
    return db.rows("""SELECT mc.id AS link_id, mc.role, mc.reference AS matter_reference, c.*
                      FROM matter_cards mc JOIN cards c ON c.id=mc.card_id WHERE mc.matter_id=?
                      ORDER BY mc.role, c.name""", matter_id)


def find_cards(q, limit=20):
    like = f"%{q.strip()}%"
    return db.rows("""SELECT c.*, (SELECT group_concat(DISTINCT mc.role) FROM matter_cards mc WHERE mc.card_id=c.id) AS roles
                      FROM cards c WHERE c.name LIKE ? OR c.organisation LIKE ? OR c.email LIKE ? ORDER BY c.name LIMIT ?""",
                   like, like, like, limit)


# ---------- conflict check ----------

def _norm(s):
    return re.sub(r"[^a-z0-9 ]", "", (s or "").lower()).strip()


def conflict_check(names: list[str]) -> list[dict]:
    """Everywhere a name appears: clients, cards on any matter, matter descriptions and documents."""
    hits = []
    for raw in names:
        n = _norm(raw)
        if len(n) < 3:
            continue
        like = f"%{n}%"
        parts = [p for p in n.split() if len(p) >= 2]
        for c in db.rows("SELECT id, name FROM clients WHERE lower(name) LIKE ?", like):
            for m in db.rows("SELECT id, ref, title, status FROM matters WHERE client_id=?", c["id"]):
                hits.append({"name": raw, "where": "Client", "detail": f"{c['name']} is the client on {m['ref']} ({m['title']}, {m['status']})",
                             "matter_id": m["id"], "level": "client"})
        for r in db.rows("""SELECT c.name, c.organisation, mc.role, m.id AS matter_id, m.ref, m.title, cl.name AS client
                            FROM cards c JOIN matter_cards mc ON mc.card_id=c.id JOIN matters m ON m.id=mc.matter_id
                            JOIN clients cl ON cl.id=m.client_id
                            WHERE lower(c.name) LIKE ? OR lower(c.organisation) LIKE ?""", like, like):
            level = "conflict" if r["role"] in ("Other side", "Other side's solicitor") else "note"
            hits.append({"name": raw, "where": r["role"], "detail": f"{r['name']}{' (' + r['organisation'] + ')' if r['organisation'] else ''} "
                         f"is {r['role'].lower()} on {r['ref']} for {r['client']}", "matter_id": r["matter_id"], "level": level})
        if len(parts) >= 2:
            fts = " ".join(f'"{p}"' for p in parts)
            try:
                rows = db.rows("""SELECT t.document_id, t.matter_id FROM doc_text t WHERE doc_text MATCH ? LIMIT 8""", fts)
            except Exception:
                rows = []
            for r in rows:
                d = db.one("""SELECT d.filename, m.ref FROM documents d JOIN matters m ON m.id=d.matter_id
                              WHERE d.id=? AND d.deleted_at IS NULL""", r["document_id"])
                if d:
                    hits.append({"name": raw, "where": "Document", "detail": f"Named in “{d['filename']}” on {d['ref']}",
                                 "matter_id": r["matter_id"], "level": "note"})
    seen, out = set(), []
    for h in hits:
        k = (h["name"], h["detail"])
        if k not in seen:
            seen.add(k)
            out.append(h)
    return out


def record_check(names, hits, who, matter_id=None):
    result = "No matches found" if not hits else (
        f"{sum(h['level'] == 'conflict' for h in hits)} possible conflict(s), {len(hits)} match(es)")
    return db.run("INSERT INTO conflict_checks(names, result, hits, matter_id, checked_by) VALUES (?,?,?,?,?)",
                  "; ".join(names), result, len(hits), matter_id, who)


# ---------- calendar ----------

def events(start: str, end: str):
    out = []
    for m in db.rows("""SELECT m.id, m.ref, m.title, m.next_date, m.next_date_note, m.person_responsible, m.fee_earner, c.name AS client
                        FROM matters m JOIN clients c ON c.id=m.client_id
                        WHERE m.next_date BETWEEN ? AND ? AND m.status != 'Closed'""", start, end):
        out.append({"date": m["next_date"], "kind": "key date", "title": m["next_date_note"] or "Key date",
                    "matter_id": m["id"], "ref": m["ref"], "client": m["client"], "who": m["person_responsible"] or m["fee_earner"]})
    for t in db.rows("""SELECT t.id, t.title, t.due_date, t.assigned_to, t.done, t.kind AS tkind, t.urgent, m.id AS matter_id, m.ref, c.name AS client
                        FROM tasks t LEFT JOIN matters m ON m.id=t.matter_id LEFT JOIN clients c ON c.id=m.client_id
                        WHERE t.due_date BETWEEN ? AND ? AND COALESCE(t.dismissed,0)=0""", start, end):
        key = t["tkind"] in ("deadline", "hearing")
        out.append({"date": t["due_date"], "kind": "key date" if key else "task", "title": t["title"], "done": t["done"], "task_id": t["id"],
                    "urgent": t["urgent"], "matter_id": t["matter_id"], "ref": t["ref"], "client": t["client"], "who": t["assigned_to"]})
    out += bookings(start, end)
    return sorted(out, key=lambda e: (e["date"], e["kind"] != "key date", e.get("time") or ""))


# ---------- the firm's bookings calendar (Google Calendar, via its secret iCal address) ----------

_BOOK = {"at": 0.0, "events": [], "error": ""}


def _ics_dt(v: str):
    """(date iso, 'HH:MM' or '') from an iCal DTSTART value, shown in UK time."""
    v = v.strip()
    if len(v) == 8:
        return f"{v[:4]}-{v[4:6]}-{v[6:8]}", ""
    try:
        dt = datetime.datetime.strptime(v[:15], "%Y%m%dT%H%M%S")
        if v.endswith("Z"):
            from zoneinfo import ZoneInfo
            dt = dt.replace(tzinfo=datetime.timezone.utc).astimezone(ZoneInfo("Europe/London"))
        return dt.date().isoformat(), dt.strftime("%H:%M")
    except Exception:
        return "", ""


def parse_ics(text: str):
    text = re.sub(r"\r?\n[ \t]", "", text)        # unfold long lines
    out, cur = [], None
    for line in text.splitlines():
        if line == "BEGIN:VEVENT":
            cur = {}
        elif line == "END:VEVENT" and cur is not None:
            if cur.get("date"):
                out.append(cur)
            cur = None
        elif cur is not None and ":" in line:
            k, v = line.split(":", 1)
            key = k.split(";")[0]
            if key == "DTSTART":
                cur["date"], cur["time"] = _ics_dt(v)
            elif key == "DTEND":
                cur["end_date"], cur["end"] = _ics_dt(v)
            elif key == "LOCATION":
                cur["where"] = v.replace("\\,", ",")[:120]
            elif key == "SUMMARY":
                cur["title"] = v.replace("\\,", ",").replace("\\;", ";").replace("\\n", " ")[:200]
            elif key == "STATUS" and v.strip().upper() == "CANCELLED":
                cur["cancelled"] = True
    return [e for e in out if not e.get("cancelled")]


def bookings(start: str, end: str):
    import time
    import urllib.request
    url = db.setting("bookings_ics_url")
    if not url:
        return []
    if time.time() - _BOOK["at"] > 600:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Vellum"})
            with urllib.request.urlopen(req, timeout=20) as r:
                _BOOK["events"] = parse_ics(r.read().decode("utf-8", "replace"))
            _BOOK["error"] = ""
        except Exception as e:
            _BOOK["error"] = f"Couldn't read the bookings calendar ({e.__class__.__name__})"
        _BOOK["at"] = time.time()
    return [{"date": e["date"], "time": e.get("time", ""), "end": e.get("end", "") if e.get("end_date") == e["date"] else "",
             "where": e.get("where", ""), "kind": "booking", "title": e.get("title") or "Booking",
             "matter_id": None, "ref": "", "client": "", "who": ""}
            for e in _BOOK["events"] if start <= e["date"] <= end]


def calendar_token(user_id):
    u = db.one("SELECT calendar_token FROM users WHERE id=?", user_id)
    if u and u["calendar_token"]:
        return u["calendar_token"]
    tok = secrets.token_urlsafe(24)
    db.run("UPDATE users SET calendar_token=? WHERE id=?", tok, user_id)
    return tok


def _ics_text(s):
    return re.sub(r"([,;\\])", r"\\\1", (s or "").replace("\n", " "))[:200]


def ics(user):
    """An Outlook / phone calendar feed. Only matter references and what's due: no client names."""
    today = datetime.date.today()
    evs = events((today - datetime.timedelta(days=60)).isoformat(), (today + datetime.timedelta(days=400)).isoformat())
    from . import access
    hid = access.hidden(user)      # restricted matters stay out of the feed too
    mine = [e for e in evs if e["kind"] != "booking" and not e.get("done") and e.get("matter_id") not in hid
            and (e["kind"] == "key date" or not e["who"] or e["who"] == user["name"])]
    now = datetime.datetime.utcnow().strftime("%Y%m%dT%H%M%SZ")
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Vellum//Vellum//EN", "CALSCALE:GREGORIAN",
             "X-WR-CALNAME:Vellum", "REFRESH-INTERVAL;VALUE=DURATION:PT1H"]
    for i, e in enumerate(mine):
        d = e["date"].replace("-", "")
        nd = (datetime.date.fromisoformat(e["date"]) + datetime.timedelta(days=1)).strftime("%Y%m%d")
        uid = f"{e['kind'].replace(' ', '')}-{e.get('task_id') or e['matter_id']}-{d}@casebook"
        lines += ["BEGIN:VEVENT", f"UID:{uid}", f"DTSTAMP:{now}", f"DTSTART;VALUE=DATE:{d}", f"DTEND;VALUE=DATE:{nd}",
                  f"SUMMARY:{_ics_text((e['ref'] + ': ' if e['ref'] else '') + e['title'])}",
                  "TRANSP:TRANSPARENT",
                  # reminders: 9am the day before, and a week before for hearings and key dates
                  "BEGIN:VALARM", "ACTION:DISPLAY", f"DESCRIPTION:{_ics_text('Due tomorrow: ' + e['title'])}",
                  "TRIGGER:-PT15H", "END:VALARM"]
        if e["kind"] == "key date":
            lines += ["BEGIN:VALARM", "ACTION:DISPLAY", f"DESCRIPTION:{_ics_text('In a week: ' + e['title'])}",
                      "TRIGGER:-P6DT15H", "END:VALARM"]
        lines.append("END:VEVENT")
    lines.append("END:VCALENDAR")
    return "\r\n".join(lines) + "\r\n"


# ---------- suggested time ----------

UNIT = 6   # minutes: the usual 0.1 hour unit

# Time measured in the background: seconds a matter's page was in front of someone who was using the computer
# ("screen"), and seconds a matter's document was open in Word while they worked (the Windows app, "word").
# It's only ever used to suggest time; nothing is recorded until the person saves it.
SCHEMA = """
CREATE TABLE IF NOT EXISTS focus_time (
  user_id INTEGER NOT NULL, matter_id INTEGER NOT NULL, day TEXT NOT NULL, source TEXT NOT NULL,
  seconds INTEGER NOT NULL DEFAULT 0, PRIMARY KEY (user_id, matter_id, day, source));
"""
FOCUS_SOURCES = ("screen", "word")
_LAST_BEAT: dict[int, float] = {}     # user id -> when their last measured second ended (one clock per person)


def init():
    with db.tx() as c:
        c.executescript(SCHEMA)


def add_focus(user, matter_id: int, seconds: int, source: str, now: float | None = None) -> int:
    """Count up to `seconds` of work on a matter. One person can't do two things at once: two tabs, or Word
    and Vellum together, never add up to more than the time that has actually passed."""
    now = time.time() if now is None else now
    if source not in FOCUS_SOURCES:
        source = "screen"
    secs = max(0, min(int(seconds or 0), 120))
    last = _LAST_BEAT.get(user["id"])
    if last is not None:
        secs = min(secs, max(0, int(now - last)))
    if not secs:
        return 0
    _LAST_BEAT[user["id"]] = now
    day = datetime.date.today().isoformat()
    db.run("""INSERT INTO focus_time(user_id, matter_id, day, source, seconds) VALUES (?,?,?,?,?)
              ON CONFLICT(user_id, matter_id, day, source) DO UPDATE SET seconds=seconds+excluded.seconds""",
           user["id"], matter_id, day, source, secs)
    return secs
WEIGHTS = {"document_uploaded": 3, "document_new_version": 12, "document_viewed": 2, "sensitive_document_viewed": 2,
           "ai_request": 6, "assistant_asked": 12, "invoice_created": 6, "bundle_generated": 18, "bundle_command": 3,
           "task_added": 2, "deadlines_added": 3, "matter_updated": 2, "whatsapp_imported": 6, "letter_created": 12,
           "note_added": 6, "accounts_": 3}
LABELS = {"document_uploaded": "adding documents", "document_new_version": "drafting in Word", "document_viewed": "reading documents",
          "sensitive_document_viewed": "reading documents", "ai_request": "reviewing AI drafts", "assistant_asked": "preparing work with the Assistant",
          "invoice_created": "billing", "bundle_generated": "preparing the bundle", "bundle_command": "preparing the bundle",
          "task_added": "planning", "deadlines_added": "diarising deadlines", "matter_updated": "updating the file",
          "whatsapp_imported": "reviewing WhatsApp messages", "letter_created": "drafting a letter", "note_added": "file note",
          "email_out": "emails sent", "email_in": "reading emails"}


def suggest_time(user, day: str):
    acts = db.rows("""SELECT action, matter_id, detail FROM audit WHERE username=? AND matter_id IS NOT NULL
                      AND date(at, 'localtime')=?""", user["username"], day)
    per = {}
    for a in acts:
        key = a["action"] if a["action"] in WEIGHTS else ("accounts_" if a["action"].startswith("accounts_") else None)
        if not key:
            continue
        per.setdefault(a["matter_id"], []).append(key)
    for e in db.rows("""SELECT i.matter_id, i.direction FROM mail_items i JOIN mailboxes b ON b.id=i.mailbox_id
                        WHERE b.user_id=? AND i.status='filed' AND date(i.sent_on)=?""", user["id"], day):
        per.setdefault(e["matter_id"], []).append("email_" + e["direction"])
    weights = {**WEIGHTS, "email_out": 6, "email_in": 3}
    focus = {}
    for f in db.rows("SELECT matter_id, source, seconds FROM focus_time WHERE user_id=? AND day=?", user["id"], day):
        focus.setdefault(f["matter_id"], {})[f["source"]] = f["seconds"]
        per.setdefault(f["matter_id"], [])
    out = []
    for mid, keys in per.items():
        caps = {}
        inside = outside = 0          # estimated from what was done in Vellum / outside it (emails)
        for k in keys:
            w = weights.get(k, 0)
            if k in ("document_viewed", "sensitive_document_viewed"):
                if caps.get("view", 0) >= 12:
                    continue
                caps["view"] = caps.get("view", 0) + w
            if k.startswith("email_"):
                outside += w
            else:
                inside += w
        fs = focus.get(mid, {})
        screen, word = fs.get("screen", 0) / 60, fs.get("word", 0) / 60
        # measured time replaces the estimate when it's longer (reading a long statement takes more than 2 minutes)
        mins = max(inside, screen + word) + outside
        done = db.one("SELECT COALESCE(SUM(minutes),0) AS m FROM time_entries WHERE matter_id=? AND user_name=? AND entry_date=?",
                      mid, user["name"], day)["m"]
        mins = max(0, mins - done)
        if mins < 3:
            continue
        mins = -(-int(mins + 0.999) // UNIT) * UNIT          # whole 6-minute units, always rounded up
        m = db.one("SELECT m.id, m.ref, m.title, m.area, c.name AS client FROM matters m JOIN clients c ON c.id=m.client_id WHERE m.id=?", mid)
        if not m:
            continue
        what = ["drafting in Word"] if word >= 1 else []
        for k in keys:
            lab = LABELS.get(k)
            if lab and lab not in what:
                what.append(lab)
        if not what:
            what = ["working on the file"]
        desc = ", ".join(what[:4])
        seen = [f"{round(word)} min in Word" if word >= 1 else "", f"{round(screen)} min on the file" if screen >= 1 else ""]
        out.append({"matter_id": mid, "ref": m["ref"], "client": m["client"], "title": m["title"], "area": m["area"],
                    "minutes": mins, "description": desc[:1].upper() + desc[1:], "already": done,
                    "measured": " and ".join(x for x in seen if x)})
    return sorted(out, key=lambda r: -r["minutes"])


# ---------- reports ----------

# Unbilled time, valued and added up by the database: each entry at its own rate (else the person's, else the
# firm's), rounded to the penny one entry at a time (halves to even, as Python's round()), as main.user_rate does.
WIP_SQL = """WITH w AS (SELECT t.matter_id, t.user_name, t.minutes, t.entry_date, t.minutes * COALESCE(NULLIF(t.rate_pence, 0),
                 (SELECT NULLIF(hourly_rate_pence, 0) FROM users WHERE name=t.user_name), ?) AS mr
                 FROM time_entries t WHERE t.invoice_id IS NULL)
             SELECT {cols}, SUM(minutes) AS minutes, MIN(entry_date) AS since,
                 SUM(CASE WHEN mr % 60 = 30 THEN mr / 60 + (mr / 60) % 2 ELSE (mr * 2 + 60) / 120 END) AS value
             FROM w GROUP BY {group}"""


def firm_rate() -> int:
    return round(float(db.setting("hourly_rate", "0") or 0) * 100)


def wip_by_matter(rate: int | None = None) -> list[dict]:
    """Each matter's unbilled time: minutes, value, and the date of the oldest entry."""
    return db.rows("SELECT g.*, m.ref, m.title, m.status, COALESCE(m.person_acting, m.fee_earner) AS person, c.name AS client FROM (" +
                   WIP_SQL.format(cols="w.matter_id", group="w.matter_id") +
                   ") g JOIN matters m ON m.id=g.matter_id JOIN clients c ON c.id=m.client_id",
                   firm_rate() if rate is None else rate)


def reports(user_rate=None, start: str | None = None, end: str | None = None):
    """The firm's figures for a period (default: this year so far). Unbilled time and money held are as at today.
    (Rates are the same rule as main.user_rate, worked out in the database.)"""
    today = datetime.date.today()
    start = start or today.replace(month=1, day=1).isoformat()
    end = end or today.isoformat()
    rate = firm_rate()
    wip_matters = wip_by_matter(rate)
    wip_people = db.rows(WIP_SQL.format(cols="COALESCE(w.user_name, '?') AS name", group="COALESCE(w.user_name, '?')"), rate)
    bills = db.rows("""SELECT i.id, i.number, i.issue_date, i.kind, i.credit_of, i.net_pence, i.vat_pence, i.disb_pence, i.sent_at,
                       i.created_by, i.matter_id, m.ref, c.name AS client, o.number AS credit_of_number
                       FROM invoices i JOIN matters m ON m.id=i.matter_id JOIN clients c ON c.id=m.client_id
                       LEFT JOIN invoices o ON o.id=i.credit_of
                       WHERE i.status='issued' AND i.issue_date BETWEEN ? AND ? ORDER BY i.issue_date, i.number""", start, end)
    return {
        "start": start, "end": end,
        "wip_matters": sorted(wip_matters, key=lambda r: -r["value"]),
        "wip_people": sorted(wip_people, key=lambda r: -r["value"]),
        "bills": bills,
        "billed_people": db.rows("""SELECT COALESCE(created_by,'?') AS name, SUM(net_pence) AS billed FROM invoices
                 WHERE status='issued' AND issue_date BETWEEN ? AND ? GROUP BY created_by ORDER BY billed DESC""", start, end),
        "time_people": db.rows("""SELECT user_name AS name, SUM(minutes) AS minutes FROM time_entries
                 WHERE entry_date BETWEEN ? AND ? GROUP BY user_name ORDER BY minutes DESC""", start, end),
        "payments": db.rows("""SELECT t.tx_date, t.kind, t.amount_pence, t.reference, t.method, i.number AS bill, m.ref, c.name AS client, t.matter_id
                 FROM transactions t JOIN bank_accounts a ON a.id=t.bank_account_id LEFT JOIN invoices i ON i.id=t.invoice_id
                 LEFT JOIN matters m ON m.id=t.matter_id LEFT JOIN clients c ON c.id=m.client_id
                 WHERE a.kind='office' AND t.kind IN ('office_receipt','transfer_in') AND t.tx_date BETWEEN ? AND ?
                 AND t.id NOT IN (SELECT reverses_id FROM transactions WHERE reverses_id IS NOT NULL)
                 ORDER BY t.tx_date, t.id""", start, end),
        "writeoffs": db.rows("""SELECT w.on_date, w.amount_pence, w.reason, w.written_off_by, i.number AS bill, m.ref, c.name AS client, w.matter_id
                 FROM bill_writeoffs w JOIN invoices i ON i.id=w.invoice_id JOIN matters m ON m.id=w.matter_id
                 JOIN clients c ON c.id=m.client_id WHERE w.on_date BETWEEN ? AND ? ORDER BY w.on_date""", start, end),
        "vat": {"sales_net": sum(b["net_pence"] + b["disb_pence"] for b in bills), "vat": sum(b["vat_pence"] for b in bills),
                "bills": sum(1 for b in bills if b["kind"] != "credit"), "credits": sum(1 for b in bills if b["kind"] == "credit")},
        "opened": db.rows("""SELECT area, COALESCE(matter_type, title) AS type, COUNT(*) AS n,
                 SUM(CASE WHEN status='Open' THEN 1 ELSE 0 END) AS open FROM matters
                 WHERE substr(created_at,1,10) BETWEEN ? AND ? GROUP BY area, COALESCE(matter_type, title) ORDER BY n DESC""", start, end),
        "referrers": db.rows("""SELECT COALESCE(NULLIF(referrer,''),'Not recorded') AS referrer, COUNT(*) AS n FROM matters
                 WHERE substr(created_at,1,10) BETWEEN ? AND ? GROUP BY 1 ORDER BY n DESC""", start, end),
        "conflicts": db.rows("SELECT * FROM conflict_checks WHERE substr(checked_at,1,10) BETWEEN ? AND ? ORDER BY id DESC LIMIT 30", start, end),
        "quiet": quiet_files(),
        "over_estimate": over_estimate(rate),
    }


QUIET_DAYS = 30


def quiet_files(days: int = QUIET_DAYS) -> list[dict]:
    """Open matters nobody has worked on for a while (looking at a document doesn't count), oldest first."""
    cutoff = (datetime.date.today() - datetime.timedelta(days=days)).isoformat()
    rows = db.rows("""SELECT m.id AS matter_id, m.ref, m.title, c.name AS client, COALESCE(m.person_acting, m.fee_earner) AS person,
                          m.next_date, m.created_at,
                          (SELECT MAX(a.at) FROM audit a WHERE a.matter_id=m.id
                             AND a.action NOT IN ('document_viewed', 'sensitive_document_viewed', 'matter_opened')) AS last_work
                      FROM matters m JOIN clients c ON c.id=m.client_id WHERE m.status='Open'""")
    out = []
    for r in rows:
        last = (r["last_work"] or r["created_at"] or "")[:10]
        if last and last < cutoff:
            r["last_work"] = last
            r["days"] = (datetime.date.today() - datetime.date.fromisoformat(last)).days
            out.append(r)
    return sorted(out, key=lambda r: -r["days"])


def over_estimate(rate: int, share: float = 0.8) -> list[dict]:
    """Open matters where the time recorded is worth 80% or more of the fee estimate the client was given,
    so the client can be told (and the estimate revised) before it is passed."""
    rows = db.rows("""SELECT g.matter_id, g.value, m.ref, m.title, m.fee_estimate_pence AS estimate, c.name AS client,
                          COALESCE(m.person_acting, m.fee_earner) AS person FROM (
                        SELECT t.matter_id, SUM(CASE WHEN mr % 60 = 30 THEN mr / 60 + (mr / 60) % 2 ELSE (mr * 2 + 60) / 120 END) AS value
                        FROM (SELECT matter_id, minutes * COALESCE(NULLIF(rate_pence, 0),
                                (SELECT NULLIF(hourly_rate_pence, 0) FROM users WHERE name=te.user_name), ?) AS mr
                              FROM time_entries te WHERE matter_id IN (SELECT id FROM matters WHERE status='Open' AND fee_estimate_pence > 0)) t
                        GROUP BY t.matter_id) g
                      JOIN matters m ON m.id=g.matter_id JOIN clients c ON c.id=m.client_id""", rate)
    out = [dict(r, used=round(100 * r["value"] / r["estimate"])) for r in rows if r["estimate"] and r["value"] >= share * r["estimate"]]
    return sorted(out, key=lambda r: -r["used"])
