"""Emails filed to matters automatically.

Each member of staff can connect their mailbox (Bluehost or any IMAP mailbox). Every few
minutes Vellum looks at new mail in the Inbox and Sent folders, without marking anything
as read, and works out which matter each email belongs to:

  1. the matter reference (e.g. IMM-260012) is in the subject or the text
  2. it is a reply in a conversation already filed to a matter
  3. it is from / to the client's email address, and the client has one open matter

Sure matches are filed straight into the matter's Emails folder, attachments too.
Possible matches (the client has several open matters, or the client's name appears but
the address doesn't) wait in the "Emails to file" tray with suggestions.
Everything else is left alone: Vellum keeps no copy of unrelated email.

The same login sends an email written in Vellum, only when the person presses Send on it.
"""
import datetime
import email
import email.policy
import imaplib
import json
import re
import threading
import time
from email.utils import getaddresses, parsedate_to_datetime

from . import db, crypto

SCHEMA = """
CREATE TABLE IF NOT EXISTS mailboxes (
  id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, address TEXT NOT NULL, host TEXT NOT NULL,
  port INTEGER DEFAULT 993, login TEXT NOT NULL, secret TEXT NOT NULL, since TEXT, state TEXT DEFAULT '{}',
  enabled INTEGER DEFAULT 1, last_sync TEXT, last_error TEXT, filed_count INTEGER DEFAULT 0,
  created_at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS mail_items (
  id INTEGER PRIMARY KEY, mailbox_id INTEGER, message_id TEXT UNIQUE, direction TEXT,
  from_addr TEXT, to_addrs TEXT, subject TEXT, sent_on TEXT, status TEXT,
  matter_id INTEGER, reason TEXT, suggestions TEXT, stored_name TEXT, filed_by TEXT,
  created_at TEXT DEFAULT CURRENT_TIMESTAMP
);
"""

INTERVAL = 300          # seconds between checks
BATCH = 150             # most messages fetched per folder per check
_file_fn = None         # set by main: file_fn(matter_id, data, direction, who) -> list of documents
_lock = threading.Lock()


def init():
    with db.tx() as c:
        c.executescript(SCHEMA)
        cols = [r[1] for r in c.execute("PRAGMA table_info(mailboxes)")]
        for col, typ in (("smtp_host", "TEXT"), ("smtp_port", "INTEGER")):
            if col not in cols:
                c.execute(f"ALTER TABLE mailboxes ADD COLUMN {col} {typ}")


# ---------- secrets ----------

def _enc(s: str) -> str:
    return crypto._fernet().encrypt(s.encode()).decode()


def _dec(s: str) -> str:
    return crypto._fernet().decrypt(s.encode()).decode()


# ---------- IMAP ----------

def connect(host, port, login, password):
    m = imaplib.IMAP4_SSL(host, int(port or 993), timeout=60)
    m.login(login, password)
    return m


def _folders(m):
    """Inbox plus the Sent folder, whatever the mail provider calls it."""
    typ, data = m.list()
    names, sent = [], None
    for raw in data or []:
        line = raw.decode(errors="replace") if isinstance(raw, bytes) else str(raw)
        mt = re.match(r'\((?P<flags>[^)]*)\)\s+(?:"[^"]*"|NIL)\s+(?P<name>.+)$', line)
        if not mt:
            continue
        name = mt.group("name").strip()
        if name.startswith('"') and name.endswith('"'):
            name = name[1:-1]
        names.append(name)
        if "\\Sent" in mt.group("flags"):
            sent = name
    if not sent:
        for n in names:
            if n.lower().replace("inbox.", "").replace("inbox/", "") in ("sent", "sent items", "sent messages", "sent mail"):
                sent = n
                break
    out = [("INBOX", "in")]
    if sent:
        out.append((sent, "out"))
    return out


def test(host, port, login, password):
    m = connect(host, port, login, password)
    try:
        return [f for f, _ in _folders(m)]
    finally:
        try:
            m.logout()
        except Exception:
            pass


# ---------- sending ----------

def mailbox_for(user_id: int) -> dict | None:
    return db.one("SELECT * FROM mailboxes WHERE user_id=? AND enabled=1 ORDER BY id LIMIT 1", user_id)


def _smtp(mb):
    import smtplib
    import ssl
    host, port = mb.get("smtp_host") or mb["host"], int(mb.get("smtp_port") or 465)
    ctx = ssl.create_default_context()
    if port == 465:
        s = smtplib.SMTP_SSL(host, port, timeout=60, context=ctx)
    else:
        s = smtplib.SMTP(host, port, timeout=60)
        s.starttls(context=ctx)
    s.login(mb["login"], _dec(mb["secret"]))
    return s


def send(mb: dict, msg, matter_id: int | None, who: str) -> bytes:
    """Send from the person's own mailbox (the same login Vellum reads it with), put a copy in their Sent folder so
    it shows in Outlook, and remember it so the mailbox check doesn't file it twice. Only ever called when a person
    presses Send."""
    s = _smtp(mb)
    try:
        s.send_message(msg)
    finally:
        try:
            s.quit()
        except Exception:
            pass
    raw = msg.as_bytes()
    try:
        m = connect(mb["host"], mb["port"], mb["login"], _dec(mb["secret"]))
        try:
            sent = next((f for f, d in _folders(m) if d == "out"), None)
            if sent:
                m.append('"' + sent.replace('"', '\\"') + '"', "(\\Seen)", imaplib.Time2Internaldate(time.time()), raw)
        finally:
            m.logout()
    except Exception as e:     # it has gone; only the Outlook copy is missing
        db.audit("system", "sent_copy_failed", matter_id, str(e)[:150])
    try:   # it has gone: from here on nothing may say it didn't
        _insert(dict(mailbox_id=mb["id"], message_id=str(msg["Message-ID"]), direction="out", from_addr=mb["address"],
                     to_addrs=str(msg["To"] or "")[:500], subject=str(msg["Subject"] or "")[:300],
                     sent_on=datetime.datetime.now().isoformat(timespec="minutes"), reason="sent from Vellum"),
                status="filed" if matter_id else "sent", matter_id=matter_id, filed_by=who)
    except Exception as e:
        db.audit("system", "sent_record_failed", matter_id, str(e)[:150])
    return raw


# ---------- matching ----------

def _addrs(*headers):
    out = []
    for _, a in getaddresses([h for h in headers if h]):
        a = (a or "").strip().lower()
        if "@" in a:
            out.append(a)
    return out


def _body_text(msg, limit=4000):
    try:
        b = msg.get_body(preferencelist=("plain", "html"))
        t = b.get_content() if b is not None else ""
        if b is not None and b.get_content_type() == "text/html":
            t = re.sub(r"<[^>]+>", " ", t)
        return t[:limit]
    except Exception:
        return ""


class Matcher:
    """Built once per check from the matters and clients in Vellum."""

    def __init__(self):
        ms = db.rows("""SELECT m.id, m.ref, m.title, m.status, c.id AS client_id, c.name, lower(c.email) AS email
                        FROM matters m JOIN clients c ON c.id=m.client_id""")
        self.by_ref = {m["ref"].upper(): m for m in ms if m["ref"]}
        refs = sorted(self.by_ref, key=len, reverse=True)
        self.ref_re = re.compile(r"(?<![A-Z0-9])(" + "|".join(re.escape(r) for r in refs) + r")(?![0-9])", re.I) if refs else None
        self.by_email = {}
        for m in ms:
            for e in re.split(r"[;,\s]+", m["email"] or ""):
                if "@" in e:
                    self.by_email.setdefault(e.strip(), []).append(m)
        for c in db.rows("""SELECT lower(c.email) AS email, c.name, mc.role, m.id, m.ref, m.title, m.status, cl.name AS client
                            FROM cards c JOIN matter_cards mc ON mc.card_id=c.id JOIN matters m ON m.id=mc.matter_id
                            JOIN clients cl ON cl.id=m.client_id WHERE c.email LIKE '%@%'"""):
            for e in re.split(r"[;,\s]+", c["email"] or ""):
                if "@" in e:
                    self.by_email.setdefault(e.strip(), []).append(
                        {"id": c["id"], "ref": c["ref"], "status": c["status"], "name": f"{c['client']}'s matter: {c['role'].lower()} {c['name']}"})
        self.names = []
        for m in ms:
            n = (m["name"] or "").strip()
            if len(n.split()) >= 2 and len(n) >= 6:
                self.names.append((re.compile(r"\b" + re.escape(n) + r"\b", re.I), m))

    def match(self, subject, text, counterparts, refs_in_thread):
        """Returns (matter_id or None, reason, [suggested matter ids])."""
        if self.ref_re:
            found = {r.upper() for r in self.ref_re.findall(subject + "\n" + text)}
            if len(found) == 1:
                m = self.by_ref[found.pop()]
                return m["id"], f"Matter reference {m['ref']} is in the email", []
            if len(found) > 1:
                return None, "More than one matter reference", [self.by_ref[r]["id"] for r in found]
        if refs_in_thread:
            q = ",".join("?" * len(refs_in_thread))
            r = db.one(f"SELECT matter_id FROM mail_items WHERE status='filed' AND message_id IN ({q}) "
                       "ORDER BY id DESC LIMIT 1", *refs_in_thread)
            if r and r["matter_id"]:
                return r["matter_id"], "Reply in a conversation already on this matter", []
        cands = {}
        for a in counterparts:
            for m in self.by_email.get(a, []):
                cands[m["id"]] = m
        if cands:
            open_ = [m for m in cands.values() if m["status"] == "Open"]
            if len(open_) == 1:
                who = open_[0]["name"]
                return open_[0]["id"], (f"From or to {who}" if "'s matter:" in who else f"From or to the client ({who})"), []
            return None, "The client has more than one matter", [m["id"] for m in (open_ or cands.values())]
        sugg = [m["id"] for rx, m in self.names if rx.search(subject) or rx.search(text[:2000])]
        if sugg:
            return None, "The client's name is in the email", sugg[:5]
        return None, None, []


# ---------- checking a mailbox ----------

def _message_ids(msg):
    own = (msg["message-id"] or "").strip()
    refs = re.findall(r"<[^>]+>", f"{msg['in-reply-to'] or ''} {msg['references'] or ''}")
    return own, refs


def sync_mailbox(mb, matcher):
    state = json.loads(mb["state"] or "{}")
    since = mb["since"] or datetime.date.today().isoformat()
    since_imap = datetime.date.fromisoformat(since).strftime("%d-%b-%Y")
    own = mb["address"].lower()
    filed = 0
    m = connect(mb["host"], mb["port"], mb["login"], _dec(mb["secret"]))
    try:
        for folder, direction in _folders(m):
            typ, _ = m.select('"' + folder.replace('"', '\\"') + '"', readonly=True)
            if typ != "OK":
                continue
            uv = (m.untagged_responses.get("UIDVALIDITY") or [b"0"])[0]
            uv = uv.decode() if isinstance(uv, bytes) else str(uv)
            fs = state.get(folder, {})
            last = fs.get("last", 0) if fs.get("uv") == uv else 0
            typ, data = m.uid("SEARCH", None, "SINCE", since_imap)
            uids = sorted(int(x) for x in (data[0] or b"").split() if int(x) > last)[:BATCH]
            for uid in uids:
                typ, got = m.uid("FETCH", str(uid), "(BODY.PEEK[])")   # PEEK: never marks as read
                raw = next((p[1] for p in got or [] if isinstance(p, tuple)), None)
                last = uid
                if not raw:
                    continue
                try:
                    filed += _handle(mb, raw, direction, own, matcher)
                except Exception as e:
                    db.audit("system", "email_filing_error", None, f"{folder} {uid}: {str(e)[:150]}")
            state[folder] = {"uv": uv, "last": last}
    finally:
        try:
            m.logout()
        except Exception:
            pass
    db.run("UPDATE mailboxes SET state=?, last_sync=?, last_error=NULL, filed_count=filed_count+? WHERE id=?",
           json.dumps(state), datetime.datetime.now().isoformat(timespec="minutes"), filed, mb["id"])
    return filed


def _handle(mb, raw, direction, own, matcher):
    msg = email.message_from_bytes(raw, policy=email.policy.default)
    mid_hdr, refs = _message_ids(msg)
    key = mid_hdr or f"mb{mb['id']}-{hash(raw)}"
    if db.one("SELECT id FROM mail_items WHERE message_id=?", key):
        return 0       # already dealt with (e.g. a colleague was copied in)
    frm = _addrs(str(msg["from"] or ""))
    to = _addrs(str(msg["to"] or ""), str(msg["cc"] or ""))
    if direction == "in" and frm and frm[0] == own and to:
        direction = "out"
    counter = [a for a in (to if direction == "out" else frm) if a != own]
    subject = str(msg["subject"] or "")
    try:
        sent_on = parsedate_to_datetime(msg["date"]).isoformat(timespec="minutes")
    except Exception:
        sent_on = ""
    matter_id, reason, sugg = matcher.match(subject, _body_text(msg), counter, refs)
    if not matter_id and not sugg:
        return 0       # nothing to do with any matter: keep nothing
    base = dict(mailbox_id=mb["id"], message_id=key, direction=direction, from_addr=", ".join(frm)[:300],
                to_addrs=", ".join(to)[:500], subject=subject[:300], sent_on=sent_on, reason=reason)
    if matter_id:
        _file_fn(matter_id, raw, direction, "Email filing")
        _insert(base, status="filed", matter_id=matter_id, filed_by="automatic")
        db.audit("system", "email_filed", matter_id, f"{direction}: {subject[:120]} ({reason})")
        return 1
    _insert(base, status="unfiled", suggestions=json.dumps(sugg), stored_name=crypto.save(raw))
    return 0


def _insert(base, **extra):
    row = {**base, **extra}
    cols = ",".join(row)
    db.run(f"INSERT OR IGNORE INTO mail_items({cols}) VALUES ({','.join('?' * len(row))})", *row.values())


def sync_all():
    if not _lock.acquire(blocking=False):
        return
    try:
        boxes = db.rows("SELECT * FROM mailboxes WHERE enabled=1")
        if not boxes:
            return
        matcher = Matcher()
        for mb in boxes:
            try:
                sync_mailbox(mb, matcher)
            except Exception as e:
                db.run("UPDATE mailboxes SET last_error=?, last_sync=? WHERE id=?", str(e)[:300],
                       datetime.datetime.now().isoformat(timespec="minutes"), mb["id"])
        # unfiled emails nobody dealt with are removed after 60 days
        for r in db.rows("SELECT id, stored_name FROM mail_items WHERE status IN ('unfiled','ignored') "
                         "AND stored_name IS NOT NULL AND created_at < datetime('now','-60 days')"):
            crypto.delete(r["stored_name"])
            db.run("UPDATE mail_items SET stored_name=NULL, status='ignored' WHERE id=?", r["id"])
    finally:
        _lock.release()


def file_item(item_id, matter_id, who):
    it = db.one("SELECT * FROM mail_items WHERE id=?", item_id)
    if not it or it["status"] != "unfiled" or not it["stored_name"]:
        raise ValueError("That email has already been dealt with")
    docs = _file_fn(matter_id, crypto.load(it["stored_name"]), it["direction"], who)
    crypto.delete(it["stored_name"])
    db.run("UPDATE mail_items SET status='filed', matter_id=?, stored_name=NULL, filed_by=? WHERE id=?",
           matter_id, who, item_id)
    return docs or []


def ignore_item(item_id):
    it = db.one("SELECT * FROM mail_items WHERE id=?", item_id)
    if it and it["stored_name"]:
        crypto.delete(it["stored_name"])
    db.run("UPDATE mail_items SET status='ignored', stored_name=NULL WHERE id=?", item_id)


def start(file_fn):
    global _file_fn
    _file_fn = file_fn

    def loop():
        time.sleep(30)
        while True:
            try:
                sync_all()
            except Exception as e:
                db.audit("system", "email_filing_failed", None, str(e)[:200])
            time.sleep(INTERVAL)
    threading.Thread(target=loop, daemon=True).start()
