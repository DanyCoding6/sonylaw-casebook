"""SQLite storage. Everything about a matter lives here except file bytes,
which are stored encrypted on disk (see crypto.py)."""
import os
import threading
import sqlite3
from contextlib import contextmanager

DATA_DIR = os.environ.get("CASEBOOK_DATA", os.path.join(os.path.dirname(__file__), "..", "data"))
DB_PATH = os.path.join(DATA_DIR, "casebook.db")

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
  id INTEGER PRIMARY KEY, username TEXT UNIQUE NOT NULL, name TEXT NOT NULL,
  pw_hash TEXT NOT NULL, role TEXT NOT NULL DEFAULT 'staff', totp_secret TEXT
);
CREATE TABLE IF NOT EXISTS clients (
  id INTEGER PRIMARY KEY, name TEXT NOT NULL, dob TEXT, nationality TEXT,
  email TEXT, phone TEXT, address TEXT, ho_ref TEXT, passport_no TEXT,
  language TEXT, created_at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS matters (
  id INTEGER PRIMARY KEY, ref TEXT UNIQUE NOT NULL, client_id INTEGER NOT NULL REFERENCES clients(id),
  title TEXT NOT NULL, area TEXT NOT NULL,           -- family | immigration
  forum TEXT,                                        -- e.g. FtT IAC, UTIAC, Family Court
  court_ref TEXT, fee_earner TEXT, status TEXT DEFAULT 'Open',
  next_date TEXT, next_date_note TEXT, notes TEXT,
  created_at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS documents (
  id INTEGER PRIMARY KEY, matter_id INTEGER NOT NULL REFERENCES matters(id),
  filename TEXT NOT NULL, mime TEXT, size INTEGER, stored_name TEXT NOT NULL,
  category TEXT, sensitive INTEGER DEFAULT 0, pages INTEGER,
  uploaded_by TEXT, uploaded_at TEXT DEFAULT CURRENT_TIMESTAMP, summary TEXT
);
CREATE TABLE IF NOT EXISTS ledger (
  id INTEGER PRIMARY KEY, matter_id INTEGER NOT NULL REFERENCES matters(id),
  kind TEXT NOT NULL,          -- invoice | payment | disbursement | credit
  description TEXT, amount_pence INTEGER NOT NULL, entry_date TEXT NOT NULL,
  account TEXT DEFAULT 'office', -- office | client
  created_by TEXT, created_at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS bundles (
  id INTEGER PRIMARY KEY, matter_id INTEGER NOT NULL REFERENCES matters(id),
  name TEXT NOT NULL, preset TEXT NOT NULL, hearing_date TEXT,
  created_at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS bundle_sections (
  id INTEGER PRIMARY KEY, bundle_id INTEGER NOT NULL REFERENCES bundles(id),
  letter TEXT NOT NULL, title TEXT NOT NULL, position INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS bundle_items (
  id INTEGER PRIMARY KEY, section_id INTEGER NOT NULL REFERENCES bundle_sections(id),
  document_id INTEGER NOT NULL REFERENCES documents(id),
  label TEXT, doc_date TEXT, position INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS notes (
  id INTEGER PRIMARY KEY, matter_id INTEGER NOT NULL REFERENCES matters(id),
  kind TEXT, title TEXT, body TEXT, created_by TEXT,
  created_at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS tasks (
  id INTEGER PRIMARY KEY, matter_id INTEGER REFERENCES matters(id), title TEXT NOT NULL,
  due_date TEXT, assigned_to TEXT, done INTEGER DEFAULT 0, created_by TEXT,
  created_at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS time_entries (
  id INTEGER PRIMARY KEY, matter_id INTEGER NOT NULL REFERENCES matters(id), user_name TEXT,
  entry_date TEXT NOT NULL, minutes INTEGER NOT NULL, description TEXT, rate_pence INTEGER NOT NULL,
  invoice_id INTEGER, created_at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS invoices (
  id INTEGER PRIMARY KEY, matter_id INTEGER NOT NULL REFERENCES matters(id), number TEXT UNIQUE NOT NULL,
  issue_date TEXT NOT NULL, net_pence INTEGER NOT NULL, vat_pence INTEGER NOT NULL,
  disb_pence INTEGER NOT NULL DEFAULT 0, document_id INTEGER, created_by TEXT
);
CREATE TABLE IF NOT EXISTS templates (
  id INTEGER PRIMARY KEY, name TEXT NOT NULL, stored_name TEXT NOT NULL, area TEXT,
  uploaded_by TEXT, uploaded_at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS cards (
  id INTEGER PRIMARY KEY, kind TEXT DEFAULT 'person', name TEXT NOT NULL, organisation TEXT, email TEXT,
  phone TEXT, address TEXT, reference TEXT, notes TEXT, created_at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS matter_cards (
  id INTEGER PRIMARY KEY, matter_id INTEGER NOT NULL, card_id INTEGER NOT NULL, role TEXT NOT NULL,
  reference TEXT, created_at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS conflict_checks (
  id INTEGER PRIMARY KEY, names TEXT, result TEXT, hits INTEGER, matter_id INTEGER, checked_by TEXT,
  checked_at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS document_versions (
  id INTEGER PRIMARY KEY, document_id INTEGER NOT NULL, stored_name TEXT NOT NULL, size INTEGER,
  replaced_by TEXT, replaced_at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS audit (
  id INTEGER PRIMARY KEY, at TEXT DEFAULT CURRENT_TIMESTAMP, username TEXT,
  action TEXT, matter_id INTEGER, detail TEXT
);
"""


def connect():
    os.makedirs(DATA_DIR, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 30000")      # wait for a busy moment to pass rather than fail
    conn.execute("PRAGMA synchronous = NORMAL")      # safe with WAL; far fewer slow disk flushes
    return conn


_local = threading.local()


def _conn():
    """One connection per thread, reused: opening a new one for every query was most of the time spent."""
    c = getattr(_local, "conn", None)
    if c is None or getattr(_local, "path", None) != DB_PATH:
        c = connect()
        _local.conn, _local.path = c, DB_PATH
    return c


@contextmanager
def tx():
    """A transaction. Used inside another one on the same thread, it joins it, so the whole thing
    is saved together or not at all."""
    conn = _conn()
    if conn.in_transaction:
        yield conn
        return
    try:
        yield conn
        conn.commit()
    except BaseException:
        conn.rollback()
        raise


@contextmanager
def write_lock():
    """A transaction that holds the database's write lock from the start, for money: the check
    (is there enough of this client's money?) and the entry it allows can't be split by
    someone else's entry. Joins a transaction already open on this thread."""
    conn = _conn()
    if conn.in_transaction:
        yield conn
        return
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
        conn.commit()
    except BaseException:
        conn.rollback()
        raise


INDEXES = """
transactions(matter_id, bank_account_id); transactions(invoice_id); transactions(bank_account_id, tx_date);
transactions(reverses_id); documents(matter_id, deleted_at); tasks(matter_id); tasks(assigned_to, done);
audit(matter_id, at); audit(at); audit(action, at); audit(username, at); time_entries(matter_id); invoices(matter_id); notes(matter_id);
matters(client_id); matters(status, next_date); document_versions(document_id); portal_docs(matter_id);
client_needs(matter_id); signature_requests(matter_id); cal_events(user_id, start_utc); ledger(matter_id);
time_entries(entry_date, user_name, minutes); time_entries(invoice_id); invoices(issue_date)
"""


def indexes():
    """Indexes for the lists that grow over the years. Run after every module has made its tables."""
    c = _conn()
    for i, spec in enumerate(x.strip() for x in INDEXES.replace("\n", " ").split(";") if x.strip()):
        table, cols = spec.split("(", 1)
        name = "ix_" + table.strip() + "_" + "_".join(x.strip() for x in cols.rstrip(")").split(","))
        try:
            c.execute(f"CREATE INDEX IF NOT EXISTS {name} ON {spec}")
        except sqlite3.OperationalError:
            pass            # that table or column isn't on this install
    c.commit()


def init():
    c0 = _conn()
    try:
        c0.execute("PRAGMA journal_mode=WAL")       # readers never wait for writers
    except sqlite3.OperationalError:
        pass
    with tx() as c:
        c.executescript(SCHEMA)
        cols = [r[1] for r in c.execute("PRAGMA table_info(users)")]
        if "totp_secret" not in cols:
            c.execute("ALTER TABLE users ADD COLUMN totp_secret TEXT")
        for table, col, typ in (("users", "hourly_rate_pence", "INTEGER"), ("users", "job_title", "TEXT"),
                                ("matters", "matter_type", "TEXT"), ("matters", "funding", "TEXT"),
                                ("documents", "checked_by", "TEXT"), ("documents", "checked_at", "TEXT"),
                                ("notes", "checked_by", "TEXT"), ("notes", "checked_at", "TEXT"),
                                ("matters", "person_responsible", "TEXT"), ("matters", "person_acting", "TEXT"),
                                ("matters", "person_assisting", "TEXT"), ("matters", "referrer", "TEXT"),
                                ("matters", "fee_estimate_pence", "INTEGER"), ("documents", "pinned", "INTEGER DEFAULT 0"),
                                ("documents", "deleted_at", "TEXT"), ("documents", "deleted_by", "TEXT"),
                                ("users", "calendar_token", "TEXT"), ("time_entries", "source", "TEXT"), ("tasks", "done_at", "TEXT")):
            if col not in [r[1] for r in c.execute(f"PRAGMA table_info({table})")]:
                c.execute(f"ALTER TABLE {table} ADD COLUMN {col} {typ}")
        dcols = [r[1] for r in c.execute("PRAGMA table_info(documents)")]
        for col in ("ocr_name", "ocr_status"):
            if col not in dcols:
                c.execute(f"ALTER TABLE documents ADD COLUMN {col} TEXT")
        # The app's old name shown as the author of automatic entries.
        c.execute("UPDATE tasks SET created_by='Vellum' || substr(created_by, 9) WHERE created_by LIKE 'Casebook%'")
        c.execute("UPDATE documents SET uploaded_by='Vellum' || substr(uploaded_by, 9) WHERE uploaded_by LIKE 'Casebook%'")


def setting(key, default=""):
    r = one("SELECT value FROM settings WHERE key=?", key)
    return r["value"] if r and r["value"] is not None else default


def rows(sql, *args):
    with tx() as c:
        return [dict(r) for r in c.execute(sql, args).fetchall()]


def one(sql, *args):
    r = rows(sql, *args)
    return r[0] if r else None


def run(sql, *args):
    with tx() as c:
        cur = c.execute(sql, args)
        return cur.lastrowid


def changed(sql, *args) -> int:
    """Run an UPDATE/DELETE and say how many rows it changed (for claim-once updates)."""
    with tx() as c:
        return c.execute(sql, args).rowcount


def audit(username, action, matter_id=None, detail=""):
    run("INSERT INTO audit(username, action, matter_id, detail) VALUES (?,?,?,?)",
        username, action, matter_id, detail)
