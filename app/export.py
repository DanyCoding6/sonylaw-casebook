"""Export everything: the firm's data as ordinary files, readable without Vellum.

A firm's data is its own. Vellum gives it all back at any time, with one button:

    Matters/<ref> - <client>/<folder>/<file>     every document, decrypted, original names
    Matters/<ref> - <client>/Matter details.txt  details, people, stages, notes, tasks and time
    Spreadsheets/<table>.csv                     every table (passwords and secret keys left out)
    READ ME.txt

The export is NOT encrypted, so it holds every client's data in readable form.
It's made in the background, kept for 24 hours, then deleted."""
import csv
import io
import os
import re
import sqlite3
import threading
import time
import zipfile
from datetime import datetime

from . import db, crypto

SKIP_TABLES = {"oauth_clients", "oauth_codes", "oauth_tokens", "settings", "sqlite_sequence", "assistant_chats", "assistant_msgs"}
SECRET_COLS = re.compile(r"pw_hash|password|totp|secret|token|api_key|refresh|access", re.I)
STATE = {"state": "idle", "done": 0, "total": 0, "file": None, "error": None, "started": None, "by": None}
LOCK = threading.Lock()


def _dir():
    d = os.path.join(db.DATA_DIR, "exports")
    os.makedirs(d, exist_ok=True)
    return d


def _clean(s: str) -> str:
    return re.sub(r'[\\/:*?"<>|\r\n\t]+', " ", s or "").strip()[:100] or "untitled"


def _tables(conn):
    return [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE '%fts%' ORDER BY name")
            if r[0] not in SKIP_TABLES]


def _csv(conn, table) -> bytes:
    cur = conn.execute(f'SELECT * FROM "{table}"')
    cols = [d[0] for d in cur.description]
    keep = [i for i, c in enumerate(cols) if not SECRET_COLS.search(c)]
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow([cols[i] for i in keep])
    for row in cur:
        w.writerow(["" if row[i] is None else row[i] for i in keep])
    return ("﻿" + buf.getvalue()).encode("utf-8")   # BOM so Excel shows £ and accents properly


def matter_text(mid: int) -> str:
    m = db.one("SELECT * FROM matters WHERE id=?", mid)
    c = db.one("SELECT * FROM clients WHERE id=?", m["client_id"])
    out = [f"{m['ref']} · {c['name']} · {m['title']}", "=" * 60, ""]
    for k, lbl in (("area", "Area"), ("matter_type", "Type"), ("status", "Status"), ("stage", "Stage"), ("forum", "Court / tribunal"),
                   ("court_ref", "Court ref"), ("fee_earner", "Fee earner"), ("person_responsible", "Person responsible"),
                   ("person_acting", "Person acting"), ("funding", "Funding"), ("next_date", "Next key date"),
                   ("next_date_note", "About the next date"), ("created_at", "Opened"), ("closed_at", "Closed")):
        if m.get(k):
            out.append(f"{lbl}: {m[k]}")
    if m.get("notes"):
        out += ["", "Notes:", m["notes"]]
    out += ["", "CLIENT", "-" * 60]
    for k in ("name", "dob", "nationality", "language", "email", "phone", "address", "ho_ref", "passport_no"):
        if c.get(k):
            out.append(f"{k.replace('_', ' ').title()}: {c[k]}")
    cards = db.rows("""SELECT mc.role, mc.reference, k.* FROM matter_cards mc JOIN cards k ON k.id=mc.card_id WHERE mc.matter_id=?""", mid)
    if cards:
        out += ["", "PEOPLE AND ORGANISATIONS", "-" * 60]
        out += [f"{k['role']}: {k['name']}{' (' + k['organisation'] + ')' if k['organisation'] else ''} {k['email'] or ''} {k['phone'] or ''} "
                f"{'Ref ' + (k['reference'] or '') if k['reference'] else ''}".strip() for k in cards]
    try:
        needs = db.rows("SELECT * FROM client_needs WHERE matter_id=? ORDER BY id", mid)
    except sqlite3.OperationalError:
        needs = []
    if needs:
        out += ["", "DOCUMENTS ASKED FOR FROM THE CLIENT", "-" * 60]
        out += [f"[{'x' if n['received_at'] else ' '}] {n['item']} (asked {n['requested_at']}"
                f"{', received ' + n['received_at'] if n['received_at'] else ''})" for n in needs]
    notes = db.rows("SELECT * FROM notes WHERE matter_id=? ORDER BY id", mid)
    if notes:
        out += ["", "NOTES AND COMMENTS", "-" * 60]
        for n in notes:
            out += [f"{n['created_at']} · {n['created_by'] or ''} · {n['title'] or n['kind'] or ''}", n["body"] or "", ""]
    tasks = db.rows("SELECT * FROM tasks WHERE matter_id=? ORDER BY id", mid)
    if tasks:
        out += ["", "TASKS AND DEADLINES", "-" * 60]
        out += [f"[{'x' if t['done'] else ' '}] {t['due_date'] or 'no date'} · {t['title']} · {t['assigned_to'] or ''}" for t in tasks]
    time_ = db.rows("SELECT * FROM time_entries WHERE matter_id=? ORDER BY entry_date", mid)
    if time_:
        out += ["", "TIME RECORDED", "-" * 60]
        out += [f"{t['entry_date']} · {t['user_name'] or ''} · {t['minutes']} min · {t['description'] or ''}" for t in time_]
    return "\n".join(out) + "\n"


def _add_matter(z: zipfile.ZipFile, m: dict, prefix: str, tick=None):
    base = f"{prefix}{_clean(m['ref'] + ' - ' + m['client'])}/"
    z.writestr(base + "Matter details.txt", matter_text(m["id"]).encode("utf-8"))
    used = set()
    for d in db.rows("SELECT * FROM documents WHERE matter_id=? AND deleted_at IS NULL ORDER BY id", m["id"]):
        folder = _clean(d["category"] or "Documents")
        name = _clean(d["filename"])
        path = f"{base}{folder}/{name}"
        stem, dot, ext = name.rpartition(".")
        n = 2
        while path.lower() in used:
            path = f"{base}{folder}/{stem or name} ({n}){dot}{ext if stem else ''}"
            n += 1
        used.add(path.lower())
        try:
            z.writestr(path, crypto.load(d["stored_name"]))
        except Exception as e:   # a missing file shouldn't stop the whole export
            z.writestr(path + " (MISSING).txt", f"This file could not be read: {e}")
        if tick:
            tick()


def matter_zip(mid: int) -> bytes:
    m = db.one("SELECT m.*, c.name AS client FROM matters m JOIN clients c ON c.id=m.client_id WHERE m.id=?", mid)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        _add_matter(z, m, "")
    return buf.getvalue()


README = """This is a full export of {firm}'s data from Vellum, made on {when} by {who}.

Matters/      one folder per matter: every document in its folder, plus "Matter details.txt"
              (client, people, stage, notes, tasks, documents asked for, time)
Spreadsheets/ every table as a CSV file that opens in Excel. Passwords and secret keys are left out.

Money is in pence in the spreadsheets (12345 = £123.45).

THIS EXPORT IS NOT ENCRYPTED. It holds every client's personal data. Keep it somewhere safe,
don't email it, and delete it when it is no longer needed (UK GDPR).
"""


def _run(who: str):
    path = os.path.join(_dir(), f"vellum-export-{datetime.now():%Y-%m-%d_%H%M}.zip")
    try:
        matters = db.rows("SELECT m.*, c.name AS client FROM matters m JOIN clients c ON c.id=m.client_id ORDER BY m.ref")
        with LOCK:
            STATE["total"] = db.one("SELECT COUNT(*) AS n FROM documents WHERE deleted_at IS NULL")["n"] + len(matters)

        def tick():
            with LOCK:
                STATE["done"] += 1
        with zipfile.ZipFile(path + ".part", "w", zipfile.ZIP_DEFLATED, allowZip64=True) as z:
            z.writestr("READ ME.txt", README.format(firm=db.setting("firm_name", "the firm"), when=f"{datetime.now():%d %B %Y at %H:%M}",
                                                    who=who))
            conn = db.connect()
            try:
                for t in _tables(conn):
                    z.writestr(f"Spreadsheets/{t}.csv", _csv(conn, t))
            finally:
                conn.close()
            for m in matters:
                _add_matter(z, m, "Matters/", tick)
                tick()
        os.replace(path + ".part", path)
        with LOCK:
            STATE.update(state="ready", file=path)
        db.audit(who, "export_everything", None, os.path.basename(path))
    except Exception as e:
        with LOCK:
            STATE.update(state="failed", error=str(e))


def start(who: str) -> dict:
    cleanup()
    with LOCK:
        if STATE["state"] == "running":
            return status()
        STATE.update(state="running", done=0, total=0, file=None, error=None, started=time.time(), by=who)
    threading.Thread(target=_run, args=(who,), daemon=True).start()
    return status()


def status() -> dict:
    with LOCK:
        s = dict(STATE)
    if s["file"] and not os.path.exists(s["file"]):
        s.update(state="idle", file=None)
    s["size"] = os.path.getsize(s["file"]) if s["file"] else 0
    s["name"] = os.path.basename(s["file"]) if s["file"] else None
    s.pop("file", None)
    return s


def ready_file() -> str | None:
    with LOCK:
        f = STATE["file"]
    return f if f and os.path.exists(f) else None


def cleanup(max_age=24 * 3600):
    d = _dir()
    for f in os.listdir(d):
        p = os.path.join(d, f)
        if time.time() - os.path.getmtime(p) > max_age:
            try:
                os.remove(p)
            except OSError:
                pass
