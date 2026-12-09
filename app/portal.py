"""The client portal: a private link plus a 6-digit PIN that staff give the client separately
(link by email, PIN by phone or text, never both in one message).

With it the client can see how their matter is going, upload what the firm asked for, open
documents the firm chose to share, send a message, and sign documents electronically. Each
signature adds a signing record to the signed PDF: who signed, when, from which connection, how
they were identified, the fingerprint of the document they saw, and every step along the way.

Nothing in the portal can reach a staff page or another matter: its session only knows its own link.
"""
import base64
import hashlib
import hmac
import html
import io
import re
import secrets
import time
from datetime import datetime, timedelta, timezone

from . import clientcare, db

LINK_DAYS = 90                 # a link stops working after this, unless staff make a new one
SESSION_IDLE = 20 * 60         # signed out after 20 minutes without use
SESSION_MAX = 2 * 3600         # and always after 2 hours
MAX_TRIES = 5                  # wrong PINs before the link locks (staff give a new PIN to unlock it)
UPLOAD_MB = 25
UPLOAD_TYPES = (".pdf", ".jpg", ".jpeg", ".png", ".heic", ".heif", ".webp", ".docx", ".xlsx", ".txt", ".csv")
VIA = " (client portal)"       # added to uploaded_by / created_by, so staff can see where things came from
AGREEMENT = ("I have read this document and I agree to sign it electronically. "
             "I understand this is as binding as signing it on paper.")

SCHEMA = """
CREATE TABLE IF NOT EXISTS portal_links (
  id INTEGER PRIMARY KEY, matter_id INTEGER NOT NULL REFERENCES matters(id), token_hash TEXT UNIQUE NOT NULL,
  pin_salt TEXT, pin_hash TEXT, pin_set_by TEXT, pin_set_at TEXT, created_by TEXT,
  created_at TEXT DEFAULT CURRENT_TIMESTAMP, expires_at TEXT, revoked_at TEXT, last_used_at TEXT,
  tries INTEGER DEFAULT 0, locked_at TEXT);
CREATE TABLE IF NOT EXISTS portal_sessions (
  token_hash TEXT PRIMARY KEY, link_id INTEGER NOT NULL, created REAL, seen REAL, ip TEXT, ua TEXT);
CREATE TABLE IF NOT EXISTS portal_docs (
  document_id INTEGER PRIMARY KEY, matter_id INTEGER NOT NULL, shared_by TEXT,
  shared_at TEXT DEFAULT CURRENT_TIMESTAMP, first_viewed_at TEXT);
CREATE TABLE IF NOT EXISTS signature_requests (
  id INTEGER PRIMARY KEY, matter_id INTEGER NOT NULL REFERENCES matters(id), document_id INTEGER NOT NULL,
  ref TEXT, title TEXT, message TEXT, status TEXT DEFAULT 'waiting', requested_by TEXT,
  requested_at TEXT DEFAULT CURRENT_TIMESTAMP, original_sha256 TEXT, pages INTEGER,
  signer_name TEXT, method TEXT, signed_at TEXT, ip TEXT, user_agent TEXT, identified_by TEXT,
  signed_document_id INTEGER, signed_sha256 TEXT, declined_reason TEXT, closed_by TEXT);
CREATE TABLE IF NOT EXISTS signature_events (
  id INTEGER PRIMARY KEY, request_id INTEGER NOT NULL, at TEXT DEFAULT CURRENT_TIMESTAMP,
  event TEXT, detail TEXT, ip TEXT);
"""


class PortalError(Exception):
    """Something the client (or staff) should be told in plain words."""
    def __init__(self, msg: str, status: int = 400):
        super().__init__(msg)
        self.status = status


def init():
    with db.tx() as c:
        c.executescript(SCHEMA)
        for col in ("doc_kind TEXT", "read_by TEXT", "name_check TEXT"):
            try:
                c.execute(f"ALTER TABLE signature_requests ADD COLUMN {col}")
            except Exception:
                pass


# What is being signed. Anything that must be witnessed can't be signed on the portal.
SIGN_KINDS = {
    "letter": "Client care letter, terms of business, authority or consent",
    "statement": "Witness statement, or anything with a statement of truth",
    "witnessed": "Deed, statutory declaration, affidavit, or anything signed in front of a witness",
}
WITNESSED_MSG = ("This has to be signed in ink in front of a witness, solicitor or commissioner for oaths, so it can't be "
                 "signed on the portal. Book the client in, or post it to them.")


# ---------- small helpers ----------

def _h(s: str) -> str:
    return hashlib.sha256(s.encode()).hexdigest()


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def _pin_hash(pin: str, salt: str) -> str:
    return hashlib.scrypt(pin.encode(), salt=bytes.fromhex(salt), n=2 ** 14, r=8, p=1, dklen=32).hex()


def _new_pin() -> str:
    while True:
        pin = f"{secrets.randbelow(10 ** 6):06d}"
        if len(set(pin)) > 2 and pin not in "0123456789012345" and pin not in "9876543210987654":
            return pin           # nothing like 000000, 121212 or 123456


def uk_time(utc: str | None, with_time=True) -> str:
    if not utc:
        return ""
    try:
        from zoneinfo import ZoneInfo
        d = datetime.strptime(utc[:19], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc).astimezone(ZoneInfo("Europe/London"))
    except (ValueError, KeyError):
        return utc
    s = f"{d.day} {d.strftime('%B %Y')}"
    return s + (f" at {d.strftime('%H:%M')}" if with_time else "")


def _event(sid: int, event: str, detail: str = "", ip: str = ""):
    db.run("INSERT INTO signature_events(request_id, event, detail, ip) VALUES (?,?,?,?)", sid, event, detail[:300], ip[:64])


# ---------- links (staff side) ----------

def link_for(mid: int) -> dict | None:
    return db.one("SELECT * FROM portal_links WHERE matter_id=? AND revoked_at IS NULL ORDER BY id DESC LIMIT 1", mid)


def _usable(link: dict | None) -> bool:
    return bool(link) and not link["revoked_at"] and not link["locked_at"] and (link["expires_at"] or "") > _now()


def create_link(mid: int, u: dict) -> dict:
    """A new link and PIN. Any older link for the matter stops working. The PIN is shown once only."""
    for old in db.rows("SELECT id FROM portal_links WHERE matter_id=? AND revoked_at IS NULL", mid):
        _revoke(old["id"])
    token, pin, salt = secrets.token_urlsafe(32), _new_pin(), secrets.token_hex(16)
    expires = (datetime.now(timezone.utc) + timedelta(days=LINK_DAYS)).strftime("%Y-%m-%d %H:%M:%S")
    db.run("""INSERT INTO portal_links(matter_id, token_hash, pin_salt, pin_hash, pin_set_by, pin_set_at, created_by, expires_at)
              VALUES (?,?,?,?,?,?,?,?)""", mid, _h(token), salt, _pin_hash(pin, salt), u["name"], _now(), u["name"], expires)
    db.audit(u["username"], "portal_set_up", mid, f"Link works until {uk_time(expires, False)}")
    return {"token": token, "pin": pin, "expires_at": expires}


def new_pin(mid: int, u: dict) -> dict:
    """A new PIN for the same link (also unlocks it after too many wrong tries)."""
    link = link_for(mid)
    if not link:
        raise PortalError("The client portal isn't set up for this matter.", 404)
    pin, salt = _new_pin(), secrets.token_hex(16)
    db.run("UPDATE portal_links SET pin_salt=?, pin_hash=?, pin_set_by=?, pin_set_at=?, tries=0, locked_at=NULL WHERE id=?",
           salt, _pin_hash(pin, salt), u["name"], _now(), link["id"])
    db.run("DELETE FROM portal_sessions WHERE link_id=?", link["id"])
    db.audit(u["username"], "portal_new_pin", mid, "")
    return {"pin": pin}


def _revoke(link_id: int):
    db.run("UPDATE portal_links SET revoked_at=? WHERE id=?", _now(), link_id)
    db.run("DELETE FROM portal_sessions WHERE link_id=?", link_id)


def turn_off(mid: int, u: dict):
    for old in db.rows("SELECT id FROM portal_links WHERE matter_id=? AND revoked_at IS NULL", mid):
        _revoke(old["id"])
    db.audit(u["username"], "portal_turned_off", mid, "")


def staff_view(mid: int) -> dict:
    link = link_for(mid)
    info = None
    if link:
        state = "locked" if link["locked_at"] else "expired" if (link["expires_at"] or "") <= _now() else "on"
        info = {"state": state, "created_at": link["created_at"], "created_by": link["created_by"], "expires_at": link["expires_at"],
                "last_used_at": link["last_used_at"], "pin_set_by": link["pin_set_by"], "tries": link["tries"]}
    shared = db.rows("""SELECT p.document_id, d.filename, p.shared_by, p.shared_at, p.first_viewed_at FROM portal_docs p
                        JOIN documents d ON d.id=p.document_id WHERE p.matter_id=? AND d.deleted_at IS NULL ORDER BY p.shared_at DESC""", mid)
    sigs = db.rows("""SELECT id, ref, title, status, requested_by, requested_at, signer_name, signed_at, signed_document_id,
                      declined_reason, document_id, name_check FROM signature_requests WHERE matter_id=? ORDER BY id DESC""", mid)
    return {"link": info, "shared": shared, "signatures": sigs}


# ---------- sharing documents ----------

def share(doc: dict, on: bool, u: dict):
    if on:
        db.run("INSERT OR IGNORE INTO portal_docs(document_id, matter_id, shared_by) VALUES (?,?,?)", doc["id"], doc["matter_id"], u["name"])
        db.audit(u["username"], "document_shared", doc["matter_id"], doc["filename"])
    else:
        db.run("DELETE FROM portal_docs WHERE document_id=?", doc["id"])
        db.audit(u["username"], "document_unshared", doc["matter_id"], doc["filename"])


def shared_ids(mid: int) -> set[int]:
    return {r["document_id"] for r in db.rows("SELECT document_id FROM portal_docs WHERE matter_id=?", mid)}


# ---------- signature requests (staff side) ----------

def request_signature(doc: dict, pdf: bytes, title: str, message: str, u: dict, kind: str = "letter", read_by: str = "") -> dict:
    from pypdf import PdfReader
    if kind not in SIGN_KINDS:
        raise PortalError("Choose what kind of document this is.")
    if kind == "witnessed":
        raise PortalError(WITNESSED_MSG)
    read_by = re.sub(r"\s+", " ", (read_by or "").strip())[:200] if kind == "statement" else ""
    try:
        r = PdfReader(io.BytesIO(pdf))
        if r.is_encrypted and not r.decrypt(""):
            raise PortalError("This PDF has a password, so it can't be signed. Save a copy without the password and try again.")
        pages = len(r.pages)
    except PortalError:
        raise
    except Exception:
        raise PortalError("Vellum couldn't read this PDF, so it can't be sent for signing.")
    title = (title or doc["filename"].rsplit(".", 1)[0]).strip()[:150]
    sid = db.run("""INSERT INTO signature_requests(matter_id, document_id, title, message, requested_by, original_sha256, pages,
                    doc_kind, read_by) VALUES (?,?,?,?,?,?,?,?,?)""", doc["matter_id"], doc["id"], title,
                 (message or "").strip()[:1000], u["name"], hashlib.sha256(pdf).hexdigest(), pages, kind, read_by or None)
    ref = f"S{sid:05d}-{secrets.token_hex(2).upper()}"
    db.run("UPDATE signature_requests SET ref=? WHERE id=?", ref, sid)
    _event(sid, "sent", f"Sent for signing by {u['name']}")
    db.audit(u["username"], "signature_requested", doc["matter_id"], title)
    return {"id": sid, "ref": ref, "pages": pages}


def cancel(sid: int, u: dict) -> dict:
    r = db.one("SELECT * FROM signature_requests WHERE id=?", sid)
    if not r:
        raise PortalError("Not found", 404)
    if r["status"] != "waiting":
        raise PortalError("Only a document still waiting to be signed can be cancelled.")
    db.run("UPDATE signature_requests SET status='cancelled', closed_by=? WHERE id=?", u["name"], sid)
    _event(sid, "cancelled", f"Cancelled by {u['name']}")
    db.audit(u["username"], "signature_cancelled", r["matter_id"], r["title"])
    return r


def record(sid: int) -> dict:
    r = db.one("SELECT * FROM signature_requests WHERE id=?", sid)
    if not r:
        raise PortalError("Not found", 404)
    r["events"] = db.rows("SELECT at, event, detail, ip FROM signature_events WHERE request_id=? ORDER BY id", sid)
    for e in r["events"]:
        e["when"] = uk_time(e["at"])
    r["signed_when"] = uk_time(r["signed_at"])
    return r


def check_copy(data: bytes) -> dict:
    """Is this file exactly a signed copy Vellum made (or the original that was sent)?"""
    sha = hashlib.sha256(data).hexdigest()
    r = db.one("SELECT id, matter_id, ref, title, signer_name, signed_at FROM signature_requests WHERE signed_sha256=?", sha)
    if r:
        return {"match": "signed", "sha256": sha, **r, "signed_when": uk_time(r["signed_at"])}
    r = db.one("SELECT id, matter_id, ref, title FROM signature_requests WHERE original_sha256=? ORDER BY id DESC", sha)
    if r:
        return {"match": "original", "sha256": sha, **r}
    return {"match": None, "sha256": sha}


# ---------- the client's side ----------

IP_FAILS: dict[str, list] = {}


def open_link(token: str, pin: str, ip: str, ua: str) -> str:
    """Check the PIN for this link and start a portal session. Returns the session token for the cookie."""
    now = time.time()
    fails = [t for t in IP_FAILS.get(ip, []) if now - t < 3600]
    IP_FAILS[ip] = fails
    if len(fails) >= 20:
        raise PortalError("Too many wrong tries from this connection. Please wait an hour, or call us.", 429)
    link = db.one("SELECT * FROM portal_links WHERE token_hash=?", _h(token or ""))
    if not link or link["revoked_at"] or (link["expires_at"] or "") <= _now():
        fails.append(now)
        raise PortalError("This link isn't working. It may have expired or been replaced. Please contact us for a new one.", 404)
    if link["locked_at"]:
        raise PortalError("This link is locked after too many wrong PINs. Please call us and we'll give you a new PIN.", 423)
    pin = re.sub(r"\D", "", pin or "")
    if not hmac.compare_digest(_pin_hash(pin, link["pin_salt"]), link["pin_hash"]):
        fails.append(now)
        tries = (link["tries"] or 0) + 1
        if tries >= MAX_TRIES:
            db.run("UPDATE portal_links SET tries=?, locked_at=? WHERE id=?", tries, _now(), link["id"])
            db.audit("system", "portal_locked", link["matter_id"], f"after {tries} wrong PINs")
            raise PortalError("That PIN isn't right, and the link is now locked. Please call us and we'll give you a new PIN.", 423)
        db.run("UPDATE portal_links SET tries=? WHERE id=?", tries, link["id"])
        left = MAX_TRIES - tries
        raise PortalError(f"That PIN isn't right. {left} {'try' if left == 1 else 'tries'} left.", 401)
    tok = secrets.token_urlsafe(32)
    db.run("UPDATE portal_links SET tries=0, last_used_at=? WHERE id=?", _now(), link["id"])
    db.run("INSERT INTO portal_sessions(token_hash, link_id, created, seen, ip, ua) VALUES (?,?,?,?,?,?)",
           _h(tok), link["id"], now, now, ip[:64], (ua or "")[:300])
    db.run("DELETE FROM portal_sessions WHERE created < ?", now - SESSION_MAX)
    db.audit("client", "portal_signed_in", link["matter_id"], "")
    return tok


def session(cookie: str | None, token: str | None = None) -> dict:
    """The portal link behind this browser's session, or a 401. With token, the session must be for that link."""
    if not cookie:
        raise PortalError("Please enter your PIN", 401)
    s = db.one("SELECT * FROM portal_sessions WHERE token_hash=?", _h(cookie))
    now = time.time()
    if not s or now - s["created"] > SESSION_MAX or now - s["seen"] > SESSION_IDLE:
        if s:
            db.run("DELETE FROM portal_sessions WHERE token_hash=?", s["token_hash"])
        raise PortalError("For your security you were signed out. Please enter your PIN again.", 401)
    link = db.one("SELECT * FROM portal_links WHERE id=?", s["link_id"])
    if not _usable(link) or (token is not None and link["token_hash"] != _h(token)):
        raise PortalError("Please enter your PIN", 401)
    db.run("UPDATE portal_sessions SET seen=? WHERE token_hash=?", now, s["token_hash"])
    db.run("UPDATE portal_links SET last_used_at=? WHERE id=?", _now(), link["id"])
    link["_ip"], link["_ua"] = s["ip"], s["ua"]
    return link


def sign_out(cookie: str | None):
    if cookie:
        db.run("DELETE FROM portal_sessions WHERE token_hash=?", _h(cookie))


def _matter(link: dict) -> dict:
    return db.one("""SELECT m.*, c.name AS client_name FROM matters m JOIN clients c ON c.id=m.client_id WHERE m.id=?""",
                  link["matter_id"])


def client_view(link: dict) -> dict:
    m = _matter(link)
    mid = m["id"]
    firm = db.setting("firm_name", "") or "Your solicitors"
    who = m.get("person_acting") or m.get("person_responsible") or m.get("fee_earner") or ""
    st = clientcare.stages(clientcare.set_key(m))
    names = [s for s, _ in st]
    cur = m.get("stage") or ""
    msg = dict(st).get(cur, "").replace("{fee_earner}", who or "We").replace("{firm}", firm)
    needs = clientcare.needs(mid)
    shared = db.rows("""SELECT d.id, d.filename, d.size, p.shared_at FROM portal_docs p JOIN documents d ON d.id=p.document_id
                        WHERE p.matter_id=? AND d.deleted_at IS NULL ORDER BY p.shared_at DESC""", mid)
    sigs = db.rows("""SELECT id, title, message, status, requested_at, signed_at, signed_document_id, pages
                      FROM signature_requests WHERE matter_id=? AND status IN ('waiting','signed') ORDER BY status='signed', id DESC""", mid)
    for s in sigs:
        s["requested"] = uk_time(s["requested_at"], False)
        s["signed"] = uk_time(s["signed_at"])
    for d in shared:
        d["shared"] = uk_time(d["shared_at"], False)
    sent = db.rows("SELECT filename, uploaded_at FROM documents WHERE matter_id=? AND uploaded_by LIKE ? AND deleted_at IS NULL ORDER BY id DESC LIMIT 50",
                   mid, "%" + VIA)
    for d in sent:
        d["when"] = uk_time(d["uploaded_at"])
    msgs = db.rows("SELECT body, created_at FROM notes WHERE matter_id=? AND kind='client_message' ORDER BY id DESC LIMIT 20", mid)
    for x in msgs:
        x["when"] = uk_time(x["created_at"])
    return {
        "firm": {"name": firm, "phone": db.setting("firm_phone", ""), "email": db.setting("firm_email", ""),
                 "address": db.setting("firm_address", "")},
        "client": (m["client_name"] or "").split(" ")[0],
        "matter": {"title": m["title"] or m.get("matter_type") or "Your case", "ref": m["ref"], "who": who,
                   "status": m["status"]},
        "progress": {"stages": names, "index": names.index(cur) if cur in names else -1, "stage": cur, "message": msg,
                     "since": uk_time((m.get("stage_at") or "") + " 00:00:00", False) if m.get("stage_at") else ""},
        "next_date": _next_date(m),
        "needs": [{"id": n["id"], "item": n["item"], "received": bool(n["received_at"])} for n in needs],
        "shared": shared, "sign": sigs, "sent": sent, "messages": msgs,
        "upload_types": ", ".join(t.lstrip(".").upper() for t in UPLOAD_TYPES if t not in (".jpeg", ".heif")),
        "upload_mb": UPLOAD_MB, "agreement": AGREEMENT,
    }


def _next_date(m: dict):
    """Only dates a client needs to know (hearings, interviews, appointments), never internal deadlines."""
    nd, note = m.get("next_date"), (m.get("next_date_note") or "")
    if nd and nd >= datetime.now().date().isoformat() and re.search(r"hearing|interview|appointment|biometric|fhdra|fdr|court", note, re.I):
        from datetime import date
        d = date.fromisoformat(nd)
        return {"date": f"{d.strftime('%A')} {d.day} {d.strftime('%B %Y')}", "what": note}
    return None


def can_see_document(link: dict, did: int) -> dict:
    d = db.one("SELECT * FROM documents WHERE id=? AND matter_id=? AND deleted_at IS NULL", did, link["matter_id"])
    if not d:
        raise PortalError("Not found", 404)
    ok = db.one("SELECT 1 FROM portal_docs WHERE document_id=?", did) or \
        db.one("SELECT 1 FROM signature_requests WHERE matter_id=? AND signed_document_id=?", link["matter_id"], did)
    if not ok:
        raise PortalError("Not found", 404)
    if not db.one("SELECT first_viewed_at FROM portal_docs WHERE document_id=? AND first_viewed_at IS NOT NULL", did):
        db.run("UPDATE portal_docs SET first_viewed_at=? WHERE document_id=?", _now(), did)
    return d


MAGIC = {".pdf": [b"%PDF"], ".jpg": [b"\xff\xd8\xff"], ".jpeg": [b"\xff\xd8\xff"], ".png": [b"\x89PNG"],
         ".webp": [b"RIFF"], ".docx": [b"PK\x03\x04"], ".xlsx": [b"PK\x03\x04"]}


def check_upload(filename: str, data: bytes) -> str:
    """A clean filename, or a PortalError. Files must really be what their name says."""
    name = re.sub(r'[\\/:*?"<>|\r\n\x00]+', " ", filename or "file").strip()[:100] or "file"
    ext = ("." + name.rsplit(".", 1)[-1].lower()) if "." in name else ""
    if ext not in UPLOAD_TYPES:
        raise PortalError(f"{name} can't be sent here. Please send a photo, a PDF or a Word document.")
    if not data:
        raise PortalError(f"{name} is empty.")
    if len(data) > UPLOAD_MB * 1024 * 1024:
        raise PortalError(f"{name} is too big (over {UPLOAD_MB} MB). Please send a smaller copy.")
    if ext in MAGIC and not any(data.startswith(m) for m in MAGIC[ext]):
        raise PortalError(f"{name} doesn't look like a real {ext[1:].upper()} file.")
    if ext in (".heic", ".heif") and data[4:8] != b"ftyp":
        raise PortalError(f"{name} doesn't look like a real photo.")
    if ext in (".txt", ".csv") and b"\x00" in data[:4000]:
        raise PortalError(f"{name} doesn't look like a text file.")
    return name


def uploads_today(link: dict) -> int:
    return db.one("SELECT COUNT(*) n FROM documents WHERE matter_id=? AND uploaded_by LIKE ? AND uploaded_at >= datetime('now','-1 day')",
                  link["matter_id"], "%" + VIA)["n"]


def after_upload(link: dict, doc: dict, need_id: int | None):
    m = _matter(link)
    if need_id:
        db.run("UPDATE client_needs SET received_at=date('now'), document_id=? WHERE id=? AND matter_id=? AND received_at IS NULL",
               doc["id"], need_id, m["id"])
    db.audit("client", "portal_uploaded", m["id"], doc["filename"])


def add_message(link: dict, text: str) -> int:
    text = (text or "").strip()
    if not text:
        raise PortalError("Please write your message first.")
    if len(text) > 4000:
        raise PortalError("That message is too long. Please keep it under 4,000 characters, or send it in parts.")
    n = db.one("SELECT COUNT(*) n FROM notes WHERE matter_id=? AND kind='client_message' AND created_at >= datetime('now','-1 day')",
               link["matter_id"])["n"]
    if n >= 20:
        raise PortalError("You've sent a lot of messages today. Please call us instead.", 429)
    m = _matter(link)
    nid = db.run("INSERT INTO notes(matter_id, kind, title, body, created_by) VALUES (?,?,?,?,?)", m["id"], "client_message",
                 "Message from the client", text, (m["client_name"] or "Client") + VIA)
    db.audit("client", "portal_message", m["id"], text[:120])
    return nid


# ---------- signing ----------

def waiting_request(link: dict, sid: int) -> dict:
    r = db.one("SELECT * FROM signature_requests WHERE id=? AND matter_id=?", sid, link["matter_id"])
    if not r or r["status"] not in ("waiting", "signed"):
        raise PortalError("This document isn't waiting for you to sign it any more.", 404)
    return r


def viewed(link: dict, r: dict, ip: str):
    if r["status"] == "waiting" and not db.one("SELECT 1 FROM signature_events WHERE request_id=? AND event='opened' AND at >= datetime('now','-30 minutes')", r["id"]):
        _event(r["id"], "opened", "Opened by the client to read", ip)


def render_page(pdf: bytes, n: int) -> bytes:
    import pypdfium2
    doc = pypdfium2.PdfDocument(pdf)
    if not 0 <= n < len(doc):
        raise PortalError("Not found", 404)
    page = doc[n]
    scale = min(2.2, 1240 / max(page.get_width(), 1))
    img = page.render(scale=scale).to_pil().convert("RGB")
    out = io.BytesIO()
    img.save(out, "PNG", optimize=True)
    return out.getvalue()


def _signature_png(data_url: str | None) -> bytes | None:
    """A drawn signature from the page, checked and trimmed. None if nothing was drawn."""
    if not data_url:
        return None
    if not data_url.startswith("data:image/png;base64,") or len(data_url) > 600_000:
        raise PortalError("The drawn signature couldn't be read. Please clear it and draw it again.")
    from PIL import Image
    try:
        raw = base64.b64decode(data_url.split(",", 1)[1], validate=True)
        img = Image.open(io.BytesIO(raw))
        img.load()
        if img.width > 3000 or img.height > 1500:
            raise ValueError
        img = img.convert("RGBA")
    except Exception:
        raise PortalError("The drawn signature couldn't be read. Please clear it and draw it again.")
    box = img.getchannel("A").getbbox()
    if not box or (box[2] - box[0]) < 20:
        return None
    img = img.crop(box)
    flat = Image.new("RGB", img.size, (255, 255, 255))
    flat.paste(img, mask=img.getchannel("A"))
    out = io.BytesIO()
    flat.save(out, "PNG")
    return out.getvalue()


def _name_words(s: str) -> set[str]:
    import unicodedata
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()
    return {w for w in re.findall(r"[a-z]+", s) if len(w) > 1 and w not in ("mr", "mrs", "ms", "miss", "dr")}


def name_mismatch(typed: str, on_file: str) -> str:
    """A note for staff when the typed name doesn't look like the client's name on file. Signing still goes ahead."""
    a, b = _name_words(typed), _name_words(on_file)
    if not a or not b or len(a & b) >= min(2, len(b)):
        return ""
    return f"The name typed ({typed}) doesn't match the client's name on file ({on_file}). Check who signed."


def clean_name(name: str) -> str:
    name = re.sub(r"\s+", " ", (name or "").strip())
    if len(name) < 3 or " " not in name or not re.search(r"[^\W\d_]{2}", name):
        raise PortalError("Please type your full name: your first name and your surname.")
    return name[:120]


def sign(link: dict, sid: int, name: str, agree: bool, drawn: str | None, ip: str, ua: str, pdf: bytes) -> dict:
    """Make the signed copy. Returns what to store: {filename, data, sha256, method}."""
    r = waiting_request(link, sid)
    if r["status"] != "waiting":
        raise PortalError("This document has already been signed.")
    if not agree:
        raise PortalError("Please tick the box to say you've read the document and agree to sign it electronically.")
    name = clean_name(name)
    if hashlib.sha256(pdf).hexdigest() != r["original_sha256"]:
        raise PortalError("This document was changed after it was sent to you, so it can't be signed. Please ask us to send it again.", 409)
    png = _signature_png(drawn)
    now = _now()
    m = _matter(link)
    check = name_mismatch(name, m["client_name"])
    if check:
        _event(sid, "name_check", check, "")
    identified = (f"Opened with a private link from {db.setting('firm_name', '') or 'the firm'} and a 6-digit PIN given to them "
                  f"separately by {link['pin_set_by'] or 'the firm'}.")
    _event(sid, "signed", f"Signed by {name}" + (" (typed name and drawn signature)" if png else " (typed name)"), ip)
    rec = {**r, "signer_name": name, "signed_at": now, "ip": ip, "user_agent": ua, "identified_by": identified,
           "method": "typed and drawn" if png else "typed", "matter_ref": m["ref"], "name_check": check,
           "events": db.rows("SELECT at, event, detail, ip FROM signature_events WHERE request_id=? ORDER BY id", sid)}
    signed = build_signed_pdf(pdf, rec, png)
    d = datetime.now().date()
    return {"filename": re.sub(r'[\\/:*?"<>|]+', " ", f"{r['title']} - signed {d.day} {d.strftime('%b %Y')}.pdf"),
            "data": signed, "sha256": hashlib.sha256(signed).hexdigest(), "rec": rec}


def finish_signing(sid: int, rec: dict, signed_doc_id: int, sha: str, matter_id: int):
    db.run("""UPDATE signature_requests SET status='signed', signer_name=?, method=?, signed_at=?, ip=?, user_agent=?,
              identified_by=?, signed_document_id=?, signed_sha256=?, name_check=? WHERE id=?""",
           rec["signer_name"], rec["method"], rec["signed_at"], rec["ip"], (rec["user_agent"] or "")[:300],
           rec["identified_by"], signed_doc_id, sha, rec.get("name_check"), sid)
    db.audit("client", "portal_signed", matter_id, rec["title"])


def decline(link: dict, sid: int, reason: str, ip: str):
    r = waiting_request(link, sid)
    if r["status"] != "waiting":
        raise PortalError("This document has already been signed.")
    reason = (reason or "").strip()[:1000]
    db.run("UPDATE signature_requests SET status='declined', declined_reason=? WHERE id=?", reason, sid)
    _event(sid, "declined", "Declined by the client" + (f": {reason}" if reason else ""), ip)
    db.audit("client", "portal_declined", r["matter_id"], r["title"] + (f": {reason[:100]}" if reason else ""))


def _latin(s) -> str:
    """The PDF's built-in fonts only cover Western European letters; anything else becomes '?'."""
    return html.escape(str(s or "").encode("latin-1", "replace").decode("latin-1"))


def _browser(ua: str) -> str:
    ua = ua or ""
    os_ = next((n for k, n in (("iPhone", "iPhone"), ("iPad", "iPad"), ("Android", "Android"), ("Windows", "Windows"),
                                 ("Mac OS X", "Mac"), ("CrOS", "Chromebook"), ("Linux", "Linux")) if k in ua), "")
    br = next((n for k, n in (("Edg/", "Edge"), ("SamsungBrowser", "Samsung Internet"), ("CriOS", "Chrome"), ("Chrome/", "Chrome"),
                                 ("FxiOS", "Firefox"), ("Firefox/", "Firefox"), ("Safari/", "Safari")) if k in ua), "")
    return " on ".join(x for x in (br, os_) if x) or "Unknown browser"


EVENT_WORDS = {"sent": "Sent for signing", "opened": "Opened", "signed": "Signed", "declined": "Declined", "cancelled": "Cancelled"}


def build_signed_pdf(pdf: bytes, rec: dict, png: bytes | None) -> bytes:
    """The original pages, each with a small line saying it was signed, followed by the signing record."""
    from pypdf import PdfReader, PdfWriter
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.pdfgen import canvas
    from reportlab.platypus import Image as RLImage, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    reader = PdfReader(io.BytesIO(pdf))
    if reader.is_encrypted:
        reader.decrypt("")
    n = len(reader.pages)
    when = uk_time(rec["signed_at"])
    out = PdfWriter()
    for i, page in enumerate(reader.pages):
        try:
            page.transfer_rotation_to_content()
        except Exception:
            pass
        box = page.mediabox
        left, bottom, w, h = float(box.left), float(box.bottom), float(box.width), float(box.height)
        buf = io.BytesIO()
        c = canvas.Canvas(buf, pagesize=(left + w, bottom + h))
        c.setFont("Helvetica", 6.5)
        c.setFillColor(colors.Color(0.35, 0.35, 0.4))
        line = f"Signed electronically by {rec['signer_name']} on {when} (UK time). Signing record {rec['ref']}. Page {i + 1} of {n}."
        c.drawString(left + 14, bottom + 9, line.encode("latin-1", "replace").decode("latin-1"))
        c.save()
        page.merge_page(PdfReader(io.BytesIO(buf.getvalue())).pages[0])
        out.add_page(page)

    firm = db.setting("firm_name", "") or "the firm"
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=20 * mm, rightMargin=20 * mm, topMargin=18 * mm, bottomMargin=18 * mm,
                            title=f"Signing record {rec['ref']}")
    ink = colors.HexColor("#13223a")
    H = ParagraphStyle("h", fontName="Helvetica-Bold", fontSize=17, leading=21, textColor=ink, spaceAfter=4)
    P = ParagraphStyle("p", fontName="Helvetica", fontSize=9.5, leading=13, textColor=colors.HexColor("#333333"))
    S = ParagraphStyle("s", parent=P, fontSize=8, leading=10.5, textColor=colors.HexColor("#555555"))
    K = ParagraphStyle("k", parent=P, fontName="Helvetica-Bold", textColor=ink)
    M = ParagraphStyle("m", parent=P, fontName="Courier", fontSize=8, leading=10)
    sig_cell = RLImage(io.BytesIO(png), width=None, height=None) if png else None
    if sig_cell is not None:
        iw, ih = sig_cell.imageWidth, sig_cell.imageHeight
        scale = min(70 * mm / iw, 22 * mm / ih)
        sig_cell.drawWidth, sig_cell.drawHeight = iw * scale, ih * scale
        sig_cell.hAlign = "LEFT"
    typed = Paragraph(_latin(rec["signer_name"]), ParagraphStyle("t", fontName="Times-Italic", fontSize=20, leading=25, textColor=ink))
    sha = rec["original_sha256"]
    rows = [
        ("Document", Paragraph(_latin(rec["title"]), P)),
        ("Pages", Paragraph(f"{n} page{'s' if n != 1 else ''}, plus this record", P)),
        ("Matter", Paragraph(_latin(rec.get("matter_ref") or ""), P)),
        ("Signed by", Paragraph(_latin(rec["signer_name"]), P)),
        ("Signature", [typed] + ([Spacer(1, 3), sig_cell] if sig_cell is not None else [])),
        ("Signed on", Paragraph(f"{_latin(when)} (UK time)<br/><font size='8' color='#666666'>{rec['signed_at']} UTC</font>", P)),
        ("Agreed to", Paragraph(f"&#8220;{_latin(AGREEMENT)}&#8221; (ticked by the signer)", P)),
        ("Identity", Paragraph(_latin(rec["identified_by"]), P)),
    ] + ([("Read to them", Paragraph(_latin(rec["read_by"]), P))] if rec.get("read_by") else []) + [
        ("Device", Paragraph(_latin(_browser(rec["user_agent"])), P)),
        ("Fingerprint", [Paragraph("SHA-256 of the document as sent, before this record was added:", S),
                         Paragraph(f"{sha[:32]}<br/>{sha[32:]}", M)]),
        ("Record", Paragraph(_latin(rec["ref"]), P)),
    ]
    t = Table([[Paragraph(k, K), v] for k, v in rows], colWidths=[32 * mm, None])
    t.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LINEBELOW", (0, 0), (-1, -2), 0.4, colors.HexColor("#d9d4c7")),
                           ("TOPPADDING", (0, 0), (-1, -1), 5), ("BOTTOMPADDING", (0, 0), (-1, -1), 6)]))
    ev = [[Paragraph("When (UK time)", K), Paragraph("What happened", K)]]
    for e in rec["events"]:
        if e["event"] == "name_check":
            continue
        ev.append([Paragraph(_latin(uk_time(e["at"])), S), Paragraph(_latin(e["detail"] or EVENT_WORDS.get(e["event"], e["event"])), S)])
    et = Table(ev, colWidths=[42 * mm, None])
    et.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LINEBELOW", (0, 0), (-1, -1), 0.4, colors.HexColor("#d9d4c7")),
                            ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 4)]))
    story = [Paragraph("Signing record", H),
             Paragraph(f"Added by {_latin(firm)} when this document was signed electronically. "
                       "It records who signed, when, how they were identified, and every step along the way.", P),
             Spacer(1, 8), t, Spacer(1, 14), Paragraph("History", K), Spacer(1, 4), et, Spacer(1, 14),
             Paragraph(f"{_latin(firm)} keeps the fingerprint of this signed copy too, so it can check later that a copy "
                       "has not been changed since it was signed. Its own record also holds the internet address used.", S)]
    doc.build(story)
    for p in PdfReader(io.BytesIO(buf.getvalue())).pages:
        out.add_page(p)
    out.add_metadata({"/Title": f"{rec['title']} (signed)", "/Subject": f"Signed electronically by {rec['signer_name']}",
                      "/Producer": "Vellum", "/Keywords": f"signing record {rec['ref']}"})
    res = io.BytesIO()
    out.write(res)
    return res.getvalue()
