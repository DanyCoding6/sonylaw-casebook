import io
import math
import mimetypes
import json
import os
import re
import secrets
import traceback
from datetime import date, timedelta

from fastapi import FastAPI, HTTPException, Request, Response, UploadFile, File, Form, Depends
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.gzip import GZipMiddleware
from pydantic import BaseModel

from . import db, crypto, bundles, ai, commands, ocr, backup, search, emails, migrate, practice, accounts, voice, lawupdates, mailsync, assistant, playbook, whatsapp, officeaddin, workspace, currency, deadlines, clientcare, enquiries, today, meetings
from . import ask as askv
from . import digests
from . import export as exporter
from . import currency as currency_mod
from . import mcpserver, xero, compliance, address, calwatch, meetbot, agents, review, workflows, access, portal, billing, bankimport, forms
from . import benefits, casesummary, payslips, finder, problems, letters, pdftools
import urllib.parse

app = FastAPI(openapi_url=None, title="Vellum", docs_url=None, redoc_url=None)
app.add_middleware(GZipMiddleware, minimum_size=1500)


@app.exception_handler(Exception)
async def _unexpected(request: Request, exc: Exception):
    """Anything not already handled: staff are told in plain words, and whoever looks after Vellum
    sees the details in Settings › Technical set-up."""
    from fastapi.responses import JSONResponse
    who = None
    try:
        s = SESSIONS.get(request.cookies.get("cb_session", ""))
        who = s and s.get("username")
    except Exception:
        pass
    plain = ai.plain_error(exc)
    if plain:
        problems.record("ai", "The AI service", plain, exc, who)
        return JSONResponse({"detail": plain}, status_code=503)
    ref = problems.record("error", f"{request.method} {request.url.path}", f"{exc.__class__.__name__}: {str(exc)[:300]}", exc, who)
    return JSONResponse({"detail": "Something went wrong and it has been noted for whoever looks after Vellum"
                         + (f" (reference {ref})" if ref else "") + ". Please try again."}, status_code=500)
STATIC = os.path.join(os.path.dirname(__file__), "..", "static")
class _Sessions(dict):
    """Who is signed in: token -> person. Kept in memory and also in the database (only a hash of each
    token), so a restart, such as the nightly update, doesn't sign everyone out. The usual limits still
    apply: signed out after the idle time and at least every 12 hours."""

    @staticmethod
    def _h(tok: str) -> str:
        import hashlib
        return hashlib.sha256((tok or "").encode()).hexdigest()

    @staticmethod
    def _data(v: dict) -> str:
        return json.dumps({k: x for k, x in v.items() if k != "_saved"})

    def __setitem__(self, tok, v):
        super().__setitem__(tok, v)
        try:
            db.run("INSERT OR REPLACE INTO sessions(token_hash, user_id, data) VALUES (?,?,?)", self._h(tok), v.get("id"), self._data(v))
        except Exception:
            pass

    def get(self, tok, default=None):
        v = super().get(tok)
        if v is None and tok:
            try:
                r = db.one("SELECT data FROM sessions WHERE token_hash=?", self._h(tok))
            except Exception:
                r = None
            if r:
                v = json.loads(r["data"])
                super().__setitem__(tok, v)
        return v if v is not None else default

    def pop(self, tok, *default):
        try:
            db.run("DELETE FROM sessions WHERE token_hash=?", self._h(tok or ""))
        except Exception:
            pass
        return super().pop(tok, *default)

    def touch(self, tok, v, now):
        """Save the last-used time now and then (not on every click)."""
        if now - v.get("_saved", 0) > 60:
            v["_saved"] = now
            try:
                db.run("UPDATE sessions SET data=? WHERE token_hash=?", self._data(v), self._h(tok))
            except Exception:
                pass

    def drop_user(self, uid: int):
        """Sign someone out everywhere."""
        for tok in [k for k, v in self.items() if v["id"] == uid]:
            super().pop(tok, None)
        db.run("DELETE FROM sessions WHERE user_id=?", uid)


SESSIONS = _Sessions()


def _sessions_init():
    import time
    with db.tx() as c:
        c.execute("""CREATE TABLE IF NOT EXISTS sessions (token_hash TEXT PRIMARY KEY, user_id INTEGER, data TEXT NOT NULL,
                     created_at TEXT DEFAULT CURRENT_TIMESTAMP)""")
    # forget sessions older than the 12-hour limit
    for r in db.rows("SELECT token_hash, data FROM sessions"):
        try:
            at = json.loads(r["data"]).get("_at", 0)
        except ValueError:
            at = 0
        if time.time() - at > SESSION_HOURS * 3600:
            db.run("DELETE FROM sessions WHERE token_hash=?", r["token_hash"])

SENSITIVE_WORDS = re.compile(r"passport|brp|biometric|evisa|e-visa|id card|identity|driving licen|birth cert|"
                             r"bank statement|payslip|p60|medical|gp record|psychiatric|nhs", re.I)


@app.on_event("startup")
def _startup():
    db.init()
    problems.init()
    ai.init()
    search.init()
    accounts.init()
    billing.init()
    bankimport.init()
    forms.init()
    benefits.init()
    payslips.init()
    casesummary.init()
    lawupdates.init()
    currency.init()
    deadlines.init()
    compliance.init()
    clientcare.init()
    enquiries.init()
    today.init()
    workspace.init()
    digests.init()
    askv.init()
    review.init()
    agents.init()
    workflows.init()
    access.init()
    portal.init()
    for r in db.rows("SELECT id, totp_secret FROM users WHERE totp_secret IS NOT NULL AND totp_secret NOT LIKE 'enc:%'"):
        db.run("UPDATE users SET totp_secret=? WHERE id=?", crypto.seal(r["totp_secret"]), r["id"])
    accounts.init_approvals()
    _sessions_init()
    meetings.init()
    calwatch.init()
    if os.environ.get("CASEBOOK_NO_CALWATCH") != "1":
        calwatch.start()
    if os.environ.get("CASEBOOK_NO_WARMUP") != "1":
        voice.warm_up()
    mcpserver.init()
    xero.init()
    mailsync.init()
    assistant.init()
    playbook.init()
    db.indexes()
    assistant.H.update(matter_record=lambda mid: _matter_record(mid), payload=lambda d: _doc_payload(d),
                       store_document=_assistant_store, search=search.search,
                       cards=workspace.card_rows)
    askv.H.update(dashboard=lambda u: dashboard(u), rate=user_rate, enquiry_add=lambda body, u: add_enquiry(body, u),
                  matter_money=_ask_money)
    review.H.update(payload=lambda d: _doc_payload(d))
    casesummary.matter_record = lambda mid: _matter_record(mid)
    agents.H.update(store_document=_agent_store)
    for d in db.rows("SELECT id, filename, mime FROM documents WHERE category IS NULL OR category=''"):
        db.run("UPDATE documents SET category=? WHERE id=?", guess_folder(d["filename"], d["mime"]), d["id"])
    import threading
    threading.Thread(target=search.index_missing, daemon=True).start()
    if os.environ.get("CASEBOOK_NO_BACKUP") != "1":
        backup.start_nightly()
    if os.environ.get("CASEBOOK_NO_LAWUPDATES") != "1":
        lawupdates.start_daily()
    workflows.start_weekly()
    mailsync._file_fn = _file_email         # filing an email by hand works even if the mailbox check is off
    if os.environ.get("CASEBOOK_NO_MAILSYNC") != "1":
        mailsync.start(_file_email)
    if os.environ.get("CASEBOOK_NO_XERO") != "1":
        xero.start()
    digests.H["reports"] = lambda start, end: reports(start, end)
    digests.start()


# Only Vellum's own files may run as script, nothing may be loaded from other websites, and no other
# site may frame Vellum or post to it. Inline styles stay allowed (they can't run code). The one exception for
# connecting is the computer search helper on the person's own PC (localhost only).
CSP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; "
       "media-src 'self' blob:; font-src 'self'; connect-src 'self' http://localhost:8766; frame-src 'self' blob:; worker-src 'self'; "
       "manifest-src 'self'; object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'self'")
CSP_WORD = ("default-src 'self'; script-src 'self' 'unsafe-inline' https://appsforoffice.microsoft.com; "
            "style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; object-src 'none'; base-uri 'none'")
CHANGES = {"POST", "PUT", "PATCH", "DELETE"}
# requests where a person asks the AI for something: when the firm's monthly AI budget is used up they still run,
# and the page says so in one line (automatic AI jobs are the ones that wait)
AI_PATHS = re.compile(r"^/api/(matters/\d+/(ai|email-ai|case-summary|time-estimate|period-work|agent-jobs|reviews)"
                      r"|agent-jobs/\d+/(approve|answer|budget|resume)|reviews/\d+/(fill|columns|documents|ask)"
                      r"|ask(/\d+/decide)?|documents/\d+/find-dates|voice/fill|intake|forms/official|forms/\d+/(latest|rework)|meetings(/upload|/\d+/finish)?)$")


@app.middleware("http")
async def security_headers(request: Request, call_next):
    path = request.url.path
    access.REQUEST.set({})      # filled in by the sign-in check, read by matter_or_404
    if request.method in CHANGES and path.startswith("/api/"):
        # Belt and braces with the SameSite cookie: a change must come from a Vellum page.
        site = request.headers.get("sec-fetch-site", "")
        origin = request.headers.get("origin", "")
        host = request.headers.get("host", "")
        if site == "cross-site" or (origin and urllib.parse.urlparse(origin).netloc != host):
            from fastapi.responses import JSONResponse
            return JSONResponse({"detail": "That request didn't come from Vellum, so it was refused."}, 403)
    resp = await call_next(request)
    h = resp.headers
    if request.method == "POST" and resp.status_code < 400 and AI_PATHS.match(path) and ai.budget_used_up():
        h["X-AI-Budget"] = "used-up"
    h["X-Frame-Options"] = "SAMEORIGIN"
    h["X-Content-Type-Options"] = "nosniff"
    h["Referrer-Policy"] = "no-referrer"
    h["Cross-Origin-Opener-Policy"] = "same-origin"
    h["Permissions-Policy"] = "camera=(), geolocation=(), payment=(), usb=(), microphone=(self), display-capture=(self)"
    if "content-security-policy" not in h:
        h["Content-Security-Policy"] = CSP_WORD if path.startswith("/office/") else CSP
    if os.environ.get("CASEBOOK_HTTPS") == "1" or request.url.scheme == "https":
        h["Strict-Transport-Security"] = "max-age=31536000"
    if path.startswith("/static/fonts/"):
        h["Cache-Control"] = "public, max-age=31536000, immutable"     # never change; saves a download per page
    elif path.startswith("/static/"):
        h["Cache-Control"] = "no-cache"                                # check for a newer copy, reuse if unchanged
    elif "cache-control" not in h or path.startswith("/api/"):
        h["Cache-Control"] = "no-store"                                # client data is never kept in the browser's cache
    return resp


SESSION_HOURS = 12          # sign in again at least twice a day


def idle_minutes() -> int:
    try:
        return max(5, min(480, int(db.setting("idle_minutes", "60") or 60)))
    except ValueError:
        return 60


def user(request: Request) -> dict:
    import time
    tok = request.cookies.get("cb_session")
    u = SESSIONS.get(tok or "")
    if not u:
        raise HTTPException(401, "Please sign in")
    now = time.time()
    if now - u.get("_at", now) > SESSION_HOURS * 3600 or now - u.get("_seen", now) > idle_minutes() * 60:
        SESSIONS.pop(tok, None)
        db.audit(u["username"], "signed_out_idle")
        raise HTTPException(401, "You were signed out because Vellum wasn't used for a while. Please sign in again.")
    if request.headers.get("x-background") != "1":     # badge counts checking in the background don't count as use
        u["_seen"] = now
        SESSIONS.touch(tok, u, now)
    h = access.REQUEST.get()
    if h is not None:
        h["u"] = u
    return u


def matter_or_404(mid: int):
    m = db.one("SELECT * FROM matters WHERE id=?", mid)
    if not m:
        raise HTTPException(404, "Matter not found")
    if not access.allowed(mid, access.current()):
        raise HTTPException(403, access.MESSAGE)
    return m


def _guard_row(sql: str, rid: int):
    """For routes that take an item's own id: refuse if the item's matter is restricted from this person."""
    r = db.one(sql, rid)
    if not r:
        raise HTTPException(404, "Not found")
    if r.get("mid") and not access.allowed(r["mid"], access.current()):
        raise HTTPException(403, access.MESSAGE)
    return r


def _guard_dest(mid) -> None:
    """Moving something to another matter: the person must be able to see that matter too."""
    if mid and not access.allowed(int(mid), access.current()):
        raise HTTPException(403, access.MESSAGE)


def _mask_hidden(rows, u, id_key="matter_id"):
    """Totals must still add up (reconciliation), so restricted matters are shown without who they are for."""
    hid = access.hidden(u)
    for r in rows:
        if r.get(id_key) in hid:
            for k in ("ref", "client", "name", "title", "description", "payee", "client_name", "matter_title"):
                if k in r and r[k]:
                    r[k] = "Restricted matter" if k in ("client", "name", "client_name") else ""
            r["restricted"] = True
    return rows


# ---------------- auth ----------------

class Login(BaseModel):
    username: str
    password: str
    code: str | None = None


PENDING: dict[str, dict] = {}   # token -> user who passed the password but still needs 2FA setup
FAILS: dict[str, list] = {}     # username -> recent failure times (slows down password guessing)


def _start_session(u, response):
    import time
    tok = secrets.token_urlsafe(32)
    SESSIONS[tok] = {"id": u["id"], "username": u["username"], "name": u["name"], "role": u["role"],
                     "_at": time.time(), "_seen": time.time()}
    response.set_cookie("cb_session", tok, httponly=True, samesite="strict",
                        secure=os.environ.get("CASEBOOK_HTTPS") == "1", max_age=12 * 3600)
    db.audit(u["username"], "login")
    return _public(SESSIONS[tok])


def _public(u: dict) -> dict:
    return {k: v for k, v in u.items() if not k.startswith("_")}


USED_CODES: dict[tuple, float] = {}     # (user id, code) -> when used: each 6-digit code works once


def code_ok(u: dict, code: str) -> bool:
    import time
    import pyotp
    code = (code or "").replace(" ", "")
    now = time.time()
    for k in [k for k, t in USED_CODES.items() if now - t > 120]:
        USED_CODES.pop(k, None)
    if not u.get("totp_secret") or (u["id"], code) in USED_CODES:
        return False
    if not pyotp.TOTP(crypto.unseal(u["totp_secret"])).verify(code, valid_window=1):
        return False
    USED_CODES[(u["id"], code)] = now
    return True


@app.post("/api/login")
def login(body: Login, response: Response, request: Request):
    import time
    import pyotp
    name = body.username.lower().strip()
    ip = "ip:" + (request.client.host if request.client else "?")
    recent = [t for t in FAILS.get(name, []) if time.time() - t < 900]
    ip_recent = [t for t in FAILS.get(ip, []) if time.time() - t < 900]
    FAILS[ip] = ip_recent
    if len(recent) >= 5 or len(ip_recent) >= 20:     # per person, and per internet connection
        raise HTTPException(429, "Too many wrong attempts. Wait 15 minutes and try again.")
    u = db.one("SELECT * FROM users WHERE username=?", name)
    if not u or not crypto.check_pw(body.password, u["pw_hash"]):
        FAILS[name] = recent + [time.time()]
        FAILS[ip].append(time.time())
        db.audit(name, "login_failed", None, ip[3:])
        raise HTTPException(401, "Wrong username or password")
    if not u["totp_secret"]:
        # first sign-in: must set up the authenticator app before going any further
        tok = secrets.token_urlsafe(32)
        PENDING[tok] = {"id": u["id"], "secret": pyotp.random_base32(), "at": time.time()}
        return {"setup_2fa": tok}
    if not body.code:
        return {"need_code": True}
    if not code_ok(u, body.code):
        FAILS[name] = recent + [time.time()]
        FAILS[ip].append(time.time())
        db.audit(name, "login_failed_code", None, ip[3:])
        raise HTTPException(401, "That code didn't work. Check the 6 numbers in your authenticator app.")
    FAILS.pop(name, None)
    return _start_session(u, response)


def _pending(tok: str):
    """A half-finished authenticator set-up lasts 10 minutes."""
    import time
    p = PENDING.get(tok or "")
    if p and time.time() - p.get("at", 0) > 600:
        PENDING.pop(tok, None)
        return None
    return p


@app.get("/api/2fa/qr/{tok}")
def twofa_qr(tok: str):
    import pyotp, qrcode, qrcode.image.svg
    p = _pending(tok)
    if not p:
        raise HTTPException(404)
    u = db.one("SELECT username FROM users WHERE id=?", p["id"])
    uri = pyotp.TOTP(p["secret"]).provisioning_uri(
        name=u["username"], issuer_name=("Vellum " + db.setting("firm_name", "")).strip())
    buf = io.BytesIO()
    qrcode.make(uri, image_factory=qrcode.image.svg.SvgPathImage).save(buf)
    return Response(buf.getvalue(), media_type="image/svg+xml")


class TwoFA(BaseModel):
    token: str
    code: str


@app.post("/api/2fa/confirm")
def twofa_confirm(body: TwoFA, response: Response):
    import pyotp
    p = _pending(body.token)
    if not p:
        raise HTTPException(400, "This set-up has expired. Sign in again.")
    if not pyotp.TOTP(p["secret"]).verify(body.code.replace(" ", ""), valid_window=1):
        raise HTTPException(400, "That code didn't match. Try the newest 6 numbers.")
    db.run("UPDATE users SET totp_secret=? WHERE id=?", crypto.seal(p["secret"]), p["id"])
    PENDING.pop(body.token, None)
    u = db.one("SELECT * FROM users WHERE id=?", p["id"])
    db.audit(u["username"], "2fa_set_up")
    return _start_session(u, response)


@app.post("/api/logout")
def logout(request: Request, response: Response):
    gone = SESSIONS.pop(request.cookies.get("cb_session", ""), None)
    if gone:
        db.audit(gone["username"], "logout")
    response.delete_cookie("cb_session")
    return {"ok": True}


def admin(u=Depends(user)):
    if u["role"] != "admin":
        raise HTTPException(403, "Only the office admin can do this")
    return u


class NewUser(BaseModel):
    name: str
    username: str
    password: str
    role: str = "staff"
    job_title: str = ""
    experience: str = ""
    hourly_rate: float | None = None
    setup_code: str | None = None


def user_rate(name: str | None) -> int:
    """Hourly rate in pence (before VAT): the person's own rate, else the firm's standard rate."""
    r = db.one("SELECT hourly_rate_pence FROM users WHERE name=?", name) if name else None
    if r and r["hourly_rate_pence"]:
        return r["hourly_rate_pence"]
    return round(float(db.setting("hourly_rate", "0") or 0) * 100)


def _check_pw(pw):
    if len(pw) < 10:
        raise HTTPException(400, "Passwords need at least 10 characters. A short sentence works well.")


@app.get("/api/setup-needed")
def setup_needed():
    f = os.environ.get("CASEBOOK_SETUP_CODE_FILE")
    return {"needed": not db.one("SELECT 1 FROM users"), "code": bool(f and os.path.exists(f)),
            "firm": db.setting("firm_name", "")}


@app.post("/api/setup")
def first_setup(body: NewUser):
    if db.one("SELECT 1 FROM users"):
        raise HTTPException(400, "Already set up")
    code_file = os.environ.get("CASEBOOK_SETUP_CODE_FILE")
    if code_file and os.path.exists(code_file):     # cloud: only whoever set up the server can claim it
        if not secrets.compare_digest((body.setup_code or "").strip().upper(), open(code_file).read().strip()):
            raise HTTPException(400, "That set-up code isn't right. It was shown when the server was set up.")
    _check_pw(body.password)
    db.run("INSERT INTO users(username, name, pw_hash, role) VALUES (?,?,?,?)",
           body.username.lower().strip(), body.name, crypto.hash_pw(body.password), "admin")
    return {"ok": True}


@app.get("/api/staff")
def staff(u=Depends(admin)):
    return db.rows("SELECT id, username, name, role, job_title, experience, hourly_rate_pence, totp_secret IS NOT NULL AS has_2fa FROM users ORDER BY name")


@app.post("/api/staff")
def add_staff(body: NewUser, u=Depends(admin)):
    _check_pw(body.password)
    if db.one("SELECT 1 FROM users WHERE username=?", body.username.lower().strip()):
        raise HTTPException(400, "That username is taken")
    db.run("INSERT INTO users(username, name, pw_hash, role, job_title, experience, hourly_rate_pence) VALUES (?,?,?,?,?,?,?)",
           body.username.lower().strip(), body.name, crypto.hash_pw(body.password),
           "admin" if body.role == "admin" else "staff", body.job_title, body.experience or None,
           round(body.hourly_rate * 100) if body.hourly_rate else None)
    db.audit(u["username"], "staff_added", None, body.username)
    return {"ok": True}


@app.post("/api/staff/{sid}/reset")
def reset_staff(sid: int, body: dict, u=Depends(admin)):
    t = db.one("SELECT * FROM users WHERE id=?", sid)
    if not t:
        raise HTTPException(404)
    if body.get("password"):
        _check_pw(body["password"])
        db.run("UPDATE users SET pw_hash=? WHERE id=?", crypto.hash_pw(body["password"]), sid)
    if "hourly_rate" in body:
        r = body["hourly_rate"]
        db.run("UPDATE users SET hourly_rate_pence=? WHERE id=?", round(float(r) * 100) if r not in (None, "") else None, sid)
    if "job_title" in body:
        db.run("UPDATE users SET job_title=? WHERE id=?", body["job_title"], sid)
    if "experience" in body:
        db.run("UPDATE users SET experience=? WHERE id=?", (body["experience"] or "").strip()[:300], sid)
    if body.get("reset_2fa"):
        db.run("UPDATE users SET totp_secret=NULL WHERE id=?", sid)
    if not (body.get("password") or body.get("reset_2fa")):
        db.audit(u["username"], "staff_changed", None, t["username"])
        return {"ok": True}
    SESSIONS.drop_user(sid)        # sign them out everywhere
    db.run("DELETE FROM oauth_tokens WHERE user_id=?", sid)     # and out of the Claude connector
    db.audit(u["username"], "staff_reset", None, t["username"])
    return {"ok": True}


@app.delete("/api/staff/{sid}")
def remove_staff(sid: int, u=Depends(admin)):
    if sid == u["id"]:
        raise HTTPException(400, "You can't remove yourself")
    t = db.one("SELECT * FROM users WHERE id=?", sid)
    if not t:
        raise HTTPException(404, "No such person")
    # sign them out everywhere first, so nothing they hold keeps working whatever happens next
    SESSIONS.drop_user(sid)
    db.run("DELETE FROM oauth_tokens WHERE user_id=?", sid)
    with db.tx() as c:
        c.execute("DELETE FROM matter_access WHERE user_id=?", (sid,))
        c.execute("DELETE FROM users WHERE id=?", (sid,))
    db.audit(u["username"], "staff_removed", None, t["username"])
    return {"ok": True}


@app.get("/api/admin/backup")
def backup_status(u=Depends(admin)):
    last = backup.last_backup()
    age = None
    if last:
        import time as _t
        age = round((_t.time() - os.path.getmtime(os.path.join(backup.backup_dir(), last))) / 3600, 1)
    return {"last": last, "last_age_hours": age, "folder": os.path.abspath(backup.backup_dir()),
            "ocr": ocr.available(), "ai": ai.available(), "voice": voice.available(), "ai_spend": ai.budget(), **_update_info()}


def _config() -> dict:
    import json
    path = os.environ.get("CASEBOOK_CONFIG")
    return json.load(open(path)) if path and os.path.exists(path) else {}


def _update_info() -> dict:
    import sys
    here = os.path.dirname(sys.executable) if getattr(sys, "frozen", False) else os.path.dirname(os.path.dirname(__file__))
    try:
        version = open(os.path.join(here, "version.txt")).read().strip()
    except OSError:
        version = "development copy"
    last = ""
    cfg_path = os.environ.get("CASEBOOK_CONFIG")
    if cfg_path:
        log = os.path.join(os.path.dirname(cfg_path), "updates", "update.log")
        try:
            last = open(log).read().strip().splitlines()[-1]
        except (OSError, IndexError):
            pass
    cfg = _config()
    if os.environ.get("CASEBOOK_CLOUD"):
        try:
            last = open("/data/update.log").read().strip().splitlines()[-1]
        except (OSError, IndexError):
            pass
    code_when = ""                       # newer code the nightly update fetched without a new installer
    if cfg_path and getattr(sys, "frozen", False):
        code = os.path.join(os.path.dirname(cfg_path), "code")
        try:
            name = open(os.path.join(code, "current.txt")).read().strip()
            if name and os.path.abspath(__file__).startswith(os.path.abspath(os.path.join(code, name))):
                code_when = open(os.path.join(code, name, "when.txt")).read().strip()
        except OSError:
            pass
    return {"version": version, "cloud": bool(os.environ.get("CASEBOOK_CLOUD")), "update_last": last, "auto_update": cfg.get("auto_update", True),
            "update_token": bool(cfg.get("update_token")), "code_when": code_when}


class UpdateSettings(BaseModel):
    auto_update: bool | None = None
    token: str | None = None


@app.post("/api/admin/updates")
def set_updates(body: UpdateSettings, u=Depends(admin)):
    import json
    path = os.environ.get("CASEBOOK_CONFIG")
    if not path:
        raise HTTPException(400, "Not available in this copy")
    cfg = _config()
    if body.auto_update is not None:
        cfg["auto_update"] = body.auto_update
    if body.token is not None:
        cfg["update_token"] = body.token.strip()
    with open(path, "w") as f:
        json.dump(cfg, f)
    db.audit(u["username"], "update_settings_changed")
    return _update_info()


@app.post("/api/admin/backup")
def backup_now(u=Depends(admin)):
    return {"file": os.path.basename(backup.make_backup())}


@app.get("/api/admin/backups")
def backups_list(u=Depends(admin)):
    return backup.list_backups()


class RestoreIn(BaseModel):
    file: str
    confirm: str = ""


@app.post("/api/admin/backups/restore")
def backups_restore(body: RestoreIn, u=Depends(admin)):
    if body.confirm.strip().upper() != "RESTORE":
        raise HTTPException(400, "Type RESTORE to confirm")
    try:
        r = backup.restore_live(body.file, u["username"])
    except (ValueError, OSError) as e:
        raise HTTPException(400, f"Couldn't restore that backup: {e}")
    SESSIONS.clear()
    return r


@app.get("/api/admin/problems")
def problems_list(u=Depends(admin)):
    return problems.recent()


def _set(key: str, value: str):
    db.run("INSERT INTO settings(key, value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", key, value)


@app.get("/api/admin/setup-steps")
def setup_steps(u=Depends(admin)):
    """What's left to do after the admin account is made, shown on Today until it's all done."""
    if db.setting("setup_steps_hidden") == "1":
        return {"steps": [], "hidden": True}
    key_where = ("on the server, in the secrets folder (see the set-up guide)" if os.environ.get("CASEBOOK_CLOUD")
                 else f"on this computer at {os.path.abspath(crypto.KEY_PATH)}")
    steps = [
        {"key": "firm", "title": "Add the firm's name, address and SRA number", "why": "They go on letters, bills and the file cover sheet.",
         "href": "#/staff/firm", "done": bool(db.setting("firm_name", "").strip())},
        {"key": "staff", "title": "Add everyone who will use Vellum, with their hourly rates", "why": "Each person signs in with their own password and a code from their phone.",
         "href": "#/staff/people", "done": db.one("SELECT COUNT(*) AS n FROM users")["n"] > 1},
        {"key": "ai", "title": "Paste the firm's AI key", "why": "Summaries, drafts, finding dates in letters and Ask Vellum need it. Everything else works without it.",
         "href": "#/staff/technical", "done": ai.available()},
        {"key": "banks", "title": "Add the client and office bank accounts", "why": "Needed before any money is recorded.",
         "href": "#/accounts", "done": bool(db.one("SELECT 1 FROM bank_accounts"))},
        {"key": "backup", "title": "Make the first backup", "why": "After this, a backup is made every night by itself.",
         "href": "#/staff/technical", "done": bool(backup.last_backup())},
        {"key": "keycopy", "title": "Keep a copy of the key file somewhere safe",
         "why": f"Without it, documents and backups can't be opened if this computer fails. The file is {key_where}. "
                "Copy it to a USB stick and lock it away, apart from the backups.", "tick": True,
         "done": db.setting("setup_keycopy") == "1"},
        {"key": "matters", "title": "Bring files across from the old system, or start the first matter", "why": "Nothing in the old system is changed.",
         "href": "#/import", "done": bool(db.one("SELECT 1 FROM matters"))},
    ]
    return {"steps": steps, "hidden": False}


@app.post("/api/admin/setup-steps")
def setup_steps_mark(body: dict, u=Depends(admin)):
    if body.get("hide"):
        _set("setup_steps_hidden", "1")
    elif body.get("key") == "keycopy":
        _set("setup_keycopy", "1")
        db.audit(u["username"], "key_copy_confirmed", None, "")
    return {"ok": True}


class AIKey(BaseModel):
    key: str


@app.post("/api/admin/ai-key")
def set_ai_key(body: AIKey, u=Depends(admin)):
    import json
    k = body.key.strip()
    if k and not k.startswith("sk-ant-"):
        raise HTTPException(400, "That doesn't look like an Anthropic API key (it should start with sk-ant-)")
    path = os.environ.get("CASEBOOK_CONFIG")
    if path:
        cfg = json.load(open(path)) if os.path.exists(path) else {}
        cfg["anthropic_api_key"] = k
        with open(path, "w") as f:
            json.dump(cfg, f)
    if k:
        os.environ["ANTHROPIC_API_KEY"] = k
    else:
        os.environ.pop("ANTHROPIC_API_KEY", None)
    db.audit(u["username"], "ai_key_changed")
    return {"ai": ai.available()}


@app.get("/ca.crt")
def ca_cert():
    p = os.environ.get("CASEBOOK_CA")
    if not p or not os.path.exists(p):
        raise HTTPException(404)
    return FileResponse(p, media_type="application/x-x509-ca-cert", filename="casebook-ca.crt")


@app.get("/api/search")
def do_search(q: str, u=Depends(user)):
    res = access.search_visible(search.search(q), u)
    db.audit(u["username"], "search", None, q[:200])
    return res


IMPORTS: dict[str, dict] = {}


@app.post("/api/import/preview")
async def import_preview(kind: str, file: UploadFile = File(...), u=Depends(admin)):
    if kind not in migrate.TARGETS:
        raise HTTPException(400, "Unknown import")
    try:
        header, body = migrate.read_table(file.filename, await file.read())
    except Exception as e:
        raise HTTPException(400, f"Couldn't read that file: {e}")
    tok = secrets.token_urlsafe(12)
    IMPORTS[tok] = {"kind": kind, "header": header, "body": body}
    return {"token": tok, "header": header, "sample": body[:5], "rows": len(body),
            "targets": [{"key": k, "label": l, "required": r} for k, l, r, _ in migrate.TARGETS[kind]],
            "mapping": migrate.guess_mapping(kind, header)}


class ImportRun(BaseModel):
    token: str
    mapping: dict


@app.post("/api/import/run")
def import_run(body: ImportRun, u=Depends(admin)):
    t = IMPORTS.get(body.token)
    if not t:
        raise HTTPException(400, "Upload the file again")
    try:
        res = migrate.run(t["kind"], t["header"], t["body"], body.mapping, u["username"])
    except ValueError as e:
        raise HTTPException(400, str(e))
    IMPORTS.pop(body.token, None)
    return res


@app.post("/api/import/documents")
async def import_documents(files: list[UploadFile] = File(...), paths: list[str] = Form(...), u=Depends(admin)):
    done, unmatched, ids = 0, [], []
    for f, path in zip(files, paths):
        mid = migrate.match_folder(path)
        if not mid:
            unmatched.append(path)
            continue
        name = os.path.basename(path)
        if name.lower() in ("thumbs.db", "desktop.ini") or name.startswith("."):
            continue
        data = await f.read()
        exists = db.one("SELECT 1 FROM documents WHERE matter_id=? AND filename=? AND size=?", mid, name, len(data))
        if exists:
            continue
        for d in store_upload(mid, name, data, f.content_type, u):
            ids.append(d["id"])
        done += 1
    ocr.process_later(ids)
    return {"saved": done, "unmatched": unmatched}


# ---------- tasks & deadlines ----------

class TaskIn(BaseModel):
    title: str
    due_date: str | None = None
    assigned_to: str | None = None


@app.get("/api/people")
def people(u=Depends(user)):
    return [r["name"] for r in db.rows("SELECT name FROM users ORDER BY name")]


@app.get("/api/tasks")
def my_tasks(u=Depends(user)):
    rows = db.rows("""SELECT t.*, m.ref, m.title AS matter_title, c.name AS client FROM tasks t
                      LEFT JOIN matters m ON m.id=t.matter_id LEFT JOIN clients c ON c.id=m.client_id
                      WHERE t.done=0 AND (t.assigned_to=? OR t.assigned_to IS NULL OR t.assigned_to='')
                      ORDER BY t.due_date IS NULL, t.due_date LIMIT 50""", u["name"])
    return access.visible(rows, u)


@app.post("/api/matters/{mid}/tasks")
def add_task(mid: int, body: TaskIn, u=Depends(user)):
    matter_or_404(mid)
    tid = db.run("INSERT INTO tasks(matter_id, title, due_date, assigned_to, created_by) VALUES (?,?,?,?,?)",
                 mid, body.title, body.due_date or None, body.assigned_to or u["name"], u["name"])
    db.audit(u["username"], "task_added", mid, body.title)
    return {"id": tid}


@app.patch("/api/tasks/{tid}")
def update_task(tid: int, body: dict, u=Depends(user)):
    _guard_row("SELECT matter_id AS mid FROM tasks WHERE id=?", tid)
    if "matter_id" in body:
        _guard_dest(body.get("matter_id"))
    sets = {k: v for k, v in body.items() if k in {"done", "title", "due_date", "assigned_to", "urgent", "kind", "matter_id"}}
    if "done" in sets:
        sets["done_at"] = date.today().isoformat() if sets["done"] else None
    if sets:
        db.run(f"UPDATE tasks SET {', '.join(k + '=?' for k in sets)} WHERE id=?", *sets.values(), tid)
    return {"ok": True}


@app.delete("/api/tasks/{tid}")
def delete_task(tid: int, u=Depends(user)):
    _guard_row("SELECT matter_id AS mid FROM tasks WHERE id=?", tid)
    db.run("DELETE FROM tasks WHERE id=?", tid)
    return {"ok": True}


class Hearing(BaseModel):
    hearing_date: str


@app.post("/api/matters/{mid}/deadlines")
def add_deadlines(mid: int, body: Hearing, u=Depends(user)):
    m = matter_or_404(mid)
    h = date.fromisoformat(body.hearing_date)
    made = []
    for title, due in practice.standard_deadlines(m["area"], h) + [("Hearing", h)]:
        db.run("INSERT INTO tasks(matter_id, title, due_date, assigned_to, created_by) VALUES (?,?,?,?,?)",
               mid, title, due.isoformat(), m["fee_earner"] or u["name"], u["name"])
        made.append({"title": title, "due_date": due.isoformat()})
    if not m["next_date"] or m["next_date"] < date.today().isoformat():
        db.run("UPDATE matters SET next_date=?, next_date_note=? WHERE id=?", made[0]["due_date"], made[0]["title"], mid)
    db.audit(u["username"], "deadlines_added", mid, body.hearing_date)
    return made


# ---------- deadline rules and the usual to-dos for each type of matter ----------

class WorkOut(BaseModel):
    rule: str
    start: str
    start2: str | None = None
    n: int | None = None
    cal: str | None = None
    task_id: int | None = None


@app.get("/api/deadline-rules")
def deadline_rules(area: str = "", u=Depends(user)):
    return {"rules": workflows.rules_for(area or None), "known_until": workflows.known_until()}


@app.post("/api/deadlines/work-out")
def deadline_work_out(body: WorkOut, u=Depends(user)):
    try:
        return workflows.work_out(body.rule, body.start, body.start2, body.n, body.cal)
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.post("/api/matters/{mid}/deadlines/add")
def deadline_add(mid: int, body: WorkOut, u=Depends(user)):
    matter_or_404(mid)
    try:
        res = workflows.work_out(body.rule, body.start, body.start2, body.n, body.cal)
    except ValueError as e:
        raise HTTPException(400, str(e))
    tid = workflows.add_deadline(mid, res, u["name"], u["name"], body.task_id)
    db.audit(u["username"], "deadline_worked_out", mid, f"{res['title']}: {res['due']}")
    return {**res, "task_id": tid}


class AccessIn(BaseModel):
    restricted: bool
    user_ids: list[int] = []


@app.get("/api/matters/{mid}/access")
def matter_access(mid: int, u=Depends(user)):
    matter_or_404(mid)
    return {**access.view(mid), "can_change": access.can_change(mid, u), "me": u["id"]}


@app.put("/api/matters/{mid}/access")
def matter_access_set(mid: int, body: AccessIn, u=Depends(user)):
    matter_or_404(mid)
    if not access.can_change(mid, u):
        raise HTTPException(403, "Only an admin or the person responsible for the matter can change who sees it")
    return {**access.set_access(mid, body.restricted, body.user_ids, u), "can_change": True, "me": u["id"]}


@app.post("/api/matters/{mid}/todos/standard")
def standard_todos(mid: int, u=Depends(user)):
    matter_or_404(mid)
    n = workflows.catch_up(mid)
    db.audit(u["username"], "standard_todos_added", mid, str(n))
    return {"added": n}


@app.get("/api/settings/todo-lists")
def todo_lists(u=Depends(admin)):
    return workflows.settings_view()


@app.put("/api/settings/todo-lists")
def todo_lists_save(body: dict, u=Depends(admin)):
    t = body.get("matter_type") or ""
    if t not in {x for a in practice.MATTER_TYPES.values() for x, _ in a["types"]}:
        raise HTTPException(400, "Unknown matter type")
    workflows.save_steps(t, body.get("steps") or [])
    db.audit(u["username"], "todo_list_changed", None, t)
    return {"ok": True, "steps": workflows.steps(t)}


@app.delete("/api/settings/todo-lists")
def todo_lists_reset(matter_type: str, u=Depends(admin)):
    workflows.reset_steps(matter_type)
    db.audit(u["username"], "todo_list_reset", None, matter_type)
    return {"ok": True, "steps": workflows.steps(matter_type)}


@app.post("/api/admin/bank-holidays/refresh")
def bank_holidays_refresh(u=Depends(admin)):
    try:
        n = workflows.refresh()
    except Exception as e:
        raise HTTPException(502, f"Couldn't reach gov.uk: {e}")
    return {"known": n, "known_until": workflows.known_until()}


# ---------- time & invoices ----------

class TimeIn(BaseModel):
    minutes: int
    description: str
    entry_date: str | None = None
    rate: float | None = None


@app.post("/api/matters/{mid}/time")
def add_time(mid: int, body: TimeIn, u=Depends(user)):
    matter_or_404(mid)
    if body.minutes <= 0:
        raise HTTPException(400, "How long did it take?")
    rate = round(body.rate * 100) if body.rate is not None else user_rate(u["name"])
    mins = -(-body.minutes // 6) * 6        # always whole 6-minute units, rounded up
    db.run("INSERT INTO time_entries(matter_id, user_name, entry_date, minutes, description, rate_pence) VALUES (?,?,?,?,?,?)",
           mid, u["name"], body.entry_date or date.today().isoformat(), mins, body.description, rate)
    return {"ok": True, "minutes": mins, "units": mins // 6}


@app.delete("/api/time/{tid}")
def del_time(tid: int, u=Depends(user)):
    t = db.one("SELECT * FROM time_entries WHERE id=?", tid)
    if not t:
        raise HTTPException(404, "Not found")
    matter_or_404(t["matter_id"])
    if t["invoice_id"]:
        raise HTTPException(400, "This time has already been billed")
    if t["user_name"] != u["name"] and u["role"] != "admin":
        raise HTTPException(403, "Only the person who recorded this time, or an admin, can remove it")
    db.run("DELETE FROM time_entries WHERE id=?", tid)
    db.audit(u["username"], "time_removed", t["matter_id"], f"{t['minutes']} min {t['user_name']}: {(t['description'] or '')[:120]}")
    return {"ok": True}


class Disb(BaseModel):
    description: str
    amount: float
    vat: bool = False


class InvoiceIn(BaseModel):
    include_time: bool = True
    fixed_fee: float = 0
    fixed_description: str = ""
    disbursements: list[Disb] = []
    vat: bool = True
    draft: bool = False


def _bill_call(fn, *a, **k):
    try:
        return fn(*a, **k)
    except (billing.BillError, accounts.RuleError) as e:
        raise HTTPException(400, str(e))


def _bill(iid: int) -> dict:
    _guard_row("SELECT matter_id AS mid FROM invoices WHERE id=?", iid)
    return _bill_call(billing.get, iid)


def _bill_pdf(inv: dict, draft: bool = False) -> bytes:
    m = db.one("SELECT * FROM matters WHERE id=?", inv["matter_id"])
    c = db.one("SELECT * FROM clients WHERE id=?", m["client_id"])
    return practice.invoice_pdf(inv, m, c, None, draft=draft)


def _bill_store(u):
    def store(mid, filename, pdf):
        d = store_document(mid, filename, pdf, "application/pdf", u["name"], u["username"], "Bills and accounts", audit=False)
        search.index_document(d["id"])
        return d["id"]
    return store


def _bill_out(inv: dict) -> dict:
    inv["unpaid"] = accounts.invoice_unpaid(inv["id"])
    inv["total"] = inv["net_pence"] + inv["vat_pence"] + inv["disb_pence"]
    return inv


@app.post("/api/matters/{mid}/invoices")
def make_invoice(mid: int, body: InvoiceIn, u=Depends(user)):
    """A draft bill; issued straight away if asked and the person may issue bills."""
    matter_or_404(mid)
    inv = _bill_call(billing.draft, mid, u, user_rate, body.include_time, round(body.fixed_fee * 100), body.fixed_description,
                     [{"description": d.description, "amount": round(d.amount * 100), "vat": d.vat} for d in body.disbursements if d.amount],
                     body.vat)
    if not body.draft and billing.can_issue(u)[0]:
        inv = _bill_call(billing.issue, inv["id"], u, _bill_pdf, _bill_store(u))
        return {"id": inv["id"], "status": "issued", "number": inv["number"], "document_id": inv["document_id"], "total": inv["total"] / 100}
    return {"id": inv["id"], "status": "draft", "number": None, "document_id": None, "total": inv["total"] / 100}


@app.get("/api/ready-to-bill")
def ready_to_bill(mine: int = 0, u=Depends(user)):
    """Matters with unbilled time, most first: what to bill at the end of the month. Restricted matters the
    person can't open are left out; a matter that already has a draft bill says so."""
    rows = [r for r in workspace.wip_by_matter() if r["value"] > 0]
    if mine:
        acting = {r["id"] for r in db.rows("""SELECT id FROM matters WHERE ? IN (COALESCE(person_acting,''), COALESCE(person_responsible,''),
                                              COALESCE(fee_earner,''))""", u["name"])}
        rows = [r for r in rows if r["matter_id"] in acting]
    rows = access.visible(rows, u, "matter_id")
    drafts = {r["matter_id"] for r in db.rows("SELECT DISTINCT matter_id FROM invoices WHERE status='draft'")}
    sums = accounts.all_summaries()
    for r in rows:
        r["draft"] = r["matter_id"] in drafts
        r["client_money"] = sums.get(r["matter_id"], accounts.EMPTY_SUMMARY)["client_money"]
    rows.sort(key=lambda r: -r["value"])
    return fast_json({"items": rows[:100], "count": len(rows), "value": sum(r["value"] for r in rows)})


@app.get("/api/invoices/{iid}")
def get_bill(iid: int, u=Depends(user)):
    inv = _bill_out(_bill(iid))
    inv["can_issue"], inv["why_not"] = billing.can_issue(u)
    if inv["status"] == "draft":
        inv["unbilled_time"] = [billing.time_line(t, user_rate) for t in
                                db.rows("SELECT * FROM time_entries WHERE matter_id=? AND invoice_id IS NULL ORDER BY entry_date", inv["matter_id"])]
        inv["checks"] = billing.checks(inv, accounts.client_balance(inv["matter_id"]))
    return inv


@app.patch("/api/invoices/{iid}")
def change_bill(iid: int, body: dict, u=Depends(user)):
    """Change a draft: new lines (time lines can be taken out), VAT on fees, or add_time: unbilled time entry ids."""
    inv = _bill(iid)
    lines = body.get("lines", inv["lines"])
    add = [int(x) for x in body.get("add_time") or []]
    if add:
        if inv["status"] != "draft":
            raise HTTPException(400, "This bill has been issued, so it can't be changed.")
        with db.write_lock():
            for t in db.rows(f"SELECT * FROM time_entries WHERE matter_id=? AND invoice_id IS NULL AND id IN ({','.join('?' * len(add))})",
                             inv["matter_id"], *add):
                db.run("UPDATE time_entries SET invoice_id=? WHERE id=?", iid, t["id"])
                inv["lines"].append(billing.time_line(t, user_rate))
            db.run("UPDATE invoices SET lines_json=? WHERE id=?", json.dumps(inv["lines"]), iid)
        lines = inv["lines"]
    return _bill_out(_bill_call(billing.update_draft, iid, lines, bool(body.get("vat", inv["fee_vat"])), u))


@app.delete("/api/invoices/{iid}")
def discard_bill(iid: int, u=Depends(user)):
    _bill(iid)
    _bill_call(billing.discard, iid, u)
    return {"ok": True}


@app.get("/api/invoices/{iid}/preview")
def preview_bill(iid: int, u=Depends(user)):
    inv = _bill(iid)
    return Response(_bill_pdf(inv, draft=inv["status"] == "draft"), media_type="application/pdf",
                    headers={"Content-Disposition": 'inline; filename="Draft bill.pdf"', "Cache-Control": "no-store"})


@app.post("/api/invoices/{iid}/issue")
def issue_bill(iid: int, u=Depends(user)):
    _bill(iid)
    return _bill_out(_bill_call(billing.issue, iid, u, _bill_pdf, _bill_store(u)))


@app.post("/api/invoices/{iid}/sent")
def bill_sent(iid: int, body: dict, u=Depends(user)):
    _bill(iid)
    return _bill_out(_bill_call(billing.mark_sent, iid, body.get("date") or "", u))


@app.post("/api/invoices/{iid}/credit")
def credit_bill(iid: int, body: dict, u=Depends(user)):
    _bill(iid)
    try:
        amount = round(float(body.get("amount")) * 100)
    except (TypeError, ValueError):
        raise HTTPException(400, "Enter the amount to take off the bill.")
    def pdf(cn):
        return _bill_pdf(cn)
    return _bill_out(_bill_call(billing.credit, iid, amount, body.get("reason") or "", u, accounts.invoice_unpaid, pdf, _bill_store(u)))


@app.post("/api/invoices/{iid}/write-off")
def write_off_bill(iid: int, body: dict, u=Depends(user)):
    _bill(iid)
    try:
        amount = round(float(body.get("amount")) * 100)
    except (TypeError, ValueError):
        raise HTTPException(400, "Enter the amount to write off.")
    return _bill_out(_bill_call(billing.write_off, iid, amount, body.get("reason") or "", u, accounts.invoice_unpaid))


# ---------- firm settings & letter templates ----------

SETTING_KEYS = ("firm_name", "firm_address", "firm_sra", "firm_vat", "firm_bank", "hourly_rate", "invoice_start", "phone_url", "bookings_ics_url", "oanda_api_key", "retention_years", "address_api_key", "idle_minutes", "payment_approval_over", "firm_phone", "firm_email", "bills_need_approval", "finder_roots", "ai_budget_gbp", "ai_fast")


@app.get("/api/admin/settings")
def get_settings(u=Depends(admin)):
    return {k: db.setting(k) for k in SETTING_KEYS}


@app.post("/api/admin/settings")
def save_settings(body: dict, u=Depends(admin)):
    for k, v in body.items():
        if k in SETTING_KEYS:
            if k == "phone_url" and v:
                v = str(v).strip().rstrip("/")
                if not v.startswith("http"):
                    v = "https://" + v
                if not v.startswith("https://"):
                    raise HTTPException(400, "The phone address must start with https://")
            if k == "ai_fast":
                v = "1" if v in (True, 1, "1", "true", "on") else "0"
            if k == "ai_budget_gbp":
                try:
                    v = round(float(str(v).replace("£", "").replace(",", "").strip() or 0), 2)
                except ValueError:
                    v = -1
                if not 0 <= v <= 100_000:
                    raise HTTPException(400, "The monthly AI budget must be an amount in pounds, such as 150 (or 0 for no budget).")
                v = f"{v:g}"
            db.run("INSERT INTO settings(key, value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", k, str(v))
    db.audit(u["username"], "settings_changed")
    return {"ok": True}


@app.get("/api/phone/home")
def phone_home(u=Depends(user)):
    """The phone's start screen: the files this person worked on lately (newest first), then their own open files,
    each with the client's phone number for one-tap calls."""
    hid = access.hidden(u)
    since = (date.today() - timedelta(days=30)).isoformat()
    ids = [r["matter_id"] for r in db.rows("""SELECT matter_id, MAX(at) AS last FROM audit WHERE username=? AND at>=?
                                             AND matter_id IS NOT NULL GROUP BY matter_id ORDER BY last DESC LIMIT 40""", u["username"], since)]
    ids += [r["id"] for r in db.rows("""SELECT id FROM matters WHERE status!='Closed' AND (person_acting=? OR fee_earner=?)
                                        ORDER BY id DESC LIMIT 40""", u["name"], u["name"])]
    seen, out = set(), []
    for mid in ids:
        if mid in seen or mid in hid:
            continue
        seen.add(mid)
        m = db.one("""SELECT m.id, m.ref, m.title, m.matter_type, m.area, m.status, c.name AS client, c.phone FROM matters m
                      JOIN clients c ON c.id=m.client_id WHERE m.id=?""", mid)
        if m and m["status"] != "Closed":
            out.append(m)
        if len(out) >= 12:
            break
    return {"matters": out}


@app.get("/api/phone")
def phone_link(request: Request, u=Depends(user)):
    """The address for phones (the cloud web address, or the office's private Tailscale address), and a QR code."""
    import qrcode, qrcode.image.svg
    cloud = bool(os.environ.get("CASEBOOK_CLOUD"))
    url = f"https://{request.headers.get('host')}" if cloud else (db.setting("phone_url") or "").strip()
    if not url:
        return {"url": "", "qr": "", "cloud": cloud}
    buf = io.BytesIO()
    qrcode.make(url, image_factory=qrcode.image.svg.SvgPathImage).save(buf)
    svg = buf.getvalue().decode()
    return {"url": url, "qr": svg[svg.find("<svg"):], "cloud": cloud}


@app.get("/api/templates")
def list_templates(u=Depends(user)):
    try:
        letters.ensure_starter_letters()
    except Exception:
        traceback.print_exc()          # the firm's own templates still list
    out = db.rows("SELECT id, name, area, uploaded_by, uploaded_at FROM templates ORDER BY name")
    for t in out:
        t["goes_to"] = letters.GOES_TO.get(t["name"], [])
    return out


@app.get("/api/matters/{mid}/letter-suggestions")
def letter_suggestions(mid: int, u=Depends(user)):
    """The letters this file says are due now, most pressing first, with the reason."""
    matter_or_404(mid)
    return letters.suggest(mid)


@app.get("/api/templates/{tid}/file")
def template_file(tid: int, u=Depends(admin)):
    """The Word file itself, to change in Word and add back."""
    t = db.one("SELECT * FROM templates WHERE id=?", tid)
    if not t:
        raise HTTPException(404, "Template not found")
    return Response(crypto.load(t["stored_name"]),
                    media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                    headers={"Content-Disposition": "attachment; filename*=UTF-8''" + urllib.parse.quote(t["name"] + ".docx")})


@app.get("/api/templates/sample")
def sample_template(u=Depends(user)):
    return Response(practice.sample_template(),
                    media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                    headers={"Content-Disposition": 'attachment; filename="Vellum template example.docx"'})


@app.get("/api/templates/fields")
def template_field_list(u=Depends(user)):
    return practice.FIELDS


@app.post("/api/templates")
async def upload_template(name: str = Form(...), area: str = Form(""), file: UploadFile = File(...), u=Depends(admin)):
    data = await file.read()
    if not file.filename.lower().endswith(".docx"):
        raise HTTPException(400, "Templates must be Word .docx files (in Word: File › Save As › Word Document).")
    try:
        fields = practice.template_fields(data)
    except Exception:
        raise HTTPException(400, "Couldn't open that Word file.")
    unknown = [f for f in fields if f not in practice.FIELDS]
    tid = db.run("INSERT INTO templates(name, stored_name, area, uploaded_by) VALUES (?,?,?,?)",
                 name, crypto.save(data), area or None, u["name"])
    return {"id": tid, "fields": fields, "unknown": unknown}


@app.delete("/api/templates/{tid}")
def delete_template(tid: int, u=Depends(admin)):
    t = db.one("SELECT * FROM templates WHERE id=?", tid)
    if t:
        crypto.delete(t["stored_name"])
        db.run("DELETE FROM templates WHERE id=?", tid)
    return {"ok": True}


class LetterIn(BaseModel):
    template_id: int
    card_link_id: int | None = None


@app.post("/api/matters/{mid}/letter")
def make_letter(mid: int, body: LetterIn, u=Depends(user)):
    m = matter_or_404(mid)
    c = db.one("SELECT * FROM clients WHERE id=?", m["client_id"])
    t = db.one("SELECT * FROM templates WHERE id=?", body.template_id)
    if not t:
        raise HTTPException(404, "Template not found")
    rec = None
    if body.card_link_id:
        rec = next((r for r in workspace.card_rows(mid) if r["link_id"] == body.card_link_id), None)
    data = practice.fill_template(crypto.load(t["stored_name"]), practice.merge_values(m, c, rec))
    name = f"{t['name']}{' to ' + rec['name'] if rec else ''} - {date.today().isoformat()}.docx"
    doc = store_document(mid, name, data, "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                         u["name"], u["username"])
    search.index_document(doc["id"])
    db.audit(u["username"], "letter_created", mid, name)
    return doc


@app.get("/api/session")
def session_state(request: Request):
    """Whether this browser has a session, asked before /api/me so the sign-in page loads without a 401 in the console."""
    return {"signed_in": bool(SESSIONS.get(request.cookies.get("cb_session") or ""))}


@app.get("/api/me")
def me(u=Depends(user)):
    return {**_public(u), "ai": ai.available(), "firm": db.setting("firm_name", ""), "idle_minutes": idle_minutes(),
            "can_send": bool(mailsync.mailbox_for(u["id"]))}


# ---------------- dashboard ----------------

@app.get("/api/matters")
def list_matters_screen(q: str = "", status: str = "", area: str = "", mine: int = 0, u=Depends(user)):
    return fast_json(list_matters(q, status, area, mine, u))


def list_matters(q: str = "", status: str = "", area: str = "", mine: int = 0, u=None):
    conds, args = [], []
    if q:
        conds.append("(m.ref LIKE ? OR m.title LIKE ? OR c.name LIKE ? OR m.court_ref LIKE ? OR c.ho_ref LIKE ?)")
        args += [f"%{q}%"] * 5
    if status:
        conds.append("m.status=?")
        args.append(status)
    if area:
        conds.append("m.area=?")
        args.append(area)
    if mine and u:
        conds.append("(m.person_responsible=? OR m.person_acting=? OR m.person_assisting=? OR m.fee_earner=?)")
        args += [u["name"]] * 4
    where = ("WHERE " + " AND ".join(conds)) if conds else ""
    out = db.rows(f"""SELECT m.id, m.ref, m.title, m.area, m.matter_type, m.status, m.next_date, m.next_date_note, m.fee_earner, m.restricted,
                      m.person_responsible, m.person_acting, m.created_at, c.name AS client,
                      (SELECT MAX(at) FROM audit a WHERE a.matter_id=m.id AND a.action != 'matter_opened') AS last_activity
                      FROM matters m JOIN clients c ON c.id=m.client_id {where}
                      ORDER BY m.next_date IS NULL, m.next_date""", *args)
    out = access.visible(out, u, "id")
    sums = accounts.all_summaries()
    for r in out:
        r.update(sums.get(r["id"], accounts.EMPTY_SUMMARY))
    return out


@app.get("/api/dashboard")
def dashboard(u=Depends(user)):
    ms = list_matters("", "", "", 0, u)
    rec_due = accounts.reconciliation_due() if u["role"] == "admin" else []
    today = date.today().isoformat()
    return {
        "upcoming": [m for m in ms if m["next_date"] and m["next_date"] >= today][:8],
        "overdue": [m for m in ms if m["next_date"] and m["next_date"] < today and m["status"] == "Open"],
        "unpaid": sorted([m for m in ms if m["owed"] > 0], key=lambda m: -m["owed"]),
        "open_count": sum(1 for m in ms if m["status"] == "Open"),
        "total_owed": sum(m["owed"] for m in ms if m["owed"] > 0),
        "reconciliation_due": rec_due,
    }


# ---------------- law updates ----------------

@app.get("/api/law-updates")
def law_updates(u=Depends(user)):
    return {"items": lawupdates.recent(60), "checked": db.setting("law_updates_checked"),
            "errors": db.setting("law_updates_errors")}


@app.post("/api/law-updates/check")
def law_updates_check(u=Depends(user)):
    added, errors = lawupdates.check(days=14)
    return {"added": added, "errors": errors}


@app.post("/api/law-updates/seen")
def law_updates_seen(u=Depends(user)):
    db.run("UPDATE law_updates SET seen=1 WHERE seen=0")
    return {"ok": True}


# ---------------- emails filed automatically ----------------

def _file_email(mid: int, raw: bytes, direction: str, who: str):
    out = store_upload(mid, "email.eml", raw, "message/rfc822", {"name": who, "username": "system"},
                       label="Email in" if direction == "in" else "Email out")
    ocr.process_later([d["id"] for d in out], scan=True)
    return out


def _agent_store(mid, filename, data, mime, who, username, folder):
    r = store_document(mid, filename, data, mime, who, username, folder)
    ocr.process_later([r["id"]])
    return r


def _assistant_store(mid, filename, data, mime, who, username, folder):
    r = store_document(mid, filename, data, mime, who + " (Assistant)", username, folder)
    ocr.process_later([r["id"]])
    return r


class MailboxIn(BaseModel):
    address: str
    password: str
    host: str | None = None
    port: int = 993
    login: str | None = None
    days_back: int = 30


def _mb_public(r):
    return {k: r[k] for k in ("id", "user_id", "address", "host", "port", "since", "enabled", "last_sync",
                              "last_error", "filed_count")}


@app.get("/api/mailboxes")
def my_mailboxes(u=Depends(user)):
    if u["role"] == "admin":
        rs = db.rows("SELECT b.*, u.name AS owner FROM mailboxes b JOIN users u ON u.id=b.user_id ORDER BY b.id")
    else:
        rs = db.rows("SELECT b.*, u.name AS owner FROM mailboxes b JOIN users u ON u.id=b.user_id WHERE b.user_id=?", u["id"])
    return [{**_mb_public(r), "owner": r["owner"]} for r in rs]


@app.post("/api/mailboxes")
def add_mailbox(body: MailboxIn, u=Depends(user)):
    addr = body.address.strip().lower()
    if "@" not in addr:
        raise HTTPException(400, "Type the full email address")
    host = (body.host or "").strip() or "mail." + addr.split("@", 1)[1]
    login = (body.login or "").strip() or addr
    try:
        folders = mailsync.test(host, body.port, login, body.password)
    except Exception as e:
        raise HTTPException(400, f"Vellum couldn't sign in to {host}. Check the password and server. ({str(e)[:120]})")
    since = (date.today() - __import__("datetime").timedelta(days=max(0, min(body.days_back, 365)))).isoformat()
    db.run("INSERT INTO mailboxes(user_id, address, host, port, login, secret, since) VALUES (?,?,?,?,?,?,?)",
           u["id"], addr, host, body.port, login, mailsync._enc(body.password), since)
    db.audit(u["username"], "mailbox_connected", None, addr)
    import threading
    threading.Thread(target=mailsync.sync_all, daemon=True).start()
    return {"ok": True, "folders": folders}


@app.delete("/api/mailboxes/{bid}")
def remove_mailbox(bid: int, u=Depends(user)):
    r = db.one("SELECT * FROM mailboxes WHERE id=?", bid)
    if not r or (r["user_id"] != u["id"] and u["role"] != "admin"):
        raise HTTPException(404, "Not found")
    db.run("DELETE FROM mailboxes WHERE id=?", bid)
    db.audit(u["username"], "mailbox_removed", None, r["address"])
    return {"ok": True}


@app.post("/api/mailboxes/check")
def check_mailboxes(u=Depends(user)):
    import threading
    threading.Thread(target=mailsync.sync_all, daemon=True).start()
    return {"ok": True}


def _matter_brief(mid):
    return db.one("SELECT m.id, m.ref, m.title, c.name AS client FROM matters m JOIN clients c ON c.id=m.client_id WHERE m.id=?", mid)


@app.get("/api/mail/unfiled")
def unfiled_mail(u=Depends(user)):
    q = "SELECT i.* FROM mail_items i JOIN mailboxes b ON b.id=i.mailbox_id WHERE i.status='unfiled'"
    rs = db.rows(q + ("" if u["role"] == "admin" else " AND b.user_id=?") + " ORDER BY i.sent_on DESC",
                 *([] if u["role"] == "admin" else [u["id"]]))
    for r in rs:
        r["suggestions"] = [b for b in (_matter_brief(i) for i in __import__("json").loads(r["suggestions"] or "[]")) if b]
        r.pop("stored_name", None)
    return rs


@app.get("/api/mail/count")
def unfiled_count(u=Depends(user)):
    return {"unfiled": len(unfiled_mail(u))}


def _my_item(iid, u):
    it = db.one("SELECT i.*, b.user_id FROM mail_items i JOIN mailboxes b ON b.id=i.mailbox_id WHERE i.id=?", iid)
    if not it or (it["user_id"] != u["id"] and u["role"] != "admin"):
        raise HTTPException(404, "Not found")
    return it


@app.get("/api/mail/{iid}/text")
def mail_text(iid: int, u=Depends(user)):
    it = _my_item(iid, u)
    if not it["stored_name"]:
        raise HTTPException(404, "Not found")
    return {"text": emails.eml_text(crypto.load(it["stored_name"]))[:20000]}


@app.post("/api/mail/{iid}/file")
def mail_file(iid: int, body: dict, u=Depends(user)):
    mid = int(body.get("matter_id") or 0)
    if not db.one("SELECT id FROM matters WHERE id=?", mid):
        raise HTTPException(400, "Choose a matter")
    _guard_dest(mid)
    _my_item(iid, u)
    try:
        docs = mailsync.file_item(iid, mid, u["name"])
    except ValueError as e:
        raise HTTPException(400, str(e))
    folder = str(body.get("folder") or "").strip()[:60]
    if folder and docs:             # the email itself goes in the folder chosen; attachments go where they belong
        db.run("UPDATE documents SET category=? WHERE id=?", folder, docs[0]["id"])
    db.audit(u["username"], "email_filed", mid, f"by hand (item {iid})" + (f" to {folder}" if folder else ""))
    return {"ok": True}


@app.post("/api/mail/{iid}/ignore")
def mail_ignore(iid: int, u=Depends(user)):
    _my_item(iid, u)
    mailsync.ignore_item(iid)
    return {"ok": True}


# ---------------- How we work (the firm's own instructions for the AI) ----------------

@app.get("/api/howwework")
def howwework(u=Depends(user)):
    out = playbook.get_all()
    out["matter_types"] = {a: [t for t, _ in v["types"]] for a, v in practice.MATTER_TYPES.items()}
    out["can_edit"] = u["role"] == "admin"
    out["jobs"] = playbook.jobs()
    return out


@app.put("/api/howwework/{key}")
def howwework_save(key: str, body: dict, u=Depends(admin)):
    try:
        playbook.save(key, str(body.get("text") or ""))
    except ValueError as e:
        raise HTTPException(400, str(e))
    db.audit(u["username"], "howwework_changed", None, key)
    return {"ok": True}

@app.get("/api/claude-jobs")
def claude_jobs(u=Depends(user)):
    return playbook.jobs()


@app.post("/api/claude-jobs")
def claude_job_save(body: dict, u=Depends(admin)):
    try:
        j = playbook.save_job(body.get("title"), body.get("text"), bool(body.get("matter", True)), body.get("id"))
    except ValueError as e:
        raise HTTPException(400, str(e))
    db.audit(u["username"], "claude_job_saved", None, j["title"])
    return j


@app.delete("/api/claude-jobs/{jid}")
def claude_job_delete(jid: int, u=Depends(admin)):
    playbook.delete_job(jid)
    db.audit(u["username"], "claude_job_removed", None, str(jid))
    return {"ok": True}



@app.post("/api/howwework/examples")
async def add_example(title: str = Form(...), kind: str = Form("Other"), text: str = Form(""),
                      file: UploadFile | None = File(None), u=Depends(admin)):
    if file is not None and file.filename:
        data = await file.read()
        fake = {"filename": file.filename, "mime": file.content_type, "ocr_name": None,
                "stored_name": crypto.save(data)}
        try:
            p = _doc_payload(fake)
        finally:
            crypto.delete(fake["stored_name"])
        text = p.get("text") or ""
        if not text.strip():
            raise HTTPException(400, "Vellum couldn't read any text in that file. Use a Word document, or paste the text.")
    if len(text.strip()) < 40:
        raise HTTPException(400, "Paste the example, or choose a Word or PDF file")
    eid = db.run("INSERT INTO firm_examples(title, kind, text, added_by) VALUES (?,?,?,?)",
                 title.strip()[:200], kind[:60], text[:200000], u["name"])
    db.audit(u["username"], "example_added", None, title[:100])
    return {"id": eid}


@app.get("/api/howwework/examples/{eid}")
def get_example(eid: int, u=Depends(user)):
    e = db.one("SELECT * FROM firm_examples WHERE id=?", eid)
    if not e:
        raise HTTPException(404, "Not found")
    return e


@app.delete("/api/howwework/examples/{eid}")
def del_example(eid: int, u=Depends(admin)):
    db.run("DELETE FROM firm_examples WHERE id=?", eid)
    return {"ok": True}


# ---------------- To check: AI work waiting for a person to approve ----------------

def _tocheck_rows():
    notes = db.rows("""SELECT n.id, n.matter_id, n.title, n.created_by, n.created_at, m.ref, c.name AS client
                       FROM notes n JOIN matters m ON m.id=n.matter_id JOIN clients c ON c.id=m.client_id
                       WHERE n.kind='ai_draft' AND n.checked_at IS NULL ORDER BY n.id DESC LIMIT 200""")
    docs = db.rows(f"""SELECT d.id, d.matter_id, d.filename AS title, d.uploaded_by AS created_by, d.uploaded_at AS created_at,
                      m.ref, c.name AS client FROM documents d JOIN matters m ON m.id=d.matter_id JOIN clients c ON c.id=m.client_id
                      WHERE {ai.AI_MADE_SQL} AND d.checked_at IS NULL AND d.deleted_at IS NULL ORDER BY d.id DESC LIMIT 200""")
    return [{**n, "kind": "note"} for n in notes] + [{**d, "kind": "document"} for d in docs]


@app.get("/api/tocheck")
def tocheck(u=Depends(user)):
    return sorted(access.visible(_tocheck_rows(), u), key=lambda r: r["created_at"], reverse=True)


@app.get("/api/tocheck/count")
def tocheck_count(u=Depends(user)):
    return {"count": len(access.visible(_tocheck_rows(), u))}


@app.post("/api/tocheck/{kind}/{iid}")
def tocheck_approve(kind: str, iid: int, u=Depends(user)):
    table = {"note": "notes", "document": "documents"}.get(kind)
    if not table:
        raise HTTPException(404, "Not found")
    r = db.one(f"SELECT matter_id FROM {table} WHERE id=?", iid)
    if not r:
        raise HTTPException(404, "Not found")
    db.run(f"UPDATE {table} SET checked_by=?, checked_at=CURRENT_TIMESTAMP WHERE id=?", u["name"], iid)
    db.audit(u["username"], "ai_work_checked", r["matter_id"], f"{kind} {iid}")
    return {"ok": True}


# ---------------- Word add-in ----------------

def _base_url(request: Request) -> str:
    return f"{request.url.scheme}://{request.url.netloc}"


@app.get("/office/manifest.xml")
def office_manifest(request: Request):
    return Response(officeaddin.manifest(_base_url(request)), media_type="application/xml")


@app.get("/office/install-word-addin.cmd")
def office_installer(request: Request):
    return Response(officeaddin.installer_cmd(_base_url(request)), media_type="application/octet-stream",
                    headers={"Content-Disposition": 'attachment; filename="Install Vellum for Word.cmd"'})


@app.get("/api/finder/plan")
def finder_plan(q: str, matter_id: int | None = None, u=Depends(user)):
    """Turn "find Amira's bank statement" into a search the helper on this computer can run."""
    if matter_id and not access.allowed(matter_id, u):
        raise HTTPException(403, access.MESSAGE)
    try:
        return finder.plan(q, matter_id, access.hidden(u))
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.get("/finder/install-computer-search.cmd")
def finder_installer(request: Request):
    return Response(finder.installer_cmd(_base_url(request)), media_type="application/octet-stream",
                    headers={"Content-Disposition": 'attachment; filename="Set up Vellum computer search.cmd"'})


@app.get("/finder/VellumFinder.exe")
def finder_exe():
    import sys
    # built by the installer's build, so it's in the program's own copy of static even when newer code is running
    for base in (STATIC, os.path.join(getattr(sys, "_MEIPASS", STATIC), "static")):
        f = os.path.join(base, "finder", "VellumFinder.exe")
        if os.path.isfile(f):
            return FileResponse(f, media_type="application/octet-stream", filename="VellumFinder.exe")
    return RedirectResponse(finder.RELEASE_URL)


DESKTOP_FILES = {"Vellum-Setup.exe": "application/octet-stream", "Vellum-Setup.exe.blockmap": "application/octet-stream",
                 "latest.yml": "text/yaml"}


@app.get("/desktop/{name}")
def desktop_app(name: str):
    """The Vellum app for Windows, and what its quiet updates read (latest.yml and the blockmap): from this
    server, which gets them with its own updates. Without a copy here, the installer comes from the latest build."""
    import sys
    if name not in DESKTOP_FILES:
        raise HTTPException(404)
    here = os.path.dirname(sys.executable) if getattr(sys, "frozen", False) else STATIC
    for f in (os.path.join(here, "desktop", name), os.path.join(STATIC, "desktop", name)):
        if os.path.isfile(f):
            return FileResponse(f, media_type=DESKTOP_FILES[name], filename=name, headers={"Cache-Control": "no-cache"})
    if name == "Vellum-Setup.exe":
        return RedirectResponse(finder.DESKTOP_URL)
    raise HTTPException(404, "No copy of the Vellum app on this server yet.")


@app.get("/office/icon-{size}.png")
def office_icon(size: int):
    if size not in (16, 32, 64, 80):
        raise HTTPException(404)
    return Response(officeaddin.icon_png(size), media_type="image/png", headers={"Cache-Control": "max-age=86400"})


@app.get("/office/taskpane.html")
def office_pane():
    return FileResponse(os.path.join(STATIC, "office", "taskpane.html"), media_type="text/html")


@app.post("/api/documents/{did}/version")
async def new_version(did: int, file: UploadFile = File(...), u=Depends(user)):
    """Word's Save to Vellum on a document that came from Vellum: replace it, keep the old copy."""
    d = _doc(did)
    data = await file.read()
    if not data or len(data) > 60 * 1024 * 1024:
        raise HTTPException(400, "That file is empty or too big")
    return replace_file(d, data, u)


def replace_file(d: dict, data: bytes, u: dict) -> dict:
    """A new copy of a document in place of the old one; the old copy is kept under Earlier versions."""
    did = d["id"]
    db.run("INSERT INTO document_versions(document_id, stored_name, size, replaced_by) VALUES (?,?,?,?)",
           did, d["stored_name"], d["size"], u["name"])
    pages = None
    try:
        pages = bundles.page_count(data) if d["filename"].lower().endswith(".pdf") else None
    except Exception:
        pass
    if d.get("ocr_name"):
        crypto.delete(d["ocr_name"])
    db.run("UPDATE documents SET stored_name=?, size=?, pages=COALESCE(?, pages), checked_at=NULL, checked_by=NULL, "
           "ocr_name=NULL, ocr_status=NULL, "
           "uploaded_by=CASE WHEN uploaded_by LIKE '%(Assistant)%' OR uploaded_by LIKE '%(Agent)%' THEN ? ELSE uploaded_by END WHERE id=?",
           crypto.save(data), len(data), pages, u["name"], did)
    db.audit(u["username"], "document_new_version", d["matter_id"], d["filename"])
    ocr.process_later([did])
    return {"ok": True, "id": did}


@app.get("/api/documents/{did}/versions")
def doc_versions(did: int, u=Depends(user)):
    _doc(did)
    return db.rows("SELECT id, size, replaced_at, replaced_by FROM document_versions WHERE document_id=? ORDER BY id DESC", did)


@app.get("/api/versions/{vid}/file")
def version_file(vid: int, u=Depends(user)):
    v = db.one("SELECT * FROM document_versions WHERE id=?", vid)
    if not v:
        raise HTTPException(404)
    d = _doc(v["document_id"])
    db.audit(u["username"], "document_viewed", d["matter_id"], f"{d['filename']} (earlier version)")
    stem, _, ext = d["filename"].rpartition(".")
    return Response(crypto.load(v["stored_name"]), media_type=d["mime"] or "application/octet-stream",
                    headers={"Content-Disposition": _disp("attachment", f'{stem} (earlier version {v["replaced_at"][:10]}).{ext}')})


# ---------------- Vellum Assistant ----------------

class AskIn(BaseModel):
    text: str
    matter_id: int | None = None
    chat_id: int | None = None


# ---------------- clients & matters ----------------

class ClientIn(BaseModel):
    name: str
    dob: str | None = None
    nationality: str | None = None
    email: str | None = None
    phone: str | None = None
    address: str | None = None
    ho_ref: str | None = None
    passport_no: str | None = None
    language: str | None = None


class MatterIn(BaseModel):
    client: ClientIn | None = None
    client_id: int | None = None
    title: str
    area: str
    matter_type: str | None = None
    funding: str | None = None
    forum: str | None = None
    court_ref: str | None = None
    fee_earner: str | None = None
    next_date: str | None = None
    next_date_note: str | None = None
    person_responsible: str | None = None
    person_acting: str | None = None
    person_assisting: str | None = None
    referrer: str | None = None
    fee_estimate: float | None = None
    other_side: str | None = None
    conflict_names: list[str] = []


@app.get("/api/matter-types")
def matter_types(u=Depends(user)):
    return {"areas": practice.MATTER_TYPES, "funding": practice.FUNDING, "methods": accounts.METHODS, "folders": FOLDERS,
            "roles": workspace.ROLES, "staff": [r["name"] for r in db.rows("SELECT name FROM users ORDER BY name")],
            "referrers": ["Existing client", "Recommendation", "Website", "Google", "Social media", "Community or mosque",
                          "Another solicitor", "Legal aid referral", "Other"]}


@app.get("/api/clients")
def clients(q: str = "", u=Depends(user)):
    if q.strip():
        return find_clients(q, u)
    rows = db.rows("SELECT id, name, nationality FROM clients ORDER BY name")
    hid = access.hidden(u)
    if not hid:
        return rows
    seen = {}
    for r in db.rows("SELECT id, client_id FROM matters"):
        seen.setdefault(r["client_id"], []).append(r["id"] not in hid)
    return [r for r in rows if r["id"] not in seen or any(seen[r["id"]])]


def find_clients(q: str, u, limit: int = 6) -> list[dict]:
    """Clients matching a name (every word, any order), phone, email, Home Office ref or passport number,
    with what staff need to tell people apart: date of birth, contact details, their matters and the last ID check.
    Clients whose only matters are restricted from this person are left out."""
    words = [w for w in re.split(r"\s+", q.strip().lower()) if w][:5]
    if not words:
        return []
    digits = re.sub(r"\D", "", q)
    conds, args = [], []
    for w in words:
        conds.append("(lower(c.name) LIKE ? OR lower(c.email) LIKE ? OR lower(c.ho_ref)=? OR lower(c.passport_no)=?)")
        args += [f"%{w}%", f"{w}%", w, w]
    where = " AND ".join(conds)
    if len(digits) >= 6:
        where = f"({where}) OR replace(replace(c.phone,' ',''),'+44','0') LIKE ?"
        args.append(f"%{digits[-9:]}%")
    found = db.rows(f"""SELECT c.id, c.name, c.dob, c.nationality, c.phone, c.email, c.ho_ref FROM clients c WHERE {where}
                        ORDER BY c.name LIMIT 40""", *args)
    if not found:
        return []
    hid = access.hidden(u)
    ids = [c["id"] for c in found]
    ms = db.rows(f"""SELECT id, client_id, ref, title, status FROM matters WHERE client_id IN ({','.join('?' * len(ids))})
                     ORDER BY created_at DESC""", *ids)
    out = []
    for c in found:
        mine = [m for m in ms if m["client_id"] == c["id"]]
        seen = [m for m in mine if m["id"] not in hid]
        if mine and not seen:
            continue
        idc = compliance.id_status(c["id"])
        out.append({**c, "matters": [{"id": m["id"], "ref": m["ref"], "title": m["title"], "status": m["status"]} for m in seen[:3]],
                    "matter_count": len(seen),
                    "id_check": {"checked_on": idc["checked_on"], "risk": idc["risk"], "checked_by": idc["checked_by"],
                                 "documents": idc["documents"]} if idc else None})
        if len(out) >= limit:
            break
    return out


def next_ref(area: str) -> str:
    prefix = {"family": "FAM", "immigration": "IMM"}.get(area, "GEN")
    n = db.one("SELECT COUNT(*) AS n FROM matters WHERE area=?", area)["n"] + 1
    return f"{prefix}-{date.today().year % 100:02d}{n:04d}"


@app.post("/api/matters")
def create_matter(body: MatterIn, u=Depends(user)):
    if body.area not in practice.MATTER_TYPES:
        raise HTTPException(400, "Choose the area of law")
    cid = body.client_id
    if not cid:
        if not body.client:
            raise HTTPException(400, "Choose or add a client")
        c = body.client.model_dump()
        cid = db.run(f"INSERT INTO clients({','.join(c)}) VALUES ({','.join('?' * len(c))})", *c.values())
    ref = next_ref(body.area)
    responsible = body.person_responsible or body.fee_earner or u["name"]
    mid = db.run("""INSERT INTO matters(ref, client_id, title, area, matter_type, funding, forum, court_ref, fee_earner, next_date,
                    next_date_note, person_responsible, person_acting, person_assisting, referrer, fee_estimate_pence)
                    VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", ref, cid, body.title, body.area, body.matter_type, body.funding,
                 body.forum, body.court_ref, responsible, body.next_date, body.next_date_note, responsible,
                 body.person_acting or responsible, body.person_assisting, body.referrer,
                 round(body.fee_estimate * 100) if body.fee_estimate else None)
    db.audit(u["username"], "matter_created", mid, ref)
    if body.other_side and body.other_side.strip():
        card = db.run("INSERT INTO cards(name) VALUES (?)", body.other_side.strip()[:200])
        db.run("INSERT INTO matter_cards(matter_id, card_id, role) VALUES (?,?,?)", mid, card, "Other side")
    names = [n for n in body.conflict_names if n and n.strip()]
    if names:
        hits = [h for h in workspace.conflict_check(names) if h.get("matter_id") != mid]
        workspace.record_check(names, hits, u["name"], mid)
        db.run("INSERT INTO notes(matter_id, kind, title, body, created_by) VALUES (?,?,?,?,?)", mid, "note",
               "Conflict check", f"Names checked: {', '.join(names)}.\n" + (
                   "No matches found in Vellum." if not hits else "Matches found and reviewed before opening:\n" +
                   "\n".join("- " + h["detail"] for h in hits)), u["name"])
    added = workflows.on_open(mid)
    return {"id": mid, "ref": ref, "todos_added": added, "client_id": cid}


@app.get("/api/matters/{mid}")
def get_matter(mid: int, u=Depends(user)):
    m = matter_or_404(mid)
    m["client"] = db.one("SELECT * FROM clients WHERE id=?", m["client_id"])
    m["documents"] = db.rows("SELECT id, filename, mime, size, category, sensitive, pages, uploaded_by, uploaded_at, summary, ocr_status, "
                             "pinned, (SELECT COUNT(*) FROM document_versions v WHERE v.document_id=documents.id) AS versions, "
                             "EXISTS(SELECT 1 FROM portal_docs p WHERE p.document_id=documents.id) AS shared "
                             "FROM documents WHERE matter_id=? AND deleted_at IS NULL ORDER BY uploaded_at DESC, id DESC", mid)
    m["deleted_documents"] = db.rows("SELECT id, filename, category, deleted_at, deleted_by FROM documents "
                                     "WHERE matter_id=? AND deleted_at IS NOT NULL ORDER BY deleted_at DESC", mid)
    m["cards"] = workspace.card_rows(mid)
    m["transactions"] = db.rows("""SELECT t.*, a.kind AS account, a.name AS bank_name FROM transactions t JOIN bank_accounts a ON a.id=t.bank_account_id
                                   WHERE t.matter_id=? ORDER BY t.tx_date, t.id""", mid)
    m["bundles"] = db.rows("SELECT * FROM bundles WHERE matter_id=? ORDER BY id DESC", mid)
    m["file_notes"] = m.get("notes")
    m["notes"] = db.rows("SELECT * FROM notes WHERE matter_id=? ORDER BY id DESC", mid)
    m["tasks"] = db.rows("SELECT * FROM tasks WHERE matter_id=? ORDER BY done, due_date IS NULL, due_date", mid)
    m["flags"] = _flags(mid)
    m["case_summary"] = casesummary.view(mid)
    m["time"] = db.rows("SELECT * FROM time_entries WHERE matter_id=? ORDER BY entry_date DESC, id DESC", mid)
    m["invoices"] = db.rows("SELECT * FROM invoices WHERE matter_id=? ORDER BY id DESC", mid)
    m["funds_requests"] = db.rows("SELECT * FROM funds_requests WHERE matter_id=? ORDER BY id DESC", mid)
    m["writeoffs"] = db.rows("SELECT * FROM bill_writeoffs WHERE matter_id=? ORDER BY id DESC", mid)
    for i in m["invoices"]:
        i["unpaid"] = accounts.invoice_unpaid(i["id"])
        i["written_off"] = sum(w["amount_pence"] for w in m["writeoffs"] if w["invoice_id"] == i["id"])
        i.pop("lines_json", None)
    m["can_issue_bills"] = billing.can_issue(access.current() or {})[0]
    m.update(accounts.matter_summary(mid))
    m["banks"] = db.rows("SELECT id, name, kind FROM bank_accounts ORDER BY kind, id")
    m["id_check"] = compliance.id_status(m["client_id"])
    m["undertakings"] = db.rows("SELECT * FROM undertakings WHERE matter_id=? ORDER BY discharged_on IS NOT NULL, given_on DESC", mid)
    m["complaints"] = db.rows("SELECT * FROM complaints WHERE matter_id=? ORDER BY received DESC", mid)
    m["reviews"] = compliance.reviews(mid)
    m["progress"] = clientcare.progress(m)
    m["following"] = today.following(u["id"], mid) if u else False
    m["wip"] = sum(round(t["minutes"] / 60 * (t["rate_pence"] or user_rate(t["user_name"]))) for t in m["time"] if not t["invoice_id"])
    m["payment_requests"] = accounts.pending_requests(mid)
    for r in m["payment_requests"]:
        r["can_approve"], r["why_not"] = accounts.can_approve(r, u) if u else (False, "")
    m["access"] = {**{k: v for k, v in access.view(mid).items() if k != "staff"}, "can_change": access.can_change(mid, u)} if u else None
    m["portal"] = portal.staff_view(mid)
    if u and m["access"]["restricted"]:
        access.log_opening(mid, u)
    m["banks_ready"] = bool(db.one("SELECT 1 FROM bank_accounts WHERE kind='client'")) and \
        bool(db.one("SELECT 1 FROM bank_accounts WHERE kind='office'"))
    if u:
        db.audit(u["username"], "matter_opened", mid)
    return m


@app.patch("/api/matters/{mid}")
def update_matter(mid: int, body: dict, u=Depends(user)):
    matter_or_404(mid)
    allowed = {"title", "forum", "court_ref", "fee_earner", "status", "next_date", "next_date_note", "notes", "matter_type", "funding",
               "person_responsible", "person_acting", "person_assisting", "referrer", "apply_on"}
    sets = {k: v for k, v in body.items() if k in allowed}
    if "apply_on" in sets:
        sets["apply_on"] = (sets["apply_on"] or "")[:10] or None
        if sets["apply_on"]:
            try:
                date.fromisoformat(sets["apply_on"])
            except ValueError:
                raise HTTPException(400, "Give the date the application will go in")
    if "fee_estimate" in body:
        try:
            sets["fee_estimate_pence"] = round(float(body["fee_estimate"]) * 100) if body["fee_estimate"] not in (None, "") else None
        except ValueError:
            raise HTTPException(400, "The fee estimate should be an amount, like 1500")
    if sets.get("person_responsible"):
        cur = matter_or_404(mid)
        if sets["person_responsible"] != cur.get("person_responsible") and cur.get("restricted") and not access.can_change(mid, u):
            # on a restricted matter the person responsible controls who can see it, so only they or an admin can hand it on
            raise HTTPException(403, "Only the person responsible or an admin can change who is responsible for a restricted matter.")
        sets["fee_earner"] = sets["person_responsible"]
    if sets.get("status") == "Closed" and matter_or_404(mid)["status"] != "Closed":
        raise HTTPException(400, "Use Close the file in the matter's ⋮ menu, so the closing checks run and a keep-until date is set.")
    if sets:
        db.run(f"UPDATE matters SET {', '.join(k + '=?' for k in sets)} WHERE id=?", *sets.values(), mid)
    if "client" in body:
        m = matter_or_404(mid)
        callowed = {"name", "dob", "nationality", "email", "phone", "address", "ho_ref", "passport_no", "language"}
        cs = {k: v for k, v in body["client"].items() if k in callowed}
        if cs:
            db.run(f"UPDATE clients SET {', '.join(k + '=?' for k in cs)} WHERE id=?", *cs.values(), m["client_id"])
    db.audit(u["username"], "matter_updated", mid, ",".join(sets))
    return {"ok": True}


# ---------------- documents ----------------

FOLDERS = ["Correspondence", "Emails", "WhatsApp", "Attendance notes", "Client documents", "Home Office", "Court and tribunal",
           "Evidence", "Drafts", "Bills and accounts", "Voice notes"]


def guess_folder(filename: str, mime: str | None = None) -> str:
    n = filename.lower()
    if n.endswith((".eml", ".msg")) or n.startswith("email "):
        return "Emails"
    if voice.is_audio(filename, mime):
        return "Voice notes"
    if " - transcript (" in n or "english translation.txt" in n or "attendance" in n:
        return "Attendance notes"
    if n.startswith(("invoice ", "request for funds")):
        return "Bills and accounts"
    if re.search(r"passport|brp|birth cert|marriage cert|bank statement|payslip|p60|utility|tenancy|id card", n):
        return "Client documents"
    if re.search(r"refusal|home office|ukvi|decision|biometric|bra\b|ho letter", n):
        return "Home Office"
    if re.search(r"tribunal|court|directions|order|hearing|c100|form e|fdr|skeleton", n):
        return "Court and tribunal"
    if re.search(r"draft", n):
        return "Drafts"
    return "Correspondence"


def store_document(mid: int, filename: str, data: bytes, mime: str | None, who: str, username: str, folder: str | None = None,
                   audit: bool = True) -> dict:
    mime = mime or mimetypes.guess_type(filename)[0]
    pages = None
    try:
        pages = bundles.page_count(data) if filename.lower().endswith(".pdf") else None
    except Exception:
        pass
    sensitive = 1 if SENSITIVE_WORDS.search(filename) else 0
    stored = crypto.save(data)
    did = db.run("""INSERT INTO documents(matter_id, filename, mime, size, stored_name, sensitive, pages, uploaded_by, category)
                    VALUES (?,?,?,?,?,?,?,?,?)""", mid, filename, mime, len(data), stored, sensitive, pages, who,
                 folder or guess_folder(filename, mime))
    if audit:
        db.audit(username, "document_uploaded", mid, filename)
    return {"id": did, "filename": filename, "sensitive": sensitive}


def _safe_name(s: str) -> str:
    return re.sub(r'[\\/:*?"<>|\r\n]+', " ", s).strip()[:120]


def _disp(kind: str, name: str) -> str:
    """Content-Disposition that copes with any filename (Urdu, Arabic, quotes) without breaking the header."""
    from urllib.parse import quote
    name = re.sub(r'[\r\n]+', " ", name)
    plain = re.sub(r'[^\x20-\x7e]|["\\]', "_", name)
    return f"{kind}; filename=\"{plain}\"; filename*=UTF-8''{quote(name, safe='')}"


def store_upload(mid: int, filename: str, data: bytes, mime, u, label: str = "Email") -> list[dict]:
    """Emails are saved with their date and subject in the name, and each attachment separately."""
    low = filename.lower()
    if low.endswith((".zip", ".txt")) and whatsapp.is_whatsapp(filename, data):
        chat, media = whatsapp.unpack(filename, data)
        msgs = whatsapp.parse(chat)
        if msgs:
            title = _safe_name(whatsapp.title_for(msgs, filename))
            out = [store_document(mid, title + ".pdf", whatsapp.to_pdf(msgs, title), "application/pdf",
                                  u["name"], u["username"], "WhatsApp"),
                   store_document(mid, title + " (original export).txt", chat.encode("utf-8"), "text/plain",
                                  u["name"], u["username"], "WhatsApp")]
            sent = {m["attachment"]: m["when"][:10] for m in msgs if m["attachment"]}
            for name, mdata in media:
                if name.lower().endswith(".webp") and len(mdata) < 60_000:   # stickers
                    continue
                when = sent.get(name, "")
                out.append(store_document(mid, _safe_name(f"WhatsApp {when} - {name}".replace("  ", " ")), mdata, None,
                                          u["name"], u["username"], "WhatsApp"))
            db.audit(u["username"], "whatsapp_imported", mid, f"{title}: {len(msgs)} messages, {len(media)} files")
            return out
    if low.endswith((".eml", ".msg")):
        try:
            e = emails.parse_msg(data) if low.endswith(".msg") else emails.parse_eml(data)
        except Exception:
            e = None
        if e:
            base = _safe_name(f"{label} {e['date']} - {e['subject'] or 'no subject'}".replace("  ", " "))
            out = [store_document(mid, base + low[-4:], data, None, u["name"], u["username"])]
            for name, adata, amime in e["attachments"]:
                is_img = name.lower().endswith((".png", ".gif", ".jpg", ".jpeg"))
                if adata and (not is_img or len(adata) > 30_000):   # skip little signature logos
                    out.append(store_document(mid, _safe_name(f"{e['subject'][:40]} - {name}"), adata, amime,
                                              u["name"], u["username"]))
            return out
    return [store_document(mid, filename, data, mime, u["name"], u["username"])]


@app.post("/api/matters/{mid}/documents")
async def upload(mid: int, files: list[UploadFile] = File(...), folder: str = Form(""), u=Depends(user)):
    matter_or_404(mid)
    out = []
    for f in files:
        data = await f.read()
        if len(data) > 60 * 1024 * 1024:
            raise HTTPException(413, f"{f.filename} is over 60 MB")
        out += store_upload(mid, os.path.basename(f.filename or "file"), data, f.content_type, u)
    if folder:
        for d in out:
            if not d["filename"].lower().endswith((".eml", ".msg")):
                db.run("UPDATE documents SET category=? WHERE id=?", folder[:60], d["id"])
    ocr.process_later([d["id"] for d in out], scan=True)
    return out


def _doc(did: int):
    d = db.one("SELECT * FROM documents WHERE id=?", did)
    if not d:
        raise HTTPException(404, "Document not found")
    if not access.allowed(d.get("matter_id"), access.current()):
        raise HTTPException(403, access.MESSAGE)
    return d


@app.get("/api/documents/{did}")
def doc_info(did: int, u=Depends(user)):
    d = _doc(did)
    m = matter_or_404(d["matter_id"])
    c = db.one("SELECT name FROM clients WHERE id=?", m["client_id"])
    out = {k: d[k] for k in ("id", "matter_id", "filename", "mime", "sensitive", "summary", "pages")}
    out.update(client=c["name"], matter_title=m["title"], matter_ref=m["ref"], area=m["area"])
    low = d["filename"].lower()
    if low.endswith((".docx", ".eml", ".msg", ".txt")):
        out["text"] = search.extract_text(d)[:20000]
    return out


@app.get("/api/documents/{did}/file")
def download(did: int, download: int = 0, u=Depends(user)):
    d = _doc(did)
    data = crypto.load(d["stored_name"])
    db.audit(u["username"], "sensitive_document_viewed" if d["sensitive"] else "document_viewed",
             d["matter_id"], d["filename"])
    mime = (d["mime"] or "application/octet-stream").split(";")[0].strip().lower()
    # Only types that can't carry scripts open inside Vellum. Anything else (a web page or SVG sent
    # by email, say) is downloaded instead, so it can never run with a member of staff's sign-in.
    disp = "inline" if not download and _inline_ok(mime) else "attachment"
    if d["filename"].lower().endswith(".docx"):
        data = officeaddin.stamp_docx(data, did)     # so the Word add-in knows where to save it back
    if mime.startswith("text/"):
        mime = "text/plain; charset=utf-8" if disp == "inline" else mime
    headers = {"Content-Disposition": _disp(disp, d["filename"])}
    if mime != "application/pdf":       # the browser's own PDF viewer needs its defaults
        headers["Content-Security-Policy"] = "default-src 'none'; img-src 'self' data:; media-src 'self'; style-src 'unsafe-inline'; frame-ancestors 'self'"
    return Response(data, media_type=mime, headers=headers)


INLINE_OK = {"application/pdf", "image/png", "image/jpeg", "image/gif", "image/webp", "image/bmp", "text/plain"}


def _inline_ok(mime: str) -> bool:
    return mime in INLINE_OK or mime.startswith(("audio/", "video/"))


@app.patch("/api/documents/{did}")
def update_doc(did: int, body: dict, u=Depends(user)):
    d = _doc(did)
    sets = {k: v for k, v in body.items() if k in {"filename", "category", "sensitive", "pinned", "matter_id"}}
    if "matter_id" in sets:
        _guard_dest(sets["matter_id"])
    if "filename" in sets:
        name = _safe_name(str(sets["filename"]))
        old_ext = d["filename"].rsplit(".", 1)[-1] if "." in d["filename"] else ""
        if old_ext and not name.lower().endswith("." + old_ext.lower()):
            name += "." + old_ext
        if not name.strip(". "):
            raise HTTPException(400, "Type a name")
        sets["filename"] = name
    if "matter_id" in sets:
        to = db.one("SELECT id, ref FROM matters WHERE id=?", int(sets["matter_id"] or 0))
        if not to:
            raise HTTPException(400, "Choose the matter to move it to")
        if db.one("SELECT 1 FROM bundle_items WHERE document_id=?", did):
            raise HTTPException(400, "Take this document out of its bundle first")
        sets["matter_id"] = to["id"]
        db.audit(u["username"], "document_moved_out", d["matter_id"], f"{d['filename']} to {to['ref']}")
        db.audit(u["username"], "document_moved_in", to["id"], d["filename"])
    if "category" in sets:
        sets["category"] = (str(sets["category"]).strip() or "Correspondence")[:60]
    if sets:
        db.run(f"UPDATE documents SET {', '.join(k + '=?' for k in sets)} WHERE id=?", *sets.values(), did)
        if "matter_id" in sets or "filename" in sets:
            search.index_document(did)
    db.audit(u["username"], "document_updated", d["matter_id"], d["filename"])
    return {"ok": True}


@app.delete("/api/documents/{did}")
def delete_doc(did: int, u=Depends(user)):
    d = _doc(did)
    if db.one("SELECT 1 FROM bundle_items WHERE document_id=?", did):
        raise HTTPException(400, "Take this document out of its bundle first")
    # deleted items stay recoverable until someone deletes them for good
    search.remove_document(did)
    db.run("UPDATE documents SET deleted_at=CURRENT_TIMESTAMP, deleted_by=?, pinned=0 WHERE id=?", u["name"], did)
    db.audit(u["username"], "document_deleted", d["matter_id"], d["filename"])
    return {"ok": True}


@app.post("/api/documents/{did}/restore")
def restore_doc(did: int, u=Depends(user)):
    d = _doc(did)
    db.run("UPDATE documents SET deleted_at=NULL, deleted_by=NULL WHERE id=?", did)
    db.audit(u["username"], "document_restored", d["matter_id"], d["filename"])
    import threading
    threading.Thread(target=search.index_document, args=(did,), daemon=True).start()
    return {"ok": True}


@app.delete("/api/documents/{did}/forever")
def purge_doc(did: int, u=Depends(admin)):
    d = _doc(did)
    if not d["deleted_at"]:
        raise HTTPException(400, "Delete it first")
    crypto.delete(d["stored_name"])
    if d.get("ocr_name"):
        crypto.delete(d["ocr_name"])
    for v in db.rows("SELECT stored_name FROM document_versions WHERE document_id=?", did):
        crypto.delete(v["stored_name"])
    db.run("DELETE FROM document_versions WHERE document_id=?", did)
    db.run("DELETE FROM documents WHERE id=?", did)
    db.audit(u["username"], "document_deleted_forever", d["matter_id"], d["filename"])
    return {"ok": True}


@app.post("/api/documents/{did}/duplicate")
def duplicate_doc(did: int, u=Depends(user)):
    d = _doc(did)
    stem, dot, ext = d["filename"].rpartition(".")
    name = f"{stem} (copy).{ext}" if dot else d["filename"] + " (copy)"
    r = store_document(d["matter_id"], name, crypto.load(d["stored_name"]), d["mime"], u["name"], u["username"], d["category"])
    ocr.process_later([r["id"]])
    return r


@app.post("/api/documents/{did}/pdf")
def doc_to_pdf(did: int, u=Depends(user)):
    d = _doc(did)
    if d["filename"].lower().endswith(".pdf"):
        raise HTTPException(400, "It's already a PDF")
    try:
        pdf = bundles.to_pdf(crypto.load(d["stored_name"]), d["filename"], d["mime"])
    except Exception as e:
        raise HTTPException(400, f"Couldn't make a PDF of this file ({str(e)[:100]})")
    if not pdf:
        raise HTTPException(400, "Couldn't make a PDF of this kind of file")
    r = store_document(d["matter_id"], d["filename"].rsplit(".", 1)[0] + ".pdf", pdf, "application/pdf",
                       u["name"], u["username"], d["category"])
    ocr.process_later([r["id"]])
    return r


# ---- page tools: put PDFs together, turn pages, take pages out, split pages off ----

def _pdf_of(d: dict) -> bytes:
    """The document as a PDF: the searchable copy of a scan if there is one, Word and pictures turned into PDF."""
    if d.get("ocr_name") and d["filename"].lower().endswith(".pdf"):
        try:
            return crypto.load(d["ocr_name"])
        except Exception:
            pass
    try:
        pdf = bundles.to_pdf(crypto.load(d["stored_name"]), d["filename"], d["mime"])
    except Exception:
        pdf = None
    if not pdf:
        raise HTTPException(400, f"{d['filename']} can't be turned into a PDF.")
    return pdf


def _pdf_only(d: dict) -> bytes:
    if not d["filename"].lower().endswith(".pdf"):
        raise HTTPException(400, "This works on PDFs. Use Make a PDF copy first.")
    if d.get("deleted_at"):
        raise HTTPException(400, "This document is in Deleted items.")
    return crypto.load(d["stored_name"])


@app.get("/api/documents/{did}/pages")
def doc_pages(did: int, u=Depends(user)):
    d = _doc(did)
    try:
        n = pdftools.page_count(_pdf_only(d))
    except pdftools.PdfError as e:
        raise HTTPException(400, str(e))
    db.audit(u["username"], "sensitive_document_viewed" if d["sensitive"] else "document_viewed", d["matter_id"],
             f"{d['filename']} (pages)")
    return {"id": did, "filename": d["filename"], "pages": n}


@app.get("/api/documents/{did}/thumb/{n}.png")
def doc_thumb(did: int, n: int, u=Depends(user)):
    d = _doc(did)
    try:
        return Response(pdftools.thumb(_pdf_only(d), n), media_type="image/png", headers={"Cache-Control": "no-store"})
    except pdftools.PdfError as e:
        raise HTTPException(404, str(e))


class PagesIn(BaseModel):
    rotate: dict[str, int] = {}
    remove: str | list[int] | None = None


@app.post("/api/documents/{did}/pages")
def doc_edit_pages(did: int, body: PagesIn, u=Depends(user)):
    """Turn pages and take pages out. The old copy stays under Earlier versions."""
    d = _doc(did)
    try:
        data = pdftools.edit(_pdf_only(d), body.rotate, body.remove)
    except pdftools.PdfError as e:
        raise HTTPException(400, str(e))
    replace_file(d, data, u)
    db.audit(u["username"], "document_pages_changed", d["matter_id"],
             f"{d['filename']}: " + "; ".join(x for x in (f"turned {len(body.rotate)} page(s)" if body.rotate else "",
                                                           f"took out pages {body.remove}" if body.remove else "") if x))
    return {"ok": True, "pages": pdftools.page_count(data)}


class SplitIn(BaseModel):
    pages: str
    name: str = ""
    take_out: bool = False


@app.post("/api/documents/{did}/split")
def doc_split(did: int, body: SplitIn, u=Depends(user)):
    """Chosen pages become a document of their own in the same folder (and can be taken out of the original)."""
    d = _doc(did)
    pdf = _pdf_only(d)
    try:
        part = pdftools.extract(pdf, body.pages)
        rest = pdftools.edit(pdf, None, body.pages) if body.take_out else None
    except pdftools.PdfError as e:
        raise HTTPException(400, str(e))
    name = (body.name or "").strip() or f"{d['filename'].rsplit('.', 1)[0]} (pages {body.pages.replace(' ', '')})"
    if not name.lower().endswith(".pdf"):
        name += ".pdf"
    new = store_document(d["matter_id"], name, part, "application/pdf", u["name"], u["username"], d["category"])
    if d["sensitive"]:
        db.run("UPDATE documents SET sensitive=1 WHERE id=?", new["id"])
    if rest:
        replace_file(d, rest, u)
    db.audit(u["username"], "document_split", d["matter_id"], f"pages {body.pages} of {d['filename']} -> {name}")
    ocr.process_later([new["id"]])
    try:
        search.index_document(new["id"])
    except Exception:
        pass
    return new


class CombineIn(BaseModel):
    ids: list[int]
    name: str = ""
    folder: str | None = None


@app.post("/api/matters/{mid}/combine")
def combine_docs(mid: int, body: CombineIn, u=Depends(user)):
    """Several documents on the matter as one PDF, in the order chosen, with a bookmark for each."""
    matter_or_404(mid)
    if len(body.ids) > 200:
        raise HTTPException(400, "Choose up to 200 documents at a time.")
    docs = []
    for i in body.ids:
        d = db.one("SELECT * FROM documents WHERE id=? AND matter_id=? AND deleted_at IS NULL", i, mid)
        if not d:
            raise HTTPException(400, "One of those documents isn't on this matter.")
        docs.append(d)
    try:
        pdf = pdftools.combine([(d["filename"].rsplit(".", 1)[0], _pdf_of(d)) for d in docs])
    except pdftools.PdfError as e:
        raise HTTPException(400, str(e))
    name = (body.name or "").strip() or f"Combined documents {date.today().isoformat()}"
    if not name.lower().endswith(".pdf"):
        name += ".pdf"
    new = store_document(mid, name, pdf, "application/pdf", u["name"], u["username"], body.folder or docs[0]["category"])
    if any(d["sensitive"] for d in docs):
        db.run("UPDATE documents SET sensitive=1 WHERE id=?", new["id"])
    db.audit(u["username"], "documents_combined", mid, f"{len(docs)} documents -> {name}")
    ocr.process_later([new["id"]])
    try:
        search.index_document(new["id"])
    except Exception:
        pass
    return new


@app.get("/api/matters/{mid}/document-list.pdf")
def document_list_pdf(mid: int, u=Depends(user)):
    """A printable list of every document on the matter."""
    m = get_matter(mid, None)
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.platypus import SimpleDocTemplate, Paragraph, Table, TableStyle, Spacer
    from reportlab.lib import colors
    from xml.sax.saxutils import escape
    st = getSampleStyleSheet()
    rows = [["Date", "Folder", "Document"]] + [[d["uploaded_at"][:10], d["category"] or "", Paragraph(escape(d["filename"]), st["Normal"])]
                                               for d in sorted(m["documents"], key=lambda d: (d["category"] or "", d["uploaded_at"]))]
    buf = io.BytesIO()
    t = Table(rows, colWidths=[70, 110, 330], repeatRows=1)
    t.setStyle(TableStyle([("FONTSIZE", (0, 0), (-1, -1), 9), ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#eef1f5")),
                           ("GRID", (0, 0), (-1, -1), 0.3, colors.HexColor("#d5dce6")), ("VALIGN", (0, 0), (-1, -1), "TOP")]))
    SimpleDocTemplate(buf, title=f"{m['ref']} documents").build(
        [Paragraph(escape(f"{m['ref']} · {m['client']['name']} · {m['title']}"), st["Heading2"]),
         Paragraph(f"Document list printed {practice.ukdate(date.today())}: {len(m['documents'])} documents", st["Normal"]), Spacer(1, 8), t])
    db.audit(u["username"], "document_list_printed", mid)
    return Response(buf.getvalue(), media_type="application/pdf",
                    headers={"Content-Disposition": _disp("inline", f'{m["ref"]} document list.pdf')})


# ---------------- new email (opens in Outlook, ready to send) ----------------

class EmailDraftIn(BaseModel):
    to: list[str] = []
    cc: list[str] = []
    subject: str = ""
    body: str = ""
    document_ids: list[int] = []
    brief: str = ""
    ask_items: list[str] = []


@app.post("/api/matters/{mid}/email-ai")
def email_ai(mid: int, body: EmailDraftIn, u=Depends(user)):
    """Claude writes the email in the firm's style from a one-line brief (and any documents ticked)."""
    m = matter_or_404(mid)
    client = db.one("SELECT * FROM clients WHERE id=?", m["client_id"])
    docs = [_doc(i) for i in body.document_ids[:8]]
    if any(d["matter_id"] != mid for d in docs):
        raise HTTPException(400, "Document belongs to another matter")
    to = ", ".join(body.to) or "the client"
    instruction = ("Write an email from the firm. It is going to: " + to + ". What it should say: " + (body.brief or "(see the documents)") +
                   "\nUse the matter record and documents for facts. Reply with the subject on the first line starting 'Subject: ', "
                   "then a blank line, then the email body only (no placeholders for the sender's details beyond the sign-off name "
                   f"{u['name']}). Plain text, no Markdown.")
    try:
        res = ai.run(instruction, [_doc_payload(d) for d in docs], client, _matter_record(mid), model=ai.STANDARD_MODEL, area=m["area"],
                     house=playbook.text_for(m["area"], m.get("matter_type"), with_examples=False) + playbook.example_excerpts("Email"))
    except RuntimeError as e:
        raise HTTPException(400, str(e))
    text = res["text"].strip()
    subject, _, rest = text.partition("\n")
    if subject.lower().startswith("subject:"):
        subject, text = subject[8:].strip(), rest.strip()
    else:
        subject = body.subject or m["title"]
    db.audit(u["username"], "ai_request", mid, "email draft")
    return {"subject": subject, "body": text, "cost_gbp": res["cost_gbp"], "citations": res.get("verified") or []}


def _build_email(mid: int, m: dict, body: "EmailDraftIn", u: dict, unsent: bool):
    from email.message import EmailMessage
    msg = EmailMessage()
    if unsent:
        msg["X-Unsent"] = "1"            # Outlook opens it as a new email ready to send
    if body.to:
        msg["To"] = ", ".join(body.to)
    if body.cc:
        msg["Cc"] = ", ".join(body.cc)
    subj = body.subject.strip() or m["title"]
    if m["ref"] not in subj:
        subj += f" [Our ref: {m['ref']}]"   # so the reply files itself to this matter
    msg["Subject"] = subj
    msg.set_content(body.body or "")
    for did in body.document_ids[:20]:
        d = _doc(did)
        if d["matter_id"] != mid:
            raise HTTPException(400, "Document belongs to another matter")
        mt = (d["mime"] or "application/octet-stream").split("/", 1)
        msg.add_attachment(crypto.load(d["stored_name"]), maintype=mt[0], subtype=mt[1] if len(mt) > 1 else "octet-stream",
                           filename=d["filename"])
    return msg, subj


@app.post("/api/matters/{mid}/email.eml")
def email_eml(mid: int, body: EmailDraftIn, u=Depends(user)):
    m = matter_or_404(mid)
    msg, subj = _build_email(mid, m, body, u, unsent=True)
    db.audit(u["username"], "email_drafted", mid, subj[:150])
    return Response(msg.as_bytes(), media_type="message/rfc822",
                    headers={"Content-Disposition": _disp("attachment", f'{_safe_name(subj)[:60] or "email"}.eml')})


EMAIL_RE = re.compile(r"^[^@\s<>,;]+@[^@\s<>,;]+\.[^@\s<>,;]+$")


@app.post("/api/matters/{mid}/email/send")
def email_send(mid: int, body: EmailDraftIn, u=Depends(user)):
    """Send from the person's own mailbox, when they press Send. Nothing is ever sent without that."""
    from email.utils import formataddr, formatdate, make_msgid
    m = matter_or_404(mid)
    mb = mailsync.mailbox_for(u["id"])
    if not mb:
        raise HTTPException(400, "Your mailbox isn't connected to Vellum yet, so this can only open in Outlook. "
                                 "Connect it under Emails to file › Your mailbox.")
    to = [a.strip() for a in body.to if a.strip()]
    if not to:
        raise HTTPException(400, "Who is it to? Add at least one address.")
    bad = [a for a in to + body.cc if not EMAIL_RE.match(a.strip())]
    if bad:
        raise HTTPException(400, f"This doesn't look like an email address: {bad[0]}")
    if not body.body.strip():
        raise HTTPException(400, "The email is empty")
    msg, subj = _build_email(mid, m, body, u, unsent=False)
    msg["From"] = formataddr((u["name"], mb["address"]))
    msg["Date"] = formatdate(localtime=True)
    msg["Message-ID"] = make_msgid(domain=mb["address"].split("@")[-1])
    try:
        raw = mailsync.send(mb, msg, mid, u["name"])
    except Exception as e:
        db.audit(u["username"], "email_send_failed", mid, f"{subj[:100]}: {e.__class__.__name__}")
        raise HTTPException(400, f"The email didn't send ({e.__class__.__name__}: {str(e)[:120]}). Nothing went out. "
                                 "Try again, or open it in Outlook instead.")
    try:
        docs = _file_email(mid, raw, "out", u["name"])
    except Exception:
        traceback.print_exc()   # sent, but the copy on the matter failed: say so rather than "didn't send"
        db.audit(u["username"], "email_sent_not_filed", mid, subj[:100])
        docs = []
    asked = 0
    if body.ask_items:       # what the email asks the client for goes on the matter's list, dated today
        have = {n["item"].lower(): n for n in clientcare.needs(mid, open_only=True)}
        for it in body.ask_items[:30]:
            it = str(it).strip()[:200]
            if not it:
                continue
            if it.lower() in have:
                db.run("UPDATE client_needs SET requested_at=date('now') WHERE id=?", have[it.lower()]["id"])
            else:
                db.run("INSERT INTO client_needs(matter_id, item, created_by) VALUES (?,?,?)", mid, it, u["name"])
                asked += 1
    db.audit(u["username"], "email_sent", mid, f"To {', '.join(to)[:120]}: {subj[:120]}")
    return {"ok": True, "filed": [d["id"] for d in docs], "asked": asked, "from": mb["address"]}


# ---------------- what Vellum spots on a file ----------------

def _flags(mid: int) -> list[dict]:
    out = []
    for f in benefits.flags(mid):
        d = f.get("detail") or ""
        if d.startswith("{"):
            j = json.loads(d)
            f["detail"], f["ask"] = j.get("text", ""), j.get("ask", [])
        else:
            f["ask"] = []
        out.append(f)
    return out


@app.post("/api/flags/{fid}")
def flag_close(fid: int, body: dict, u=Depends(user)):
    _guard_row("SELECT matter_id AS mid FROM matter_flags WHERE id=?", fid)
    try:
        return benefits.close(fid, body.get("status") or "", u["name"])
    except (ValueError, LookupError) as e:
        raise HTTPException(400, str(e))


@app.get("/api/matters/{mid}/case-summary")
def case_summary_get(mid: int, u=Depends(user)):
    matter_or_404(mid)
    return casesummary.view(mid)


@app.post("/api/matters/{mid}/case-summary")
def case_summary_start(mid: int, u=Depends(user)):
    matter_or_404(mid)
    try:
        sid = casesummary.start(mid, "asked", u["name"])
    except (RuntimeError, ValueError) as e:
        raise HTTPException(400, str(e))
    db.audit(u["username"], "case_summary_requested", mid, "")
    return {"id": sid}


@app.post("/api/matters/{mid}/taken-over")
def case_taken_over(mid: int, body: dict, u=Depends(user)):
    matter_or_404(mid)
    return casesummary.set_taken_over(mid, bool(body.get("yes")), u["username"])


@app.post("/api/case-summaries/{sid}/checked")
def case_summary_checked(sid: int, u=Depends(user)):
    _guard_row("SELECT matter_id AS mid FROM case_summaries WHERE id=?", sid)
    return casesummary.mark_checked(sid, u["name"])


@app.post("/api/case-summaries/{sid}/save")
def case_summary_save(sid: int, u=Depends(user)):
    r = _guard_row("SELECT matter_id AS mid FROM case_summaries WHERE id=?", sid)
    s = casesummary.latest(r["mid"])
    if not s or s["id"] != sid or s["status"] != "done":
        raise HTTPException(400, "Save the latest summary")
    m = matter_or_404(r["mid"])
    c = db.one("SELECT name FROM clients WHERE id=?", m["client_id"])
    fn = f"Case summary {date.today():%d %b %Y}.docx"
    d = store_document(r["mid"], fn, assistant.md_to_docx(casesummary.to_markdown(s, m, c["name"])),
                       "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                       u["name"] + " (AI draft)", u["username"], "Drafts")
    return {"id": d["id"], "filename": fn}


# ---------------- cards: everyone else on a matter ----------------

class CardIn(BaseModel):
    name: str
    kind: str = "person"
    organisation: str | None = None
    email: str | None = None
    phone: str | None = None
    address: str | None = None
    reference: str | None = None
    notes: str | None = None


class CardLinkIn(BaseModel):
    role: str
    card_id: int | None = None
    card: CardIn | None = None
    reference: str | None = None


@app.get("/api/cards")
def cards_search(q: str = "", u=Depends(user)):
    return workspace.find_cards(q)


@app.post("/api/matters/{mid}/cards")
def add_matter_card(mid: int, body: CardLinkIn, u=Depends(user)):
    matter_or_404(mid)
    if body.role not in workspace.ROLES:
        raise HTTPException(400, "Choose who they are")
    cid = body.card_id
    if not cid:
        if not body.card or not body.card.name.strip():
            raise HTTPException(400, "Type their name")
        c = body.card.model_dump()
        cid = db.run(f"INSERT INTO cards({','.join(c)}) VALUES ({','.join('?' * len(c))})", *c.values())
    elif not db.one("SELECT id FROM cards WHERE id=?", cid):
        raise HTTPException(404, "Not found")
    lid = db.run("INSERT INTO matter_cards(matter_id, card_id, role, reference) VALUES (?,?,?,?)", mid, cid, body.role, body.reference)
    db.audit(u["username"], "card_added", mid, body.role)
    return {"id": lid, "card_id": cid}


@app.patch("/api/cards/{cid}")
def update_card(cid: int, body: dict, u=Depends(user)):
    sets = {k: v for k, v in body.items() if k in {"name", "kind", "organisation", "email", "phone", "address", "reference", "notes"}}
    if sets:
        db.run(f"UPDATE cards SET {', '.join(k + '=?' for k in sets)} WHERE id=?", *sets.values(), cid)
    if "matter_reference" in body and body.get("link_id"):
        db.run("UPDATE matter_cards SET reference=? WHERE id=?", body["matter_reference"], body["link_id"])
    return {"ok": True}


@app.delete("/api/matter-cards/{lid}")
def remove_matter_card(lid: int, u=Depends(user)):
    r = db.one("SELECT * FROM matter_cards WHERE id=?", lid)
    if r:
        db.run("DELETE FROM matter_cards WHERE id=?", lid)
        db.audit(u["username"], "card_removed", r["matter_id"], r["role"])
    return {"ok": True}


# ---------------- conflict check ----------------

class ConflictIn(BaseModel):
    names: list[str]
    matter_id: int | None = None
    record: bool = False


@app.post("/api/conflicts")
def conflicts(body: ConflictIn, u=Depends(user)):
    names = [n.strip() for n in body.names if n and n.strip()][:10]
    hits = [h for h in workspace.conflict_check(names) if not body.matter_id or h.get("matter_id") != body.matter_id]
    if body.record:
        workspace.record_check(names, hits, u["name"], body.matter_id)
    db.audit(u["username"], "conflict_check", body.matter_id, "; ".join(names)[:200])
    return {"hits": hits}


# ---------------- calendar ----------------

@app.get("/api/calendar")
def calendar(start: str, end: str, u=Depends(user)):
    out = workspace.events(start, end) + calwatch.events_for(u["id"], start, end)
    linked = {e["meeting"]["id"] for e in out if e.get("meeting")}
    # meeting notes made without the calendar (in the room, on the phone): shown where they happened
    for m in db.rows("""SELECT id, user_id, user_name, kind, status, title, tldr, started_local, seconds, note_doc_id,
                               COALESCE(saved_matter_id, matter_id) AS mid FROM meetings
                        WHERE substr(started_local,1,10) BETWEEN ? AND ? AND status IN ('ready','saved')
                        AND (user_id=? OR status='saved')""", start, end, u["id"]):
        if m["id"] in linked:
            continue
        mt = db.one("SELECT m.ref, c.name FROM matters m JOIN clients c ON c.id=m.client_id WHERE m.id=?", m["mid"]) if m["mid"] else None
        t = m["started_local"][11:16]
        end_t = ""
        if t and m["seconds"]:
            hh, mm = map(int, t.split(":"))
            fin = hh * 60 + mm + -(-int(m["seconds"]) // 60)
            end_t = f"{min(fin // 60, 23):02d}:{fin % 60:02d}" if fin < 24 * 60 else ""
        out.append({"date": m["started_local"][:10], "time": t, "end": end_t, "kind": "meeting", "title": m["title"] or meetings.KINDS[m["kind"]][1],
                    "matter_id": m["mid"], "ref": mt["ref"] if mt else "", "client": mt["name"] if mt else "", "who": m["user_name"],
                    "link": "", "platform": "", "attendees": [], "notetaker": False, "bot_status": "",
                    "meeting": {"id": m["id"], "status": m["status"], "title": m["title"], "tldr": m["tldr"],
                                "note_doc_id": m["note_doc_id"], "mine": m["user_id"] == u["id"]}})
    for e in out:
        if e.get("meeting") and "mine" not in e["meeting"]:
            e["meeting"]["mine"] = True
    out = access.visible(out, u)
    return sorted(out, key=lambda e: (e["date"], e.get("kind") != "key date", e.get("time") or ""))


# ---------- each person's own calendar and the notetaker ----------

class MyCalendar(BaseModel):
    ics_url: str | None = None
    notetaker: str | None = None


@app.get("/api/me/calendar")
def my_calendar(u=Depends(user)):
    r = db.one("SELECT ics_url, notetaker FROM users WHERE id=?", u["id"])
    url = r["ics_url"] or ""
    return {"connected": bool(url), "address": (url[:38] + "…" + url[-12:]) if len(url) > 60 else url,
            "notetaker": r["notetaker"] or "ask", "problem": calwatch.problem(u["id"]), "bot_ready": meetbot.available(),
            "firm": db.setting("firm_name", "")}


@app.post("/api/me/calendar")
def set_my_calendar(body: MyCalendar, u=Depends(user)):
    if body.notetaker is not None:
        if body.notetaker not in calwatch.MODES:
            raise HTTPException(400, "Choose when the notetaker should join")
        db.run("UPDATE users SET notetaker=? WHERE id=?", body.notetaker, u["id"])
    if body.ics_url is not None:
        url = body.ics_url.strip()
        if url and not re.match(r"^https://[^\s]+$", url):
            raise HTTPException(400, "Paste the secret address in iCal format. It starts with https://")
        db.run("UPDATE users SET ics_url=? WHERE id=?", url or None, u["id"])
        if not url:
            db.run("DELETE FROM cal_events WHERE user_id=? AND meeting_id IS NULL", u["id"])
            db.audit(u["username"], "calendar_disconnected")
            return {"ok": True, "events": 0}
        r = calwatch.sync(u["id"])
        if not r.get("ok"):
            raise HTTPException(400, r.get("error") or "Couldn't read that calendar")
        db.audit(u["username"], "calendar_connected", None, f"{r['events']} events")
        return {"ok": True, "events": r["events"]}
    db.audit(u["username"], "notetaker_setting", None, body.notetaker or "")
    return {"ok": True}


def _cal_event(eid: int, u) -> dict:
    ev = db.one("SELECT * FROM cal_events WHERE id=?", eid)
    if not ev or ev["user_id"] != u["id"]:
        raise HTTPException(404, "No such event")
    return ev


class NotetakerChoice(BaseModel):
    choice: str


@app.post("/api/cal-events/{eid}/notetaker")
def notetaker_choice(eid: int, body: NotetakerChoice, u=Depends(user)):
    _guard_row("SELECT matter_id AS mid FROM cal_events WHERE id=?", eid)
    ev = _cal_event(eid, u)
    if body.choice == "now":
        if ev["platform"] != "meet":
            raise HTTPException(400, "The notetaker can only join Google Meet calls. Use Take notes on this computer instead.")
        if not meetbot.available():
            raise HTTPException(400, "The notetaker isn't installed on this server yet.")
        db.audit(u["username"], "notetaker_sent", ev["matter_id"], ev["title"][:120])
        return meetbot.send_now(eid)
    if body.choice not in ("yes", "no", ""):
        raise HTTPException(400, "Choose yes or no")
    db.run("UPDATE cal_events SET join_choice=? WHERE id=?", body.choice, eid)
    if body.choice == "no":
        meetbot.stop(eid)
    return {"ok": True}


class EventMatter(BaseModel):
    matter_id: int | None = None


@app.post("/api/cal-events/{eid}/matter")
def cal_event_matter(eid: int, body: EventMatter, u=Depends(user)):
    _cal_event(eid, u)
    if body.matter_id:
        matter_or_404(body.matter_id)
    ev = db.one("SELECT meeting_id FROM cal_events WHERE id=?", eid)
    db.run("UPDATE cal_events SET matter_id=? WHERE id=?", body.matter_id, eid)
    if ev["meeting_id"]:
        db.run("UPDATE meetings SET matter_id=? WHERE id=? AND status!='saved'", body.matter_id, ev["meeting_id"])
    return {"ok": True}


@app.get("/api/calls/soon")
def calls_soon(u=Depends(user)):
    return calwatch.soon(u["id"])


@app.get("/api/calendar/link")
def calendar_link(request: Request, u=Depends(user)):
    return {"url": f"{_base_url(request)}/calendar/{workspace.calendar_token(u['id'])}.ics"}


@app.get("/calendar/{token}.ics")
def calendar_feed(token: str):
    u = db.one("SELECT * FROM users WHERE calendar_token=?", token) if len(token) > 20 else None
    if not u:
        raise HTTPException(404)
    return Response(workspace.ics(u), media_type="text/calendar")


# ---------------- timesheet ----------------

class FocusIn(BaseModel):
    matter_id: int | None = None
    doc_id: int | None = None
    seconds: int = 0
    source: str = "screen"


@app.post("/api/activity")
def activity(body: FocusIn, u=Depends(user)):
    """Seconds spent on a matter, sent by the page (while it's in front and in use) or by the Windows app (while
    one of the matter's documents is open in Word). Only used to suggest time."""
    mid = body.matter_id
    if body.doc_id:
        d = db.one("SELECT matter_id FROM documents WHERE id=?", body.doc_id)
        mid = d["matter_id"] if d else None
    if not mid or not db.one("SELECT 1 FROM matters WHERE id=?", mid) or not access.allowed(mid, u):
        return {"counted": 0}
    return {"counted": workspace.add_focus(u, mid, body.seconds, body.source)}


@app.get("/api/timesheet")
def timesheet(day: str = "", u=Depends(user)):
    day = day or date.today().isoformat()
    entries = db.rows("""SELECT t.*, m.ref, c.name AS client FROM time_entries t JOIN matters m ON m.id=t.matter_id
                         JOIN clients c ON c.id=m.client_id WHERE t.user_name=? AND t.entry_date=? ORDER BY t.id""", u["name"], day)
    return {"day": day, "entries": entries, "suggestions": workspace.suggest_time(u, day), "rate": user_rate(u["name"])}


# ---------------- reports ----------------

def _period(start: str, end: str) -> tuple[str, str]:
    try:
        s = date.fromisoformat(start).isoformat() if start else date.today().replace(month=1, day=1).isoformat()
        e = date.fromisoformat(end).isoformat() if end else date.today().isoformat()
    except ValueError:
        raise HTTPException(400, "Dates should look like 2026-12-31")
    if s > e:
        raise HTTPException(400, "The start date is after the end date.")
    return s, e


def fast_json(data) -> Response:
    """For the long lists behind the main screens: plain rows go straight to JSON, skipping
    FastAPI's slower item-by-item conversion (most of the time on a busy firm's lists)."""
    return Response(json.dumps(data, default=str, separators=(",", ":")), media_type="application/json")


REPORT_SHOWN = 100     # rows per list sent to the Reports screen; the downloads have every row


@app.get("/api/reports")
def reports_screen(start: str = "", end: str = "", u=Depends(admin)):
    r = reports(start, end, u)
    r["totals"] = {"payments": sum(x["amount_pence"] for x in r["payments"]), "owed": sum(x["unpaid"] for x in r["debtors"]),
                   "wip": sum(x["value"] for x in r["wip_matters"]), "client_money": sum(x["held"] for x in r["client_money"])}
    r["counts"] = {}
    for k in ("bills", "payments", "debtors", "client_money", "wip_matters", "writeoffs", "quiet", "over_estimate"):
        r["counts"][k] = len(r[k])
        r[k] = r[k][:REPORT_SHOWN]
    return fast_json(r)


def reports(start: str = "", end: str = "", u=None):
    """Every figure for the period (the screen shows part of each list; the downloads use all of it)."""
    r = workspace.reports(user_rate, *_period(start, end))
    unpaid_now = accounts.all_unpaid()
    off = {x["iid"]: x["w"] for x in db.rows("SELECT invoice_id AS iid, SUM(amount_pence) AS w FROM bill_writeoffs GROUP BY invoice_id")}
    for b in r["bills"]:
        b["total"] = b["net_pence"] + b["vat_pence"] + b["disb_pence"]
        b["unpaid"] = unpaid_now.get(b["id"], 0)
        b["written_off"] = off.get(b["id"], 0)
    today = date.today()
    aged = {"0-30": 0, "31-60": 0, "61-90": 0, "Over 90": 0}
    debtors = []
    all_unpaid = unpaid_now
    for i in db.rows("""SELECT i.*, m.ref, c.name AS client FROM invoices i JOIN matters m ON m.id=i.matter_id
                        JOIN clients c ON c.id=m.client_id WHERE i.status='issued' AND COALESCE(i.kind,'bill')='bill'"""):
        unpaid = all_unpaid.get(i["id"], 0)
        if unpaid <= 0:
            continue
        days = (today - date.fromisoformat(i["issue_date"])).days
        band = "0-30" if days <= 30 else "31-60" if days <= 60 else "61-90" if days <= 90 else "Over 90"
        aged[band] += unpaid
        debtors.append({"matter_id": i["matter_id"], "ref": i["ref"], "client": i["client"], "number": i["number"],
                        "issue_date": i["issue_date"], "days": days, "unpaid": unpaid})
    r["aged"] = aged
    r["debtors"] = sorted(debtors, key=lambda d: -d["days"])
    sums = accounts.all_summaries()
    r["client_money"] = [x for x in (dict(matter_id=m["id"], ref=m["ref"], client=m["client"],
                                          held=sums.get(m["id"], accounts.EMPTY_SUMMARY)["client_money"])
                                     for m in db.rows("SELECT m.id, m.ref, c.name AS client FROM matters m JOIN clients c ON c.id=m.client_id"))
                         if x["held"]]
    return r


REPORT_CSV = {
    "bills": ("Bills and credit notes", ["Date", "Number", "Type", "Against", "Client", "Matter", "Fees", "VAT", "Disbursements", "Total",
                                         "Unpaid now", "Sent to client", "By"],
              lambda b: [b["issue_date"], b["number"], "Credit note" if b["kind"] == "credit" else "Bill", b.get("credit_of_number") or "",
                         b["client"], b["ref"], b["net_pence"], b["vat_pence"], b["disb_pence"], b["total"], b["unpaid"], b.get("sent_at") or "",
                         b["created_by"] or ""]),
    "payments": ("Payments received", ["Date", "Client", "Matter", "Bill", "How", "From client account", "Amount", "Reference"],
                 lambda p: [p["tx_date"], p["client"] or "", p["ref"] or "", p["bill"] or "", p["method"] or "",
                            "Yes" if p["kind"] == "transfer_in" else "No", p["amount_pence"], p["reference"] or ""]),
    "debtors": ("Who owes us", ["Client", "Matter", "Bill", "Bill date", "Days", "Unpaid"],
                lambda d: [d["client"], d["ref"], d["number"], d["issue_date"], d["days"], d["unpaid"]]),
    "wip": ("Unbilled time", ["Client", "Matter", "Minutes", "Value"], lambda w: [w["client"], w["ref"], w["minutes"], w["value"]]),
    "time": ("Time recorded", ["Person", "Minutes"], lambda t: [t["name"], t["minutes"]]),
    "writeoffs": ("Write-offs", ["Date", "Client", "Matter", "Bill", "Amount", "Reason", "By"],
                  lambda w: [w["on_date"], w["client"], w["ref"], w["bill"], w["amount_pence"], w["reason"], w["written_off_by"]]),
    "client_money": ("Client money held", ["Client", "Matter", "Held"], lambda c: [c["client"], c["ref"], c["held"]]),
    "quiet": ("Open files with no work for 30 days", ["Client", "Matter", "Description", "Person acting", "Last worked on", "Days", "Next key date"],
              lambda q: [q["client"], q["ref"], q["title"], q["person"] or "", q["last_work"], q["days"], q["next_date"] or ""]),
    "over_estimate": ("Near or over the fee estimate", ["Client", "Matter", "Person acting", "Estimate", "Value", "Per cent used"],
                      lambda o: [o["client"], o["ref"], o["person"] or "", o["estimate"], o["value"], o["used"]]),
}
_MONEY_COLS = {"Fees", "VAT", "Disbursements", "Total", "Unpaid now", "Amount", "Unpaid", "Value", "Held", "Estimate"}


@app.get("/api/report-subs")
def report_sub(u=Depends(admin)):
    s = digests.sub(u["id"])
    return {"every": s["every"], "email": bool(s["email"]), "choices": digests.EVERY, "can_email": bool(mailsync.mailbox_for(u["id"]))}


@app.post("/api/report-subs")
def save_report_sub(body: dict, u=Depends(admin)):
    digests.save(u["id"], str(body.get("every") or ""), bool(body.get("email")))
    db.audit(u["username"], "report_schedule", None, f"{body.get('every') or 'off'}{' + email to self' if body.get('email') else ''}")
    return report_sub(u)


@app.get("/api/digest")
def digest_due(u=Depends(user)):
    return {"due": digests.due(u)}


@app.post("/api/digest/seen")
def digest_seen(body: dict, u=Depends(user)):
    digests.put_away(u["id"], str(body.get("start") or ""))
    return {"ok": True}


@app.get("/api/reports/export")
def report_csv(what: str, start: str = "", end: str = "", u=Depends(admin)):
    """One report as a spreadsheet (CSV opens in Excel). Money in pounds."""
    import csv
    if what not in REPORT_CSV:
        raise HTTPException(404, "Unknown report")
    r = reports(start, end, u)
    title, head, row = REPORT_CSV[what]
    data = {"wip": r["wip_matters"], "time": r["time_people"], "client_money": r["client_money"]}.get(what, r.get(what))
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(head)
    for x in data:
        vals = row(x)
        w.writerow([f"{v / 100:.2f}" if h in _MONEY_COLS and isinstance(v, int) else
                    ("'" + v if isinstance(v, str) and v[:1] in ("=", "+", "-", "@") else v) for h, v in zip(head, vals)])
    db.audit(u["username"], "report_downloaded", None, f"{title} {r['start']} to {r['end']}")
    name = f"{title} {r['start']} to {r['end']}.csv"
    return Response("\ufeff" + buf.getvalue(), media_type="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="{name}"', "Cache-Control": "no-store"})


# ---------------- accounts ----------------

class MoneyIn(BaseModel):
    kind: str
    amount: float
    tx_date: str
    description: str = ""
    payee: str = ""
    reference: str = ""
    invoice_id: int | None = None
    method: str = ""
    bank_id: int | None = None
    to_matter_id: int | None = None
    cleared: bool = False        # the person checked with the bank that a recent cheque has cleared


@app.post("/api/matters/{mid}/money")
def record_money(mid: int, body: MoneyIn, u=Depends(user)):
    matter_or_404(mid)
    pence = round(body.amount * 100)
    try:
        if accounts.needs_approval(body.kind, pence):
            if body.to_matter_id:
                matter_or_404(body.to_matter_id)
            accounts.record(body.kind, mid, pence, body.tx_date, body.description, u["name"], body.payee, body.reference,
                            body.invoice_id, body.method, body.bank_id, body.to_matter_id, dry_run=True, cleared=body.cleared)
            rid = accounts.request_payment(body.kind, mid, pence, {k: getattr(body, k) for k in (
                "tx_date", "description", "payee", "reference", "method", "bank_id", "to_matter_id", "cleared")}, u)
            return {"ids": [], "pending": True, "request_id": rid, "over": accounts.approval_over()}
        ids = accounts.record(body.kind, mid, pence, body.tx_date, body.description, u["name"],
                              body.payee, body.reference, body.invoice_id, body.method, body.bank_id, body.to_matter_id,
                              cleared=body.cleared)
    except accounts.RuleError as e:
        raise HTTPException(409 if str(e).startswith(accounts.UNCLEARED) else 400, str(e))
    if body.cleared and accounts.uncleared(mid):
        db.audit(u["username"], "cheque_cleared_confirmed", mid, f"said the bank confirmed the cheque cleared before paying out £{pence / 100:,.2f}")
    return {"ids": ids}


@app.get("/api/payment-requests")
def payment_requests(u=Depends(user)):
    rows = access.visible(accounts.pending_requests(), u)
    for r in rows:
        r["can_approve"], r["why_not"] = accounts.can_approve(r, u)
    return rows


class Decision(BaseModel):
    approve: bool
    reason: str = ""


@app.post("/api/payment-requests/{rid}")
def payment_decide(rid: int, body: Decision, u=Depends(user)):
    req = db.one("SELECT matter_id FROM payment_requests WHERE id=?", rid)
    if not req:
        raise HTTPException(404, "Not found")
    matter_or_404(req["matter_id"])
    try:
        return accounts.decide(rid, body.approve, u, body.reason)
    except accounts.RuleError as e:
        raise HTTPException(400, str(e))


class FundsReq(BaseModel):
    amount: float
    reason: str = ""
    due_date: str | None = None


@app.post("/api/matters/{mid}/funds-request")
def request_funds(mid: int, body: FundsReq, u=Depends(user)):
    m = matter_or_404(mid)
    if body.amount <= 0:
        raise HTTPException(400, "Enter the amount to ask for")
    c = db.one("SELECT * FROM clients WHERE id=?", m["client_id"])
    n = db.one("SELECT COUNT(*) AS n FROM funds_requests WHERE matter_id=?", mid)["n"] + 1
    number = f"{m['ref']}-R{n}"
    pdf = practice.funds_request_pdf(m, c, round(body.amount * 100), body.reason, body.due_date or None, number)
    d = store_document(mid, f"Request for funds {number}.pdf", pdf, "application/pdf", u["name"], u["username"])
    db.run("INSERT INTO funds_requests(matter_id, amount_pence, reason, due_date, document_id, requested_by) VALUES (?,?,?,?,?,?)",
           mid, round(body.amount * 100), body.reason, body.due_date or None, d["id"], u["name"])
    return {"document_id": d["id"], "number": number}


@app.get("/api/address")
def address_suggest(q: str = "", u=Depends(user)):
    """Suggestions for an address box (see address.py: only the typed words are sent)."""
    try:
        return address.suggest(q[:120])
    except Exception:
        return {"full": False, "items": [], "offline": True}


@app.get("/api/address/pick")
def address_pick(id: str, typed: str = "", u=Depends(user)):
    try:
        return address.pick(id[:40], typed[:200])
    except Exception:
        raise HTTPException(502, "Couldn't look up that address just now. Type it in instead.")


@app.post("/api/voice/text")
async def voice_text(audio: UploadFile = File(...), u=Depends(user)):
    """Speak instead of typing (e.g. in Find anything). Typed out on this server; nothing leaves it."""
    import tempfile
    from starlette.concurrency import run_in_threadpool
    if not voice.available():
        raise HTTPException(400, "Speaking isn't installed on this server")
    data = await audio.read()
    if len(data) < 2000:
        raise HTTPException(400, "Didn't catch anything. Try again.")
    with tempfile.NamedTemporaryFile(suffix=".webm", delete=False) as f:
        f.write(data)
        path = f.name
    try:
        text = await run_in_threadpool(voice.dictate, path)
    finally:
        os.unlink(path)
    return {"text": text.strip()}


@app.post("/api/voice/fill")
async def voice_fill(audio: UploadFile = File(...), fields: str = Form(...), u=Depends(user)):
    """Speak-to-fill: the recording is typed out on this server, then (if AI is on) sorted into the form's boxes."""
    import json
    import tempfile
    from starlette.concurrency import run_in_threadpool
    if not voice.available():
        raise HTTPException(400, "Speaking into forms isn't installed on this server")
    data = await audio.read()
    if len(data) < 2000:
        raise HTTPException(400, "Didn't catch anything. Hold the button a little longer and speak clearly.")
    with tempfile.NamedTemporaryFile(suffix=".webm", delete=False) as f:
        f.write(data)
        path = f.name
    try:
        text = await run_in_threadpool(voice.dictate, path)
    finally:
        os.unlink(path)
    values = {}
    if text.strip() and ai.available():
        try:
            values = await run_in_threadpool(ai.extract_fields, text, json.loads(fields))
        except Exception:
            values = {}
    db.audit(u["username"], "voice_fill", None, f"{len(values)} fields")
    return {"text": text, "values": values, "ai": ai.available()}


class Reverse(BaseModel):
    reason: str


@app.post("/api/transactions/{tid}/reverse")
def reverse_tx(tid: int, body: Reverse, u=Depends(user)):
    _guard_row("SELECT matter_id AS mid FROM transactions WHERE id=?", tid)
    if not body.reason.strip():
        raise HTTPException(400, "Say why it's being corrected")
    try:
        accounts.reverse(tid, body.reason, u["name"])
    except accounts.RuleError as e:
        raise HTTPException(400, str(e))
    return {"ok": True}


class BankIn(BaseModel):
    name: str
    kind: str
    sort_code: str = ""
    account_no: str = ""
    opening: float = 0
    opening_date: str | None = None


@app.post("/api/accounts/banks")
def add_bank(body: BankIn, u=Depends(admin)):
    if body.kind not in ("client", "office"):
        raise HTTPException(400, "Choose client or office account")
    bid = db.run("INSERT INTO bank_accounts(name, kind, sort_code, account_no, opening_pence, opening_date) VALUES (?,?,?,?,?,?)",
                 body.name, body.kind, body.sort_code, body.account_no[-4:] if body.account_no else "",
                 round(body.opening * 100) if body.kind == "office" else 0, body.opening_date or date.today().isoformat())
    db.audit(u["username"], "bank_account_added", None, body.name)
    return {"id": bid}


@app.get("/api/accounts")
def accounts_overview(all_bills: int = 0, u=Depends(user)):
    banks = db.rows("SELECT * FROM bank_accounts ORDER BY kind, id")
    for b in banks:
        b["balance"] = accounts.cashbook_balance(b["id"])
        b["last_rec"] = db.one("SELECT * FROM reconciliations WHERE bank_account_id=? ORDER BY id DESC LIMIT 1", b["id"])
        b["transactions"] = db.rows("""SELECT t.*, m.ref, c.name AS client FROM transactions t LEFT JOIN matters m ON m.id=t.matter_id
                                       LEFT JOIN clients c ON c.id=m.client_id WHERE t.bank_account_id=? ORDER BY t.tx_date DESC, t.id DESC LIMIT 100""", b["id"])
    bills = db.rows("""SELECT i.*, m.ref, c.name AS client FROM invoices i JOIN matters m ON m.id=i.matter_id
                       JOIN clients c ON c.id=m.client_id ORDER BY i.status='draft' DESC, i.issue_date DESC, i.id DESC""")
    unpaid = accounts.all_unpaid()
    off = {r["iid"]: r["w"] for r in db.rows("SELECT invoice_id AS iid, SUM(amount_pence) AS w FROM bill_writeoffs GROUP BY invoice_id")}
    for i in bills:
        i["unpaid"] = unpaid.get(i["id"], 0)
        i["written_off"] = off.get(i["id"], 0)
        i.pop("lines_json", None)
    bills_count = sum(1 for i in bills if i["status"] == "issued")
    if not all_bills:
        # A busy firm has thousands of bills: send drafts, everything still unpaid and the latest 100.
        # The full record is one click away (all_bills=1) and in Reports.
        n = 0
        keep = []
        for i in bills:
            if i["status"] == "issued":
                n += 1
            if i["status"] != "issued" or i["unpaid"] > 0 or n <= 100:
                keep.append(i)
        bills = keep
    for b in banks:
        _mask_hidden(b["transactions"], u)
    return fast_json({"banks": banks, "ledgers": _mask_hidden(accounts.client_ledgers(), u, "id"), "bills": _mask_hidden(bills, u),
            "reconciliations": db.rows("""SELECT r.*, a.name AS bank FROM reconciliations r JOIN bank_accounts a ON a.id=r.bank_account_id
                                          ORDER BY r.id DESC LIMIT 20"""),
            "due": accounts.reconciliation_due(), "bills_need_approval": billing.approval_needed(), "bills_count": bills_count,
            "to_office": _mask_hidden(accounts.billed_still_held(), u)})


class RecIn(BaseModel):
    bank_id: int
    statement_date: str
    statement_balance: float
    explanation: str = ""


@app.post("/api/accounts/reconcile")
def do_reconcile(body: RecIn, u=Depends(user)):
    return accounts.reconcile(body.bank_id, body.statement_date, round(body.statement_balance * 100), body.explanation, u["name"])


@app.post("/api/accounts/reconciliations/{rid}/signoff")
def sign_off(rid: int, u=Depends(admin)):
    r = db.one("SELECT * FROM reconciliations WHERE id=?", rid)
    if not r:
        raise HTTPException(404)
    if r["difference_pence"] and not (r["explanation"] or "").strip():
        raise HTTPException(400, "This reconciliation doesn't balance. Add an explanation of the difference before signing off.")
    if r["signed_off_at"]:
        raise HTTPException(400, f"Already signed off by {r['signed_off_by']}.")
    others = db.one("SELECT COUNT(*) n FROM users WHERE role='admin' AND name!=?", u["name"])["n"]
    if r["prepared_by"] == u["name"] and others:
        raise HTTPException(400, "Another manager needs to sign this off: it shouldn't be checked by the person who prepared it.")
    db.run("UPDATE reconciliations SET signed_off_by=?, signed_off_at=CURRENT_TIMESTAMP WHERE id=?", u["name"], rid)
    db.audit(u["username"], "reconciliation_signed_off", None, str(rid))
    return {"ok": True}


def _bank_call(fn, *a, **k):
    try:
        return fn(*a, **k)
    except (bankimport.ImportError_, accounts.RuleError) as e:
        raise HTTPException(400, str(e))


@app.post("/api/accounts/banks/{bid}/statement")
async def import_statement(bid: int, file: UploadFile = File(...), u=Depends(admin)):
    data = await file.read(bankimport.MAX_BYTES + 1)
    return _bank_call(bankimport.import_file, bid, file.filename, data, u)


@app.get("/api/accounts/banks/{bid}/lines")
def statement_lines(bid: int, show: str = "open", u=Depends(admin)):
    b = db.one("SELECT * FROM bank_accounts WHERE id=?", bid)
    if not b:
        raise HTTPException(404, "Not found")
    last = bankimport.latest(bid)
    if last:
        last["cashbook_pence"] = accounts.cashbook_balance(bid, last["last_date"])
    return {"bank": b, "lines": bankimport.lines(bid, show), "latest": last,
            "counts": {r["status"]: r["n"] for r in db.rows("SELECT status, COUNT(*) n FROM statement_lines WHERE bank_account_id=? GROUP BY status", bid)}}


@app.post("/api/accounts/banks/{bid}/match")
def rematch_statement(bid: int, u=Depends(admin)):
    return _bank_call(bankimport.match, bid)


@app.post("/api/bank-lines/{lid}/record")
def record_statement_line(lid: int, body: dict, u=Depends(admin)):
    return _bank_call(bankimport.record_line, lid, body.get("kind") or "", body.get("matter_id") or None,
                      body.get("invoice_id") or None, body.get("description") or "", u)


@app.post("/api/bank-lines/{lid}/ignore")
def ignore_statement_line(lid: int, body: dict, u=Depends(admin)):
    _bank_call(bankimport.ignore_line, lid, body.get("note") or "", u)
    return {"ok": True}


# ---------- official forms filled from the matter ----------

def _form_call(fn, *a, **kw):
    try:
        return fn(*a, **kw)
    except forms.FormError as e:
        raise HTTPException(400, str(e))


@app.get("/api/forms")
def form_library(u=Depends(user)):
    tpls = forms.templates()
    held = {t["code"]: t["id"] for t in tpls if t.get("code")}
    for c, *_ in forms.LIBRARY:          # a copy the firm added by hand counts too ("C100 child arrangements")
        if c not in held:
            hit = next((t["id"] for t in tpls if re.match(re.escape(c) + r"(?![\w-])", t["name"] or "", re.I)), None)
            if hit:
                held[c] = hit
    return {"templates": tpls, "ai": ai.available(),
            "library": [{"code": c, "what": w, "area": a, "url": forms.GOVUK + p, "template_id": held.get(c)} for c, w, a, p in forms.LIBRARY],
            "links": [{"code": c, "what": w, "area": a, "url": url} for c, w, a, url in forms.FORM_LINKS],
            "online": [{"id": o["id"], "name": o["name"], "area": o["area"]} for o in forms.ONLINE]}


@app.post("/api/forms")
async def add_form(file: UploadFile = File(...), name: str = Form(""), source_url: str = Form(""), area: str = Form(""),
                   u=Depends(user)):
    data = await file.read(forms.MAX_FORM_BYTES + 1)
    r = _form_call(forms.add_template, file.filename or "form.pdf", data, u["name"], ai.available(), name, source_url, area)
    db.audit(u["username"], "form_added", None, f"{r['name']}: {r['boxes']} boxes, {r['matched']} matched ({r['mapped_by']})")
    return r


@app.post("/api/forms/official")
def add_official_form(body: dict, u=Depends(user)):
    """One of the usual forms: the server fetches the latest blank from gov.uk the first time anyone needs it."""
    r = _form_call(forms.fetch_official, str(body.get("code") or ""), u["name"], ai.available())
    if r.get("fetched"):
        db.audit(u["username"], "form_added", None, f"{r['name']} from gov.uk: {r['boxes']} boxes, {r['matched']} matched ({r['mapped_by']})")
    return r


@app.post("/api/forms/{tid}/latest")
def latest_form(tid: int, u=Depends(user)):
    r = _form_call(forms.refresh_official, tid, ai.available())
    if r.get("newer"):
        db.audit(u["username"], "form_updated", None, f"form {tid}: newer version from gov.uk")
    return r


@app.patch("/api/forms/{tid}")
def edit_form(tid: int, body: dict, u=Depends(user)):
    _form_call(forms.rename_template, tid, str(body.get("name") or ""), body.get("source_url"), body.get("area"))
    return {"ok": True}


@app.post("/api/forms/{tid}/rework")
def rework_form(tid: int, u=Depends(admin)):
    r = _form_call(forms.remap, tid, ai.available())
    db.audit(u["username"], "form_reworked", None, f"form {tid}: {r['matched']} matched")
    return r


@app.delete("/api/forms/{tid}")
def delete_form(tid: int, u=Depends(admin)):
    t = _form_call(forms.template, tid)
    forms.delete_template(tid)
    db.audit(u["username"], "form_deleted", None, t["name"])
    return {"ok": True}


@app.get("/api/forms/{tid}/blank")
def blank_form(tid: int, u=Depends(user)):
    t = _form_call(forms.template, tid)
    return Response(crypto.load(t["stored_name"]), media_type="application/pdf",
                    headers={"Content-Disposition": _disp("inline", t["filename"] or (t["name"] + ".pdf"))})


@app.get("/api/matters/{mid}/forms")
def matter_forms(mid: int, u=Depends(user)):
    matter_or_404(mid)
    return {"filled": forms.fills(mid)}


@app.get("/api/matters/{mid}/forms/{tid}")
def form_proposal(mid: int, tid: int, client_is: str = "applicant", u=Depends(user)):
    matter_or_404(mid)
    return _form_call(forms.proposal, tid, mid, "respondent" if client_is == "respondent" else "applicant")


@app.post("/api/matters/{mid}/forms/{tid}")
def fill_form(mid: int, tid: int, body: dict, u=Depends(user)):
    m = matter_or_404(mid)
    if m.get("destroyed_at"):
        raise HTTPException(400, "This file has been destroyed")
    client_is = "respondent" if body.get("client_is") == "respondent" else "applicant"
    rows = body.get("rows") if isinstance(body.get("rows"), list) else []
    r = _form_call(forms.save_fill, tid, mid, client_is, rows, u, store_document)
    db.audit(u["username"], "form_filled", mid, f"{r['filename']}: {r['filled']} boxes")
    return r


@app.get("/api/matters/{mid}/answer-sheets/{sid}")
def answer_sheet(mid: int, sid: str, u=Depends(user)):
    matter_or_404(mid)
    return _form_call(forms.sheet, sid, mid)


@app.get("/api/accounts/export")
def export_cashbook(u=Depends(admin)):
    import csv
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["Bank account", "Date", "Matter", "Client", "Type", "Description", "Payee", "Reference", "Bill", "Amount", "Entered by", "Entry id"])
    for t in db.rows("""SELECT t.*, a.name AS bank, m.ref, c.name AS client, i.number AS bill FROM transactions t
                        JOIN bank_accounts a ON a.id=t.bank_account_id LEFT JOIN matters m ON m.id=t.matter_id
                        LEFT JOIN clients c ON c.id=m.client_id LEFT JOIN invoices i ON i.id=t.invoice_id ORDER BY a.id, t.tx_date, t.id"""):
        w.writerow([t["bank"], t["tx_date"], t["ref"] or "", t["client"] or "", t["kind"], t["description"] or "", t["payee"] or "",
                    t["reference"] or "", t["bill"] or "", f"{t['amount_pence'] / 100:.2f}", t["created_by"], t["id"]])
    db.audit(u["username"], "accounts_exported")
    return Response(buf.getvalue(), media_type="text/csv",
                    headers={"Content-Disposition": _disp("attachment", f'vellum-cashbook-{date.today().isoformat()}.csv')})


# ---------------- bundles ----------------

class BundleIn(BaseModel):
    name: str
    preset: str
    hearing_date: str | None = None


@app.get("/api/bundle-presets")
def presets(u=Depends(user)):
    return {k: {"label": v["label"], "sections": v["sections"]} for k, v in bundles.PRESETS.items()}


@app.post("/api/matters/{mid}/bundles")
def create_bundle(mid: int, body: BundleIn, u=Depends(user)):
    matter_or_404(mid)
    if body.preset not in bundles.PRESETS:
        raise HTTPException(400, "Unknown bundle type")
    bid = db.run("INSERT INTO bundles(matter_id, name, preset, hearing_date) VALUES (?,?,?,?)",
                 mid, body.name, body.preset, body.hearing_date)
    for i, (letter, title) in enumerate(bundles.PRESETS[body.preset]["sections"]):
        db.run("INSERT INTO bundle_sections(bundle_id, letter, title, position) VALUES (?,?,?,?)", bid, letter, title, i)
    db.audit(u["username"], "bundle_created", mid, body.name)
    return {"id": bid}


def _bundle_access(bid: int):
    b = db.one("SELECT matter_id FROM bundles WHERE id=?", bid)
    if b and not access.allowed(b["matter_id"], access.current()):
        raise HTTPException(403, access.MESSAGE)


def _bundle_state(bid: int):
    b = db.one("SELECT * FROM bundles WHERE id=?", bid)
    if not b:
        raise HTTPException(404, "Bundle not found")
    _bundle_access(bid)
    secs = db.rows("SELECT * FROM bundle_sections WHERE bundle_id=? ORDER BY position", bid)
    for s in secs:
        s["items"] = db.rows("""SELECT bi.*, d.filename, d.pages, d.sensitive FROM bundle_items bi
                                JOIN documents d ON d.id=bi.document_id WHERE section_id=? ORDER BY position""", s["id"])
    b["sections"] = secs
    b["preset_label"] = bundles.PRESETS[b["preset"]]["label"]
    return b


@app.get("/api/bundles/{bid}")
def get_bundle(bid: int, u=Depends(user)):
    _bundle_access(bid)
    return _bundle_state(bid)


def _renumber(section_id: int, ordered_ids: list[int]):
    for i, iid in enumerate(ordered_ids):
        db.run("UPDATE bundle_items SET position=?, section_id=? WHERE id=?", i, section_id, iid)


def _ids(section_id):
    return [r["id"] for r in db.rows("SELECT id FROM bundle_items WHERE section_id=? ORDER BY position", section_id)]


def _clean_label(filename):
    base = filename.rsplit(".", 1)[0]
    return re.sub(r"_+", " ", base).strip()


def _add_item(section_id: int, doc: dict, where="end"):
    iid = db.run("INSERT INTO bundle_items(section_id, document_id, label, position) VALUES (?,?,?,?)",
                 section_id, doc["id"], _clean_label(doc["filename"]), 10_000)
    ids = [i for i in _ids(section_id) if i != iid]
    _renumber(section_id, [iid] + ids if where == "top" else ids + [iid])
    return iid


class ItemIn(BaseModel):
    document_id: int
    section_id: int
    where: str = "end"


def _belongs(bid: int, section_id: int, item_ids: list[int] = (), document_id: int | None = None):
    """The section and items must be this bundle's, and a document must be on this bundle's own matter."""
    b = db.one("SELECT matter_id FROM bundles WHERE id=?", bid)
    if not b or not db.one("SELECT 1 FROM bundle_sections WHERE id=? AND bundle_id=?", section_id, bid):
        raise HTTPException(400, "That section isn't part of this bundle")
    if item_ids:
        mine = {r["id"] for r in db.rows("SELECT i.id FROM bundle_items i JOIN bundle_sections s ON s.id=i.section_id WHERE s.bundle_id=?", bid)}
        if not set(item_ids) <= mine:
            raise HTTPException(400, "Those items aren't all in this bundle")
    if document_id is not None and not db.one("SELECT 1 FROM documents WHERE id=? AND matter_id=? AND deleted_at IS NULL", document_id, b["matter_id"]):
        raise HTTPException(400, "Only documents on this matter can go in its bundle")


@app.post("/api/bundles/{bid}/items")
def add_item(bid: int, body: ItemIn, u=Depends(user)):
    _bundle_access(bid)
    _bundle_state(bid)
    _belongs(bid, body.section_id, document_id=body.document_id)
    return {"id": _add_item(body.section_id, _doc(body.document_id), body.where)}


@app.patch("/api/bundle-items/{iid}")
def update_item(iid: int, body: dict, u=Depends(user)):
    _guard_row("SELECT b.matter_id AS mid FROM bundle_items i JOIN bundle_sections s ON s.id=i.section_id JOIN bundles b ON b.id=s.bundle_id WHERE i.id=?", iid)
    sets = {k: v for k, v in body.items() if k in {"label", "doc_date"}}
    if sets:
        db.run(f"UPDATE bundle_items SET {', '.join(k + '=?' for k in sets)} WHERE id=?", *sets.values(), iid)
    return {"ok": True}


@app.delete("/api/bundle-items/{iid}")
def delete_item(iid: int, u=Depends(user)):
    _guard_row("SELECT b.matter_id AS mid FROM bundle_items i JOIN bundle_sections s ON s.id=i.section_id JOIN bundles b ON b.id=s.bundle_id WHERE i.id=?", iid)
    it = db.one("SELECT * FROM bundle_items WHERE id=?", iid)
    db.run("DELETE FROM bundle_items WHERE id=?", iid)
    if it:
        _renumber(it["section_id"], _ids(it["section_id"]))
    return {"ok": True}


class Reorder(BaseModel):
    section_id: int
    item_ids: list[int]


@app.post("/api/bundles/{bid}/reorder")
def reorder(bid: int, body: Reorder, u=Depends(user)):
    _bundle_access(bid)
    _belongs(bid, body.section_id, body.item_ids)
    _renumber(body.section_id, body.item_ids)
    return {"ok": True}


@app.patch("/api/bundle-sections/{sid}")
def rename_section(sid: int, body: dict, u=Depends(user)):
    _guard_row("SELECT b.matter_id AS mid FROM bundle_sections s JOIN bundles b ON b.id=s.bundle_id WHERE s.id=?", sid)
    if body.get("title"):
        db.run("UPDATE bundle_sections SET title=? WHERE id=?", body["title"], sid)
    return {"ok": True}


class Command(BaseModel):
    text: str


@app.post("/api/bundles/{bid}/command")
def command(bid: int, body: Command, u=Depends(user)):
    _bundle_access(bid)
    b = _bundle_state(bid)
    docs = db.rows("SELECT * FROM documents WHERE matter_id=?", b["matter_id"])
    items = [dict(i, section_id=s["id"]) for s in b["sections"] for i in s["items"]]
    try:
        a = commands.parse(body.text, b["sections"], docs, items)
    except ValueError as e:
        raise HTTPException(400, str(e))
    op = a["op"]
    if op == "add":
        _add_item(a["section"]["id"], a["doc"], a["where"])
        msg = f"Added '{a['doc']['filename']}' to section {a['section']['letter']} ({a['section']['title']})."
    elif op == "move":
        it = a["item"]
        sec = a["section"]["id"] if a["section"] else it["section_id"]
        old = [i for i in _ids(it["section_id"]) if i != it["id"]]
        _renumber(it["section_id"], old)
        ids = [i for i in _ids(sec) if i != it["id"]]
        _renumber(sec, [it["id"]] + ids if a["where"] == "top" else ids + [it["id"]])
        msg = f"Moved '{it['label']}' to the {a['where']}" + (f" of section {a['section']['letter']}." if a["section"] else ".")
    elif op == "move_rel":
        it, ref = a["item"], a["ref"]
        _renumber(it["section_id"], [i for i in _ids(it["section_id"]) if i != it["id"]])
        ids = [i for i in _ids(ref["section_id"]) if i != it["id"]]
        k = ids.index(ref["id"]) + (1 if a["where"] == "after" else 0)
        _renumber(ref["section_id"], ids[:k] + [it["id"]] + ids[k:])
        msg = f"Moved '{it['label']}' {a['where']} '{ref['label']}'."
    elif op == "remove":
        delete_item(a["item"]["id"], u)
        msg = f"Took '{a['item']['label']}' out of the bundle (the document is still saved on the matter)."
    elif op == "rename_section":
        db.run("UPDATE bundle_sections SET title=? WHERE id=?", a["title"], a["section"]["id"])
        msg = f"Section {a['section']['letter']} is now '{a['title']}'."
    db.audit(u["username"], "bundle_command", b["matter_id"], body.text)
    return {"message": msg, "bundle": _bundle_state(bid)}


def _uk(iso):
    if not iso:
        return ""
    try:
        return practice.ukdate(date.fromisoformat(iso), short=True)
    except ValueError:
        return iso


@app.get("/api/bundles/{bid}/pdf")
def bundle_pdf(bid: int, u=Depends(user)):
    _bundle_access(bid)
    b = _bundle_state(bid)
    m = matter_or_404(b["matter_id"])
    c = db.one("SELECT * FROM clients WHERE id=?", m["client_id"])
    sections, not_searchable = [], []
    for s in b["sections"]:
        items = []
        for it in s["items"]:
            d = _doc(it["document_id"])
            try:
                pdf = crypto.load(d["ocr_name"]) if d.get("ocr_name") else \
                    bundles.to_pdf(crypto.load(d["stored_name"]), d["filename"], d["mime"])
            except Exception as e:
                raise HTTPException(400, f"Couldn't convert {d['filename']}: {e}")
            if not d.get("ocr_name") and d.get("ocr_status") != "not needed" and ocr.needs_ocr(pdf):
                not_searchable.append(d["filename"])
            items.append({"label": it["label"], "date": _uk(it["doc_date"]), "pdf": pdf})
        sections.append({"letter": s["letter"], "title": s["title"], "items": items})
    title = f"{c['name']}  -  {m['court_ref'] or m['ref']}"
    subtitle = f"{b['name']}" + (f"  |  Hearing {_uk(b['hearing_date'])}" if b["hearing_date"] else "")
    pdf, report = bundles.build(title, subtitle, b["preset"], sections)
    if not_searchable:
        report["warnings"].append("Not yet searchable (scan reading still running or unavailable): " + ", ".join(not_searchable))
    db.audit(u["username"], "bundle_generated", m["id"], f"{b['name']} {report['total_pages']}pp")
    safe = re.sub(r"[^\w\-]+", "_", f"{m['court_ref'] or m['ref']}_{b['name']}")
    return Response(pdf, media_type="application/pdf", headers={
        "Content-Disposition": _disp("inline", f"{safe}.pdf"),
        "X-Bundle-Report": str(report["total_pages"]) + " pages; " + " | ".join(report["warnings"])})


# ---------------- AI ----------------

class AIReq(BaseModel):
    task: str
    document_ids: list[int] = []
    extra: str = ""
    research: bool = False


def _doc_payload(d: dict) -> dict:
    if voice.is_audio(d["filename"], d["mime"]):
        return {"filename": d["filename"], "text": "(voice recording: see its transcript document)"}
    if d.get("ocr_name"):   # scanned document that has been read: send text, which can be anonymised
        data, name = crypto.load(d["ocr_name"]), "x.pdf"
    else:
        data = crypto.load(d["stored_name"])
        name = d["filename"].lower()
    return _payload_bytes(d["filename"], name, d["mime"], data)


def _payload_bytes(filename: str, name: str, mime: str | None, data: bytes) -> dict:
    d = {"filename": filename, "mime": mime}
    if name.endswith(".pdf"):
        from pypdf import PdfReader
        text = "\n".join((p.extract_text() or "") for p in PdfReader(io.BytesIO(data)).pages)
        if len(text.strip()) < 50:      # scanned: send the PDF itself so Claude can read it
            return {"filename": d["filename"], "pdf": data}
        return {"filename": d["filename"], "text": text}
    if name.endswith(".docx"):
        import docx
        doc = docx.Document(io.BytesIO(data))
        parts = [p.text for p in doc.paragraphs]
        for t in doc.tables:
            parts.append("")
            for row in t.rows:
                parts.append(" | ".join(c.text.strip() for c in row.cells))
        return {"filename": d["filename"], "text": "\n".join(parts)}
    if (d["mime"] or "").startswith("image/"):
        return {"filename": d["filename"], "image": (data, d["mime"])}
    if name.endswith((".eml", ".msg")):
        e = emails.parse_msg(data) if name.endswith(".msg") else emails.parse_eml(data)
        return {"filename": d["filename"], "text": f"From: {e['from']}\nTo: {e['to']}\nDate: {e['date']}\nSubject: {e['subject']}\n\n{e['text']}"}
    return {"filename": d["filename"], "text": data.decode("utf-8", "replace")}


def _matter_record(mid: int) -> str:
    """Everything Vellum knows about a matter apart from the documents, for the whole-matter summary."""
    m = get_matter(mid, u=None)
    c = m["client"]
    out = [f"<matter_record>\nRef {m['ref']}. {m['title']} ({m.get('matter_type') or m['area']}). Status {m['status']}. "
           f"Opened {m['created_at'][:10]}. Fee earner {m.get('fee_earner') or ''}. Court/tribunal {m.get('forum') or ''} {m.get('court_ref') or ''}. "
           f"Next date {m.get('next_date') or 'none'} {m.get('next_date_note') or ''}."
           + (f" The next application (or appeal) is planned to be made on {m['apply_on']}." if m.get("apply_on") else ""),
           f"Client nationality {c.get('nationality') or ''}, language {c.get('language') or ''}."]
    raw = db.one("SELECT notes FROM matters WHERE id=?", mid)["notes"]
    if raw:
        out.append("Matter notes: " + raw)
    for n in m["notes"]:
        if n["kind"] != "ai_draft":
            out.append(f"Note {n['created_at'][:10]} by {n['created_by']}: {n['title']}: {n['body'][:2000]}")
    for t in m["tasks"]:
        out.append(f"Task {'done' if t['done'] else 'open'}: {t['title']} due {t.get('due_date') or '-'} ({t.get('assigned_to') or ''})")
    out.append(f"Money: billed £{m['billed'] / 100:,.2f}, paid £{m['paid'] / 100:,.2f}, owed £{m['owed'] / 100:,.2f}, "
               f"client money held £{m['client_money'] / 100:,.2f}.")
    for i in m["invoices"]:
        out.append(f"Bill {i['number']} {i['issue_date']}: £{(i['net_pence'] + i['vat_pence'] + i['disb_pence']) / 100:,.2f}, unpaid £{i['unpaid'] / 100:,.2f}")
    for t in m["transactions"]:
        out.append(f"{t['tx_date']} {t['account']} account: {t['description'] or t['kind']} £{t['amount_pence'] / 100:,.2f}")
    mins = sum(t["minutes"] for t in m["time"])
    out.append(f"Time recorded: {mins // 60}h {mins % 60}m.")
    pr = m.get("progress") or {}
    if pr.get("stage"):
        out.append(f"Stage: {pr['stage']} (stages: {' > '.join(pr['stages'])}). Last update to the client: {pr.get('last_update_at') or 'none recorded'}.")
    for n in pr.get("needs", []):
        out.append(f"Asked the client for: {n['item']} ({'received ' + n['received_at'] if n['received_at'] else 'still outstanding, asked ' + (n['requested_at'] or '') + (', chased ' + str(n['chase_count']) + ' times' if n['chase_count'] else '')})")
    return "\n".join(out) + "\n</matter_record>"


TASK_TITLES = {"cover_letter": "Draft cover letter", "bank_statements": "Bank statement breakdown",
               "complaint_response": "Complaint: allegations and draft response",
               "matter_summary": "Summary of the whole matter", "summarise": "Summary", "email": "Draft email", "translate": "Translation",
               "refusal_review": "Refusal letter review", "skeleton": "Draft skeleton argument",
               "ask": "Question", "research": "Country research", "chronology": "Chronology", "evidence_table": "Evidence table"}
EVIDENCE_COLUMNS = ("Type of document | Date or period | Name on it | Employer, bank or issuer | Gross pay | Net pay | "
                    "Paid into the bank (date and amount) | Closing balance")


@app.post("/api/matters/{mid}/ai")
def run_ai(mid: int, body: AIReq, u=Depends(user)):
    m = matter_or_404(mid)
    client = db.one("SELECT * FROM clients WHERE id=?", m["client_id"])
    docs = [_doc(i) for i in body.document_ids]
    if any(d["matter_id"] != mid for d in docs):
        raise HTTPException(400, "Document belongs to another matter")
    task = body.task
    extra = body.extra
    if task == "evidence_table":
        extra = (extra.strip() or EVIDENCE_COLUMNS)
    if task in ("matter_summary", "cover_letter", "complaint_response", "chronology"):
        extra = _matter_record(mid) + ("\n\n" + extra if extra else "")
    whole_file = task == "matter_summary" or (task in ("chronology", "evidence_table") and not docs)
    if whole_file:      # the file's own documents (not deleted ones, nor the AI's own drafts), kept to the case summary's size
        docs = [d for d in db.rows("SELECT * FROM documents WHERE matter_id=? AND deleted_at IS NULL ORDER BY uploaded_at", mid)
                if not voice.is_audio(d["filename"], d["mime"]) and not ai.ai_made(d.get("uploaded_by"))][-60:]
    if task == "research":
        task = ("Research the country information questions below using the search tool, preferring "
                "Home Office CPIN/country policy notes, UK country guidance (CG) cases, UNHCR, EUAA and "
                "reputable NGO reports. For each question give a short answer, quotes with the source name, "
                "date and URL, and note if the information is more than two years old.")
    db.audit(u["username"], "ai_request", mid, f"{body.task} docs={[d['filename'] for d in docs]}")
    try:
        house = playbook.text_for(m["area"], m.get("matter_type"), with_examples=False)
        house += playbook.example_excerpts({"cover_letter": "Letter to", "email": "Email", "complaint_response": "Letter to client"}
                                           .get(body.task, ""))
        res = ai.run(task, [_doc_payload(d) for d in docs], client, extra,
                     research=body.research or body.task == "research", house=house, area=m["area"],
                     budget=casesummary.TEXT_BUDGET if whole_file else 0)
    except RuntimeError as e:
        raise HTTPException(400, str(e))
    title = TASK_TITLES.get(body.task, "AI") + (": " + ", ".join(d["filename"] for d in docs) if docs else "")
    nid = db.run("INSERT INTO notes(matter_id, kind, title, body, created_by) VALUES (?,?,?,?,?)",
                 mid, "ai_draft", title[:200], res["text"], u["name"] + " (AI draft)")
    if body.task == "summarise" and len(docs) == 1:
        db.run("UPDATE documents SET summary=? WHERE id=?", res["text"][:4000], docs[0]["id"])
    word = None
    if body.task in ("chronology", "evidence_table"):
        # a Word copy in Drafts, with a real table, ready to edit and put in a bundle
        fn = f"{TASK_TITLES[body.task]} {date.today():%d %b %Y}.docx"
        word = store_document(mid, fn, assistant.md_to_docx(res["text"]),
                              "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                              u["name"] + " (AI draft)", u["username"], "Drafts")
    return {**res, "note_id": nid, "word_id": word["id"] if word else None}


class NoteIn(BaseModel):
    title: str
    body: str
    kind: str = "note"


@app.post("/api/matters/{mid}/notes")
def add_note(mid: int, body: NoteIn, u=Depends(user)):
    matter_or_404(mid)
    nid = db.run("INSERT INTO notes(matter_id, kind, title, body, created_by) VALUES (?,?,?,?,?)",
                 mid, body.kind, body.title, body.body, u["name"])
    db.audit(u["username"], "note_added", mid, body.title[:100])
    return {"id": nid}


@app.delete("/api/notes/{nid}")
def del_note(nid: int, u=Depends(user)):
    _guard_row("SELECT matter_id AS mid FROM notes WHERE id=?", nid)
    db.run("DELETE FROM notes WHERE id=?", nid)
    return {"ok": True}


@app.get("/api/matters/{mid}/audit")
def matter_audit(mid: int, u=Depends(user)):
    matter_or_404(mid)
    # people by name, as staff know them (the log itself keeps the sign-in name)
    return db.rows("""SELECT a.id, a.at, a.action, a.matter_id, a.detail, COALESCE(u.name, a.username) AS username,
                             a.username AS login FROM audit a
                      LEFT JOIN users u ON u.username=a.username WHERE a.matter_id=? ORDER BY a.id DESC LIMIT 200""", mid)


# ---------- compare two documents (like a Word redline; no AI) ----------

def _plain_text(d) -> str:
    p = _doc_payload(d)
    t = p.get("text") or ""
    if not t.strip():   # scans: use the text the OCR found for search
        r = db.one("SELECT body FROM doc_text WHERE document_id=?", d["id"])
        t = (r or {}).get("body") or ""
    return t


@app.get("/api/documents/{a}/compare/{b}")
def compare_documents(a: int, b: int, u=Depends(user)):
    """What changed from document a (older) to document b (newer), word by word, paragraph by paragraph."""
    import difflib
    da, dbb = _doc(a), _doc(b)
    ta, tb = _plain_text(da), _plain_text(dbb)
    if not ta.strip() or not tb.strip():
        raise HTTPException(400, "One of these documents has no readable text yet (a scan still being read, or a picture).")
    pa = [x.strip() for x in re.split(r"\n\s*\n|\n", ta) if x.strip()]
    pb = [x.strip() for x in re.split(r"\n\s*\n|\n", tb) if x.strip()]
    out, added, removed = [], 0, 0
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, pa, pb, autojunk=False).get_opcodes():
        if op == "equal":
            out += [{"same": p} for p in pa[i1:i2]]
        elif op == "delete":
            out += [{"del": p} for p in pa[i1:i2]]; removed += i2 - i1
        elif op == "insert":
            out += [{"ins": p} for p in pb[j1:j2]]; added += j2 - j1
        else:   # changed paragraphs: pair each old one with a similar new one (word-level changes); the rest are taken out or added
            olds, news, j = pa[i1:i2], pb[j1:j2], 0
            def sim(x, y):
                sm = difflib.SequenceMatcher(None, x, y, autojunk=False)
                return sm.ratio() if sm.quick_ratio() >= 0.5 else 0
            for o in olds:
                hit = next((k for k in range(j, min(j + 6, len(news))) if sim(o, news[k]) >= 0.5), None)
                if hit is None:
                    out.append({"del": o}); removed += 1
                    continue
                for n in news[j:hit]:
                    out.append({"ins": n}); added += 1
                wa, wb = o.split(), news[hit].split()
                parts = []
                for op2, x1, x2, y1, y2 in difflib.SequenceMatcher(None, wa, wb, autojunk=False).get_opcodes():
                    if op2 == "equal":
                        parts.append(["=", " ".join(wa[x1:x2])])
                    else:
                        if x2 > x1:
                            parts.append(["-", " ".join(wa[x1:x2])])
                        if y2 > y1:
                            parts.append(["+", " ".join(wb[y1:y2])])
                out.append({"words": parts})
                j = hit + 1
            for n in news[j:]:
                out.append({"ins": n}); added += 1
    db.audit(u["username"], "compared", dbb["matter_id"], f"{da['filename']} -> {dbb['filename']}")
    return {"old": da["filename"], "new": dbb["filename"], "paragraphs": out[:4000],
            "changed": sum(1 for x in out if "same" not in x), "same": sum(1 for x in out if "same" in x)}


# ---------------- to-do lists ----------------

@app.get("/api/todo")
def todo(who: str = "", u=Depends(user)):
    """Someone's to-do list: their own tasks, and unassigned tasks on matters they run."""
    name = who if (who and u["role"] == "admin") else u["name"]
    rows = db.rows("""SELECT t.*, m.ref, m.title AS matter_title, m.area, c.name AS client, d.filename AS source_name
                      FROM tasks t LEFT JOIN matters m ON m.id=t.matter_id LEFT JOIN clients c ON c.id=m.client_id
                      LEFT JOIN documents d ON d.id=t.source_doc_id
                      WHERE t.done=0 AND COALESCE(t.dismissed,0)=0 AND (t.assigned_to=? OR ((t.assigned_to IS NULL OR t.assigned_to='')
                        AND (m.id IS NULL OR m.person_responsible=? OR m.person_acting=? OR m.person_assisting=? OR m.fee_earner=?)))
                      ORDER BY t.due_date IS NULL, t.due_date, t.urgent DESC, t.id""", name, name, name, name, name)
    done = db.rows("""SELECT t.*, m.ref, m.title AS matter_title, c.name AS client FROM tasks t LEFT JOIN matters m ON m.id=t.matter_id
                      LEFT JOIN clients c ON c.id=m.client_id WHERE t.done=1 AND t.assigned_to=? AND t.done_at>=?
                      ORDER BY t.done_at DESC, t.id DESC LIMIT 60""", name, (date.today() - timedelta(days=14)).isoformat())
    rows, done = access.visible(rows, u), access.visible(done, u)
    return {"who": name, "tasks": rows, "done": done, "people": [r["name"] for r in db.rows("SELECT name FROM users ORDER BY name")]}


@app.get("/api/todo/count")
def todo_count(u=Depends(user)):
    # the same number as the "Today" list on the to-do page: due today or late
    r = db.one("""SELECT COUNT(*) AS n FROM tasks t LEFT JOIN matters m ON m.id=t.matter_id
                  WHERE t.done=0 AND COALESCE(t.dismissed,0)=0 AND (t.assigned_to=? OR ((t.assigned_to IS NULL OR t.assigned_to='')
                    AND (m.person_responsible=? OR m.person_acting=? OR m.fee_earner=?)))
                    AND t.due_date IS NOT NULL AND t.due_date<=?""", u["name"], u["name"], u["name"], u["name"], date.today().isoformat())
    return {"count": r["n"]}


class QuickTask(BaseModel):
    title: str
    matter_id: int | None = None
    due_date: str | None = None
    assigned_to: str | None = None
    kind: str | None = None
    urgent: bool = False


@app.post("/api/tasks")
def quick_task(body: QuickTask, u=Depends(user)):
    if not body.title.strip():
        raise HTTPException(400, "What needs doing?")
    if body.matter_id:
        matter_or_404(body.matter_id)
    tid = db.run("INSERT INTO tasks(matter_id, title, due_date, assigned_to, created_by, kind, urgent) VALUES (?,?,?,?,?,?,?)",
                 body.matter_id, body.title.strip()[:200], body.due_date or None, body.assigned_to or u["name"], u["name"],
                 body.kind if body.kind in ("deadline", "hearing", "appointment") else None, 1 if body.urgent else 0)
    db.audit(u["username"], "task_added", body.matter_id, body.title[:100])
    return {"id": tid}


@app.post("/api/tasks/{tid}/dismiss")
def dismiss_task(tid: int, u=Depends(user)):
    _guard_row("SELECT matter_id AS mid FROM tasks WHERE id=?", tid)
    """A date Vellum found that isn't really a task."""
    t = db.one("SELECT * FROM tasks WHERE id=?", tid)
    if not t:
        raise HTTPException(404)
    db.run("UPDATE tasks SET dismissed=1, done=1 WHERE id=?", tid)
    db.audit(u["username"], "task_dismissed", t["matter_id"], t["title"][:100])
    return {"ok": True}


@app.post("/api/documents/{did}/find-dates")
def find_dates(did: int, u=Depends(user)):
    _doc(did)
    if not ai.available():
        raise HTTPException(400, "AI is switched off: add the Claude key in Settings.")
    db.run("UPDATE documents SET dates_checked=0 WHERE id=?", did)
    added = deadlines.scan(did, auto=False)
    return {"added": len(added)}


# ---------------- time from the file ----------------

TIME_PROMPT = """You are helping a UK solicitor record time retrospectively on a {area} matter, in 6-minute units.
For each item below (documents, emails, WhatsApp chats, notes on the file), estimate the time a competent
solicitor would reasonably have spent on it: reading and considering what came in, or drafting/preparing what
went out (emails out and letters out include drafting time; forms include completing them). Be realistic and
fair: a short routine email in is about 3-6 minutes, a short email out 6, a detailed letter out 30-60, a long
witness statement several hours; reading scales with length. Don't count the same work twice (e.g. a PDF that is
just an attachment of an email already counted only needs reading time). Give minutes (not units) and a short
description of the work in the style of a time ledger, e.g. "Perused letter from Home Office" or "Drafted
email to client re bank statements"."""

TIME_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["items"], "properties": {"items": {
    "type": "array", "items": {"type": "object", "additionalProperties": False, "required": ["ref", "minutes", "description"],
                               "properties": {"ref": {"type": "string"}, "minutes": {"type": "integer"},
                                              "description": {"type": "string"}}}}}}


class TimeEstimateIn(BaseModel):
    document_ids: list[int] = []
    since: str | None = None
    until: str | None = None


@app.post("/api/matters/{mid}/time-estimate")
def time_estimate(mid: int, body: TimeEstimateIn, u=Depends(user)):
    import json as _json, math
    import anthropic
    m = matter_or_404(mid)
    if not ai.available():
        raise HTTPException(400, "AI is switched off: add the Claude key in Settings.")
    client = db.one("SELECT * FROM clients WHERE id=?", m["client_id"])
    docs = db.rows("SELECT * FROM documents WHERE matter_id=? AND deleted_at IS NULL ORDER BY uploaded_at", mid)
    if body.document_ids:
        docs = [d for d in docs if d["id"] in body.document_ids]
    if body.since:
        docs = [d for d in docs if d["uploaded_at"][:10] >= body.since]
    if body.until:
        docs = [d for d in docs if d["uploaded_at"][:10] <= body.until]
    docs = [d for d in docs if not ai.ai_made(d["uploaded_by"]) and not (d["uploaded_by"] or "").startswith(("Vellum", "Casebook"))]
    notes = [n for n in db.rows("SELECT * FROM notes WHERE matter_id=? AND kind != 'ai_draft' ORDER BY created_at", mid)
             if not body.document_ids and (not body.since or n["created_at"][:10] >= body.since)
             and (not body.until or n["created_at"][:10] <= body.until)]
    done = {r["source"] for r in db.rows("SELECT source FROM time_entries WHERE matter_id=? AND source IS NOT NULL", mid)}
    items, lines = [], []
    for d in docs[:150]:
        text = search.extract_text(d) if not voice.is_audio(d["filename"], d["mime"]) else ""
        key = f"doc:{d['id']}"
        items.append({"key": key, "date": d["uploaded_at"][:10], "name": d["filename"], "done": key in done})
        lines.append(f'<item ref="{key}" date="{d["uploaded_at"][:10]}" name="{d["filename"]}" pages="{d.get("pages") or ""}" '
                     f'words="{len(text.split())}">\n{ai.redact(text[:1200], client)}\n</item>')
    for n in notes[:60]:
        key = f"note:{n['id']}"
        items.append({"key": key, "date": n["created_at"][:10], "name": n["title"], "done": key in done})
        lines.append(f'<item ref="{key}" date="{n["created_at"][:10]}" name="File note: {n["title"]}" words="{len((n["body"] or "").split())}">\n'
                     f'{ai.redact((n["body"] or "")[:800], client)}\n</item>')
    if not items:
        return {"items": [], "rate": user_rate(u["name"]) / 100, "cost_gbp": 0}
    msg = anthropic.Anthropic().messages.create(      # estimating minutes: the fast model does this as well, at a twentieth of the price
        model=ai.FAST_MODEL, max_tokens=16000,
        output_config={"effort": "medium", "format": {"type": "json_schema", "schema": TIME_SCHEMA}},
        messages=[{"role": "user", "content": TIME_PROMPT.format(area=m["area"]) + "\n\n" + "\n".join(lines)}])
    if msg.stop_reason == "refusal":
        raise HTTPException(400, "The AI declined this. Please estimate by hand.")
    est = {e["ref"]: e for e in _json.loads("".join(b.text for b in msg.content if getattr(b, "type", "") == "text")).get("items", [])}
    out = []
    for it in items:
        e = est.get(it["key"])
        if not e:
            continue
        mins = max(1, int(e["minutes"]))
        out.append({**it, "minutes": mins, "units": max(1, math.ceil(mins / 6)), "description": ai.restore(e["description"], client)[:200]})
    db.audit(u["username"], "ai_request", mid, f"time estimate for {len(out)} items")
    return {"items": out, "rate": user_rate(u["name"]) / 100, "cost_gbp": ai.cost_gbp(ai.FAST_MODEL, msg.usage)}


class TimeRows(BaseModel):
    rows: list[dict]
    rate: float


@app.post("/api/matters/{mid}/time-estimate/save")
def time_estimate_save(mid: int, body: TimeRows, u=Depends(user)):
    matter_or_404(mid)
    n = 0
    for r in body.rows:
        units = int(r.get("units") or 0)
        if units <= 0:
            continue
        db.run("""INSERT INTO time_entries(matter_id, user_name, entry_date, minutes, description, rate_pence, source)
                  VALUES (?,?,?,?,?,?,?)""", mid, u["name"], r.get("date") or date.today().isoformat(), units * 6,
               (r.get("description") or "Work on file")[:300], round(body.rate * 100), r.get("key"))
        n += 1
    db.audit(u["username"], "time_from_file", mid, f"{n} entries")
    return {"saved": n}


# ---------------- a bill for a period: all the work, itemised, for checking ----------------
# Everything done on the matter between two dates: time already recorded, plus each email, letter, document
# and note no one has recorded time for yet, with the units a reasonable solicitor would charge. The person
# checks each line (and can open the document behind it); then one click records the new time, drafts the
# bill with every item and its units, and saves a schedule of work in Word.

PERIOD_STYLE = """
Write each description as a bill line the client will read, in the firm's usual ledger style, naming what the
item was: e.g. "Perusing email from client re payslips", "Email to client re documents needed: drafting and
sending", "Perusing letter from Home Office dated 3 November 2026", "Drafting witness statement",
"Attendance on client by telephone", "Considering court order and diarising dates". Never write a vague line
like "Work done" or "Email"."""


def _guess_units(d: dict | None, n: dict | None) -> tuple[int, str]:
    """Units without the AI: a fair default by kind of item, for the person to adjust."""
    if n:
        words = len((n.get("body") or "").split())
        return max(1, math.ceil(words / 150)), f"File note: {n.get('title') or 'attendance'}"
    name = d["filename"]
    low = name.lower()
    stem = name.rsplit(".", 1)[0]
    if low.startswith("email in"):
        return 1, "Perusing " + stem[6:].strip(" -").replace(" - ", ": ", 1) if len(stem) > 6 else "Perusing email"
    if low.startswith("email out"):
        return 1, "Email " + stem[9:].strip(" -").replace(" - ", ": ", 1) + ": drafting and sending"
    if (d.get("category") or "") in ("Letters", "Drafts") or low.endswith(".docx"):
        return 3, f"Drafting {stem}"
    pages = d.get("pages") or 1
    return max(1, math.ceil(pages / 5)), f"Perusing {stem}"


class PeriodIn(BaseModel):
    start: str
    end: str


@app.post("/api/matters/{mid}/period-work")
def period_work(mid: int, body: PeriodIn, u=Depends(user)):
    import json as _json
    m = matter_or_404(mid)
    start, end = body.start[:10], body.end[:10]
    if not start or not end or start > end:
        raise HTTPException(400, "Choose a start date before the end date.")
    staff = {r["name"] for r in db.rows("SELECT name FROM users")}
    who_of = lambda name: name if name in staff else u["name"]
    items = []
    # time already recorded and not yet billed
    for t in db.rows("""SELECT * FROM time_entries WHERE matter_id=? AND invoice_id IS NULL AND entry_date BETWEEN ? AND ?
                        ORDER BY entry_date, id""", mid, start, end):
        src = t.get("source") or ""
        items.append({"kind": "recorded", "time_id": t["id"], "date": t["entry_date"], "who": t["user_name"],
                      "description": t["description"] or "", "units": max(1, math.ceil(t["minutes"] / 6)),
                      "rate": t["rate_pence"] or user_rate(t["user_name"]),
                      "doc_id": int(src[4:]) if src.startswith("doc:") and src[4:].isdigit() else None})
    # work on the file no one has recorded time for (billed or not)
    covered = {r["source"] for r in db.rows("SELECT source FROM time_entries WHERE matter_id=? AND source IS NOT NULL", mid)}
    docs = [d for d in db.rows("""SELECT * FROM documents WHERE matter_id=? AND deleted_at IS NULL
                                  AND substr(uploaded_at,1,10) BETWEEN ? AND ? ORDER BY uploaded_at""", mid, start, end)
            if f"doc:{d['id']}" not in covered and not ai.ai_made(d["uploaded_by"])
            and not (d["uploaded_by"] or "").startswith(("Vellum", "Casebook"))
            and (d.get("category") or "") != "Bills and accounts"]
    notes = [n for n in db.rows("""SELECT * FROM notes WHERE matter_id=? AND kind != 'ai_draft'
                                   AND substr(created_at,1,10) BETWEEN ? AND ? ORDER BY created_at""", mid, start, end)
             if f"note:{n['id']}" not in covered]
    found = []
    for d in docs[:150]:
        units, desc = _guess_units(d, None)
        found.append({"kind": "found", "key": f"doc:{d['id']}", "date": d["uploaded_at"][:10], "who": who_of(d["uploaded_by"]),
                      "description": desc[:200], "units": units, "doc_id": d["id"], "name": d["filename"],
                      "sensitive": bool(d.get("sensitive")), "_d": d})
    for n in notes[:60]:
        units, desc = _guess_units(None, n)
        found.append({"kind": "found", "key": f"note:{n['id']}", "date": n["created_at"][:10], "who": who_of(n.get("created_by")),
                      "description": desc[:200], "units": units, "doc_id": None, "name": n.get("title") or "File note", "_n": n})
    cost, guessed = 0.0, not ai.available()
    if found and ai.available():
        import anthropic
        client = db.one("SELECT * FROM clients WHERE id=?", m["client_id"])
        lines = []
        for it in found:
            if "_d" in it:
                d = it["_d"]
                text = search.extract_text(d) if not voice.is_audio(d["filename"], d["mime"]) else ""
                lines.append(f'<item ref="{it["key"]}" date="{it["date"]}" name="{ai.redact(d["filename"], client)}" '
                             f'pages="{d.get("pages") or ""}" words="{len(text.split())}">\n{ai.redact(text[:1200], client)}\n</item>')
            else:
                n = it["_n"]
                lines.append(f'<item ref="{it["key"]}" date="{it["date"]}" name="File note: {ai.redact(n.get("title") or "", client)}" '
                             f'words="{len((n.get("body") or "").split())}">\n{ai.redact((n.get("body") or "")[:800], client)}\n</item>')
        try:
            msg = anthropic.Anthropic().messages.create(      # estimating minutes: the fast model
                model=ai.FAST_MODEL, max_tokens=16000,
                output_config={"effort": "medium", "format": {"type": "json_schema", "schema": TIME_SCHEMA}},
                messages=[{"role": "user", "content": TIME_PROMPT.format(area=m["area"]) + PERIOD_STYLE + "\n\n" + "\n".join(lines)}])
            est = {e["ref"]: e for e in _json.loads("".join(b.text for b in msg.content if getattr(b, "type", "") == "text")).get("items", [])}
            for it in found:
                e = est.get(it["key"])
                if e:
                    it["units"] = max(1, math.ceil(max(1, int(e["minutes"])) / 6))
                    it["description"] = ai.restore(e["description"], client)[:200]
            cost = ai.cost_gbp(ai.FAST_MODEL, msg.usage)
            db.audit(u["username"], "ai_request", mid, f"bill for {start} to {end}: {len(found)} items")
        except Exception as e:
            guessed = True                     # the person still gets the list, with fair defaults to adjust
            problems.record("ai", "Bill for a period", "The AI couldn't estimate the time, so Vellum used its usual defaults.", e, u["name"])
    for it in found:
        it.pop("_d", None); it.pop("_n", None)
        it["rate"] = user_rate(it["who"])
    items += found
    items.sort(key=lambda x: (x["date"], 0 if x["kind"] == "recorded" else 1))
    return {"items": items, "start": start, "end": end, "cost_gbp": cost, "guessed": guessed,
            "staff": sorted(staff), "rates": {n: user_rate(n) for n in staff}}


class PeriodBillIn(BaseModel):
    start: str
    end: str
    items: list[dict]
    vat: bool = True
    schedule: bool = True


def _schedule_docx(m: dict, client: dict, start: str, end: str, rows: list[dict]) -> bytes:
    """A schedule of work for the period, in Word, so it can be adjusted or sent with the bill."""
    from docx import Document
    from docx.shared import Pt
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    doc = Document()
    st = doc.styles["Normal"]; st.font.name = "Arial"; st.font.size = Pt(10)
    fmt = lambda v: f"£{v / 100:,.2f}"
    ukd = lambda s: date.fromisoformat(s).strftime("%d/%m/%Y")
    doc.add_heading("Schedule of work", level=1)
    doc.add_paragraph(f"{db.setting('firm_name', '') or ''}\n{client['name']}: {m['title']} ({m['ref']})\n"
                      f"Work from {ukd(start)} to {ukd(end)}, in 6-minute units")
    t = doc.add_table(rows=1, cols=5); t.style = "Table Grid"
    for c, h in zip(t.rows[0].cells, ["Date", "Fee earner", "Work done", "Units", "Value"]):
        c.text = h; c.paragraphs[0].runs[0].bold = True
    per = {}
    for r in rows:
        val = round(r["units"] * 6 / 60 * r["rate"])
        p = per.setdefault(r["who"], {"units": 0, "value": 0, "rate": r["rate"]})
        p["units"] += r["units"]; p["value"] += val
        cells = t.add_row().cells
        for c, v in zip(cells, [ukd(r["date"]), r["who"], r["description"], str(r["units"]), fmt(val)]):
            c.text = v
        for c in cells[3:]:
            c.paragraphs[0].alignment = WD_ALIGN_PARAGRAPH.RIGHT
    doc.add_heading("Summary", level=2)
    s = doc.add_table(rows=1, cols=5); s.style = "Table Grid"
    for c, h in zip(s.rows[0].cells, ["Fee earner", "Units", "Time", "Hourly rate", "Value"]):
        c.text = h; c.paragraphs[0].runs[0].bold = True
    tu = tv = 0
    for who, p in per.items():
        mins = p["units"] * 6
        for c, v in zip(s.add_row().cells, [who, str(p["units"]), f"{mins // 60}h {mins % 60:02d}m", fmt(p["rate"]), fmt(p["value"])]):
            c.text = v
        tu += p["units"]; tv += p["value"]
    cells = s.add_row().cells
    for c, v in zip(cells, ["Total", str(tu), f"{tu * 6 // 60}h {tu * 6 % 60:02d}m", "", fmt(tv)]):
        c.text = v
        if c.paragraphs[0].runs:
            c.paragraphs[0].runs[0].bold = True
    doc.add_paragraph("Values are before VAT.")
    buf = io.BytesIO(); doc.save(buf)
    return buf.getvalue()


@app.post("/api/matters/{mid}/period-bill")
def period_bill(mid: int, body: PeriodBillIn, u=Depends(user)):
    m = matter_or_404(mid)
    start, end = body.start[:10], body.end[:10]
    staff = {r["name"] for r in db.rows("SELECT name FROM users")}
    picked = [it for it in body.items if int(it.get("units") or 0) > 0]
    if not picked:
        raise HTTPException(400, "Tick at least one item to bill.")
    ids, rows = [], []
    with db.write_lock():
        for it in picked:
            units = min(int(it["units"]), 999)
            desc = " ".join(str(it.get("description") or "").split())[:300]
            if not desc:
                raise HTTPException(400, "Every line needs a description of the work.")
            who = it.get("who") if it.get("who") in staff else u["name"]
            day = str(it.get("date") or "")[:10] or date.today().isoformat()
            if it.get("kind") == "recorded":
                t = db.one("SELECT * FROM time_entries WHERE id=? AND matter_id=? AND invoice_id IS NULL", int(it.get("time_id") or 0), mid)
                if not t:
                    raise HTTPException(400, "Some of this time has been billed or changed meanwhile. Gather the work again.")
                db.run("UPDATE time_entries SET minutes=?, description=? WHERE id=?", units * 6, desc, t["id"])
                ids.append(t["id"]); rate = t["rate_pence"] or user_rate(t["user_name"]); who = t["user_name"]
            else:
                key = str(it.get("key") or "")
                if key and db.one("SELECT 1 FROM time_entries WHERE matter_id=? AND source=?", mid, key):
                    raise HTTPException(400, "Some of this work has been recorded meanwhile. Gather the work again.")
                rate = user_rate(who)
                ids.append(db.run("""INSERT INTO time_entries(matter_id, user_name, entry_date, minutes, description, rate_pence, source)
                                     VALUES (?,?,?,?,?,?,?)""", mid, who, day, units * 6, desc, rate, key or None))
            rows.append({"date": day, "who": who, "description": desc, "units": units, "rate": rate})
        inv = _bill_call(billing.draft, mid, u, user_rate, True, 0, "", [], body.vat, ids)
    sched = None
    if body.schedule:
        client = db.one("SELECT * FROM clients WHERE id=?", m["client_id"])
        rows.sort(key=lambda r: r["date"])
        ukd = lambda s: date.fromisoformat(s).strftime("%d %b %Y")
        d = store_document(mid, f"Schedule of work {ukd(start)} to {ukd(end)}.docx", _schedule_docx(m, client, start, end, rows),
                           "application/vnd.openxmlformats-officedocument.wordprocessingml.document", u["name"], u["username"],
                           "Bills and accounts", audit=False)
        search.index_document(d["id"]); sched = d["id"]
    db.audit(u["username"], "period_bill_drafted", mid, f"{start} to {end}: {len(rows)} items")
    return {"id": inv["id"], "schedule_id": sched, "total": (inv["net_pence"] + inv["vat_pence"] + inv["disb_pence"]) / 100}


# ---------------- currency (OANDA) ----------------

@app.get("/api/fx")
def fx(currency: str, amount: float = 1, on: str = "", u=Depends(user)):
    return currency_mod.convert(amount, currency, on or None, u["name"])


class FxIn(BaseModel):
    currency: str
    on: str
    rate: float


@app.post("/api/fx")
def fx_save(body: FxIn, u=Depends(user)):
    try:
        currency_mod.save_rate(body.currency, body.on, body.rate, u["name"])
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"ok": True}


@app.get("/api/calendar/bookings-status")
def bookings_status(u=Depends(user)):
    return {"connected": bool(db.setting("bookings_ics_url")), "error": workspace._BOOK["error"]}


# ---------------- Xero ----------------

@app.get("/api/xero")
def xero_status(request: Request, u=Depends(admin)):
    return {**xero.status(), "redirect_uri": mcpserver.base(request) + "/xero/callback"}


class XeroApp(BaseModel):
    client_id: str
    client_secret: str = ""


@app.post("/api/xero/app")
def xero_app(body: XeroApp, u=Depends(admin)):
    if not body.client_id.strip():
        raise HTTPException(400, "Paste the client id from Xero")
    xero.save_app(body.client_id, body.client_secret)
    db.audit(u["username"], "xero_app_saved")
    return {"ok": True}


@app.get("/api/xero/connect")
def xero_connect(request: Request, u=Depends(admin)):
    if not xero.configured():
        raise HTTPException(400, "Paste the Xero client id and secret first")
    return {"url": xero.connect_url(mcpserver.base(request) + "/xero/callback")}


@app.get("/xero/callback")
def xero_callback(code: str = "", state: str = "", error: str = ""):
    from fastapi.responses import RedirectResponse
    if error or not code:
        return RedirectResponse("/#/accounts?xero=cancelled", 302)
    try:
        xero.finish(code, state)
    except Exception as e:
        return RedirectResponse("/#/accounts?xero=" + urllib.parse.quote(str(e)[:200]), 302)
    db.audit("admin", "xero_connected")
    return RedirectResponse("/#/accounts?xero=connected", 302)


@app.post("/api/xero/disconnect")
def xero_disconnect(u=Depends(admin)):
    xero.disconnect()
    db.audit(u["username"], "xero_disconnected")
    return {"ok": True}


@app.get("/api/xero/accounts")
def xero_accounts(u=Depends(admin)):
    try:
        return xero.accounts_list()
    except Exception as e:
        raise HTTPException(400, str(e))


@app.post("/api/xero/mapping")
def xero_mapping(body: dict, u=Depends(admin)):
    for k, v in body.items():
        if k in xero.MAP_KEYS:
            db.run("INSERT INTO settings(key, value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", k, str(v or ""))
        if k == "xero_since" and v:
            db.run("INSERT INTO settings(key, value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", k, str(v))
    return {"ok": True}


@app.post("/api/xero/sync")
def xero_sync_now(u=Depends(admin)):
    try:
        return xero.sync()
    except Exception as e:
        raise HTTPException(400, str(e))


@app.post("/api/xero/retry/{kind}/{local_id}")
def xero_retry(kind: str, local_id: int, u=Depends(admin)):
    xero.retry(kind, local_id)
    return xero.sync()



# ---------- new matter from the client's documents ----------
@app.post("/api/intake")
async def intake(files: list[UploadFile] = File(...), fields: str = Form(...), u=Depends(user)):
    """Read a folder or a few files the client brought and fill in the new-matter form. Nothing is saved here:
    the files are filed to the matter once it is created."""
    import json
    from starlette.concurrency import run_in_threadpool
    if not ai.available():
        raise HTTPException(400, "Switch AI on (Settings › AI key) to fill a matter from documents")
    docs, skipped, images, scans = [], [], 0, 0
    for f in files[:40]:
        name = (f.filename or "file").replace("\\", "/").split("/")[-1]
        low = name.lower()
        if low.startswith(".") or low in ("thumbs.db", "desktop.ini") or voice.is_audio(low, f.content_type):
            continue
        data = await f.read()
        if len(data) > 20_000_000:
            skipped.append(name); continue
        mime = mimetypes.guess_type(name)[0] or f.content_type or ""
        if not low.endswith((".pdf", ".docx", ".txt", ".md", ".csv", ".eml", ".msg", ".jpg", ".jpeg", ".png", ".gif", ".webp", ".heic")):
            skipped.append(name); continue
        try:
            if mime.startswith("image/") or low.endswith(".heic"):
                from PIL import Image   # phone photos: shrink, and turn into JPEG, so they can be read
                im = Image.open(io.BytesIO(data))
                im.thumbnail((1800, 1800))
                b = io.BytesIO(); im.convert("RGB").save(b, "JPEG", quality=85)
                data, mime = b.getvalue(), "image/jpeg"
            p = _payload_bytes(name, low, mime, data)
        except Exception:
            skipped.append(name); continue
        if p.get("image"):
            if images >= 10:
                skipped.append(name); continue
            images += 1
        if p.get("pdf") is not None:
            if scans >= 6:
                skipped.append(name); continue
            scans += 1
            try:   # scanned PDF: the first 8 pages are plenty for names and references
                from pypdf import PdfReader, PdfWriter
                r = PdfReader(io.BytesIO(data))
                if len(r.pages) > 8:
                    w = PdfWriter()
                    for pg in r.pages[:8]:
                        w.add_page(pg)
                    b = io.BytesIO(); w.write(b); p["pdf"] = b.getvalue()
            except Exception:
                pass
        if p.get("text") is not None and not p["text"].strip() and not p.get("image") and p.get("pdf") is None:
            skipped.append(name); continue
        docs.append(p)
    if not docs:
        raise HTTPException(400, "Vellum couldn't read any of those files. PDFs, Word, photos and emails work best.")
    areas = {k: [t[0] for t in a["types"]] for k, a in practice.MATTER_TYPES.items()}
    try:
        out = await run_in_threadpool(ai.intake, docs, json.loads(fields), areas)
    except Exception as e:
        raise HTTPException(502, f"Couldn't read the documents: {e}")
    db.audit(u["username"], "ai_intake", None, f"{len(docs)} documents read to open a matter")
    return {**out, "read": len(docs), "skipped": skipped}


# ---------- Risk and compliance ----------
def _need(body, *keys):
    for k in keys:
        if not str(body.get(k) or "").strip():
            raise HTTPException(400, "Please fill in: " + k.replace("_", " "))


@app.get("/api/compliance")
def compliance_overview(u=Depends(user)):
    out = {**compliance.overview(), "complaints_all": compliance.complaints(), "undertakings_all": compliance.undertakings()}
    hid = access.hidden(u)
    if hid:
        for k, v in out.items():
            if isinstance(v, list) and v and isinstance(v[0], dict):
                key = "matter_id" if "matter_id" in v[0] else ("id" if "ref" in v[0] else None)
                if key:
                    out[k] = [r for r in v if r.get(key) not in hid]
    return out


@app.get("/api/matters/{mid}/close-check")
def close_check(mid: int, u=Depends(user)):
    matter_or_404(mid)
    return compliance.close_check(mid)


@app.post("/api/matters/{mid}/close")
def close_matter(mid: int, body: dict, u=Depends(user)):
    matter_or_404(mid)
    try:
        out = compliance.close(mid, u["name"], body.get("destroy_after") or "", body.get("note") or "")
    except ValueError as e:
        raise HTTPException(400, str(e))
    link = portal.link_for(mid)
    if link and not link.get("revoked_at"):
        portal.turn_off(mid, u)        # a closed file's portal link stops working
    return out


@app.post("/api/matters/{mid}/reopen")
def reopen_matter(mid: int, u=Depends(user)):
    matter_or_404(mid)
    compliance.reopen(mid, u["name"])
    return {"ok": True}


@app.post("/api/matters/{mid}/destroy")
def destroy_matter(mid: int, body: dict, u=Depends(admin)):
    m = matter_or_404(mid)
    if m["status"] != "Closed" or not m.get("destroy_after") or m["destroy_after"] > date.today().isoformat():
        raise HTTPException(400, "Only closed files past their keep-until date can be destroyed")
    if (body.get("confirm") or "").strip().upper() != m["ref"].upper():
        raise HTTPException(400, f"Type the matter number ({m['ref']}) to confirm")
    compliance.mark_destroyed(mid, u["name"])
    return {"ok": True}


@app.post("/api/complaints")
def add_complaint(body: dict, u=Depends(user)):
    _need(body, "complainant", "received", "summary")
    cid = db.run("INSERT INTO complaints(matter_id, complainant, received, summary, about, handler, created_by) VALUES (?,?,?,?,?,?,?)",
                 body.get("matter_id") or None, body["complainant"], body["received"], body["summary"], body.get("about"),
                 body.get("handler") or u["name"], u["name"])
    db.audit(u["username"], "complaint_logged", body.get("matter_id") or None, body["complainant"])
    return {"id": cid}


@app.post("/api/complaints/{cid}/close")
def close_complaint(cid: int, body: dict, u=Depends(user)):
    _guard_row("SELECT matter_id AS mid FROM complaints WHERE id=?", cid)
    _need(body, "outcome")
    db.run("UPDATE complaints SET status='Closed', outcome=?, closed_at=? WHERE id=?", body["outcome"], date.today().isoformat(), cid)
    db.audit(u["username"], "complaint_closed", None, str(cid))
    return {"ok": True}


@app.post("/api/undertakings")
def add_undertaking(body: dict, u=Depends(user)):
    _need(body, "given_to", "wording", "given_on")
    uid = db.run("INSERT INTO undertakings(matter_id, given_by, given_to, wording, given_on, due, created_by) VALUES (?,?,?,?,?,?,?)",
                 body.get("matter_id") or None, body.get("given_by") or u["name"], body["given_to"], body["wording"], body["given_on"],
                 body.get("due") or None, u["name"])
    if body.get("due") and body.get("matter_id"):
        db.run("INSERT INTO tasks(matter_id, title, due_date, assigned_to, created_by, urgent) VALUES (?,?,?,?,?,1)",
               body["matter_id"], "Undertaking due: " + body["wording"][:80], body["due"], body.get("given_by") or u["name"], u["name"])
    db.audit(u["username"], "undertaking_given", body.get("matter_id") or None, body["given_to"])
    return {"id": uid}


@app.post("/api/undertakings/{uid}/discharge")
def discharge_undertaking(uid: int, u=Depends(user)):
    _guard_row("SELECT matter_id AS mid FROM undertakings WHERE id=?", uid)
    db.run("UPDATE undertakings SET discharged_on=?, discharged_by=? WHERE id=?", date.today().isoformat(), u["name"], uid)
    db.audit(u["username"], "undertaking_discharged", None, str(uid))
    return {"ok": True}


@app.post("/api/clients/{cid}/id-check")
def add_id_check(cid: int, body: dict, u=Depends(user)):
    mids = [r["id"] for r in db.rows("SELECT id FROM matters WHERE client_id=?", cid)]
    if mids and all(not access.allowed(x, u) for x in mids):
        raise HTTPException(403, access.MESSAGE)
    _need(body, "documents", "risk")
    if body["risk"] not in ("Low", "Medium", "High"):
        raise HTTPException(400, "Choose low, medium or high risk")
    pep = body.get("pep") or "No"
    sanctions = body.get("sanctions") or "Not checked"
    if pep not in ("No", "Yes") or sanctions not in ("Not on the list", "Possible match", "Not checked"):
        raise HTTPException(400, "Answer the politically exposed person and sanctions questions")
    risk = body["risk"]
    if pep == "Yes" or sanctions == "Possible match":
        risk = "High"          # enhanced checks and a senior person's sign-off are needed before any work
    db.run("""INSERT INTO id_checks(client_id, matter_id, documents, address_doc, met_in_person, risk, risk_notes, funds_source,
              checked_by, checked_on, pep, sanctions) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
           cid, body.get("matter_id") or None, body["documents"], body.get("address_doc"),
           1 if body.get("met_in_person", True) else 0, risk, body.get("risk_notes"), body.get("funds_source"),
           u["name"], body.get("checked_on") or date.today().isoformat(), pep, sanctions)
    db.audit(u["username"], "id_checked", body.get("matter_id") or None,
             f"client {cid}: {risk} risk" + ("; PEP" if pep == "Yes" else "") + ("; possible sanctions match" if sanctions == "Possible match" else ""))
    return compliance.id_status(cid)


@app.post("/api/matters/{mid}/review")
def add_review(mid: int, body: dict, u=Depends(admin)):
    matter_or_404(mid)
    _need(body, "outcome")
    db.run("INSERT INTO file_reviews(matter_id, reviewer, reviewed_on, outcome, notes, actions) VALUES (?,?,?,?,?,?)",
           mid, u["name"], date.today().isoformat(), body["outcome"], body.get("notes"), body.get("actions"))
    if body.get("actions"):
        m = db.one("SELECT * FROM matters WHERE id=?", mid)
        db.run("INSERT INTO tasks(matter_id, title, assigned_to, created_by, due_date) VALUES (?,?,?,?,?)", mid,
               "From file review: " + body["actions"][:120], m.get("person_acting") or m.get("person_responsible") or m.get("fee_earner"),
               u["name"], (date.today() + timedelta(days=14)).isoformat())
    db.audit(u["username"], "file_reviewed", mid, body["outcome"])
    return {"ok": True}



# ---------------- keeping clients informed: stages, updates, chasers ----------------

def _client_of(m):
    return db.one("SELECT * FROM clients WHERE id=?", m["client_id"])


@app.get("/api/matters/{mid}/progress")
def matter_progress(mid: int, u=Depends(user)):
    m = matter_or_404(mid)
    return {**clientcare.progress(m), "usual": clientcare.usual_needs(m)}


@app.post("/api/matters/{mid}/stage")
def matter_stage(mid: int, body: dict, u=Depends(user)):
    m = matter_or_404(mid)
    stage = (body.get("stage") or "").strip()
    if stage not in clientcare.stage_names(m):
        raise HTTPException(400, "Pick one of this matter's stages")
    added = clientcare.set_stage(mid, stage, u["name"])
    db.audit(u["username"], "stage_changed", mid, stage)
    m = matter_or_404(mid)
    return {"ok": True, "todos_added": added, "draft": clientcare.draft_update(m, _client_of(m), stage)}


@app.get("/api/matters/{mid}/client-update")
def client_update_draft(mid: int, stage: str = "", u=Depends(user)):
    m = matter_or_404(mid)
    c = _client_of(m)
    return {**clientcare.draft_update(m, c, stage or None), "email": c.get("email"), "phone": c.get("phone"), "language": c.get("language")}


@app.post("/api/matters/{mid}/client-update/sent")
def client_update_sent(mid: int, body: dict, u=Depends(user)):
    matter_or_404(mid)
    kind = body.get("kind") if body.get("kind") in ("update", "chaser", "review", "portal") else "update"
    channel = body.get("channel") if body.get("channel") in ("email", "whatsapp", "phone", "letter") else "email"
    clientcare.record_sent(mid, kind, channel, u["name"], body.get("stage") or "", body.get("summary") or "", body.get("need_ids") or [])
    db.audit(u["username"], f"client_{kind}_sent", mid, channel)
    return {"ok": True}


@app.post("/api/matters/{mid}/needs")
def add_needs(mid: int, body: dict, u=Depends(user)):
    m = matter_or_404(mid)
    items = clientcare.usual_needs(m) if body.get("usual") else [str(x).strip() for x in body.get("items") or []]
    have = {n["item"].lower() for n in clientcare.needs(mid, open_only=True)}
    added = 0
    for it in items:
        if it and it.lower() not in have:
            db.run("INSERT INTO client_needs(matter_id, item, created_by) VALUES (?,?,?)", mid, it[:200], u["name"])
            have.add(it.lower())
            added += 1
    db.audit(u["username"], "client_needs_added", mid, f"{added} items")
    return {"added": added}


@app.patch("/api/needs/{nid}")
def update_need(nid: int, body: dict, u=Depends(user)):
    _guard_row("SELECT matter_id AS mid FROM client_needs WHERE id=?", nid)
    n = db.one("SELECT * FROM client_needs WHERE id=?", nid)
    if not n:
        raise HTTPException(404)
    if "received" in body:
        db.run("UPDATE client_needs SET received_at=? WHERE id=?", date.today().isoformat() if body["received"] else None, nid)
    if body.get("document_id"):
        db.run("UPDATE client_needs SET document_id=? WHERE id=?", int(body["document_id"]), nid)
    if (body.get("item") or "").strip():
        db.run("UPDATE client_needs SET item=? WHERE id=?", body["item"].strip()[:200], nid)
    db.audit(u["username"], "client_need_changed", n["matter_id"], n["item"])
    return {"ok": True}


@app.delete("/api/needs/{nid}")
def delete_need(nid: int, u=Depends(user)):
    _guard_row("SELECT matter_id AS mid FROM client_needs WHERE id=?", nid)
    n = db.one("SELECT * FROM client_needs WHERE id=?", nid)
    if n:
        db.run("DELETE FROM client_needs WHERE id=?", nid)
        db.audit(u["username"], "client_need_removed", n["matter_id"], n["item"])
    return {"ok": True}


@app.get("/api/matters/{mid}/chaser")
def chaser_draft(mid: int, u=Depends(user)):
    m = matter_or_404(mid)
    c = _client_of(m)
    try:
        return {**clientcare.draft_chaser(m, c), "email": c.get("email"), "phone": c.get("phone"), "language": c.get("language")}
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.get("/api/clientcare/due")
def clientcare_due(u=Depends(user)):
    r = clientcare.due(u["name"])
    r["updates"], r["chasers"] = access.visible(r["updates"], u, "id"), access.visible(r["chasers"], u, "id")
    return r


@app.get("/api/clientcare/settings")
def clientcare_settings(u=Depends(admin)):
    return clientcare.settings_view()


@app.post("/api/clientcare/settings")
def clientcare_settings_save(body: dict, u=Depends(admin)):
    try:
        clientcare.save_setting(body.get("key") or "", str(body.get("text") or ""))
    except ValueError as e:
        raise HTTPException(400, str(e))
    db.audit(u["username"], "settings_changed", None, body.get("key"))
    return {"ok": True}


@app.get("/api/matters/{mid}/close-suggestions")
def close_suggestions(mid: int, u=Depends(user)):
    return clientcare.close_suggestions(matter_or_404(mid))


@app.post("/api/matters/{mid}/reminders")
def add_reminders(mid: int, body: dict, u=Depends(user)):
    m = matter_or_404(mid)
    who = deadlines.owner(m) or u["name"]
    n = 0
    for it in body.get("items") or []:
        if (it.get("title") or "").strip() and it.get("due"):
            db.run("INSERT INTO tasks(matter_id, title, due_date, assigned_to, created_by, kind) VALUES (?,?,?,?,?,?)",
                   mid, it["title"].strip()[:300], it["due"], who, u["name"], "reminder")
            n += 1
    db.audit(u["username"], "reminders_added", mid, str(n))
    return {"added": n}


@app.get("/api/matters/{mid}/review-request")
def review_request(mid: int, u=Depends(user)):
    m = matter_or_404(mid)
    c = _client_of(m)
    try:
        return {**clientcare.draft_review_request(m, c), "email": c.get("email"), "phone": c.get("phone")}
    except ValueError as e:
        raise HTTPException(400, str(e))


# ---------------- enquiries, quotes and prices ----------------

ENQ_FIELDS = ("name", "phone", "email", "language", "area", "matter_type", "source", "summary", "status", "assigned_to",
              "follow_up", "lost_reason", "matter_id")


def _enq(eid):
    e = db.one("SELECT * FROM enquiries WHERE id=?", eid)
    if not e:
        raise HTTPException(404, "Enquiry not found")
    e["quote"] = json.loads(e["quote_json"]) if e["quote_json"] else None
    return e


@app.get("/api/enquiries")
def list_enquiries(status: str = "open", u=Depends(user)):
    where = {"open": "status IN ('New','Quoted')", "all": "1=1"}.get(status)
    args = []
    if where is None:
        where, args = "status=?", [status]
    rows = db.rows(f"SELECT id, created_at, name, phone, email, area, matter_type, source, summary, status, assigned_to, follow_up, "
                   f"quote_total_pence, quoted_at, lost_reason, matter_id, conflict FROM enquiries WHERE {where} "
                   f"ORDER BY CASE WHEN status IN ('New','Quoted') THEN 0 ELSE 1 END, COALESCE(follow_up, '9999'), id DESC", *args)
    counts = {r["status"]: r["n"] for r in db.rows("SELECT status, COUNT(*) AS n FROM enquiries GROUP BY status")}
    return {"items": rows, "counts": counts, "statuses": enquiries.STATUSES, "sources": enquiries.SOURCES,
            "lost_reasons": enquiries.LOST_REASONS, "people": [r["name"] for r in db.rows("SELECT name FROM users ORDER BY name")],
            "due": sum(1 for r in db.rows("SELECT follow_up FROM enquiries WHERE status IN ('New','Quoted') AND follow_up <= ?",
                                         date.today().isoformat()))}


@app.post("/api/enquiries")
def add_enquiry(body: dict, u=Depends(user)):
    _need(body, "name")
    vals = {k: (str(body[k]).strip() if body.get(k) not in (None, "") else None) for k in ENQ_FIELDS if k in body}
    vals.setdefault("status", "New")
    vals.setdefault("assigned_to", u["name"])
    vals.setdefault("follow_up", (date.today() + timedelta(days=1)).isoformat())
    hits = workspace.conflict_check([vals["name"]])
    vals["conflict"] = "; ".join(h.get("detail") or h.get("name") or "" for h in hits)[:500] if hits else ""
    cols = list(vals) + ["created_by"]
    eid = db.run(f"INSERT INTO enquiries({','.join(cols)}) VALUES ({','.join('?' * len(cols))})", *vals.values(), u["name"])
    workspace.record_check([vals["name"]], hits, u["name"], None)
    db.audit(u["username"], "enquiry_added", None, vals["name"])
    return {"id": eid, "conflicts": hits}


@app.get("/api/enquiries/{eid}")
def get_enquiry(eid: int, u=Depends(user)):
    return _enq(eid)


@app.patch("/api/enquiries/{eid}")
def update_enquiry(eid: int, body: dict, u=Depends(user)):
    e = _enq(eid)
    sets = {k: (body[k] if body[k] not in ("",) else None) for k in ENQ_FIELDS if k in body}
    if sets.get("status") and sets["status"] not in enquiries.STATUSES:
        raise HTTPException(400, "Unknown status")
    if sets.get("status") in ("Instructed", "Lost", "Not for us") and e["status"] != sets["status"]:
        sets["closed_at"] = date.today().isoformat()
    elif sets.get("status") in ("New", "Quoted"):
        sets["closed_at"] = None
    if sets:
        db.run(f"UPDATE enquiries SET {', '.join(k + '=?' for k in sets)} WHERE id=?", *sets.values(), eid)
        db.audit(u["username"], "enquiry_changed", sets.get("matter_id"), f"{e['name']}: {', '.join(sets)}")
    return {"ok": True}


@app.delete("/api/enquiries/{eid}")
def delete_enquiry(eid: int, u=Depends(admin)):
    e = _enq(eid)
    if e["quote_stored"]:
        crypto.delete(e["quote_stored"])
    db.run("DELETE FROM enquiries WHERE id=?", eid)
    db.audit(u["username"], "enquiry_deleted", None, e["name"])
    return {"ok": True}


@app.post("/api/enquiries/{eid}/quote")
def make_quote(eid: int, body: dict, u=Depends(user)):
    try:
        return enquiries.save_quote(eid, body, u["username"])
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.get("/api/enquiries/{eid}/quote.pdf")
def quote_file(eid: int, u=Depends(user)):
    e = _enq(eid)
    if not e["quote_stored"]:
        raise HTTPException(404, "No quote yet")
    return Response(crypto.load(e["quote_stored"]), media_type="application/pdf",
                    headers={"Content-Disposition": _disp("inline", f'Quote - {_safe_name(e["name"])}.pdf')})


@app.get("/api/enquiries/{eid}/quote.eml")
def quote_eml(eid: int, u=Depends(user)):
    try:
        raw, name = enquiries.quote_email(eid)
    except ValueError as e:
        raise HTTPException(400, str(e))
    db.audit(u["username"], "quote_emailed", None, name)
    return Response(raw, media_type="message/rfc822", headers={"Content-Disposition": _disp("attachment", f'{_safe_name(name)}')})


@app.get("/api/enquiries-report")
def enquiries_report(u=Depends(user)):
    return enquiries.report()


@app.get("/api/prices")
def list_prices(u=Depends(user)):
    return {"items": enquiries.prices(), "areas": {k: v["label"] for k, v in practice.MATTER_TYPES.items()}}


PRICE_FIELDS = ("area", "matter_type", "service", "basis", "vat", "disbursements", "included", "excluded", "timescale", "publish", "position")


def _price_vals(body):
    vals = {k: body[k] for k in PRICE_FIELDS if k in body}
    for k in ("fee", "fee_to"):
        if k in body:
            v = str(body[k] or "").replace("£", "").replace(",", "").strip()
            try:
                vals[k + "_pence"] = round(float(v) * 100) if v else None
            except ValueError:
                raise HTTPException(400, "Type the fee as a number, e.g. 1250")
    for k in ("vat", "publish"):
        if k in vals:
            vals[k] = 1 if vals[k] in (1, True, "1", "on", "true") else 0
    return vals


@app.post("/api/prices")
def add_price(body: dict, u=Depends(admin)):
    _need(body, "service")
    vals = _price_vals(body)
    pid = db.run(f"INSERT INTO prices({','.join(vals)}) VALUES ({','.join('?' * len(vals))})", *vals.values())
    db.audit(u["username"], "price_added", None, body["service"])
    return {"id": pid}


@app.patch("/api/prices/{pid}")
def update_price(pid: int, body: dict, u=Depends(admin)):
    vals = _price_vals(body)
    if vals:
        db.run(f"UPDATE prices SET {', '.join(k + '=?' for k in vals)} WHERE id=?", *vals.values(), pid)
    db.audit(u["username"], "price_changed", None, str(pid))
    return {"ok": True}


@app.delete("/api/prices/{pid}")
def delete_price(pid: int, u=Depends(admin)):
    db.run("DELETE FROM prices WHERE id=?", pid)
    db.audit(u["username"], "price_deleted", None, str(pid))
    return {"ok": True}


@app.post("/api/prices/usual")
def usual_prices(u=Depends(admin)):
    return {"added": enquiries.add_usual_services()}


@app.get("/api/prices/page.html")
def price_page(download: int = 0, u=Depends(user)):
    headers = {"Content-Disposition": 'attachment; filename="our-fees.html"'} if download else {}
    return Response(enquiries.price_page(), media_type="text/html", headers=headers)


# ---------------- export everything ----------------

@app.post("/api/admin/export")
def export_start(u=Depends(admin)):
    return exporter.start(u["username"])


@app.get("/api/admin/export")
def export_status(u=Depends(admin)):
    return exporter.status()


@app.get("/api/admin/export/download")
def export_download(u=Depends(admin)):
    f = exporter.ready_file()
    if not f:
        raise HTTPException(404, "Make the export first")
    db.audit(u["username"], "export_downloaded", None, os.path.basename(f))
    return FileResponse(f, media_type="application/zip", filename=os.path.basename(f))


@app.get("/api/matters/{mid}/export.zip")
def export_matter(mid: int, u=Depends(user)):
    m = matter_or_404(mid)
    db.audit(u["username"], "matter_exported", mid, m["ref"])
    return Response(exporter.matter_zip(mid), media_type="application/zip",
                    headers={"Content-Disposition": _disp("attachment", f'{_safe_name(m["ref"])} - whole file.zip')})


# ---------------- Today: priorities, alerts, firm feed; following matters ----------------

@app.get("/api/today")
def today_view(u=Depends(user)):
    mine = [r for r in _tocheck_rows() if (r.get("created_by") or "").startswith(u["name"])]
    out = today.priorities(u, len(mine))
    pay = [r for r in access.visible(accounts.pending_requests(), u) if accounts.can_approve(r, u)[0]]
    if pay:
        out["top"].insert(0, {"kind": "approve", "title": f"{len(pay)} payment{'s' if len(pay) != 1 else ''} out of client account waiting for you to approve",
                              "detail": "Nothing is paid until a second person approves it.", "href": "#/accounts",
                              "due": date.today().isoformat(), "urgent": True})
    return out


@app.get("/api/alerts")
def alerts_view(u=Depends(user)):
    return today.alerts(u)


@app.post("/api/alerts/seen")
def alerts_seen(u=Depends(user)):
    today.mark_seen(u["id"])
    return {"ok": True}


@app.get("/api/feed")
def firm_feed(u=Depends(admin)):
    return today.feed()


@app.post("/api/matters/{mid}/follow")
def follow_matter(mid: int, body: dict, u=Depends(user)):
    matter_or_404(mid)
    today.follow(u["id"], mid, bool(body.get("on", True)))
    return {"ok": True, "following": today.following(u["id"], mid)}


# ---------------- Ask Vellum: questions and everyday jobs, every change approved first ----------------

def _ask_money(mid: int, u) -> str:
    m = get_matter(mid, u)
    return (f"Matter id={mid} {m['ref']} ({m['client']['name']}): owes £{m['owed'] / 100:,.2f}; client money held £{m['client_money'] / 100:,.2f}; "
            f"unbilled time £{m['wip'] / 100:,.2f}; billed so far £{m['billed'] / 100:,.2f}"
            + (f"; fee estimate £{m['fee_estimate_pence'] / 100:,.2f}" if m.get("fee_estimate_pence") else ""))


def _ask_chat(cid: int, u):
    c = db.one("SELECT * FROM ask_chats WHERE id=?", cid)
    if not c or c["user_id"] != u["id"]:
        raise HTTPException(404, "Not found")
    return c


@app.post("/api/ask")
def ask_start(body: AskIn, u=Depends(user)):
    if not ai.available():
        raise HTTPException(400, "AI is switched off: an administrator adds the AI key in Settings › AI and connections.")
    text = body.text.strip()
    if not text:
        raise HTTPException(400, "Type or say what you'd like")
    if body.chat_id:
        cid = _ask_chat(body.chat_id, u)["id"]
    else:
        if body.matter_id:
            matter_or_404(body.matter_id)
        cid = db.run("INSERT INTO ask_chats(user_id, matter_id) VALUES (?,?)", u["id"], body.matter_id)
    try:
        askv.start(cid, text[:8000], u)
    except ValueError as e:
        raise HTTPException(400, str(e))
    db.audit(u["username"], "ask_asked", body.matter_id, text[:200])
    return {"chat_id": cid}


@app.post("/api/ask/warm")
def ask_warm(u=Depends(user)):
    """Ask Vellum was opened: get the AI ready while the person types."""
    return {"warming": askv.warm()}


@app.get("/api/ask/{cid}")
def ask_get(cid: int, u=Depends(user)):
    _ask_chat(cid, u)
    return askv.view(cid)


@app.post("/api/ask/{cid}/decide")
def ask_decide(cid: int, body: dict, u=Depends(user)):
    _ask_chat(cid, u)
    d = body.get("decision")
    if d not in ("once", "all", "no"):
        raise HTTPException(400, "Choose approve, approve all or cancel")
    try:
        askv.decide(cid, d, u)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"ok": True}


@app.get("/api/ask-recent")
def ask_recent(u=Depends(user)):
    return db.rows("SELECT id, title, status, matter_id, updated_at, cost_gbp FROM ask_chats WHERE user_id=? AND title IS NOT NULL ORDER BY COALESCE(updated_at, created_at) DESC LIMIT 20", u["id"])


@app.delete("/api/ask/{cid}")
def ask_delete(cid: int, u=Depends(user)):
    c = _ask_chat(cid, u)
    if c["status"] == "working":
        raise HTTPException(400, "Wait until it has finished")
    db.run("DELETE FROM ask_msgs WHERE chat_id=?", cid)
    db.run("DELETE FROM ask_chats WHERE id=?", cid)
    return {"ok": True}


# ---------------- Agents: hand a whole job on a matter to Vellum ----------------

class AgentJobIn(BaseModel):
    agent: str | None = None
    brief: str = ""


class AgentApproveIn(BaseModel):
    steps: list[dict]
    extra: str = ""
    mode: str = "plan"


class AgentDefIn(BaseModel):
    name: str
    description: str = ""
    instructions: str
    area: str = ""
    careful: bool = True
    shared: bool = False


def _job(jid: int, u, act: bool = False) -> dict:
    j = db.one("SELECT * FROM agent_jobs WHERE id=?", jid)
    if not j:
        raise HTTPException(404, "No such job")
    matter_or_404(j["matter_id"])
    if act and j["user_id"] != u["id"] and u["role"] != "admin":
        raise HTTPException(403, f"Only {j['user_name']} (who started this job) or an administrator can do that")
    return j


@app.get("/api/agents")
def agent_catalogue(matter_id: int | None = None, u=Depends(user)):
    area = matter_or_404(matter_id)["area"] if matter_id else None
    return {"agents": agents.catalogue(area, u), "cap_gbp": agents.cap_default(), "ai": ai.available()}


@app.post("/api/matters/{mid}/agent-jobs")
def agent_start(mid: int, body: AgentJobIn, u=Depends(user)):
    matter_or_404(mid)
    if not ai.available():
        raise HTTPException(400, "AI is switched off: an administrator adds the AI key in Settings › AI and connections.")
    try:
        jid = agents.create(mid, u, body.agent, body.brief)
    except ValueError as e:
        raise HTTPException(400, str(e))
    named = next((a["name"] for a in agents.catalogue(None, u) if a["key"] == body.agent), None) if body.agent else None
    db.audit(u["username"], "agent_started", mid, (named or body.agent or body.brief)[:200])
    return {"id": jid}


@app.get("/api/agent-jobs/mine")
def agent_jobs_mine(u=Depends(user)):
    """Jobs this person started that need them, are still going, or finished in the last day."""
    return db.rows("""SELECT j.id, j.title, j.status, j.matter_id, m.ref, c.name AS client FROM agent_jobs j
                      JOIN matters m ON m.id=j.matter_id JOIN clients c ON c.id=m.client_id
                      WHERE j.user_id=? AND (j.status IN ('planning','plan_ready','running','asking','approving')
                            OR (j.status IN ('done','stopped') AND j.updated_at >= datetime('now','localtime','-1 day')))
                      ORDER BY CASE WHEN j.status IN ('plan_ready','asking','approving') THEN 0 ELSE 1 END, j.id DESC LIMIT 8""", u["id"])


@app.get("/api/matters/{mid}/agent-jobs")
def agent_jobs(mid: int, u=Depends(user)):
    matter_or_404(mid)
    return agents.jobs_for(mid)


@app.get("/api/agent-jobs/{jid}")
def agent_job(jid: int, u=Depends(user)):
    j = _job(jid, u)
    v = agents.view(jid)
    v["can_act"] = j["user_id"] == u["id"] or u["role"] == "admin"
    return v


@app.post("/api/agent-jobs/{jid}/approve")
def agent_approve(jid: int, body: AgentApproveIn, u=Depends(user)):
    _job(jid, u, act=True)
    try:
        agents.approve(jid, body.steps, body.extra, body.mode, u)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"ok": True}


@app.post("/api/agent-jobs/{jid}/answer")
def agent_answer(jid: int, body: dict, u=Depends(user)):
    _job(jid, u, act=True)
    text = str(body.get("answer") or "").strip()
    if not text:
        raise HTTPException(400, "Type or pick an answer")
    try:
        agents.answer(jid, text, u)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"ok": True}


@app.post("/api/agent-jobs/{jid}/decide")
def agent_decide(jid: int, body: dict, u=Depends(user)):
    _job(jid, u, act=True)
    if body.get("decision") not in ("once", "all", "no"):
        raise HTTPException(400, "Choose approve, approve the rest or skip")
    try:
        agents.decide(jid, body["decision"], u)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"ok": True}


@app.post("/api/agent-jobs/{jid}/budget")
def agent_budget(jid: int, body: dict, u=Depends(user)):
    _job(jid, u, act=True)
    try:
        agents.budget(jid, bool(body.get("go")), u)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"ok": True}


@app.post("/api/agent-jobs/{jid}/stop")
def agent_stop(jid: int, u=Depends(user)):
    _job(jid, u, act=True)
    agents.stop(jid, u)
    return {"ok": True}


@app.post("/api/agent-jobs/{jid}/resume")
def agent_resume(jid: int, u=Depends(user)):
    _job(jid, u, act=True)
    if not ai.available():
        raise HTTPException(400, "AI is switched off")
    try:
        agents.resume(jid, u)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"ok": True}


@app.post("/api/agent-jobs/{jid}/undo/{idx}")
def agent_undo(jid: int, idx: int, u=Depends(user)):
    _job(jid, u, act=True)
    try:
        return {"undone": agents.undo(jid, idx, u)}
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.get("/api/agent-defs")
def agent_defs(u=Depends(user)):
    return db.rows("SELECT * FROM agent_defs WHERE archived=0 AND (shared=1 OR created_by_id=? OR ?) ORDER BY name", u["id"], u["role"] == "admin")


@app.post("/api/agent-defs")
def agent_def_add(body: AgentDefIn, u=Depends(user)):
    if not body.name.strip() or len(body.instructions.strip()) < 20:
        raise HTTPException(400, "Give the agent a name and say in a few sentences what it should do")
    did = db.run("""INSERT INTO agent_defs(name, area, description, instructions, careful, shared, created_by, created_by_id, approved_by)
                    VALUES (?,?,?,?,?,?,?,?,?)""", body.name.strip()[:80], body.area or "", body.description.strip()[:300],
                 body.instructions.strip()[:8000], 1 if body.careful else 0, 1 if (body.shared and u["role"] == "admin") else 0,
                 u["name"], u["id"], u["name"] if (body.shared and u["role"] == "admin") else None)
    db.audit(u["username"], "agent_defined", None, body.name[:100])
    return {"id": did}


@app.patch("/api/agent-defs/{did}")
def agent_def_edit(did: int, body: AgentDefIn, u=Depends(user)):
    d = db.one("SELECT * FROM agent_defs WHERE id=?", did)
    if not d or (d["created_by_id"] != u["id"] and u["role"] != "admin"):
        raise HTTPException(404, "Not found")
    share = 1 if (body.shared and u["role"] == "admin") else (d["shared"] if u["role"] != "admin" else 0)
    db.run("UPDATE agent_defs SET name=?, area=?, description=?, instructions=?, careful=?, shared=?, approved_by=? WHERE id=?",
           body.name.strip()[:80], body.area or "", body.description.strip()[:300], body.instructions.strip()[:8000],
           1 if body.careful else 0, share, u["name"] if share and u["role"] == "admin" else d["approved_by"], did)
    db.audit(u["username"], "agent_def_changed", None, body.name[:100] + (" (shared with everyone)" if share else ""))
    return {"ok": True}


@app.delete("/api/agent-defs/{did}")
def agent_def_del(did: int, u=Depends(user)):
    d = db.one("SELECT * FROM agent_defs WHERE id=?", did)
    if not d or (d["created_by_id"] != u["id"] and u["role"] != "admin"):
        raise HTTPException(404, "Not found")
    db.run("UPDATE agent_defs SET archived=1 WHERE id=?", did)
    return {"ok": True}


# ---------------- Review tables: the same questions across many documents ----------------

class ReviewIn(BaseModel):
    title: str = "Review table"
    columns: list[str]
    document_ids: list[int]


class CellIn(BaseModel):
    checked: bool | None = None
    rag: str | None = None
    comment: str | None = None
    answer: str | None = None


def _review(tid: int) -> dict:
    t = db.one("SELECT * FROM review_tables WHERE id=?", tid)
    if not t:
        raise HTTPException(404, "No such table")
    matter_or_404(t["matter_id"])
    return t


@app.get("/api/review-presets")
def review_presets(matter_id: int | None = None, u=Depends(user)):
    area = matter_or_404(matter_id)["area"] if matter_id else None
    return review.presets_for(area)


@app.post("/api/matters/{mid}/reviews")
def review_add(mid: int, body: ReviewIn, u=Depends(user)):
    matter_or_404(mid)
    if not ai.available():
        raise HTTPException(400, "AI is switched off: an administrator adds the AI key in Settings › AI and connections.")
    try:
        tid = review.create(mid, body.title, body.columns, body.document_ids, u["name"])
    except ValueError as e:
        raise HTTPException(400, str(e))
    db.audit(u["username"], "review_table", mid, f"{body.title[:100]} ({len(body.document_ids)} documents)")
    review.start(tid)
    return {"id": tid}


@app.get("/api/matters/{mid}/reviews")
def review_list(mid: int, u=Depends(user)):
    matter_or_404(mid)
    return db.rows("""SELECT t.id, t.title, t.status, t.created_by, t.created_at, t.cost_gbp,
                      (SELECT COUNT(*) FROM review_rows r WHERE r.table_id=t.id) AS documents
                      FROM review_tables t WHERE t.matter_id=? ORDER BY t.id DESC""", mid)


@app.get("/api/reviews/{tid}")
def review_get(tid: int, u=Depends(user)):
    t = _review(tid)
    v = review.view(tid)
    m = db.one("SELECT m.ref, m.title, c.name AS client FROM matters m JOIN clients c ON c.id=m.client_id WHERE m.id=?", t["matter_id"])
    return {**v, "matter": m}


@app.post("/api/reviews/{tid}/fill")
def review_fill(tid: int, u=Depends(user)):
    _review(tid)
    review.start(tid)
    return {"ok": True}


@app.post("/api/reviews/{tid}/columns")
def review_col(tid: int, body: dict, u=Depends(user)):
    _review(tid)
    q = str(body.get("question") or "").strip()
    if not q:
        raise HTTPException(400, "Type the question")
    try:
        review.add_column(tid, q)
    except ValueError as e:
        raise HTTPException(400, str(e))
    review.start(tid)
    return {"ok": True}


@app.delete("/api/reviews/{tid}/columns/{col}")
def review_col_del(tid: int, col: int, u=Depends(user)):
    _review(tid)
    try:
        review.remove_column(tid, col)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"ok": True}


@app.post("/api/reviews/{tid}/documents")
def review_docs(tid: int, body: dict, u=Depends(user)):
    _review(tid)
    review.add_documents(tid, [int(x) for x in body.get("document_ids") or []])
    review.start(tid)
    return {"ok": True}


@app.patch("/api/review-cells/{cid}")
def review_cell(cid: int, body: CellIn, u=Depends(user)):
    c = db.one("SELECT table_id FROM review_cells WHERE id=?", cid)
    if not c:
        raise HTTPException(404, "Not found")
    _review(c["table_id"])
    try:
        return review.mark(cid, u["name"], body.checked, body.rag, body.comment, body.answer)
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.post("/api/reviews/{tid}/ask")
def review_ask(tid: int, body: dict, u=Depends(user)):
    t = _review(tid)
    q = str(body.get("question") or "").strip()
    if not q:
        raise HTTPException(400, "Type a question")
    db.audit(u["username"], "review_question", t["matter_id"], q[:200])
    return review.ask(tid, q[:2000])


@app.get("/api/reviews/{tid}/export.csv")
def review_csv(tid: int, u=Depends(user)):
    t = _review(tid)
    db.audit(u["username"], "review_exported", t["matter_id"], t["title"])
    return Response(review.csv_bytes(tid), media_type="text/csv", headers={"Content-Disposition": _disp("attachment", t["title"] + ".csv")})


@app.post("/api/reviews/{tid}/save")
def review_save(tid: int, u=Depends(user)):
    t = _review(tid)
    fn = re.sub(r'[\\/:*?"<>|\r\n]+', " ", t["title"]).strip()[:100] + ".xlsx"
    r = store_document(t["matter_id"], fn, review.xlsx_bytes(tid), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                       u["name"], u["username"], "Drafts")
    return {"id": r["id"], "filename": fn}


@app.delete("/api/reviews/{tid}")
def review_del(tid: int, u=Depends(user)):
    t = _review(tid)
    if t["status"] == "working":
        raise HTTPException(400, "Wait until it has finished")
    db.run("DELETE FROM review_cells WHERE table_id=?", tid)
    db.run("DELETE FROM review_rows WHERE table_id=?", tid)
    db.run("DELETE FROM review_tables WHERE id=?", tid)
    db.audit(u["username"], "review_deleted", t["matter_id"], t["title"])
    return {"ok": True}


# ---------------- Meeting and call notes ----------------

def _meeting(mid: int, u) -> dict:
    m = db.one("SELECT * FROM meetings WHERE id=?", mid)
    if not m or (m["user_id"] != u["id"] and u["role"] != "admin"):
        raise HTTPException(404, "No such meeting note")
    return m


class MeetingIn(BaseModel):
    kind: str = "meeting"
    matter_id: int | None = None
    started_local: str = ""
    consent: bool = False
    transcript: str = ""
    typed_notes: str = ""


@app.post("/api/meetings")
def meeting_start(body: MeetingIn, u=Depends(user)):
    if body.matter_id:
        matter_or_404(body.matter_id)
    if body.kind != "note" and not body.consent:
        raise HTTPException(400, "Tell everyone it's being recorded, then tick the box.")
    if body.transcript.strip():
        mid = meetings.from_text(u, body.kind, body.matter_id, body.started_local, body.transcript, body.typed_notes)
        db.audit(u["username"], "meeting_transcript_pasted", body.matter_id, body.kind)
        return {"id": mid}
    if not voice.available():
        raise HTTPException(400, "Recording isn't installed on this server. Upload a recording or paste a transcript instead.")
    mid = meetings.start(u, body.kind, body.matter_id, body.started_local)
    db.audit(u["username"], "meeting_recording_started", body.matter_id, f"{body.kind}; everyone told: {body.consent}")
    return {"id": mid}


@app.post("/api/meetings/{mid}/part")
async def meeting_part(mid: int, seq: int = Form(...), start_s: float = Form(0), layout: str = Form(""),
                       audio: UploadFile = File(...), u=Depends(user)):
    m = _meeting(mid, u)
    if m["status"] not in ("recording", "transcribing"):        # late parts can still arrive after Finish
        raise HTTPException(400, "This recording has finished")
    data = await audio.read()
    if len(data) > 60_000_000:
        raise HTTPException(400, "That part is too big")
    ext = os.path.splitext(audio.filename or "")[1].lower() or ".webm"
    meetings.add_part(mid, seq, start_s, data, ext if ext in voice.AUDIO_EXT else ".webm", layout)
    return {"ok": True}


@app.post("/api/meetings/upload")
async def meeting_upload(kind: str = Form("meeting"), matter_id: int | None = Form(None), started_local: str = Form(""),
                         consent: bool = Form(False), audio: UploadFile = File(...), u=Depends(user)):
    if matter_id:
        matter_or_404(matter_id)
    if not voice.available():
        raise HTTPException(400, "Typing out recordings isn't installed on this server. Paste a transcript instead.")
    name = audio.filename or "recording.m4a"
    if not voice.is_audio(name, audio.content_type):
        raise HTTPException(400, "That isn't a sound recording. Choose an audio file (for example .m4a, .mp3 or .wav).")
    if kind != "note" and not consent:
        raise HTTPException(400, "Confirm everyone knew the meeting was being recorded.")
    data = await audio.read()
    if len(data) > 400_000_000:
        raise HTTPException(400, "That recording is too big (over 400 MB)")
    mid = meetings.start(u, kind, matter_id, started_local, source="upload")
    meetings.add_part(mid, 0, 0, data, os.path.splitext(name)[1].lower() or ".m4a")
    try:
        import av
        with av.open(io.BytesIO(data)) as c:
            secs = int((c.duration or 0) / 1_000_000)
    except Exception:
        secs = None
    meetings.finish(mid, secs, 1)
    db.audit(u["username"], "meeting_recording_uploaded", matter_id, name)
    return {"id": mid}


class MeetingPatch(BaseModel):
    typed_notes: str | None = None
    matter_id: int | None = None


@app.patch("/api/meetings/{mid}")
def meeting_patch(mid: int, body: MeetingPatch, u=Depends(user)):
    _meeting(mid, u)
    if body.typed_notes is not None:
        db.run("UPDATE meetings SET typed_notes=? WHERE id=?", body.typed_notes[:20000], mid)
    if body.matter_id:
        matter_or_404(body.matter_id)
        db.run("UPDATE meetings SET matter_id=? WHERE id=?", body.matter_id, mid)
    return {"ok": True}


class MeetingFinish(BaseModel):
    seconds: int | None = None
    parts: int | None = None


@app.post("/api/meetings/{mid}/finish")
def meeting_finish(mid: int, body: MeetingFinish, u=Depends(user)):
    _meeting(mid, u)
    meetings.finish(mid, body.seconds, body.parts)
    return {"ok": True}


@app.post("/api/meetings/{mid}/write-now")
def meeting_write_now(mid: int, u=Depends(user)):
    """Write the note with what has arrived (a part got lost), or try again after a failure."""
    m = _meeting(mid, u)
    if m["status"] in ("failed", "ready"):
        db.run("UPDATE meetings SET status='transcribing', error=NULL WHERE id=?", mid)
    meetings._maybe_write(mid, now=True)
    return {"ok": True}


@app.get("/api/meetings/{mid}")
def meeting_get(mid: int, u=Depends(user)):
    _meeting(mid, u)
    return meetings.view(mid)


class MeetingSave(BaseModel):
    matter_id: int
    note: str
    picks: list[dict] = []
    keep_transcript: bool = True
    keep_audio: bool = False


@app.post("/api/meetings/{mid}/save")
def meeting_save(mid: int, body: MeetingSave, u=Depends(user)):
    m = _meeting(mid, u)
    if m["status"] != "ready":
        raise HTTPException(400, "This note isn't ready to save" if m["status"] != "saved" else "This note is already on the file")
    matter_or_404(body.matter_id)
    try:
        return meetings.save(mid, body.matter_id, body.note, body.picks, body.keep_transcript, body.keep_audio, u)
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.delete("/api/meetings/{mid}")
def meeting_delete(mid: int, u=Depends(user)):
    m = _meeting(mid, u)
    if m["status"] == "saved":
        raise HTTPException(400, "This note is on the file. Delete the document there instead.")
    meetings.discard(mid)
    db.audit(u["username"], "meeting_discarded", m["matter_id"], m["kind"])
    return {"ok": True}



# ---------------- client portal and e-signature ----------------
# Staff make a private link and a 6-digit PIN for a matter. The link goes to the client by email
# (as a draft staff send themselves) and the PIN separately, by phone or text.

PORTAL_COOKIE = "vp_session"


def _portal_base(request: Request) -> str:
    return f"https://{request.headers.get('host')}" if os.environ.get("CASEBOOK_CLOUD") else _base_url(request)


def _pcall(fn, *a, **k):
    try:
        return fn(*a, **k)
    except portal.PortalError as e:
        raise HTTPException(e.status, str(e))


def _ip(request: Request) -> str:
    return request.client.host if request.client else "?"


@app.get("/api/matters/{mid}/portal")
def portal_info(mid: int, u=Depends(user)):
    matter_or_404(mid)
    return {**portal.staff_view(mid), "online": bool(os.environ.get("CASEBOOK_CLOUD"))}


@app.post("/api/matters/{mid}/portal")
def portal_create(mid: int, request: Request, u=Depends(user)):
    m = matter_or_404(mid)
    c = db.one("SELECT name, email, phone FROM clients WHERE id=?", m["client_id"]) or {}
    r = portal.create_link(mid, u)
    url = f"{_portal_base(request)}/p/{r['token']}"
    firm = db.setting("firm_name", "") or "us"
    until = portal.uk_time(r["expires_at"], False)
    body = "\n\n".join([
        f"Dear {(c.get('name') or '').split(' ')[0] or 'client'},",
        f"You can now follow your case with {firm} online. Use this private link to see how things are going, "
        "send us the documents we've asked for, and read and sign papers:",
        url,
        "To open it you need a 6-digit PIN. We will give you the PIN separately, by phone or text message. "
        "For your security we never send the PIN by email, and we will never ask you for it.",
        f"The link works until {until}. Please don't share it with anyone.",
        "If you have any questions, just reply to this email or call us.",
        clientcare._sign(m)])
    return {"url": url, "pin": r["pin"], "expires": until, "online": bool(os.environ.get("CASEBOOK_CLOUD")),
            "draft": {"subject": f"Your private link from {firm}", "body": body, "email": c.get("email"), "phone": c.get("phone")}}


@app.post("/api/matters/{mid}/portal/pin")
def portal_new_pin(mid: int, u=Depends(user)):
    matter_or_404(mid)
    return _pcall(portal.new_pin, mid, u)


@app.delete("/api/matters/{mid}/portal")
def portal_off(mid: int, u=Depends(user)):
    matter_or_404(mid)
    portal.turn_off(mid, u)
    return {"ok": True}


@app.post("/api/documents/{did}/share")
def share_doc(did: int, body: dict, u=Depends(user)):
    d = _doc(did)
    if d.get("deleted_at"):
        raise HTTPException(400, "That document has been deleted")
    portal.share(d, bool(body.get("shared")), u)
    return {"ok": True, "shared": bool(body.get("shared")), "portal": bool(portal.link_for(d["matter_id"]))}


@app.post("/api/documents/{did}/sign-request")
def sign_request(did: int, body: dict, u=Depends(user)):
    d = _doc(did)
    kind = body.get("kind") or "letter"
    if kind not in portal.SIGN_KINDS:
        raise HTTPException(400, "Choose what kind of document this is.")
    if kind == "witnessed":
        raise HTTPException(400, portal.WITNESSED_MSG)
    data = crypto.load(d["stored_name"])
    if not d["filename"].lower().endswith(".pdf"):
        try:
            pdf = bundles.to_pdf(data, d["filename"], d["mime"])
        except Exception as e:
            raise HTTPException(400, f"Couldn't make a PDF of this file to sign ({str(e)[:120]})")
        r = store_document(d["matter_id"], d["filename"].rsplit(".", 1)[0] + ".pdf", pdf, "application/pdf",
                           u["name"], u["username"], d["category"], audit=False)
        d, data = db.one("SELECT * FROM documents WHERE id=?", r["id"]), pdf
    out = _pcall(portal.request_signature, d, data, body.get("title") or "", body.get("message") or "", u,
                 kind, body.get("read_by") or "")
    return {**out, "document_id": d["id"], "portal": bool(portal.link_for(d["matter_id"]))}


def _sig(sid: int) -> dict:
    r = db.one("SELECT * FROM signature_requests WHERE id=?", sid)
    if not r:
        raise HTTPException(404, "Not found")
    matter_or_404(r["matter_id"])
    return r


@app.get("/api/signatures/{sid}")
def signature_record(sid: int, u=Depends(user)):
    _sig(sid)
    return _pcall(portal.record, sid)


@app.delete("/api/signatures/{sid}")
def signature_cancel(sid: int, u=Depends(user)):
    _sig(sid)
    _pcall(portal.cancel, sid, u)
    return {"ok": True}


@app.post("/api/signatures/check")
async def signature_check(file: UploadFile = File(...), u=Depends(user)):
    data = await file.read()
    r = portal.check_copy(data)
    if r.get("matter_id") and not access.allowed(r["matter_id"], u):
        return {"match": "hidden", "sha256": r["sha256"]}
    if r.get("matter_id"):
        r["matter_ref"] = (db.one("SELECT ref FROM matters WHERE id=?", r["matter_id"]) or {}).get("ref")
    return r


# --- the client's side: no staff sign-in, only the portal's own session ---

def _psession(request: Request, token: str | None = None) -> dict:
    return _pcall(portal.session, request.cookies.get(PORTAL_COOKIE), token)


@app.get("/p/{token}")
def portal_page(token: str):
    return FileResponse(os.path.join(STATIC, "portal.html"), media_type="text/html",
                        headers={"X-Robots-Tag": "noindex, nofollow", "Cache-Control": "no-store"})


@app.get("/api/portal/hello")
def portal_hello():
    """Only what's on the firm's own website: its name and phone number, for the PIN page."""
    return {"firm": db.setting("firm_name", ""), "phone": db.setting("firm_phone", "")}


@app.post("/api/portal/open")
def portal_open(body: dict, request: Request):
    from fastapi.responses import JSONResponse
    tok = _pcall(portal.open_link, str(body.get("token") or ""), str(body.get("pin") or ""), _ip(request),
                 request.headers.get("user-agent", ""))
    resp = JSONResponse({"ok": True})
    resp.set_cookie(PORTAL_COOKIE, tok, httponly=True, samesite="strict", max_age=portal.SESSION_MAX,
                    secure=os.environ.get("CASEBOOK_HTTPS") == "1" or bool(os.environ.get("CASEBOOK_CLOUD")))
    return resp


@app.get("/api/portal/me")
def portal_me(t: str, request: Request):
    return portal.client_view(_psession(request, t))


@app.post("/api/portal/signout")
def portal_signout(request: Request):
    from fastapi.responses import JSONResponse
    portal.sign_out(request.cookies.get(PORTAL_COOKIE))
    resp = JSONResponse({"ok": True})
    resp.delete_cookie(PORTAL_COOKIE)
    return resp


@app.get("/api/portal/documents/{did}")
def portal_document(did: int, request: Request, download: int = 0):
    link = _psession(request)
    d = _pcall(portal.can_see_document, link, did)
    db.audit("client", "portal_document_viewed", d["matter_id"], d["filename"])
    mime = (d["mime"] or "application/octet-stream").split(";")[0].strip().lower()
    disp = "inline" if not download and mime in ("application/pdf", "image/png", "image/jpeg") else "attachment"
    return Response(crypto.load(d["stored_name"]), media_type=mime, headers={"Content-Disposition": _disp(disp, d["filename"])})


@app.post("/api/portal/upload")
async def portal_upload(request: Request, files: list[UploadFile] = File(...), need_id: str = Form("")):
    link = _psession(request)
    if len(files) > 10:
        raise HTTPException(400, "Please send up to 10 files at a time.")
    if portal.uploads_today(link) + len(files) > 60:
        raise HTTPException(429, "You've sent a lot of files today. Please try again tomorrow, or call us.")
    m = db.one("SELECT m.id, c.name FROM matters m JOIN clients c ON c.id=m.client_id WHERE m.id=?", link["matter_id"])
    need = None
    if need_id.strip().isdigit():
        need = db.one("SELECT * FROM client_needs WHERE id=? AND matter_id=?", int(need_id), m["id"])
    checked = []
    for f in files:
        data = await f.read()
        checked.append((_pcall(portal.check_upload, f.filename or "file", data), data, f.content_type))
    out, ids = [], []
    for name, data, mime in checked:
        if need:
            name = _safe_name(f"{need['item'][:60]} - {name}")
        d = store_document(m["id"], name, data, mime if mime in ("application/pdf", "image/jpeg", "image/png") else None,
                           (m["name"] or "Client") + portal.VIA, "client", "Client documents", audit=False)
        portal.after_upload(link, d, need["id"] if need else None)
        out.append(d["filename"])
        ids.append(d["id"])
    ocr.process_later(ids, scan=True)
    return {"ok": True, "files": out}


@app.post("/api/portal/message")
def portal_message(body: dict, request: Request):
    link = _psession(request)
    _pcall(portal.add_message, link, str(body.get("text") or ""))
    return {"ok": True}


def _portal_sig(request: Request, sid: int):
    link = _psession(request)
    r = _pcall(portal.waiting_request, link, sid)
    d = db.one("SELECT * FROM documents WHERE id=?", r["document_id"])
    if not d:
        raise HTTPException(404, "This document isn't available any more. Please contact us.")
    return link, r, d


@app.get("/api/portal/sign/{sid}")
def portal_sign_info(sid: int, request: Request):
    link, r, d = _portal_sig(request, sid)
    portal.viewed(link, r, _ip(request))
    return {"id": r["id"], "title": r["title"], "message": r["message"], "pages": r["pages"], "status": r["status"],
            "agreement": portal.AGREEMENT, "signed_document_id": r["signed_document_id"]}


@app.get("/api/portal/sign/{sid}/page/{n}.png")
def portal_sign_page(sid: int, n: int, request: Request):
    link, r, d = _portal_sig(request, sid)
    return Response(_pcall(portal.render_page, crypto.load(d["stored_name"]), n), media_type="image/png")


@app.get("/api/portal/sign/{sid}/file")
def portal_sign_file(sid: int, request: Request):
    link, r, d = _portal_sig(request, sid)
    return Response(crypto.load(d["stored_name"]), media_type="application/pdf",
                    headers={"Content-Disposition": _disp("inline", r["title"] + ".pdf")})


@app.post("/api/portal/sign/{sid}")
def portal_sign(sid: int, body: dict, request: Request):
    link, r, d = _portal_sig(request, sid)
    out = _pcall(portal.sign, link, sid, str(body.get("name") or ""), bool(body.get("agree")), body.get("drawn") or None,
                 _ip(request), request.headers.get("user-agent", ""), crypto.load(d["stored_name"]))
    rec = out["rec"]
    who = (db.one("SELECT c.name FROM matters m JOIN clients c ON c.id=m.client_id WHERE m.id=?", r["matter_id"]) or {}).get("name") or "Client"
    nd = store_document(r["matter_id"], out["filename"], out["data"], "application/pdf", who + portal.VIA, "client",
                        d["category"] or "Client documents", audit=False)
    portal.finish_signing(sid, rec, nd["id"], out["sha256"], r["matter_id"])
    return {"ok": True, "signed_document_id": nd["id"]}


@app.post("/api/portal/sign/{sid}/decline")
def portal_decline(sid: int, body: dict, request: Request):
    link, r, d = _portal_sig(request, sid)
    _pcall(portal.decline, link, sid, str(body.get("reason") or ""), _ip(request))
    return {"ok": True}

app.include_router(mcpserver.router)

# ---------------- front end ----------------

app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.get("/sw.js")
def sw():
    return FileResponse(os.path.join(STATIC, "sw.js"), media_type="text/javascript")


@app.get("/manifest.webmanifest")
def manifest():
    return FileResponse(os.path.join(STATIC, "manifest.webmanifest"), media_type="application/manifest+json")


@app.get("/")
def index():
    return FileResponse(os.path.join(STATIC, "index.html"))
