"""Each person's own calendar, so Vellum knows when their calls are.

A person pastes their calendar's secret iCal address once (Google Calendar: Settings › the calendar ›
Integrate calendar). Vellum reads it every couple of minutes, keeps the next three weeks of events, and
for calls with a Google Meet link it can send the notetaker in (see meetbot.py): automatically, or after
asking a minute before. No sign-in to Google and no calendar permissions are needed, and Vellum never
writes to the calendar.
"""
import json
import re
import threading
import time
import urllib.request
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from . import db

UK = ZoneInfo("Europe/London")
SCHEMA = """
CREATE TABLE IF NOT EXISTS cal_events (
  id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, uid TEXT NOT NULL, start_utc TEXT NOT NULL, end_utc TEXT,
  title TEXT, link TEXT, platform TEXT, attendees TEXT, organizer TEXT, matter_id INTEGER,
  join_choice TEXT DEFAULT '', bot_status TEXT DEFAULT '', bot_error TEXT, meeting_id INTEGER,
  seen_at REAL, UNIQUE(user_id, uid, start_utc));
"""
MODES = ("auto", "ask", "off")          # send the notetaker to Google Meet calls: always / ask first / never
SYNC_SECS = 120
_FAIL: dict[int, str] = {}              # user id -> last problem reading their calendar
_last_sync: dict[int, float] = {}


def init():
    with db.tx() as c:
        c.executescript(SCHEMA)
        cols = [r[1] for r in c.execute("PRAGMA table_info(users)")]
        if "ics_url" not in cols:
            c.execute("ALTER TABLE users ADD COLUMN ics_url TEXT")
        if "notetaker" not in cols:
            c.execute("ALTER TABLE users ADD COLUMN notetaker TEXT DEFAULT 'ask'")


def start():
    threading.Thread(target=_loop, daemon=True, name="calendar-watch").start()


def _loop():
    from . import meetbot
    while True:
        try:
            for u in db.rows("SELECT id FROM users WHERE COALESCE(ics_url,'')!=''"):
                if time.time() - _last_sync.get(u["id"], 0) >= SYNC_SECS:
                    sync(u["id"])
            meetbot.dispatch()
        except Exception as e:          # a bad feed must never stop the watcher
            print("calendar watch:", e)
        time.sleep(20)


# ---------- reading an iCal feed ----------

def _unescape(v: str) -> str:
    return v.replace("\\n", "\n").replace("\\N", "\n").replace("\\,", ",").replace("\\;", ";").replace("\\\\", "\\")


def _split(line: str):
    """'NAME;P=V;Q="a:b":value' -> ('NAME', {'P': 'V', 'Q': 'a:b'}, 'value'). Colons inside quotes don't count."""
    q = False
    for i, ch in enumerate(line):
        if ch == '"':
            q = not q
        elif ch == ":" and not q:
            head, val = line[:i], line[i + 1:]
            break
    else:
        return None
    bits = re.findall(r'(?:[^;"]|"[^"]*")+', head)
    if not bits:
        return None
    params = {}
    for b in bits[1:]:
        if "=" in b:
            k, v = b.split("=", 1)
            params[k.strip().upper()] = v.strip().strip('"')
    return bits[0].strip().upper(), params, val


def _props(block: list[str]):
    return [x for x in (_split(line) for line in block) if x]


def _dt(val: str, params: dict):
    """(aware datetime, all_day)"""
    val = val.strip()
    if params.get("VALUE") == "DATE" or re.fullmatch(r"\d{8}", val):
        d = datetime.strptime(val[:8], "%Y%m%d")
        return d.replace(tzinfo=UK), True
    d = datetime.strptime(val[:15], "%Y%m%dT%H%M%S")
    if val.endswith("Z"):
        return d.replace(tzinfo=timezone.utc), False
    try:
        tz = ZoneInfo(params["TZID"]) if params.get("TZID") else UK
    except Exception:
        tz = UK
    return d.replace(tzinfo=tz), False


MEET_RE = re.compile(r"https://meet\.google\.com/[a-z]{3,4}-[a-z]{3,4}-[a-z]{3,4}(?:\?[^\s<>\"]*)?", re.I)
ZOOM_RE = re.compile(r"https://[\w.-]*zoom\.us/(?:j|my|w)/[^\s<>\"]+", re.I)
TEAMS_RE = re.compile(r"https://teams\.(?:microsoft|live)\.com/[^\s<>\"]+", re.I)


def find_link(*texts):
    for t in texts:
        for rx, kind in ((MEET_RE, "meet"), (ZOOM_RE, "zoom"), (TEAMS_RE, "teams")):
            m = rx.search(t or "")
            if m:
                return m.group(0).rstrip(".,);"), kind
    return "", ""


def parse(text: str, frm: datetime, to: datetime) -> tuple[list[dict], str]:
    """Events between frm and to (aware), with repeats worked out. Also returns the calendar owner's email."""
    from dateutil.rrule import rrulestr
    text = re.sub(r"\r?\n[ \t]", "", text)
    owner = ""
    m = re.search(r"^X-WR-CALNAME:(.+)$", text, re.M)
    if m and "@" in m.group(1):
        owner = m.group(1).strip().lower()
    blocks, cur = [], None
    for line in text.splitlines():
        if line == "BEGIN:VEVENT":
            cur = []
        elif line == "END:VEVENT" and cur is not None:
            blocks.append(cur)
            cur = None
        elif cur is not None:
            cur.append(line)
    masters, overrides = [], {}
    for b in blocks:
        ev = {"attendees": [], "exdates": set(), "rrule": None, "rid": None, "desc": "", "where": "", "conf": "", "title": "",
              "cancelled": False, "organizer": ""}
        for name, params, val in _props(b):
            if name == "UID":
                ev["uid"] = val.strip()
            elif name == "DTSTART":
                ev["start"], ev["all_day"] = _dt(val, params)
            elif name == "DTEND":
                ev["end"], _ = _dt(val, params)
            elif name == "DURATION":
                mm = re.fullmatch(r"P(?:(\d+)D)?T?(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", val.strip())
                if mm:
                    ev["duration"] = timedelta(days=int(mm.group(1) or 0), hours=int(mm.group(2) or 0),
                                               minutes=int(mm.group(3) or 0), seconds=int(mm.group(4) or 0))
            elif name == "SUMMARY":
                ev["title"] = _unescape(val).strip()[:200]
            elif name == "DESCRIPTION":
                ev["desc"] = _unescape(val)
            elif name == "LOCATION":
                ev["where"] = _unescape(val)[:200]
            elif name == "X-GOOGLE-CONFERENCE":
                ev["conf"] = val.strip()
            elif name == "STATUS" and val.strip().upper() == "CANCELLED":
                ev["cancelled"] = True
            elif name == "RRULE":
                ev["rrule"] = val.strip()
            elif name == "EXDATE":
                for v in val.split(","):
                    try:
                        ev["exdates"].add(_dt(v, params)[0].astimezone(timezone.utc))
                    except ValueError:
                        pass
            elif name == "RECURRENCE-ID":
                ev["rid"] = _dt(val, params)[0].astimezone(timezone.utc)
            elif name == "ATTENDEE":
                email = re.sub(r"(?i)^mailto:", "", val.strip()).lower()
                if params.get("CUTYPE", "").upper() in ("RESOURCE", "ROOM"):
                    continue
                ev["attendees"].append({"email": email, "name": params.get("CN", "") if params.get("CN", "") != email else "",
                                        "status": params.get("PARTSTAT", "").lower()})
            elif name == "ORGANIZER":
                ev["organizer"] = re.sub(r"(?i)^mailto:", "", val.strip()).lower()
        if not ev.get("uid") or not ev.get("start"):
            continue
        if ev["rid"]:
            overrides[(ev["uid"], ev["rid"])] = ev
        else:
            masters.append(ev)

    out = []

    def add(ev, start):
        if ev["cancelled"] or ev.get("all_day"):
            return
        length = (ev["end"] - ev["start"]) if ev.get("end") else ev.get("duration") or timedelta(hours=1)
        end = start + length
        if end < frm or start > to:
            return
        link, kind = find_link(ev["conf"], ev["where"], ev["desc"])
        me = next((a for a in ev["attendees"] if owner and a["email"] == owner), None)
        if me and me["status"] == "declined":
            return
        out.append({"uid": ev["uid"], "start": start.astimezone(timezone.utc), "end": end.astimezone(timezone.utc),
                    "title": ev["title"] or "(No title)", "link": link, "platform": kind, "where": ev["where"],
                    "attendees": [a for a in ev["attendees"] if a["email"] != owner], "organizer": ev["organizer"]})

    for ev in masters:
        if ev["rrule"]:
            try:
                rule = rrulestr(ev["rrule"], dtstart=ev["start"], forceset=True)
                for exd in ev["exdates"]:
                    rule.exdate(exd.astimezone(ev["start"].tzinfo))
                lead = (ev["end"] - ev["start"]) if ev.get("end") else timedelta(hours=1)
                for occ in rule.between(frm - lead, to, inc=True):
                    key = (ev["uid"], occ.astimezone(timezone.utc))
                    if key in overrides:
                        o = overrides.pop(key)
                        add(o, o["start"])
                    else:
                        add(ev, occ)
            except Exception:
                add(ev, ev["start"])
        else:
            add(ev, ev["start"])
    for o in overrides.values():           # a moved occurrence of a repeat outside the window's expansion
        add(o, o["start"])
    return out, owner


# ---------- keeping each person's events ----------

def _guess_matter(ev) -> int | None:
    emails = [a["email"] for a in ev["attendees"] if a.get("email")]
    if emails:
        qs = ",".join("?" * len(emails))
        r = db.one(f"""SELECT m.id FROM matters m JOIN clients c ON c.id=m.client_id
                      WHERE lower(c.email) IN ({qs}) AND m.status!='Closed' ORDER BY m.id DESC LIMIT 1""", *emails)
        if r:
            return r["id"]
    title = (ev["title"] or "").lower()
    for r in db.rows("""SELECT m.id, c.name FROM matters m JOIN clients c ON c.id=m.client_id
                        WHERE m.status!='Closed' ORDER BY m.id DESC LIMIT 500"""):
        name = (r["name"] or "").lower().strip()
        if len(name) >= 5 and name in title:
            return r["id"]
    return None


def fetch(url: str) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": "Vellum calendar"})
    with urllib.request.urlopen(req, timeout=25) as r:
        return r.read(8_000_000).decode("utf-8", "replace")


def sync(user_id: int, text: str | None = None) -> dict:
    """Read a person's calendar and bring their stored events up to date."""
    _last_sync[user_id] = time.time()
    u = db.one("SELECT id, ics_url FROM users WHERE id=?", user_id)
    if not u or not (u["ics_url"] or text):
        return {"ok": False}
    try:
        text = text if text is not None else fetch(u["ics_url"])
        if "BEGIN:VCALENDAR" not in text:
            raise ValueError("that address didn't return a calendar")
    except Exception as e:
        _FAIL[user_id] = f"Couldn't read your calendar ({e.__class__.__name__}). Check the address in Calendar › Your calendar."
        return {"ok": False, "error": _FAIL[user_id]}
    _FAIL.pop(user_id, None)
    now = datetime.now(timezone.utc)
    events, _owner = parse(text, now - timedelta(days=2), now + timedelta(days=21))
    seen = time.time()
    for ev in events:
        s = ev["start"].strftime("%Y-%m-%dT%H:%M:%SZ")
        row = db.one("SELECT id, matter_id FROM cal_events WHERE user_id=? AND uid=? AND start_utc=?", user_id, ev["uid"], s)
        vals = (ev["end"].strftime("%Y-%m-%dT%H:%M:%SZ"), ev["title"], ev["link"], ev["platform"],
                json.dumps(ev["attendees"][:40]), ev["organizer"], seen)
        if row:
            db.run("""UPDATE cal_events SET end_utc=?, title=?, link=?, platform=?, attendees=?, organizer=?, seen_at=?,
                      matter_id=COALESCE(matter_id, ?) WHERE id=?""", *vals, _guess_matter(ev) if not row["matter_id"] else None, row["id"])
        else:
            db.run("""INSERT INTO cal_events(user_id, uid, start_utc, end_utc, title, link, platform, attendees, organizer, seen_at, matter_id)
                      VALUES (?,?,?,?,?,?,?,?,?,?,?)""", user_id, ev["uid"], s, *vals, _guess_matter(ev))
    # moved or cancelled: forget future events that are no longer in the feed (unless the notetaker already went)
    db.run("""DELETE FROM cal_events WHERE user_id=? AND COALESCE(seen_at,0)<? AND start_utc>? AND meeting_id IS NULL""",
           user_id, seen, now.strftime("%Y-%m-%dT%H:%M:%SZ"))
    db.run("DELETE FROM cal_events WHERE start_utc<? AND meeting_id IS NULL",
           (now - timedelta(days=60)).strftime("%Y-%m-%dT%H:%M:%SZ"))
    return {"ok": True, "events": len(events)}


def problem(user_id: int) -> str:
    return _FAIL.get(user_id, "")


def _local(iso_utc: str) -> datetime:
    return datetime.strptime(iso_utc, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).astimezone(UK)


def will_join(ev: dict, mode: str) -> bool:
    """Is the notetaker going to this call?"""
    if ev["platform"] != "meet" or not ev["link"]:
        return False
    if ev["join_choice"] in ("yes", "no"):
        return ev["join_choice"] == "yes"
    return mode == "auto"


def describe(ev: dict, mode: str) -> dict:
    s, e = _local(ev["start_utc"]), _local(ev["end_utc"] or ev["start_utc"])
    att = json.loads(ev["attendees"] or "[]")
    m = db.one("""SELECT m.id, m.ref, m.title, c.name AS client FROM matters m JOIN clients c ON c.id=m.client_id WHERE m.id=?""",
               ev["matter_id"]) if ev["matter_id"] else None
    meet = db.one("SELECT id, status, title, tldr, note_doc_id, saved_matter_id FROM meetings WHERE id=?", ev["meeting_id"]) \
        if ev["meeting_id"] else None
    return {"id": ev["id"], "date": s.date().isoformat(), "time": s.strftime("%H:%M"),
            "end": e.strftime("%H:%M") if e.date() == s.date() else "", "title": ev["title"], "kind": "meeting",
            "link": ev["link"], "platform": ev["platform"], "attendees": att, "matter_id": m["id"] if m else None,
            "ref": m["ref"] if m else "", "client": m["client"] if m else "", "who": "",
            "notetaker": will_join(ev, mode), "join_choice": ev["join_choice"], "bot_status": ev["bot_status"],
            "bot_error": ev["bot_error"] or "", "meeting": dict(meet) if meet else None,
            "starts_in_min": round((datetime.strptime(ev["start_utc"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
                                    - datetime.now(timezone.utc)).total_seconds() / 60)}


def events_for(user_id: int, start: str, end: str) -> list[dict]:
    """This person's calendar events between two UK dates (inclusive), for the Vellum calendar."""
    mode = (db.one("SELECT notetaker FROM users WHERE id=?", user_id) or {}).get("notetaker") or "ask"
    a = datetime.combine(date.fromisoformat(start), datetime.min.time(), UK).astimezone(timezone.utc)
    b = datetime.combine(date.fromisoformat(end) + timedelta(days=1), datetime.min.time(), UK).astimezone(timezone.utc)
    rows = db.rows("SELECT * FROM cal_events WHERE user_id=? AND start_utc>=? AND start_utc<? ORDER BY start_utc", user_id,
                   a.strftime("%Y-%m-%dT%H:%M:%SZ"), b.strftime("%Y-%m-%dT%H:%M:%SZ"))
    return [describe(r, mode) for r in rows]


def soon(user_id: int, within_min: int = 3) -> list[dict]:
    """Calls with a link starting in the next few minutes (or just started), for the 'send the notetaker?' prompt."""
    now = datetime.now(timezone.utc)
    rows = db.rows("""SELECT * FROM cal_events WHERE user_id=? AND link!='' AND start_utc BETWEEN ? AND ?
                      ORDER BY start_utc""", user_id, (now - timedelta(minutes=5)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                   (now + timedelta(minutes=within_min)).strftime("%Y-%m-%dT%H:%M:%SZ"))
    mode = (db.one("SELECT notetaker FROM users WHERE id=?", user_id) or {}).get("notetaker") or "ask"
    return [describe(r, mode) for r in rows]
