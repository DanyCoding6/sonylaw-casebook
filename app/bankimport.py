"""Bank statements: read the CSV the bank lets you download, match each line to the cash book, and
suggest what the rest are.

* Lines that match an entry already in the cash book (same amount, within a week, best wording
  match) are ticked off by themselves.
* Money in that isn't in the cash book yet gets a suggestion: the client matter whose number or
  name is in the bank's wording, a request for funds of that amount, or (office account) the bill
  it pays. Staff check it and press Record; nothing is entered by itself.
* The statement's closing balance is offered for the reconciliation.
Money out of client account is recorded from the matter (so the second-person approval applies),
then matched here.
"""
import csv
import hashlib
import io
import json
import re
from datetime import date, datetime, timedelta

from . import accounts, db

SCHEMA = """
CREATE TABLE IF NOT EXISTS bank_statements (
  id INTEGER PRIMARY KEY, bank_account_id INTEGER NOT NULL REFERENCES bank_accounts(id), filename TEXT,
  uploaded_by TEXT, uploaded_at TEXT DEFAULT CURRENT_TIMESTAMP, first_date TEXT, last_date TEXT,
  closing_pence INTEGER, lines INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS statement_lines (
  id INTEGER PRIMARY KEY, statement_id INTEGER NOT NULL, bank_account_id INTEGER NOT NULL,
  line_date TEXT NOT NULL, description TEXT, amount_pence INTEGER NOT NULL, balance_pence INTEGER,
  fingerprint TEXT UNIQUE, tx_id INTEGER, status TEXT DEFAULT 'unmatched', suggestion TEXT, note TEXT
);
CREATE INDEX IF NOT EXISTS ix_statement_lines_bank ON statement_lines(bank_account_id, status);
"""

MAX_BYTES = 5 * 1024 * 1024
MAX_LINES = 5000


class ImportError_(ValueError):
    pass


def init():
    with db.tx() as c:
        c.executescript(SCHEMA)


# ---------- reading the file ----------

_DATE_COLS = ("transaction date", "date", "posting date", "value date", "completed date")
_DESC_COLS = ("transaction description", "description", "details", "memo", "narrative", "reference", "payee",
              "name", "subcategory", "type", "transaction type")
_AMOUNT_COLS = ("amount", "value", "amount (gbp)", "amount(gbp)")
_IN_COLS = ("paid in", "money in", "credit amount", "credit", "in", "receipts")
_OUT_COLS = ("paid out", "money out", "debit amount", "debit", "out", "payments")


def _norm(h: str) -> str:
    return re.sub(r"\s+", " ", (h or "").strip().lower().replace("£", "").replace("_", " ")).strip()


def parse_date(s: str) -> str | None:
    s = (s or "").strip()
    for fmt in ("%d/%m/%Y", "%d/%m/%y", "%Y-%m-%d", "%d-%m-%Y", "%d %b %Y", "%d %B %Y", "%d-%b-%Y", "%d-%b-%y", "%d.%m.%Y",
                "%Y/%m/%d", "%d %b %y"):
        try:
            return datetime.strptime(s[:20].strip(), fmt).date().isoformat()
        except ValueError:
            continue
    return None


def parse_money(s: str) -> int | None:
    s = (s or "").strip().replace("£", "").replace(",", "").replace(" ", "")
    if not s:
        return None
    neg = False
    if s.startswith("(") and s.endswith(")"):
        neg, s = True, s[1:-1]
    up = s.upper()
    if up.endswith("DR"):
        neg, s = True, s[:-2]
    elif up.endswith("CR"):
        s = s[:-2]
    try:
        v = round(float(s) * 100)
    except ValueError:
        return None
    return -v if neg else v


def _find(headers: list[str], names) -> int | None:
    for n in names:
        if n in headers:
            return headers.index(n)
    return None


def parse(data: bytes) -> list[dict]:
    if len(data) > MAX_BYTES:
        raise ImportError_("That file is too big for a bank statement. Download a shorter date range.")
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("latin-1")
    rows = [r for r in csv.reader(io.StringIO(text)) if any(c.strip() for c in r)]
    head_at = None
    for i, r in enumerate(rows[:15]):
        h = [_norm(c) for c in r]
        if _find(h, _DATE_COLS) is not None and (_find(h, _AMOUNT_COLS) is not None or
                                                  (_find(h, _IN_COLS) is not None and _find(h, _OUT_COLS) is not None)):
            head_at = i
            break
    if head_at is None:
        raise ImportError_("Vellum couldn't find the columns in this file. It needs a date and an amount (or paid in and "
                           "paid out) column. Download the statement from online banking as a CSV file.")
    h = [_norm(c) for c in rows[head_at]]
    di, ai = _find(h, _DATE_COLS), _find(h, _AMOUNT_COLS)
    ii, oi, bi = _find(h, _IN_COLS), _find(h, _OUT_COLS), _find(h, ("balance", "running balance"))
    desc_cols = [h.index(n) for n in _DESC_COLS if n in h]
    out = []
    for r in rows[head_at + 1:]:
        if len(out) >= MAX_LINES:
            raise ImportError_(f"More than {MAX_LINES} lines. Download a shorter date range.")
        get = lambda i: r[i] if i is not None and i < len(r) else ""
        d = parse_date(get(di))
        if not d:
            continue
        if ai is not None:
            amt = parse_money(get(ai))
        else:
            pin, pout = parse_money(get(ii)) or 0, parse_money(get(oi)) or 0
            amt = abs(pin) - abs(pout)
        if not amt:
            continue
        desc = " ".join(dict.fromkeys(x.strip() for x in (get(i) for i in desc_cols) if x and x.strip()))[:300]
        out.append({"date": d, "description": desc, "amount_pence": amt, "balance_pence": parse_money(get(bi)) if bi is not None else None})
    if not out:
        raise ImportError_("No transactions found in that file.")
    return out


# ---------- importing and matching ----------

def import_file(bank_id: int, filename: str, data: bytes, u: dict) -> dict:
    b = db.one("SELECT * FROM bank_accounts WHERE id=?", bank_id)
    if not b:
        raise ImportError_("Choose the bank account this statement is for.")
    lines = parse(data)
    if b.get("opening_date"):
        lines = [l for l in lines if l["date"] >= b["opening_date"]]
    with db.write_lock():
        sid = db.run("INSERT INTO bank_statements(bank_account_id, filename, uploaded_by) VALUES (?,?,?)",
                     bank_id, (filename or "statement.csv")[:150], u["name"])
        seen: dict = {}
        added = 0
        for l in lines:
            key = f"{bank_id}|{l['date']}|{l['amount_pence']}|{l['description']}|{l['balance_pence']}"
            seen[key] = seen.get(key, 0) + 1
            fp = hashlib.sha256(f"{key}|{seen[key]}".encode()).hexdigest()
            if db.one("SELECT 1 FROM statement_lines WHERE fingerprint=?", fp):
                continue
            db.run("""INSERT INTO statement_lines(statement_id, bank_account_id, line_date, description, amount_pence, balance_pence, fingerprint)
                      VALUES (?,?,?,?,?,?,?)""", sid, bank_id, l["date"], l["description"], l["amount_pence"], l["balance_pence"], fp)
            added += 1
        ordered = sorted(lines, key=lambda x: x["date"])
        closing = next((x["balance_pence"] for x in reversed(_in_bank_order(lines)) if x["balance_pence"] is not None), None)
        db.run("UPDATE bank_statements SET first_date=?, last_date=?, closing_pence=?, lines=? WHERE id=?",
               ordered[0]["date"] if ordered else None, ordered[-1]["date"] if ordered else None, closing, added, sid)
        db.audit(u["username"], "bank_statement_imported", None, f"{b['name']}: {added} new lines")
    res = match(bank_id)
    return {"statement_id": sid, "added": added, "skipped": len(lines) - added, **res,
            "closing_pence": closing, "last_date": ordered[-1]["date"] if ordered else None}


def _in_bank_order(lines):
    """Banks list newest first or oldest first; the closing balance is the one on the latest date, and on that
    date the last line in the file's own order (oldest-first files) or the first (newest-first files)."""
    if len(lines) > 1 and lines[0]["date"] > lines[-1]["date"]:
        lines = list(reversed(lines))
    return sorted(lines, key=lambda x: x["date"])


def _words(s: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]{3,}", (s or "").lower())}


def match(bank_id: int) -> dict:
    """Tick off statement lines against cash book entries; suggest the rest."""
    matched = suggested = 0
    with db.write_lock():
        used = {r["tx_id"] for r in db.rows("SELECT tx_id FROM statement_lines WHERE tx_id IS NOT NULL")}
        for l in db.rows("SELECT * FROM statement_lines WHERE bank_account_id=? AND status IN ('unmatched','suggested') ORDER BY line_date, id",
                         bank_id):
            d = date.fromisoformat(l["line_date"])
            cands = [t for t in db.rows("""SELECT * FROM transactions WHERE bank_account_id=? AND amount_pence=? AND tx_date BETWEEN ? AND ?
                                          AND kind != 'reversal' AND id NOT IN (SELECT reverses_id FROM transactions WHERE reverses_id IS NOT NULL)""",
                                        bank_id, l["amount_pence"], (d - timedelta(days=7)).isoformat(), (d + timedelta(days=7)).isoformat())
                     if t["id"] not in used]
            if cands:
                lw = _words(l["description"])
                best = min(cands, key=lambda t: (abs((date.fromisoformat(t["tx_date"]) - d).days)
                                                 - 2 * len(lw & _words(" ".join(str(t.get(k) or "") for k in ("reference", "payee", "description"))))))
                db.run("UPDATE statement_lines SET tx_id=?, status='matched', suggestion=NULL WHERE id=?", best["id"], l["id"])
                used.add(best["id"])
                matched += 1
                continue
            s = suggest(l)
            db.run("UPDATE statement_lines SET status=?, suggestion=? WHERE id=?",
                   "suggested" if s else "unmatched", json.dumps(s) if s else None, l["id"])
            suggested += 1 if s else 0
    left = db.one("SELECT COUNT(*) n FROM statement_lines WHERE bank_account_id=? AND status IN ('unmatched','suggested')", bank_id)["n"]
    return {"matched": matched, "suggested": suggested, "left": left}


def _ref_variants(ref: str) -> list[str]:
    r = ref.upper()
    return list(dict.fromkeys([r, r.replace("-", ""), r.replace("-", " ")]))


def suggest(l: dict) -> dict | None:
    """What a line not in the cash book probably is."""
    b = db.one("SELECT kind FROM bank_accounts WHERE id=?", l["bank_account_id"])
    desc = (l["description"] or "").upper()
    amt = l["amount_pence"]
    if amt < 0:
        if b["kind"] == "office":
            return {"kind": "office_payment", "why": "Money out of office account", "matter_id": None}
        return None
    ms = db.rows("""SELECT m.id, m.ref, m.title, c.name FROM matters m JOIN clients c ON c.id=m.client_id
                    WHERE m.status != 'Closed' OR m.closed_at >= ?""", (date.today() - timedelta(days=365)).isoformat())
    if b["kind"] == "office":
        bills = [i for i in db.rows("""SELECT i.id, i.number, i.matter_id FROM invoices i WHERE i.status='issued'
                                      AND COALESCE(i.kind,'bill')='bill'""") if accounts.invoice_unpaid(i["id"]) > 0]
        for i in bills:
            if re.search(r"(?<![0-9])" + re.escape(i["number"]) + r"(?![0-9])", desc):
                return {"kind": "office_receipt", "matter_id": i["matter_id"], "invoice_id": i["id"],
                        "why": f"Bill {i['number']} is in the bank's wording"}
        same = [i for i in bills if accounts.invoice_unpaid(i["id"]) == amt]
        if len(same) == 1:
            i = same[0]
            return {"kind": "office_receipt", "matter_id": i["matter_id"], "invoice_id": i["id"],
                    "why": f"Exactly what's unpaid on bill {i['number']}"}
        return None
    for m in ms:
        if any(re.search(r"(?<![A-Z0-9])" + re.escape(v) + r"(?![0-9])", desc) for v in _ref_variants(m["ref"])):
            return {"kind": "client_receipt", "matter_id": m["id"], "why": f"Matter number {m['ref']} is in the bank's wording"}
    reqs = db.rows("""SELECT f.matter_id FROM funds_requests f JOIN matters m ON m.id=f.matter_id WHERE f.amount_pence=? AND m.status!='Closed'
                      AND f.created_at >= ?""", amt, (date.today() - timedelta(days=120)).isoformat())
    if len({r["matter_id"] for r in reqs}) == 1:
        return {"kind": "client_receipt", "matter_id": reqs[0]["matter_id"], "why": "The same amount we asked this client for"}
    hits = []
    for m in ms:
        parts = [p for p in re.findall(r"[A-Z]{3,}", m["name"].upper())]
        if len(parts) >= 2 and sum(1 for p in parts if re.search(r"\b" + p + r"\b", desc)) >= 2:
            hits.append(m)
    if len({m["id"] for m in hits}) == 1:
        return {"kind": "client_receipt", "matter_id": hits[0]["id"], "why": f"{hits[0]['name']}'s name is in the bank's wording"}
    return None


def lines(bank_id: int, show: str = "open") -> list[dict]:
    q = "SELECT * FROM statement_lines WHERE bank_account_id=?"
    if show == "open":
        q += " AND status IN ('unmatched','suggested')"
    rows = db.rows(q + " ORDER BY line_date DESC, id DESC LIMIT 400", bank_id)
    mids = set()
    for r in rows:
        r["suggestion"] = json.loads(r["suggestion"]) if r["suggestion"] else None
        if r["suggestion"] and r["suggestion"].get("matter_id"):
            mids.add(r["suggestion"]["matter_id"])
    names = {m["id"]: m for m in db.rows(f"""SELECT m.id, m.ref, c.name FROM matters m JOIN clients c ON c.id=m.client_id
                                              WHERE m.id IN ({",".join("?" * len(mids)) or "NULL"})""", *mids)} if mids else {}
    for r in rows:
        s = r["suggestion"]
        if s and s.get("matter_id") in names:
            s["ref"], s["client"] = names[s["matter_id"]]["ref"], names[s["matter_id"]]["name"]
    return rows


def record_line(lid: int, kind: str, matter_id: int | None, invoice_id: int | None, description: str, u: dict) -> dict:
    l = db.one("SELECT * FROM statement_lines WHERE id=?", lid)
    if not l or l["status"] not in ("unmatched", "suggested"):
        raise ImportError_("That line has already been dealt with.")
    b = db.one("SELECT * FROM bank_accounts WHERE id=?", l["bank_account_id"])
    allowed = {"client": ("client_receipt",), "office": ("office_receipt", "office_payment")}[b["kind"]]
    if kind not in allowed:
        raise ImportError_("Record money paid out of client account from the matter's Client funds tab, so the usual "
                           "checks and approvals apply. Then press Match again.")
    if (kind == "office_payment") != (l["amount_pence"] < 0):
        raise ImportError_("That doesn't fit: check whether the money went in or out.")
    with db.write_lock():
        ids = accounts.record(kind, matter_id, abs(l["amount_pence"]), l["line_date"], description or l["description"] or "",
                              u["name"], payee="", reference=(l["description"] or "")[:80], invoice_id=invoice_id,
                              method="Bank transfer", bank_id=l["bank_account_id"])
        db.run("UPDATE statement_lines SET tx_id=?, status='matched', suggestion=NULL, note=? WHERE id=?", ids[0], f"Recorded by {u['name']}", lid)
    return {"tx_id": ids[0]}


def ignore_line(lid: int, note: str, u: dict):
    note = " ".join((note or "").split())[:200]
    if not note:
        raise ImportError_("Say why this line can be left out (kept on record).")
    if not db.changed("UPDATE statement_lines SET status='ignored', note=? WHERE id=? AND status IN ('unmatched','suggested')",
                      f"{note} ({u['name']})", lid):
        raise ImportError_("That line has already been dealt with.")


def latest(bank_id: int) -> dict | None:
    return db.one("SELECT * FROM bank_statements WHERE bank_account_id=? AND closing_pence IS NOT NULL ORDER BY last_date DESC, id DESC LIMIT 1",
                  bank_id)
