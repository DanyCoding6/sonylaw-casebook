"""Connect Claude to Vellum.

Vellum is a remote MCP server ("custom connector" in Claude). In Claude: Settings > Connectors > Add custom
connector, paste https://<casebook address>/mcp. Claude then opens Vellum's sign-in page: each person signs in
with their own Vellum username, password and 6-digit code, and everything Claude does is done as them and
written to the activity log.

What Claude can do through it: search everything, read matters and documents (scans and photos as images), follow
the firm's "How we work" instructions and examples, draft documents and fill forms on a matter, see and add to-do
items and key dates, add file notes and time, look at the calendar and law updates, and convert currency at OANDA
rates. It also offers ready-made jobs (prompts) such as "What's missing from the file?". It can't delete anything,
send anything, or change the accounts. This replaces the old built-in Assistant page.

OAuth 2.1: authorization code with PKCE (S256), dynamic client registration (RFC 7591), protected resource
metadata (RFC 9728) and authorization server metadata (RFC 8414). Access tokens last an hour; refresh tokens
30 days and rotate on every use. Only hashes of tokens and codes are stored.
"""
import base64
import datetime
import hashlib
import html
import json
import re
import secrets
import time
import urllib.parse

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response

from . import assistant, clientcare, crypto, currency, db, lawupdates, playbook, workspace

router = APIRouter()

SCHEMA = """
CREATE TABLE IF NOT EXISTS oauth_clients (
  client_id TEXT PRIMARY KEY, name TEXT, redirect_uris TEXT, created_at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS oauth_codes (
  code_hash TEXT PRIMARY KEY, client_id TEXT, user_id INTEGER, redirect_uri TEXT, challenge TEXT,
  expires REAL
);
CREATE TABLE IF NOT EXISTS oauth_tokens (
  token_hash TEXT PRIMARY KEY, kind TEXT, client_id TEXT, user_id INTEGER, expires REAL,
  created_at TEXT DEFAULT CURRENT_TIMESTAMP
);
"""
ACCESS_SECS = 3600
REFRESH_SECS = 7 * 86400
PROTOCOL_VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26")


def init():
    with db.tx() as c:
        c.executescript(SCHEMA)
        c.execute("DELETE FROM oauth_codes WHERE expires < ?", (time.time(),))
        c.execute("DELETE FROM oauth_tokens WHERE expires < ?", (time.time(),))


def _h(s: str) -> str:
    return hashlib.sha256(s.encode()).hexdigest()


def base(request: Request) -> str:
    host = request.headers.get("x-forwarded-host") or request.headers.get("host") or request.url.netloc
    scheme = request.headers.get("x-forwarded-proto") or request.url.scheme
    return f"{scheme}://{host}"


def _redirect_ok(uri: str) -> bool:
    """Claude's hosted apps, or Claude Code's loopback redirect on any port."""
    if uri == "https://claude.ai/api/mcp/auth_callback" or uri == "https://claude.com/api/mcp/auth_callback":
        return True
    p = urllib.parse.urlparse(uri)
    return p.scheme == "http" and p.hostname in ("localhost", "127.0.0.1") and p.path in ("/callback", "/oauth/callback")


def _registered(client_id: str, uri: str) -> bool:
    c = db.one("SELECT * FROM oauth_clients WHERE client_id=?", client_id)
    if not c:
        return False
    uris = json.loads(c["redirect_uris"] or "[]")
    if uri in uris:
        return True
    p = urllib.parse.urlparse(uri)            # loopback: match ignoring the port
    return p.hostname in ("localhost", "127.0.0.1") and any(
        urllib.parse.urlparse(u)._replace(netloc=urllib.parse.urlparse(u).hostname or "").geturl()
        == p._replace(netloc=p.hostname).geturl() for u in uris)


# ---------- discovery ----------

@router.get("/.well-known/oauth-protected-resource")
@router.get("/.well-known/oauth-protected-resource/mcp")
def protected_resource(request: Request):
    b = base(request)
    return {"resource": b + "/mcp", "authorization_servers": [b], "scopes_supported": ["casebook"],
            "bearer_methods_supported": ["header"], "resource_name": "Vellum"}


@router.get("/.well-known/oauth-authorization-server")
@router.get("/.well-known/openid-configuration")
def auth_server(request: Request):
    b = base(request)
    return {"issuer": b, "authorization_endpoint": b + "/oauth/authorize", "token_endpoint": b + "/oauth/token",
            "registration_endpoint": b + "/oauth/register", "response_types_supported": ["code"],
            "grant_types_supported": ["authorization_code", "refresh_token"],
            "code_challenge_methods_supported": ["S256"], "token_endpoint_auth_methods_supported": ["none"],
            "scopes_supported": ["casebook"]}


@router.post("/oauth/register")
async def register(request: Request):
    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"error": "invalid_client_metadata"}, 400)
    uris = [u for u in body.get("redirect_uris") or [] if isinstance(u, str)]
    if not uris or not all(_redirect_ok(u) for u in uris):
        return JSONResponse({"error": "invalid_redirect_uri",
                             "error_description": "Only Claude can connect to Vellum."}, 400)
    cid = "cb_" + secrets.token_urlsafe(18)
    db.run("INSERT INTO oauth_clients(client_id, name, redirect_uris) VALUES (?,?,?)",
           cid, str(body.get("client_name") or "Claude")[:80], json.dumps(uris))
    return JSONResponse({"client_id": cid, "client_name": body.get("client_name") or "Claude", "redirect_uris": uris,
                         "grant_types": ["authorization_code", "refresh_token"], "response_types": ["code"],
                         "token_endpoint_auth_method": "none", "client_id_issued_at": int(time.time())}, 201)


# ---------- sign in and allow ----------

PAGE = """<!DOCTYPE html><html lang="en-GB"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Connect Claude to Vellum</title><style>
@font-face{{font-family:"Vellum Sans";src:url(/static/fonts/sans.woff2) format("woff2");font-weight:200 900}}
@font-face{{font-family:"Vellum Serif";src:url(/static/fonts/serif.woff2) format("woff2");font-weight:200 900}}
body{{font:15px/1.5 "Vellum Sans","Segoe UI",system-ui,sans-serif;background:#ede6d4;color:#1c1913;display:grid;place-items:center;min-height:100vh;margin:0}}
.box{{background:#faf6ec;border:1px solid #d9cdb1;border-radius:10px;padding:28px;width:100%;max-width:400px;box-sizing:border-box}}
h1{{font:600 24px/1.2 "Vellum Serif",Georgia,serif;margin:14px 0 6px}}p{{color:#6c6350;font-size:14px}}
label{{display:block;font-size:13px;font-weight:600;margin:12px 0 4px;color:#3f382c}}
input{{width:100%;box-sizing:border-box;font:inherit;padding:9px 10px;border:1px solid #c9bb98;border-radius:6px;background:#fffcf5}}
input:focus{{outline:2px solid rgba(29,76,138,.28);border-color:#1d4c8a}}
button{{margin-top:18px;width:100%;font:inherit;font-weight:600;background:#13223a;color:#f7f1e3;border:0;border-radius:6px;padding:10px;cursor:pointer}}
button:hover{{background:#22375a}}
.err{{background:#f4e0da;color:#a3302a;padding:9px 11px;border-radius:6px;font-size:14px}}
.mark{{width:36px;height:36px;border-radius:8px;background:#13223a;display:grid;place-items:center;font:500 21px "Vellum Serif",Georgia,serif;color:#ece5d3}}
ul{{font-size:14px;color:#3f382c;padding-left:18px}}</style></head><body><form class="box" method="post">
<div class="mark">V</div><h1>Connect Claude to Vellum</h1>
<p>Claude ({host}) is asking to use Vellum as you. It will be able to:</p>
<ul><li>search and read matters, documents, emails and WhatsApp chats</li><li>see and add to your to-do list, file notes and time</li>
<li>see the calendar and law updates</li></ul><p>It can't delete or send anything, or touch the accounts. Everything it does is in the activity log.</p>
{err}<label>Username</label><input name="username" autocomplete="username" required autofocus>
<label>Password</label><input name="password" type="password" autocomplete="current-password" required>
<label>6-digit code from your authenticator app</label><input name="code" inputmode="numeric" autocomplete="one-time-code" required>
{hidden}<button>Allow</button></form></body></html>"""

# After "Allow" the browser is sent back to Claude, so the form may hand over to claude.ai / claude.com only.
PAGE_CSP = ("default-src 'none'; style-src 'unsafe-inline'; font-src 'self'; "
            "form-action 'self' https://claude.ai https://claude.com; frame-ancestors 'none'; base-uri 'none'")


def _page(params: dict, err: str = ""):
    hidden = "".join(f'<input type="hidden" name="{k}" value="{html.escape(v)}">' for k, v in params.items())
    host = urllib.parse.urlparse(params.get("redirect_uri", "")).hostname or "?"
    return HTMLResponse(PAGE.format(host=html.escape(host), hidden=hidden,
                                    err=f'<div class="err">{html.escape(err)}</div>' if err else ""),
                        headers={"Content-Security-Policy": PAGE_CSP})


AUTH_KEYS = ("client_id", "redirect_uri", "state", "code_challenge", "code_challenge_method", "scope", "response_type", "resource")


@router.get("/oauth/authorize")
def authorize_page(request: Request):
    q = {k: request.query_params.get(k, "") for k in AUTH_KEYS}
    if not _registered(q["client_id"], q["redirect_uri"]):
        return HTMLResponse("<p>This sign-in link isn't valid. Start again from Claude.</p>", 400)
    if q["response_type"] != "code" or q["code_challenge_method"] != "S256" or not q["code_challenge"]:
        return RedirectResponse(q["redirect_uri"] + "?" + urllib.parse.urlencode(
            {"error": "invalid_request", "state": q["state"]}), 302)
    return _page(q)


@router.post("/oauth/authorize")
def authorize(request: Request, username: str = Form(...), password: str = Form(...), code: str = Form(...),
              client_id: str = Form(...), redirect_uri: str = Form(...), state: str = Form(""),
              code_challenge: str = Form(...), code_challenge_method: str = Form("S256"), scope: str = Form(""),
              response_type: str = Form("code"), resource: str = Form("")):
    from .main import FAILS, code_ok
    params = dict(client_id=client_id, redirect_uri=redirect_uri, state=state, code_challenge=code_challenge,
                  code_challenge_method=code_challenge_method, scope=scope, response_type=response_type, resource=resource)
    if not _registered(client_id, redirect_uri):
        return HTMLResponse("<p>This sign-in link isn't valid. Start again from Claude.</p>", 400)
    name = username.lower().strip()
    recent = [t for t in FAILS.get(name, []) if time.time() - t < 900]
    if len(recent) >= 5:
        return _page(params, "Too many wrong attempts. Wait 15 minutes and try again.")
    u = db.one("SELECT * FROM users WHERE username=?", name)
    ok = bool(u) and crypto.check_pw(password, u["pw_hash"]) and bool(u["totp_secret"]) and code_ok(u, code)
    if not ok:
        FAILS[name] = recent + [time.time()]
        db.audit(name, "claude_connect_failed")
        msg = "Sign in to Vellum once in the normal way first, to set up your 6-digit code." if u and not u["totp_secret"] \
            else "Wrong username, password or code."
        return _page(params, msg)
    FAILS.pop(name, None)
    c = secrets.token_urlsafe(32)
    db.run("INSERT INTO oauth_codes(code_hash, client_id, user_id, redirect_uri, challenge, expires) VALUES (?,?,?,?,?,?)",
           _h(c), client_id, u["id"], redirect_uri, code_challenge, time.time() + 300)
    db.audit(u["username"], "claude_connected")
    return RedirectResponse(redirect_uri + ("&" if "?" in redirect_uri else "?") + urllib.parse.urlencode(
        {"code": c, "state": state}), 302)


def _issue(client_id: str, user_id: int):
    access, refresh = secrets.token_urlsafe(32), secrets.token_urlsafe(40)
    db.run("INSERT INTO oauth_tokens(token_hash, kind, client_id, user_id, expires) VALUES (?,?,?,?,?)",
           _h(access), "access", client_id, user_id, time.time() + ACCESS_SECS)
    db.run("INSERT INTO oauth_tokens(token_hash, kind, client_id, user_id, expires) VALUES (?,?,?,?,?)",
           _h(refresh), "refresh", client_id, user_id, time.time() + REFRESH_SECS)
    return JSONResponse({"access_token": access, "token_type": "Bearer", "expires_in": ACCESS_SECS,
                         "refresh_token": refresh, "scope": "casebook"}, headers={"Cache-Control": "no-store"})


def _err(code, desc=""):
    return JSONResponse({"error": code, "error_description": desc}, 400, headers={"Cache-Control": "no-store"})


@router.post("/oauth/token")
async def token(request: Request):
    form = await request.form()
    grant, client_id = form.get("grant_type"), form.get("client_id", "")
    if grant == "authorization_code":
        r = db.one("SELECT * FROM oauth_codes WHERE code_hash=?", _h(form.get("code", "")))
        if r:
            db.run("DELETE FROM oauth_codes WHERE code_hash=?", r["code_hash"])     # single use
        if not r or r["expires"] < time.time() or (client_id and client_id != r["client_id"]) \
                or form.get("redirect_uri", r["redirect_uri"]) != r["redirect_uri"]:
            return _err("invalid_grant", "The sign-in code has expired. Try connecting again.")
        verifier = form.get("code_verifier", "")
        calc = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
        if not verifier or calc != r["challenge"]:
            return _err("invalid_grant", "PKCE check failed")
        return _issue(r["client_id"], r["user_id"])
    if grant == "refresh_token":
        r = db.one("SELECT * FROM oauth_tokens WHERE token_hash=? AND kind='refresh'", _h(form.get("refresh_token", "")))
        if not r or r["expires"] < time.time() or (client_id and client_id != r["client_id"]):
            return _err("invalid_grant", "Sign in again")
        db.run("DELETE FROM oauth_tokens WHERE token_hash=?", r["token_hash"])     # rotate
        if not db.one("SELECT id FROM users WHERE id=?", r["user_id"]):
            return _err("invalid_grant", "This person no longer has a Vellum account")
        return _issue(r["client_id"], r["user_id"])
    return _err("unsupported_grant_type")


# ---------- the MCP endpoint ----------

def _who(request: Request):
    auth = request.headers.get("authorization", "")
    if not auth.lower().startswith("bearer "):
        return None
    r = db.one("SELECT * FROM oauth_tokens WHERE token_hash=? AND kind='access'", _h(auth[7:].strip()))
    if not r or r["expires"] < time.time():
        return None
    return db.one("SELECT id, username, name, role FROM users WHERE id=?", r["user_id"])


def _401(request: Request):
    return Response(status_code=401, headers={"WWW-Authenticate": f'Bearer resource_metadata="{base(request)}/.well-known/oauth-protected-resource", scope="casebook"'})


def _schema(props: dict, required=()):
    return {"type": "object", "properties": props, "required": list(required)}


TOOLS = [
    {"name": "search_vellum", "description": "Search Vellum (clients, matters, documents, emails, WhatsApp chats, notes) by words, names or references. Returns matters and documents with their ids.",
     "inputSchema": _schema({"query": {"type": "string"}, "matter_id": {"type": "integer", "description": "Only search this matter"}}, ["query"])},
    {"name": "how_we_work", "description": "The firm's own instructions for how it does its work (style, letters, advice, checklists) and its examples of good work. Read it before drafting anything or advising on a matter, and follow it.",
     "inputSchema": _schema({"matter_id": {"type": "integer", "description": "The matter, to get the rules for its area and type"}})},
    {"name": "work_out_deadline", "description": "Count a deadline exactly from the rule that sets it (First-tier and Upper Tribunal rules, Family Procedure Rules, Home Office rules), skipping weekends and England and Wales bank holidays where the rule says so. Call with no rule to list the rules. Use it instead of counting days yourself and quote its working and authority; then add the date with add_todo (kind deadline).",
     "inputSchema": _schema({"rule": {"type": "string", "description": "rule key from the list"}, "start": {"type": "string", "description": "YYYY-MM-DD the rule counts from"},
                             "start2": {"type": "string", "description": "YYYY-MM-DD, only where the rule needs a second date"},
                             "n": {"type": "integer", "description": "days, only for custom_after / custom_before"},
                             "counting": {"type": "string", "enum": ["ftt", "ut", "family", "office"], "description": "only for custom rules"},
                             "matter_id": {"type": "integer", "description": "to list only the rules for this matter's area"}})},
    {"name": "read_example", "description": "Read one of the firm's examples of its own work (listed by how_we_work), to copy its style and layout.",
     "inputSchema": _schema({"example_id": {"type": "integer"}}, ["example_id"])},
    {"name": "list_matters", "description": "List matters whose client name, title or reference contains the text (empty for the latest).",
     "inputSchema": _schema({"text": {"type": "string"}})},
    {"name": "matter_overview", "description": "A matter's record (client, dates, status, people, tasks, money, time) and every document on it with ids.",
     "inputSchema": _schema({"matter_id": {"type": "integer"}}, ["matter_id"])},
    {"name": "read_document", "description": "Read a document's text (Word, PDF, email, WhatsApp chat). Long documents come in parts: part=2, 3...",
     "inputSchema": _schema({"document_id": {"type": "integer"}, "part": {"type": "integer"}}, ["document_id"])},
    {"name": "my_todo", "description": "The signed-in person's to-do list in Vellum (or someone else's, by name), with due dates.",
     "inputSchema": _schema({"person": {"type": "string"}})},
    {"name": "add_todo", "description": "Add an item to a Vellum to-do list and calendar, optionally on a matter, with a due date (YYYY-MM-DD) and person (defaults to the signed-in person). Use kind 'deadline' or 'hearing' for key dates (shown in red on the calendar), e.g. an appeal deadline (count it with work_out_deadline first) or a visa expiry.",
     "inputSchema": _schema({"title": {"type": "string"}, "matter_id": {"type": "integer"}, "due_date": {"type": "string"},
                             "person": {"type": "string"}, "kind": {"type": "string", "enum": ["task", "deadline", "hearing", "appointment"]},
                             "urgent": {"type": "boolean"}}, ["title"])},
    {"name": "complete_todo", "description": "Tick off a to-do item by its id.", "inputSchema": _schema({"task_id": {"type": "integer"}}, ["task_id"])},
    {"name": "add_note", "description": "Add a file note to a matter.",
     "inputSchema": _schema({"matter_id": {"type": "integer"}, "title": {"type": "string"}, "text": {"type": "string"}}, ["matter_id", "title", "text"])},
    {"name": "record_time", "description": "Record time on a matter for the signed-in person, in minutes (rounded up to 6-minute units).",
     "inputSchema": _schema({"matter_id": {"type": "integer"}, "minutes": {"type": "integer"}, "description": {"type": "string"},
                             "date": {"type": "string"}}, ["matter_id", "minutes", "description"])},
    {"name": "calendar", "description": "Hearings, deadlines, tasks and bookings between two dates (YYYY-MM-DD).",
     "inputSchema": _schema({"start": {"type": "string"}, "end": {"type": "string"}}, ["start", "end"])},
    {"name": "law_updates", "description": "Recent changes to immigration and family law and guidance that Vellum found (GOV.UK and new judgments).",
     "inputSchema": _schema({"area": {"type": "string", "enum": ["immigration", "family", ""]}, "days": {"type": "integer"}})},
    {"name": "convert_currency", "description": "Convert an amount to pounds at the OANDA rate (the rate the Home Office uses) for a date.",
     "inputSchema": _schema({"amount": {"type": "number"}, "currency": {"type": "string"}, "date": {"type": "string"}}, ["amount", "currency"])},
    {"name": "write_document", "description": "Save a new Word document on a matter (in Drafts), written in simple Markdown: # headings, - bullets, **bold**, | tables |. It waits in 'To check' for a person.",
     "inputSchema": _schema({"matter_id": {"type": "integer"}, "filename": {"type": "string", "description": "e.g. 'Draft witness statement.docx'"}, "content": {"type": "string"}}, ["matter_id", "filename", "content"])},
    {"name": "form_fields", "description": "List the fillable parts of a Word (.docx) or PDF form on file. PDFs: the form field names, types and options. Word: table cells and lines with keys like T0R2C1 or P14.",
     "inputSchema": _schema({"document_id": {"type": "integer"}}, ["document_id"])},
    {"name": "fill_form", "description": "Fill a Word or PDF form on file and save the result as a NEW document on the matter (the original is untouched). values maps field keys from form_fields to text. For PDF tick boxes use the option value shown, e.g. '/Yes'. Leave out anything the file doesn't show.",
     "inputSchema": _schema({"document_id": {"type": "integer"}, "values": {"type": "object", "additionalProperties": {"type": "string"}}, "filename": {"type": "string"}}, ["document_id", "values"])},
    {"name": "save_official_form", "description": "Download an official blank form or guidance file from a GOV.UK, justice.gov.uk or judiciary.uk address and save it on the matter, so it can be read or filled.",
     "inputSchema": _schema({"matter_id": {"type": "integer"}, "url": {"type": "string"}, "filename": {"type": "string"}}, ["matter_id", "url"])},
    {"name": "client_progress", "description": "Where a matter stands for the client: its stages and the current one, when the client was last updated, and the documents still needed from the client (with how often they've been chased).",
     "inputSchema": _schema({"matter_id": {"type": "integer"}}, ["matter_id"])},
    {"name": "set_stage", "description": "Move a matter to one of its stages (use client_progress for the names). This only records the stage: nothing is sent to the client.",
     "inputSchema": _schema({"matter_id": {"type": "integer"}, "stage": {"type": "string"}}, ["matter_id", "stage"])},
    {"name": "ask_client_for", "description": "Add documents or information to the matter's 'Still needed from the client' list, one short item each (e.g. 'Bank statements for the last 6 months'). Staff then chase the client from Vellum. Nothing is sent automatically.",
     "inputSchema": _schema({"matter_id": {"type": "integer"}, "items": {"type": "array", "items": {"type": "string"}}}, ["matter_id", "items"])},
]
READ_ONLY = {"search_vellum", "client_progress", "how_we_work", "read_example", "list_matters", "matter_overview", "read_document", "form_fields", "my_todo", "calendar", "law_updates", "convert_currency"}
for t in TOOLS:
    t["annotations"] = {"readOnlyHint": t["name"] in READ_ONLY, "destructiveHint": False}


def _pdf_pages(data: bytes, max_pages=12, width=1400):
    """A scanned PDF as JPEG page images, for Claude to read."""
    import io
    import pypdfium2
    pdf = pypdfium2.PdfDocument(data)
    out = []
    for i in range(min(len(pdf), max_pages)):
        page = pdf[i]
        img = page.render(scale=width / max(page.get_width(), 1)).to_pil().convert("RGB")
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=72)
        out.append(base64.b64encode(buf.getvalue()).decode())
    return out, len(pdf)


def _blocks(out):
    """Tool output as MCP content: text stays text; pictures and scans come back as images Claude can read."""
    if not isinstance(out, list):
        return out
    content = []
    for b in out:
        if b.get("type") == "text":
            content.append({"type": "text", "text": b["text"]})
        elif b.get("type") == "image":
            content.append({"type": "image", "data": b["source"]["data"], "mimeType": b["source"]["media_type"]})
        elif b.get("type") == "document":
            try:
                pages, total = _pdf_pages(base64.b64decode(b["source"]["data"]))
                content += [{"type": "image", "data": p, "mimeType": "image/jpeg"} for p in pages]
                if total > len(pages):
                    content.append({"type": "text", "text": f"(Showing the first {len(pages)} of {total} pages. Open it in Vellum for the rest.)"})
            except Exception:
                content.append({"type": "text", "text": "(This scan couldn't be shown here. Open it in Vellum.)"})
    return content


def call(name: str, a: dict, u: dict):
    from . import access
    access.guard(a, u)
    hid = access.hidden(u)
    chat = {"who": u["name"] + " via Claude", "made": [], "hidden": hid}
    if name == "search_vellum":
        return assistant.run_tool("find", {"query": a["query"], "matter_id": a.get("matter_id")}, chat)
    if name == "work_out_deadline":
        from . import workflows
        m = db.one("SELECT area FROM matters WHERE id=?", a["matter_id"]) if a.get("matter_id") else None
        return workflows.tool_text(a, m["area"] if m else None)
    if name == "how_we_work":
        m = db.one("SELECT area, matter_type FROM matters WHERE id=?", a["matter_id"]) if a.get("matter_id") else None
        t = playbook.text_for(m["area"] if m else None, m["matter_type"] if m else None)
        return (t or "The firm hasn't written down any instructions yet. Work carefully, in plain British English.") + \
            "\n\nAlways: UK law and real UK authorities only (never invent a citation: write [authority needed - solicitor to find]); " \
            "apply the rules in force today and mark anything unsure with [CHECK]; money in pounds at the OANDA rate; " \
            "everything you write is a draft for a solicitor; never send anything to a client or the other side."
    if name in ("list_matters", "matter_overview", "read_document", "add_note", "write_document",
                "read_example", "form_fields", "fill_form", "save_official_form"):
        return _blocks(assistant.run_tool(name, a, chat))
    if name == "my_todo":
        who = a.get("person") or u["name"]
        rows = db.rows("""SELECT t.id, t.title, t.due_date, t.urgent, m.ref, c.name AS client, m.id AS mid FROM tasks t
                          LEFT JOIN matters m ON m.id=t.matter_id LEFT JOIN clients c ON c.id=m.client_id
                          WHERE t.done=0 AND COALESCE(t.dismissed,0)=0 AND t.assigned_to=?
                          ORDER BY t.due_date IS NULL, t.due_date LIMIT 100""", who)
        rows = [r for r in rows if r["mid"] not in hid]
        return "\n".join(f"task id={r['id']}: {r['title']}" + (f" (due {r['due_date']})" if r["due_date"] else "")
                         + (" URGENT" if r["urgent"] else "") + (f" [{r['ref']} {r['client']}]" if r["ref"] else "")
                         for r in rows) or f"{who} has nothing on their to-do list."
    if name == "add_todo":
        due = a.get("due_date") or None
        if due and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", due):
            return "due_date must be YYYY-MM-DD"
        if a.get("matter_id") and not db.one("SELECT id FROM matters WHERE id=?", a["matter_id"]):
            return "No such matter"
        kind = a.get("kind") if a.get("kind") in ("deadline", "hearing", "appointment") else None
        tid = db.run("INSERT INTO tasks(matter_id, title, due_date, assigned_to, created_by, kind, urgent) VALUES (?,?,?,?,?,?,?)",
                     a.get("matter_id"), a["title"][:200], due, a.get("person") or u["name"], chat["who"], kind,
                     1 if (a.get("urgent") or kind in ("deadline", "hearing")) else 0)
        return f"Added to {a.get('person') or u['name']}'s to-do list and the calendar in Vellum (task id={tid})."
    if name == "complete_todo":
        db.run("UPDATE tasks SET done=1 WHERE id=?", a["task_id"])
        return "Ticked off."
    if name == "record_time":
        import math
        if not db.one("SELECT id FROM matters WHERE id=?", a["matter_id"]):
            return "No such matter"
        from .main import user_rate
        mins = max(1, math.ceil(int(a["minutes"]) / 6)) * 6
        db.run("INSERT INTO time_entries(matter_id, user_name, entry_date, minutes, description, rate_pence) VALUES (?,?,?,?,?,?)",
               a["matter_id"], u["name"], a.get("date") or datetime.date.today().isoformat(), mins, a["description"][:300], user_rate(u["name"]))
        return f"Recorded {mins} minutes ({mins // 6} units)."
    if name == "calendar":
        evs = [e for e in workspace.events(a["start"], a["end"]) if e.get("matter_id") not in hid]
        return "\n".join(f"{e['date']}{' ' + e['time'] if e.get('time') else ''} {e['kind']}: {e['title']}"
                         + (f" [{e['ref']} {e['client']}]" if e.get("ref") else "") + (f" ({e['who']})" if e.get("who") else "")
                         for e in evs) or "Nothing in those dates."
    if name == "law_updates":
        return lawupdates.context(a.get("area") or "", int(a.get("days") or 60), 40).strip() or "No recent updates."
    if name == "convert_currency":
        r = currency.convert(float(a["amount"]), a["currency"], a.get("date") or None, u["name"])
        return r["text"] if not r.get("needed") else f"No OANDA rate available automatically. Check {r['link']}"
    if name in ("client_progress", "set_stage", "ask_client_for"):
        m = db.one("SELECT * FROM matters WHERE id=?", a.get("matter_id"))
        if not m:
            return "No such matter"
        m = dict(m)
        if name == "set_stage":
            if a["stage"] not in clientcare.stage_names(m):
                return "Not one of this matter's stages: " + ", ".join(clientcare.stage_names(m))
            clientcare.set_stage(m["id"], a["stage"], chat["who"])
            db.audit(u["username"], "stage_changed", m["id"], a["stage"] + " (via Claude)")
            return f"Moved to \"{a['stage']}\". Nothing was sent to the client: staff send the update from Vellum."
        if name == "ask_client_for":
            have = {n["item"].lower() for n in clientcare.needs(m["id"], open_only=True)}
            items = [str(x).strip()[:200] for x in a.get("items") or [] if str(x).strip() and str(x).strip().lower() not in have]
            for it in items:
                db.run("INSERT INTO client_needs(matter_id, item, created_by) VALUES (?,?,?)", m["id"], it, chat["who"])
            return f"Added {len(items)} item(s) to the list of things still needed from the client." if items else "Those are already on the list."
        p = clientcare.progress(m)
        lines = [f"Stages: {' > '.join(p['stages'])}", f"Current stage: {p['stage'] or 'not set'}",
                 f"Client last updated: {p['last_update_at'] or 'never'}" + (f" ({p['days_since_update']} days ago)" if p["last_update_at"] else "")
                 + (" - an update is due" if p["update_due"] else "")]
        owed = [n for n in p["needs"] if not n["received_at"]]
        lines.append("Still needed from the client:" + ("".join(f"\n- {n['item']} (asked {n['requested_at']}" + (f", chased {n['chase_count']}x" if n["chase_count"] else "") + ")" for n in owed) if owed else " nothing"))
        got = [n for n in p["needs"] if n["received_at"]]
        if got:
            lines.append("Received: " + "; ".join(f"{n['item']} ({n['received_at']})" for n in got))
        return "\n".join(lines)
    return f"Unknown tool {name}"


# Ready-made jobs. In Claude they appear under the + button (Vellum), so staff can pick one instead of typing.
_FIND = ("Use the Vellum connector. Find the matter for {matter} with search_vellum, open it with matter_overview, "
         "and read how_we_work for it first. ")
PROMPTS = [
    {"name": "summarise_matter", "title": "Summarise a matter",
     "description": "Where the matter stands: what has happened, what's outstanding, the next deadline.",
     "text": _FIND + "Read the whole file (documents, emails, WhatsApp chats, notes). Tell me where this matter stands: "
             "what has happened so far, what is outstanding and from whom, the next deadline and anything urgent. Keep it short."},
    {"name": "whats_missing", "title": "What's missing from the file?",
     "description": "Checks the file against the route's requirements and lists exactly what's missing.",
     "text": _FIND + "Check this file for what is missing, like an experienced caseworker would before submitting.\n"
             "1. Work out the exact application or appeal route from the file (e.g. spouse/partner visa under Appendix FM with the financial "
             "requirement under Category A or B and Appendix FM-SE; settlement; citizenship; human rights or asylum appeal; family court "
             "application). If it isn't clear, say what you assumed and ask.\n"
             "2. List every document and piece of information that route needs, using the rules and Home Office guidance in force today "
             "(check GOV.UK if unsure), including the required period and form (e.g. 6 months of payslips and matching bank statements for "
             "Category A, 12 months for Category B; translations with translator certification).\n"
             "3. Check each requirement against what is actually on file. Be exact: name each missing month (e.g. \"March 2026 payslip "
             "missing\"), gaps in bank statements, documents out of date or outside the required period, figures that don't match, missing "
             "pages and translations, and evidence for the wrong period or route.\n"
             "4. Flag first anything that takes a long time to get (from abroad, from official bodies).\n"
             "Save it on the matter with write_document as \"What's missing\" (a checklist: requirement, on file?, what's missing). Then give "
             "me the short list and draft a plain-English email to the client asking for exactly those items. Don't send anything."},
    {"name": "deal_with_letter", "title": "Deal with a letter, order or direction",
     "description": "Reads it, says what it requires and by when, does the work and adds the deadlines.",
     "args": [("letter", "Which letter, order or direction (leave blank for the latest)", False)],
     "text": _FIND + "Read {letter} on this matter. Tell me exactly what it requires, from whom and by when. Then do the work: if it needs "
             "a form, find it on file or on GOV.UK (save_official_form), fill it from everything on the matter (fill_form) and save the draft. "
             "Add each deadline with add_todo (kind 'deadline' or 'hearing'). Finish with what is still needed from the client or from me."},
    {"name": "options_advice", "title": "Options and next steps",
     "description": "Every possible outcome and route from here, with the evidence each one needs.",
     "text": _FIND + "Set out every realistic option from here and what each leads to (e.g. error of law granted means a fresh hearing, so "
             "back to stage one). Compare the Home Office's reasons with the judge's findings where there are both. For each option, list "
             "the narrowest evidence needed, and flag first anything that takes long to get from abroad. Then draft a plain-English email to "
             "the client explaining the options. Save both on the matter with write_document. Don't send anything."},
    {"name": "client_update", "title": "Update the client",
     "description": "A short plain-English update email for the client, saved as a draft.",
     "text": _FIND + "Check client_progress for the stage and anything still needed from the client. Draft a short, plain-English email to the client saying where their matter is, what we are waiting for, what they need "
             "to do (with dates) and what happens next. Save it on the matter with write_document as \"Client update\". Don't send it."},
    {"name": "chronology", "title": "Make a chronology",
     "description": "Every dated event in a table, with the document it comes from and conflicts flagged.",
     "text": _FIND + "Read every document, email, WhatsApp chat and note on the matter and make a chronology: one table with the columns "
             "Date | What happened | Source, oldest first. Include applications, decisions, letters, hearings and directions, and the life "
             "events that matter (entry to the UK, marriage, births, separation, incidents). Where documents disagree, add a row starting "
             "[CONFLICT]. After the table list Gaps: events mentioned but not evidenced. Save it on the matter with write_document as \"Chronology\"."},
    {"name": "evidence_table", "title": "Make an evidence table",
     "description": "Payslips and bank statements (or any documents) side by side, with what doesn't match.",
     "args": [("columns", "What to put in the columns (leave blank for payslips and bank statements)", False)],
     "text": _FIND + "Make an evidence table: one row per document (or per pay period or statement period), first column Document, then "
             "these columns: {columns}. Copy dates and amounts exactly; write - where a document doesn't show it, never guess. Then list "
             "what doesn't match (e.g. a payslip with no matching deposit, different employer names, net pay that differs from the amount "
             "paid in) and missing months or pages. Save it on the matter with write_document as \"Evidence table\"."},
    {"name": "reuse_earlier_work", "title": "Reuse earlier work for this client",
     "description": "Finds a document on another matter (e.g. an old cover letter), brings the law up to date and rewrites the part you want for this client.",
     "args": [("earlier", "Which earlier document, e.g. \"Jeffrey's cover letter\"", True),
              ("part", "Which part to reuse, e.g. \"the suitability section\" (blank for all of it)", False)],
     "text": _FIND + "Then find {earlier} with search_vellum (it is on another matter; use matter_overview on that matter if search "
             "misses it) and read it with read_document. Don't copy it onto this matter. Take {part} and write it again for THIS client:\n"
             "1. Law: the earlier text may be years old. Check every rule, paragraph number, guidance and threshold it relies on against "
             "GOV.UK and legislation.gov.uk as in force today (or on the planned application date shown on the matter). Rules get replaced "
             "and renumbered (e.g. Part 9 and Appendix FM's own suitability paragraphs became Part Suitability from 11 November 2025). "
             "Use the current wording and numbers.\n"
             "2. Facts: use only this client's facts from this matter's documents. Where the file doesn't say, write [CHECK: ...].\n"
             "3. Don't copy blindly: keep the structure and arguments that still fit, drop what doesn't, add what this client needs.\n"
             "4. Nothing about the earlier client (names, dates, references, facts) may appear.\n"
             "Save it on this matter with write_document, ending with a \"For checking\" list: what changed in the law (with the GOV.UK "
             "page), this client's facts used and where they came from, what was left out, and anything to check."},
    {"name": "my_day", "title": "My day",
     "description": "Your to-do list, today's hearings and bookings, and deadlines in the next two weeks.",
     "text": "Use the Vellum connector. Show my to-do list (my_todo) and the calendar from today for 14 days (calendar). "
             "Put overdue items and deadlines first, then today, then the rest of the week. Keep it short."},
]
for _p in PROMPTS:
    _p["arguments"] = ([] if _p["name"] == "my_day" else [{"name": "matter", "description": "Client name or matter reference", "required": True}]) + \
        [{"name": n, "description": d, "required": r} for n, d, r in _p.get("args", [])]


def prompt_text(name: str, args: dict) -> str:
    p = next(x for x in PROMPTS if x["name"] == name)
    vals = {"matter": (args.get("matter") or "").strip() or "the matter I mean (ask me which)",
            "letter": (args.get("letter") or "").strip() or "the latest letter, order or direction",
            "earlier": (args.get("earlier") or "").strip() or "the earlier document I mean (ask me which)",
            "part": (args.get("part") or "").strip() or "the whole document",
            "columns": (args.get("columns") or "").strip() or "type of document, date or period, name on it, employer or bank, "
                       "gross pay, net pay, paid into the bank (date and amount), closing balance"}
    return p["text"].format(**vals)


def all_prompts() -> list[dict]:
    """The ready-made jobs plus the firm's own (How we work > Our own jobs for Claude)."""
    out = [{k: p[k] for k in ("name", "title", "description", "arguments")} for p in PROMPTS]
    for j in playbook.jobs():
        out.append({"name": f"firm_job_{j['id']}", "title": j["title"], "description": "One of the firm's own jobs.",
                    "arguments": [{"name": "matter", "description": "Client name or matter reference", "required": True}] if j.get("matter") else []})
    return out


def any_prompt_text(name: str, args: dict) -> str | None:
    if name in {p["name"] for p in PROMPTS}:
        return prompt_text(name, args)
    m = re.fullmatch(r"firm_job_(\d+)", name or "")
    j = next((x for x in playbook.jobs() if m and x["id"] == int(m.group(1))), None)
    if not j:
        return None
    head = _FIND.format(matter=(args.get("matter") or "").strip() or "the matter I mean (ask me which)") if j.get("matter") \
        else "Use the Vellum connector. Read how_we_work first. "
    return head + j["text"]


@router.post("/mcp")
async def mcp(request: Request):
    u = _who(request)
    if not u:
        return _401(request)
    try:
        msg = await request.json()
    except Exception:
        return JSONResponse({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}, 400)
    if isinstance(msg, list):
        return JSONResponse({"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Batches not supported"}}, 400)
    mid, method, params = msg.get("id"), msg.get("method"), msg.get("params") or {}
    if mid is None:                      # a notification (e.g. notifications/initialized)
        return Response(status_code=202)

    def ok(result):
        return JSONResponse({"jsonrpc": "2.0", "id": mid, "result": result})

    if method == "initialize":
        v = params.get("protocolVersion")
        return ok({"protocolVersion": v if v in PROTOCOL_VERSIONS else PROTOCOL_VERSIONS[0],
                   "capabilities": {"tools": {"listChanged": False}, "prompts": {"listChanged": False}},
                   "serverInfo": {"name": "casebook", "title": f"Vellum ({db.setting('firm_name') or 'the firm'})", "version": "1.0"},
                   "instructions": f"Vellum is {db.setting('firm_name') or 'the firm'}'s case management system (family, immigration, asylum and human rights). "
                                   "Find things with search_vellum, then matter_overview and read_document (scans and photos come back as images). "
                                   "Before drafting or advising on a matter, read how_we_work and follow it. Save drafts on the matter with "
                                   "write_document or fill_form; they wait in 'To check' for a solicitor. Put deadlines in with add_todo "
                                   "(kind 'deadline'). UK law and real authorities only: never invent a citation. Apply the rules in force "
                                   "today. Money in pounds at OANDA rates. Never send anything to a client or the other side."})
    if method == "ping":
        return ok({})
    if method == "tools/list":
        return ok({"tools": TOOLS})
    if method == "prompts/list":
        return ok({"prompts": all_prompts()})
    if method == "prompts/get":
        name = params.get("name")
        text = any_prompt_text(name, params.get("arguments") or {})
        if text is None:
            return JSONResponse({"jsonrpc": "2.0", "id": mid, "error": {"code": -32602, "message": f"Unknown prompt {name}"}})
        desc = next((p["description"] for p in all_prompts() if p["name"] == name), "")
        return ok({"description": desc, "messages": [{"role": "user", "content": {"type": "text", "text": text}}]})
    if method == "tools/call":
        name, args = params.get("name"), params.get("arguments") or {}
        if name not in {t["name"] for t in TOOLS}:
            return JSONResponse({"jsonrpc": "2.0", "id": mid, "error": {"code": -32602, "message": f"Unknown tool {name}"}})
        try:
            out = call(name, args, u)
            db.audit(u["username"], "claude_" + name, args.get("matter_id"), json.dumps(args)[:200])
            content = out if isinstance(out, list) else [{"type": "text", "text": out}]
            return ok({"content": content, "isError": False})
        except Exception as e:
            return ok({"content": [{"type": "text", "text": f"That didn't work: {e}"}], "isError": True})
    return JSONResponse({"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": "Method not found"}})


@router.get("/mcp")
def mcp_get(request: Request):
    if not _who(request):
        return _401(request)
    return Response(status_code=405)     # no server-sent stream: every answer comes back on the POST


@router.get("/api/claude-connector")
def connector_info(request: Request):
    return {"url": base(request) + "/mcp"}
