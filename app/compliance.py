"""Risk and compliance: closing files, how long to keep them, complaints and
undertakings registers, client ID checks, old client money and file reviews."""
import random
from datetime import date, timedelta

from . import accounts, db

SCHEMA = """
CREATE TABLE IF NOT EXISTS complaints (
  id INTEGER PRIMARY KEY, matter_id INTEGER REFERENCES matters(id), complainant TEXT NOT NULL,
  received TEXT NOT NULL, summary TEXT NOT NULL, about TEXT, handler TEXT,
  status TEXT DEFAULT 'Open', outcome TEXT, closed_at TEXT, created_by TEXT,
  created_at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS undertakings (
  id INTEGER PRIMARY KEY, matter_id INTEGER REFERENCES matters(id), given_by TEXT NOT NULL,
  given_to TEXT NOT NULL, wording TEXT NOT NULL, given_on TEXT NOT NULL, due TEXT,
  discharged_on TEXT, discharged_by TEXT, created_by TEXT, created_at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS id_checks (
  id INTEGER PRIMARY KEY, client_id INTEGER NOT NULL REFERENCES clients(id), matter_id INTEGER REFERENCES matters(id),
  documents TEXT NOT NULL, address_doc TEXT, met_in_person INTEGER DEFAULT 1, risk TEXT NOT NULL,
  risk_notes TEXT, funds_source TEXT, checked_by TEXT NOT NULL, checked_on TEXT NOT NULL,
  created_at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS file_reviews (
  id INTEGER PRIMARY KEY, matter_id INTEGER NOT NULL REFERENCES matters(id), reviewer TEXT NOT NULL,
  reviewed_on TEXT NOT NULL, outcome TEXT NOT NULL, notes TEXT, actions TEXT,
  created_at TEXT DEFAULT CURRENT_TIMESTAMP
);
"""

# Complaints: SRA/LeO - firm has 8 weeks to send a final response.
COMPLAINT_WEEKS = 8
# How long to keep a closed file (years). Settings can change it.
DEFAULT_KEEP_YEARS = 6
OLD_MONEY_DAYS = 90
REVIEW_MONTHS = 6


def init():
    with db.tx() as c:
        c.executescript(SCHEMA)
        for col, typ in (("closed_at", "TEXT"), ("closed_by", "TEXT"), ("destroy_after", "TEXT"),
                         ("closing_note", "TEXT"), ("destroyed_at", "TEXT")):
            if col not in [r[1] for r in c.execute("PRAGMA table_info(matters)")]:
                c.execute(f"ALTER TABLE matters ADD COLUMN {col} {typ}")
        for col in ("pep", "sanctions"):        # money laundering checks: politically exposed person, UK Sanctions List
            if col not in [r[1] for r in c.execute("PRAGMA table_info(id_checks)")]:
                c.execute(f"ALTER TABLE id_checks ADD COLUMN {col} TEXT")


def today():
    return date.today().isoformat()


def keep_years():
    try:
        return max(1, int(db.setting("retention_years", str(DEFAULT_KEEP_YEARS))))
    except ValueError:
        return DEFAULT_KEEP_YEARS


def add_years(d: date, n: int) -> date:
    try:
        return d.replace(year=d.year + n)
    except ValueError:  # 29 Feb
        return d.replace(year=d.year + n, day=28)


# ---------- closing a file ----------
def close_check(mid: int) -> dict:
    """Everything that should be sorted before a file is closed."""
    s = accounts.matter_summary(mid)
    unbilled = db.one("SELECT COUNT(*) n, COALESCE(SUM(minutes),0) mins FROM time_entries WHERE matter_id=? AND invoice_id IS NULL", mid)
    open_tasks = db.one("SELECT COUNT(*) n FROM tasks WHERE matter_id=? AND done=0 AND COALESCE(dismissed,0)=0", mid)["n"]
    und = db.one("SELECT COUNT(*) n FROM undertakings WHERE matter_id=? AND discharged_on IS NULL", mid)["n"]
    comp = db.one("SELECT COUNT(*) n FROM complaints WHERE matter_id=? AND status='Open'", mid)["n"]
    m = db.one("SELECT * FROM matters WHERE id=?", mid)
    child = (m.get("area") == "family")
    items = [
        {"key": "client_money", "ok": s["client_money"] == 0, "must": True,
         "text": "No client money left on this matter" if s["client_money"] == 0 else
         f"£{s['client_money']/100:,.2f} of client money still held. Return it to the client (or transfer to office against a bill) first."},
        {"key": "owed", "ok": s["owed"] <= 0, "must": False,
         "text": "All bills paid" if s["owed"] <= 0 else f"£{s['owed']/100:,.2f} still owed on bills."},
        {"key": "unbilled", "ok": unbilled["n"] == 0, "must": False,
         "text": "No unbilled time" if unbilled["n"] == 0 else f"{unbilled['mins']} minutes of time not yet billed (bill it or write it off)."},
        {"key": "tasks", "ok": open_tasks == 0, "must": False,
         "text": "No open tasks" if open_tasks == 0 else f"{open_tasks} open task(s) on the to-do list."},
        {"key": "undertakings", "ok": und == 0, "must": True,
         "text": "No undertakings outstanding" if und == 0 else f"{und} undertaking(s) not yet discharged."},
        {"key": "complaints", "ok": comp == 0, "must": True,
         "text": "No open complaints" if comp == 0 else f"{comp} complaint(s) still open."},
    ]
    years = keep_years()
    return {"items": items, "can_close": all(i["ok"] for i in items if i["must"]),
            "keep_years": years, "destroy_after": add_years(date.today(), years).isoformat(),
            "child_note": "Family file involving children: consider keeping it longer (for example until the youngest child is 21). [CHECK the firm's retention policy]" if child else ""}


def close(mid: int, user_name: str, destroy_after: str, note: str = "") -> dict:
    chk = close_check(mid)
    if not chk["can_close"]:
        bad = " ".join(i["text"] for i in chk["items"] if i["must"] and not i["ok"])
        raise ValueError("Can't close yet: " + bad)
    db.run("UPDATE matters SET status='Closed', closed_at=?, closed_by=?, destroy_after=?, closing_note=? WHERE id=?",
           today(), user_name, destroy_after or chk["destroy_after"], note, mid)
    db.run("UPDATE tasks SET done=1 WHERE matter_id=? AND done=0", mid)
    db.audit(user_name, "matter_closed", mid, f"keep until {destroy_after}")
    return db.one("SELECT id, status, closed_at, destroy_after FROM matters WHERE id=?", mid)


def reopen(mid: int, user_name: str):
    db.run("UPDATE matters SET status='Open', closed_at=NULL, closed_by=NULL, destroy_after=NULL WHERE id=?", mid)
    db.audit(user_name, "matter_reopened", mid)


def due_for_destruction():
    return db.rows("""SELECT m.id, m.ref, m.title, c.name, m.closed_at, m.destroy_after FROM matters m JOIN clients c ON c.id=m.client_id
                      WHERE m.status='Closed' AND m.destroy_after IS NOT NULL AND m.destroy_after<=? AND m.destroyed_at IS NULL
                      ORDER BY m.destroy_after""", today())


def mark_destroyed(mid: int, user_name: str):
    """Deletes the file's documents (bytes and text) and marks it destroyed. The
    matter record, ledger and audit trail stay, as the accounts rules need them."""
    from . import crypto
    names = [d["stored_name"] for d in db.rows("SELECT stored_name FROM documents WHERE matter_id=?", mid)]
    try:
        names += [v["stored_name"] for v in db.rows("SELECT v.stored_name FROM document_versions v JOIN documents d ON d.id=v.document_id WHERE d.matter_id=?", mid)]
    except Exception:
        pass
    for sql in ("SELECT p.stored_name FROM meeting_parts p JOIN meetings g ON g.id=p.meeting_id WHERE g.matter_id=? AND p.stored_name IS NOT NULL",
                "SELECT stored_name FROM mail_items WHERE matter_id=? AND stored_name IS NOT NULL"):
        try:
            names += [r["stored_name"] for r in db.rows(sql, mid)]
        except Exception:
            pass
    for n in names:
        try:
            crypto.delete(n)
        except Exception:
            pass
    db.run("DELETE FROM doc_text WHERE matter_id=?", mid)
    # Everything else that holds what the file said. The matter record, money, complaints, undertakings,
    # ID checks and the audit trail stay.
    for sql in ("DELETE FROM notes WHERE matter_id=?",
                "UPDATE meeting_parts SET stored_name=NULL, text=NULL WHERE meeting_id IN (SELECT id FROM meetings WHERE matter_id=?)",
                "UPDATE meetings SET transcript=NULL, typed_notes=NULL WHERE matter_id=?",
                "UPDATE mail_items SET stored_name=NULL, suggestions=NULL WHERE matter_id=?",
                "DELETE FROM review_cells WHERE table_id IN (SELECT id FROM review_tables WHERE matter_id=?)",
                "DELETE FROM review_rows WHERE table_id IN (SELECT id FROM review_tables WHERE matter_id=?)",
                "DELETE FROM review_tables WHERE matter_id=?",
                "DELETE FROM ask_msgs WHERE chat_id IN (SELECT id FROM ask_chats WHERE matter_id=?)",
                "DELETE FROM ask_chats WHERE matter_id=?",
                "DELETE FROM assistant_msgs WHERE chat_id IN (SELECT id FROM assistant_chats WHERE matter_id=?)",
                "DELETE FROM assistant_chats WHERE matter_id=?",
                "DELETE FROM agent_msgs WHERE job_id IN (SELECT id FROM agent_jobs WHERE matter_id=?)",
                "DELETE FROM agent_events WHERE job_id IN (SELECT id FROM agent_jobs WHERE matter_id=?)",
                "DELETE FROM agent_jobs WHERE matter_id=?",
                "DELETE FROM portal_sessions WHERE link_id IN (SELECT id FROM portal_links WHERE matter_id=?)",
                "DELETE FROM portal_links WHERE matter_id=?",
                "DELETE FROM portal_docs WHERE matter_id=?",
                "DELETE FROM form_fills WHERE matter_id=?",
                "DELETE FROM case_summaries WHERE matter_id=?",
                "DELETE FROM matter_flags WHERE matter_id=?",
                "DELETE FROM evidence_docs WHERE matter_id=?"):
        try:
            db.run(sql, mid)
        except Exception as e:
            db.audit(user_name, "destroy_step_failed", mid, f"{sql[:60]}: {str(e)[:120]}")
    db.run("UPDATE documents SET summary=NULL, deleted_at=COALESCE(deleted_at, ?), deleted_by=COALESCE(deleted_by, ?) WHERE matter_id=?",
           today(), user_name, mid)
    db.run("UPDATE matters SET destroyed_at=? WHERE id=?", today(), mid)
    db.audit(user_name, "matter_destroyed", mid, "documents deleted at end of retention period")


# ---------- registers ----------
def complaints(open_only=False):
    q = """SELECT k.*, m.ref FROM complaints k LEFT JOIN matters m ON m.id=k.matter_id"""
    rows = db.rows(q + (" WHERE k.status='Open'" if open_only else "") + " ORDER BY k.status='Open' DESC, k.received DESC")
    for r in rows:
        due = date.fromisoformat(r["received"]) + timedelta(weeks=COMPLAINT_WEEKS)
        r["final_response_due"] = due.isoformat()
        r["overdue"] = r["status"] == "Open" and due.isoformat() < today()
    return rows


def undertakings(open_only=False):
    q = """SELECT u.*, m.ref FROM undertakings u LEFT JOIN matters m ON m.id=u.matter_id"""
    rows = db.rows(q + (" WHERE u.discharged_on IS NULL" if open_only else "") + " ORDER BY u.discharged_on IS NOT NULL, u.due IS NULL, u.due, u.given_on DESC")
    for r in rows:
        r["overdue"] = not r["discharged_on"] and bool(r["due"]) and r["due"] < today()
    return rows


# ---------- ID checks ----------
def id_status(client_id: int):
    return db.one("SELECT * FROM id_checks WHERE client_id=? ORDER BY checked_on DESC, id DESC LIMIT 1", client_id)


def missing_id():
    return db.rows("""SELECT m.id, m.ref, m.title, c.name, m.created_at FROM matters m JOIN clients c ON c.id=m.client_id
                      WHERE m.status='Open' AND NOT EXISTS (SELECT 1 FROM id_checks i WHERE i.client_id=m.client_id)
                      ORDER BY m.created_at""")


# ---------- old client money ----------
def old_client_money(days=OLD_MONEY_DAYS):
    cutoff = (date.today() - timedelta(days=days)).isoformat()
    out = []
    for l in accounts.client_ledgers():
        last = db.one("""SELECT MAX(t.tx_date) d FROM transactions t JOIN bank_accounts a ON a.id=t.bank_account_id
                         WHERE a.kind='client' AND t.matter_id=?""", l["id"])["d"]
        st = db.one("SELECT status FROM matters WHERE id=?", l["id"])["status"]
        if l["balance"] > 0 and (st != "Open" or (last and last < cutoff)):
            out.append({**l, "last_movement": last, "status": st})
    return out


# ---------- file reviews ----------
def review_sample(n=None):
    """Open matters with no review in the last six months; pick a few at random per fee earner."""
    cutoff = (date.today() - timedelta(days=REVIEW_MONTHS * 30)).isoformat()
    due = db.rows("""SELECT m.id, m.ref, m.title, c.name, COALESCE(m.person_acting, m.person_responsible, m.fee_earner) AS who,
                     (SELECT MAX(reviewed_on) FROM file_reviews r WHERE r.matter_id=m.id) AS last_review
                     FROM matters m JOIN clients c ON c.id=m.client_id WHERE m.status='Open'""")
    due = [d for d in due if not d["last_review"] or d["last_review"] < cutoff]
    by = {}
    for d in due:
        by.setdefault(d["who"] or "Nobody", []).append(d)
    rnd = random.Random(date.today().strftime("%Y-%m"))  # same picks all month
    pick = []
    for who, ms in sorted(by.items()):
        rnd.shuffle(ms)
        pick += ms[: (n or 2)]
    return {"due_count": len(due), "sample": pick}


def reviews(mid=None):
    q = "SELECT r.*, m.ref, m.title FROM file_reviews r JOIN matters m ON m.id=r.matter_id"
    return db.rows(q + (" WHERE r.matter_id=?" if mid else "") + " ORDER BY r.reviewed_on DESC, r.id DESC LIMIT 100", *([mid] if mid else []))


def overview():
    comp = complaints(True)
    und = undertakings(True)
    return {
        "complaints": comp, "undertakings": und, "missing_id": missing_id(), "old_money": old_client_money(),
        "destroy": due_for_destruction(), "review": review_sample(), "reviews": reviews(),
        "reconciliation_due": accounts.reconciliation_due(), "keep_years": keep_years(),
        "counts": {"complaints": sum(1 for c in comp if c["overdue"]) or len(comp), "undertakings": len(und)},
    }
