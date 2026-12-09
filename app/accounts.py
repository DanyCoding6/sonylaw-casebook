"""Legal accounts, following the SRA Accounts Rules 2019 (checked Dec 2026).

What this enforces:
* Every client account movement is tied to a client and matter (rule 8.1a),
  with a running cash book for each bank account (rule 8.1c).
* A client's ledger can never go below zero, on the entry's date or any
  later one: payments out and transfers are refused if there isn't enough of
  that client's money (rules 5.3, 6.1). The check and the entry happen under
  one write lock, so two people can't both spend the same money.
* Money can only move from client account to office account against a bill
  that has been issued and given to the client (rule 4.3), and never more
  than is unpaid. Money paid into office account must be against a bill.
* Nothing is deleted. Mistakes are put right with a reversing entry, so the
  audit trail stays complete.
* Three-way reconciliation (bank statement v cash book v total of client
  ledgers), for each client bank account, at least every five weeks, signed
  off by a manager or the COFA (rule 8.3), who isn't the person who prepared
  it unless they are the firm's only manager. The Today screen warns when one
  is due.
* A central record of all bills, credit notes and write-offs (rule 8.4).

This is bookkeeping software, not advice: the firm's accountant should check
the set-up and the first few reconciliations."""
from datetime import date, timedelta

from . import db

KINDS = {
    "client_receipt": ("client", +1, "Money received into client account"),
    "client_payment": ("client", -1, "Payment out of client account"),
    "transfer_out": ("client", -1, "Transfer to office account for a bill"),
    "transfer_in": ("office", +1, "Transfer from client account for a bill"),
    "office_receipt": ("office", +1, "Client paid our bill (office account)"),
    "office_payment": ("office", -1, "Payment from office account for this matter"),
    "client_to_client": ("client", -1, "General transfer to another client matter"),
    "client_from_client": ("client", +1, "General transfer from another client matter"),
    "reversal": (None, 0, "Correction"),
}

SCHEMA = """
CREATE TABLE IF NOT EXISTS bank_accounts (
  id INTEGER PRIMARY KEY, name TEXT NOT NULL, kind TEXT NOT NULL CHECK (kind IN ('client','office')),
  sort_code TEXT, account_no TEXT, opening_pence INTEGER NOT NULL DEFAULT 0, opening_date TEXT
);
CREATE TABLE IF NOT EXISTS transactions (
  id INTEGER PRIMARY KEY, bank_account_id INTEGER NOT NULL REFERENCES bank_accounts(id),
  matter_id INTEGER REFERENCES matters(id), tx_date TEXT NOT NULL, kind TEXT NOT NULL,
  description TEXT, payee TEXT, reference TEXT, amount_pence INTEGER NOT NULL,
  invoice_id INTEGER REFERENCES invoices(id), pair_id INTEGER, reverses_id INTEGER,
  created_by TEXT, created_at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS funds_requests (
  id INTEGER PRIMARY KEY, matter_id INTEGER NOT NULL REFERENCES matters(id), amount_pence INTEGER NOT NULL,
  reason TEXT, due_date TEXT, document_id INTEGER, requested_by TEXT, created_at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS reconciliations (
  id INTEGER PRIMARY KEY, bank_account_id INTEGER NOT NULL REFERENCES bank_accounts(id),
  statement_date TEXT NOT NULL, statement_pence INTEGER NOT NULL, cashbook_pence INTEGER NOT NULL,
  ledgers_pence INTEGER, difference_pence INTEGER NOT NULL, explanation TEXT,
  prepared_by TEXT, signed_off_by TEXT, signed_off_at TEXT, created_at TEXT DEFAULT CURRENT_TIMESTAMP
);
"""


class RuleError(ValueError):
    pass


METHODS = ("Bank transfer", "Cash", "Card", "Cheque", "Direct debit", "Other")


def init():
    with db.tx() as c:
        c.executescript(SCHEMA)
        if "method" not in [r[1] for r in c.execute("PRAGMA table_info(transactions)")]:
            c.execute("ALTER TABLE transactions ADD COLUMN method TEXT")
        try:        # an entry can only be corrected once
            c.execute("CREATE UNIQUE INDEX IF NOT EXISTS ux_transactions_reverses ON transactions(reverses_id) WHERE reverses_id IS NOT NULL")
        except Exception:
            pass


def bank(kind: str, bank_id: int | None = None):
    if bank_id:
        b = db.one("SELECT * FROM bank_accounts WHERE id=?", bank_id)
        if not b or b["kind"] != kind:
            raise RuleError(f"Choose one of the firm's {kind} bank accounts.")
        return b
    b = db.one("SELECT * FROM bank_accounts WHERE kind=? ORDER BY id LIMIT 1", kind)
    if not b:
        raise RuleError(f"Set up the firm's {kind} bank account first (Accounts › Bank accounts).")
    return b


def client_balance(matter_id: int, upto: str | None = None, bank_id: int | None = None) -> int:
    """Client money held for this matter (pence), in every client bank account or just one."""
    q = """SELECT COALESCE(SUM(t.amount_pence),0) AS b FROM transactions t JOIN bank_accounts a ON a.id=t.bank_account_id
           WHERE a.kind='client' AND t.matter_id=?"""
    args = [matter_id]
    if upto:
        q += " AND t.tx_date<=?"
        args.append(upto)
    if bank_id:
        q += " AND t.bank_account_id=?"
        args.append(bank_id)
    return db.one(q, *args)["b"]


def lowest_balance_from(matter_id: int, from_date: str) -> int:
    """The least client money held on this matter on from_date or any later day (so a back-dated
    payment can't overdraw the ledger in between)."""
    low = client_balance(matter_id, from_date)
    run = low
    for r in db.rows("""SELECT t.tx_date, SUM(t.amount_pence) AS s FROM transactions t JOIN bank_accounts a ON a.id=t.bank_account_id
                        WHERE a.kind='client' AND t.matter_id=? AND t.tx_date>? GROUP BY t.tx_date ORDER BY t.tx_date""",
                     matter_id, from_date):
        run += r["s"]
        low = min(low, run)
    return low


PAID_SQL = """SELECT COALESCE(SUM(t.amount_pence),0) AS p FROM transactions t JOIN bank_accounts a ON a.id=t.bank_account_id
               WHERE a.kind='office' AND t.kind IN ('transfer_in','office_receipt','reversal')
               AND (t.kind != 'reversal' OR t.reverses_id IN (SELECT id FROM transactions WHERE kind IN ('transfer_in','office_receipt')))"""


ISSUED = "status='issued'"          # drafts aren't bills yet


def invoice_unpaid(invoice_id: int) -> int:
    """What's left to pay on a bill: its total, less payments, credit notes and write-offs."""
    inv = db.one("SELECT * FROM invoices WHERE id=?", invoice_id)
    if not inv or inv.get("status") != "issued" or inv.get("kind") == "credit":
        return 0
    total = inv["net_pence"] + inv["vat_pence"] + inv["disb_pence"]
    credits = db.one("SELECT COALESCE(SUM(net_pence+vat_pence+disb_pence),0) AS c FROM invoices WHERE credit_of=? AND status='issued'",
                     invoice_id)["c"]
    off = db.one("SELECT COALESCE(SUM(amount_pence),0) AS w FROM bill_writeoffs WHERE invoice_id=?", invoice_id)["w"]
    return total + credits - off - db.one(PAID_SQL + " AND t.invoice_id=?", invoice_id)["p"]


def matter_summary(matter_id: int) -> dict:
    """Billed is net of credit notes; owed is after payments and write-offs."""
    billed = db.one(f"SELECT COALESCE(SUM(net_pence+vat_pence+disb_pence),0) AS b FROM invoices WHERE matter_id=? AND {ISSUED}",
                    matter_id)["b"]
    paid = db.one(PAID_SQL + " AND t.matter_id=?", matter_id)["p"]
    off = db.one("SELECT COALESCE(SUM(amount_pence),0) AS w FROM bill_writeoffs WHERE matter_id=?", matter_id)["w"]
    return {"billed": billed, "paid": paid, "written_off": off, "owed": billed - paid - off, "client_money": client_balance(matter_id)}


def all_summaries() -> dict[int, dict]:
    """Money summary for every matter at once (three grouped queries instead of three per matter)."""
    out: dict[int, dict] = {}

    def row(mid):
        return out.setdefault(mid, dict(EMPTY_SUMMARY))
    for r in db.rows(f"SELECT matter_id, SUM(net_pence+vat_pence+disb_pence) AS b FROM invoices WHERE {ISSUED} GROUP BY matter_id"):
        row(r["matter_id"])["billed"] = r["b"] or 0
    for r in db.rows("SELECT matter_id, SUM(amount_pence) AS w FROM bill_writeoffs GROUP BY matter_id"):
        row(r["matter_id"])["written_off"] = r["w"] or 0
    for r in db.rows(PAID_SQL.replace("COALESCE(SUM(t.amount_pence),0) AS p", "t.matter_id AS mid, SUM(t.amount_pence) AS p")
                     + " AND t.matter_id IS NOT NULL GROUP BY t.matter_id"):
        row(r["mid"])["paid"] = r["p"] or 0
    for r in db.rows("""SELECT t.matter_id AS mid, SUM(t.amount_pence) AS b FROM transactions t JOIN bank_accounts a
                        ON a.id=t.bank_account_id WHERE a.kind='client' AND t.matter_id IS NOT NULL GROUP BY t.matter_id"""):
        row(r["mid"])["client_money"] = r["b"] or 0
    for v in out.values():
        v["owed"] = v["billed"] - v["paid"] - v["written_off"]
    return out


EMPTY_SUMMARY = {"billed": 0, "paid": 0, "written_off": 0, "owed": 0, "client_money": 0}


def all_unpaid() -> dict[int, int]:
    """Unpaid amount for every bill at once."""
    paid = {r["iid"]: r["p"] or 0 for r in db.rows(
        PAID_SQL.replace("COALESCE(SUM(t.amount_pence),0) AS p", "t.invoice_id AS iid, SUM(t.amount_pence) AS p")
        + " AND t.invoice_id IS NOT NULL GROUP BY t.invoice_id")}
    credits = {r["cid"]: r["c"] for r in db.rows(
        "SELECT credit_of AS cid, SUM(net_pence+vat_pence+disb_pence) AS c FROM invoices WHERE credit_of IS NOT NULL AND status='issued' GROUP BY credit_of")}
    off = {r["iid"]: r["w"] for r in db.rows("SELECT invoice_id AS iid, SUM(amount_pence) AS w FROM bill_writeoffs GROUP BY invoice_id")}
    return {i["id"]: i["t"] + credits.get(i["id"], 0) - off.get(i["id"], 0) - paid.get(i["id"], 0)
            for i in db.rows(f"SELECT id, net_pence+vat_pence+disb_pence AS t FROM invoices WHERE {ISSUED} AND COALESCE(kind,'bill')='bill'")}


def record(kind: str, matter_id: int | None, amount_pence: int, tx_date: str, description: str, user_name: str,
           payee: str = "", reference: str = "", invoice_id: int | None = None, method: str = "",
           bank_id: int | None = None, to_matter_id: int | None = None, dry_run: bool = False, cleared: bool = False) -> list[int]:
    """Record money in or out, after checking the SRA Accounts Rules. dry_run only checks.
    The checks and the entry happen under one write lock."""
    with db.write_lock():
        return _record(kind, matter_id, amount_pence, tx_date, description, user_name, payee, reference, invoice_id,
                       method, bank_id, to_matter_id, dry_run, cleared)


CLEARING_DAYS = 6       # a cheque paid in takes about 5 working days to clear
UNCLEARED = "Cheque may not have cleared"


def uncleared(matter_id: int, today: date | None = None) -> list[dict]:
    """Cheques paid in for this client recently enough that the bank may not have cleared them."""
    since = ((today or date.today()) - timedelta(days=CLEARING_DAYS)).isoformat()
    return db.rows("""SELECT t.id, t.tx_date, t.amount_pence FROM transactions t JOIN bank_accounts a ON a.id=t.bank_account_id
                      WHERE a.kind='client' AND t.matter_id=? AND t.kind='client_receipt' AND t.method='Cheque' AND t.tx_date>=?
                      AND NOT EXISTS (SELECT 1 FROM transactions r WHERE r.reverses_id=t.id)""", matter_id, since)


def billed_still_held() -> list[dict]:
    """Issued bills that client money held for them could pay. Once a bill has been given to the client, that money
    is the firm's and shouldn't stay in client account: each row can be moved with one click. Bills not yet marked as
    sent are listed too (sent_at empty), as staff often forget to mark them: they must be marked sent first."""
    unpaid = all_unpaid()
    out = []
    for i in db.rows(f"""SELECT i.id, i.number, i.matter_id, i.sent_at, m.ref, c.name AS client FROM invoices i
                         JOIN matters m ON m.id=i.matter_id JOIN clients c ON c.id=m.client_id
                         WHERE i.{ISSUED} AND COALESCE(i.kind,'bill')='bill' ORDER BY i.sent_at IS NULL, i.sent_at, i.id"""):
        if unpaid.get(i["id"], 0) <= 0:
            continue
        held = client_balance(i["matter_id"]) - sum(x["amount_pence"] for x in uncleared(i["matter_id"]))
        held -= sum(x["amount"] for x in out if x["matter_id"] == i["matter_id"])
        if held <= 0:
            continue
        out.append({**i, "unpaid": unpaid[i["id"]], "held": held, "amount": min(held, unpaid[i["id"]])})
    return out


def _record(kind, matter_id, amount_pence, tx_date, description, user_name, payee="", reference="", invoice_id=None,
            method="", bank_id=None, to_matter_id=None, dry_run=False, cleared=False) -> list[int]:
    if kind not in ("client_receipt", "client_payment", "transfer", "office_receipt", "office_payment", "client_to_client"):
        raise RuleError("Unknown kind of entry")
    if amount_pence <= 0:
        raise RuleError("Enter an amount above £0.")
    if tx_date > date.today().isoformat():
        raise RuleError("Entries can't be dated in the future.")
    if kind != "office_payment" and not matter_id:
        raise RuleError("Choose the client matter this money belongs to.")

    if kind == "client_to_client":
        if not to_matter_id or to_matter_id == matter_id:
            raise RuleError("Choose the other client matter the money is going to.")
        if not db.one("SELECT 1 FROM matters WHERE id=?", to_matter_id):
            raise RuleError("That matter doesn't exist.")
        if not (description or "").strip():
            raise RuleError("Say why the money is moving between clients (it's kept on record).")
    if kind in ("client_payment", "transfer", "client_to_client"):
        held = client_balance(matter_id)
        if amount_pence > held:
            raise RuleError(f"Not allowed: only £{held / 100:,.2f} of this client's money is held. Paying out more would use "
                            "other clients' money (SRA Accounts Rules 5.3). Check the amount or receive the money first.")
        low = lowest_balance_from(matter_id, tx_date)
        if amount_pence > low:
            raise RuleError(f"Not allowed on that date: from {tx_date} this client's ledger only ever has £{low / 100:,.2f} in it, "
                            "so a payment dated then would overdraw it (SRA Accounts Rules 5.3). Use the date the money "
                            "actually left, after the money came in.")
        waiting = uncleared(matter_id)
        if waiting and not cleared and amount_pence > held - sum(x["amount_pence"] for x in waiting):
            w = waiting[-1]
            raise RuleError(f"{UNCLEARED}: £{w['amount_pence'] / 100:,.2f} was paid in by cheque on {w['tx_date']}. Paying out "
                            "money that hasn't cleared could use other clients' money if it bounces. Check with the bank first.")
    if kind == "transfer" and not invoice_id:
        raise RuleError("Choose the bill this transfer pays. Client money can only be taken for costs after a bill "
                        "has been given to the client (SRA Accounts Rules 4.3).")
    if kind == "office_receipt" and not invoice_id:
        raise RuleError("Choose the bill this payment is for. Money for work not yet billed is client money and goes "
                        "into client account (SRA Accounts Rules 2.1(d) and 2.3).")
    if kind in ("transfer", "office_receipt"):
        inv = db.one("SELECT * FROM invoices WHERE id=? AND matter_id=?", invoice_id, matter_id)
        if not inv:
            raise RuleError("That bill isn't on this matter.")
        if inv.get("status") != "issued" or inv.get("kind") == "credit":
            raise RuleError("That bill is still a draft. Issue it first.")
        if kind == "transfer" and not inv.get("sent_at"):
            raise RuleError(f"Bill {inv['number']} hasn't been given to the client yet. Send it, mark it as sent, then "
                            "transfer the money (SRA Accounts Rules 4.3).")
        if kind == "transfer" and tx_date < inv["sent_at"][:10]:
            raise RuleError(f"Bill {inv['number']} was given to the client on {inv['sent_at'][:10]}, so the transfer can't be dated before that.")
        unpaid = invoice_unpaid(invoice_id)
        if amount_pence > unpaid:
            raise RuleError(f"Bill {inv['number']} only has £{unpaid / 100:,.2f} left to pay.")
    if dry_run:
        return []

    ids = []
    if kind == "client_to_client":
        b = bank("client", bank_id)
        other = db.one("SELECT ref FROM matters WHERE id=?", to_matter_id)["ref"]
        this = db.one("SELECT ref FROM matters WHERE id=?", matter_id)["ref"]
        out_id = db.run("""INSERT INTO transactions(bank_account_id, matter_id, tx_date, kind, description, reference, amount_pence, method, created_by)
                           VALUES (?,?,?,?,?,?,?,?,?)""", b["id"], matter_id, tx_date, "client_to_client",
                        f"Transfer to {other}: {description}", reference, -amount_pence, "Transfer", user_name)
        in_id = db.run("""INSERT INTO transactions(bank_account_id, matter_id, tx_date, kind, description, reference, amount_pence, method, pair_id, created_by)
                          VALUES (?,?,?,?,?,?,?,?,?,?)""", b["id"], to_matter_id, tx_date, "client_from_client",
                       f"Transfer from {this}: {description}", reference, amount_pence, "Transfer", out_id, user_name)
        db.run("UPDATE transactions SET pair_id=? WHERE id=?", in_id, out_id)
        db.audit(user_name, "accounts_client_to_client", matter_id, f"£{amount_pence / 100:,.2f} to {other}")
        return [out_id, in_id]
    if kind == "transfer":
        out_id = db.run("""INSERT INTO transactions(bank_account_id, matter_id, tx_date, kind, description, amount_pence, invoice_id, created_by)
                           VALUES (?,?,?,?,?,?,?,?)""", bank("client", bank_id)["id"], matter_id, tx_date, "transfer_out",
                        description or "Transfer to office account", -amount_pence, invoice_id, user_name)
        in_id = db.run("""INSERT INTO transactions(bank_account_id, matter_id, tx_date, kind, description, amount_pence, invoice_id, pair_id, created_by)
                          VALUES (?,?,?,?,?,?,?,?,?)""", bank("office")["id"], matter_id, tx_date, "transfer_in",
                       description or "Transfer from client account", amount_pence, invoice_id, out_id, user_name)
        db.run("UPDATE transactions SET pair_id=? WHERE id=?", in_id, out_id)
        ids = [out_id, in_id]
    else:
        acct, sign, _ = KINDS[kind]
        ids = [db.run("""INSERT INTO transactions(bank_account_id, matter_id, tx_date, kind, description, payee, reference, amount_pence, invoice_id, method, created_by)
                         VALUES (?,?,?,?,?,?,?,?,?,?,?)""", bank(acct, bank_id)["id"], matter_id, tx_date, kind, description, payee,
                      reference, sign * amount_pence, invoice_id, method or None, user_name)]
    db.audit(user_name, "accounts_" + kind, matter_id, f"£{amount_pence / 100:,.2f} {description}")
    return ids


def reverse(tx_id: int, reason: str, user_name: str):
    with db.write_lock():
        _reverse(tx_id, reason, user_name)


def _reverse(tx_id: int, reason: str, user_name: str):
    t = db.one("SELECT * FROM transactions WHERE id=?", tx_id)
    if not t or t["kind"] == "reversal":
        raise RuleError("Can't correct that entry")
    if db.one("SELECT 1 FROM transactions WHERE reverses_id=?", tx_id):
        raise RuleError("That entry has already been corrected")
    todo = [t] + ([db.one("SELECT * FROM transactions WHERE id=?", t["pair_id"])] if t["pair_id"] else [])
    # reversing a receipt must not push the client ledger below zero
    client_side = sum(-x["amount_pence"] for x in todo
                      if db.one("SELECT kind FROM bank_accounts WHERE id=?", x["bank_account_id"])["kind"] == "client")
    if t["matter_id"] and client_balance(t["matter_id"]) + client_side < 0:
        raise RuleError("Correcting this would leave the client ledger overdrawn. Sort out the later payments first.")
    for x in todo:
        db.run("""INSERT INTO transactions(bank_account_id, matter_id, tx_date, kind, description, amount_pence, invoice_id, reverses_id, created_by)
                  VALUES (?,?,?,?,?,?,?,?,?)""", x["bank_account_id"], x["matter_id"], date.today().isoformat(), "reversal",
               f"Correction of entry {x['id']}: {reason}", -x["amount_pence"], x["invoice_id"], x["id"], user_name)
    db.audit(user_name, "accounts_reversal", t["matter_id"], f"entry {tx_id}: {reason}")


def cashbook_balance(bank_id: int, upto: str | None = None) -> int:
    b = db.one("SELECT * FROM bank_accounts WHERE id=?", bank_id)
    q, args = "SELECT COALESCE(SUM(amount_pence),0) AS s FROM transactions WHERE bank_account_id=?", [bank_id]
    if upto:
        q += " AND tx_date<=?"
        args.append(upto)
    return b["opening_pence"] + db.one(q, *args)["s"]


def client_ledgers(upto: str | None = None, bank_id: int | None = None):
    out = []
    for m in db.rows("""SELECT DISTINCT m.id, m.ref, m.title, c.name FROM transactions t JOIN bank_accounts a ON a.id=t.bank_account_id
                        JOIN matters m ON m.id=t.matter_id JOIN clients c ON c.id=m.client_id WHERE a.kind='client'"""):
        bal = client_balance(m["id"], upto, bank_id)
        if bal:
            out.append({**m, "balance": bal})
    return sorted(out, key=lambda r: r["name"])


def reconcile(bank_id: int, statement_date: str, statement_pence: int, explanation: str, user_name: str) -> dict:
    """Three-way check: bank statement v cash book v total of client ledgers.
    (Opening client balances should be entered per client, not as the bank
    account's opening balance, so the three can agree.)"""
    b = db.one("SELECT * FROM bank_accounts WHERE id=?", bank_id)
    cb = cashbook_balance(bank_id, statement_date)
    ledgers = sum(l["balance"] for l in client_ledgers(statement_date, bank_id)) if b["kind"] == "client" else None
    diff = abs(statement_pence - cb) + (abs(cb - ledgers) if ledgers is not None else 0)
    rid = db.run("""INSERT INTO reconciliations(bank_account_id, statement_date, statement_pence, cashbook_pence, ledgers_pence,
                    difference_pence, explanation, prepared_by) VALUES (?,?,?,?,?,?,?,?)""",
                 bank_id, statement_date, statement_pence, cb, ledgers, diff, explanation, user_name)
    db.audit(user_name, "reconciliation_prepared", None, f"{b['name']} {statement_date}")
    return db.one("SELECT * FROM reconciliations WHERE id=?", rid)


def reconciliation_due():
    """Client accounts not reconciled and signed off within five weeks."""
    due = []
    for b in db.rows("SELECT * FROM bank_accounts WHERE kind='client'"):
        last = db.one("SELECT statement_date FROM reconciliations WHERE bank_account_id=? AND signed_off_at IS NOT NULL "
                      "ORDER BY statement_date DESC LIMIT 1", b["id"])
        if not last or last["statement_date"] < (date.today() - timedelta(days=35)).isoformat():
            due.append({"bank": b["name"], "last": last["statement_date"] if last else None})
    return due


# ---------- a second person approves large payments out of client account ----------

APPROVAL_KINDS = {"client_payment": "Payment out of client account", "client_to_client": "Transfer to another client matter"}


def approval_over() -> int:
    """Payments out of client account of this many pence or more need a second person (0 = never)."""
    try:
        return max(0, round(float(db.setting("payment_approval_over", "1000") or 0) * 100))
    except ValueError:
        return 100000


def needs_approval(kind: str, amount_pence: int) -> bool:
    lim = approval_over()
    return kind in APPROVAL_KINDS and lim > 0 and amount_pence >= lim


def init_approvals():
    with db.tx() as c:
        c.execute("""CREATE TABLE IF NOT EXISTS payment_requests (
          id INTEGER PRIMARY KEY, matter_id INTEGER NOT NULL REFERENCES matters(id), kind TEXT NOT NULL,
          amount_pence INTEGER NOT NULL, details TEXT NOT NULL, requested_by TEXT NOT NULL, requested_by_role TEXT,
          requested_at TEXT DEFAULT CURRENT_TIMESTAMP, status TEXT NOT NULL DEFAULT 'pending',
          decided_by TEXT, decided_at TEXT, reason TEXT, tx_ids TEXT)""")


def request_payment(kind: str, matter_id: int, amount_pence: int, details: dict, u: dict) -> int:
    import json
    rid = db.run("INSERT INTO payment_requests(matter_id, kind, amount_pence, details, requested_by, requested_by_role) VALUES (?,?,?,?,?,?)",
                 matter_id, kind, amount_pence, json.dumps(details), u["name"], u.get("role"))
    db.audit(u["username"], "payment_approval_asked", matter_id, f"£{amount_pence / 100:,.2f} {details.get('description') or ''}"[:200])
    return rid


def can_approve(req: dict, u: dict) -> tuple[bool, str]:
    if req["status"] != "pending":
        return False, "This has already been dealt with."
    if req["requested_by"] == u["name"]:
        return False, "A second person must approve it: you asked for this payment."
    if req.get("requested_by_role") != "admin" and u.get("role") != "admin":
        return False, "An admin must approve payments asked for by other staff."
    return True, ""


def pending_requests(matter_id: int | None = None) -> list[dict]:
    import json
    q = """SELECT p.*, m.ref, c.name AS client FROM payment_requests p JOIN matters m ON m.id=p.matter_id
           JOIN clients c ON c.id=m.client_id"""
    rows = db.rows(q + (" WHERE p.matter_id=? ORDER BY p.id DESC LIMIT 30" if matter_id else " WHERE p.status='pending' ORDER BY p.id"),
                   *([matter_id] if matter_id else []))
    for r in rows:
        r["details"] = json.loads(r["details"])
        r["label"] = APPROVAL_KINDS.get(r["kind"], r["kind"])
    return rows


def decide(rid: int, approve: bool, u: dict, reason: str = "") -> dict:
    """Approve or reject once. The check, the payment and the new status happen under one write lock,
    so a double-click or two people approving at the same moment can't pay out twice."""
    with db.write_lock():
        return _decide(rid, approve, u, reason)


def _decide(rid: int, approve: bool, u: dict, reason: str) -> dict:
    import json
    req = db.one("SELECT * FROM payment_requests WHERE id=?", rid)
    if not req:
        raise RuleError("That request doesn't exist.")
    ok, why = can_approve(req, u)
    if not ok:
        raise RuleError(why)
    if not db.changed("UPDATE payment_requests SET status='deciding' WHERE id=? AND status='pending'", rid):
        raise RuleError("This has already been dealt with.")
    d = json.loads(req["details"])
    if approve:
        ids = record(req["kind"], req["matter_id"], req["amount_pence"], d["tx_date"], d.get("description") or "",
                     req["requested_by"], d.get("payee") or "", d.get("reference") or "", None, d.get("method") or "",
                     d.get("bank_id"), d.get("to_matter_id"), cleared=bool(d.get("cleared")))
        db.run("UPDATE payment_requests SET status='approved', decided_by=?, decided_at=CURRENT_TIMESTAMP, tx_ids=? WHERE id=?",
               u["name"], json.dumps(ids), rid)
        db.audit(u["username"], "payment_approved", req["matter_id"], f"£{req['amount_pence'] / 100:,.2f} asked for by {req['requested_by']}")
    else:
        db.run("UPDATE payment_requests SET status='rejected', decided_by=?, decided_at=CURRENT_TIMESTAMP, reason=? WHERE id=?",
               u["name"], (reason or "")[:300], rid)
        db.audit(u["username"], "payment_rejected", req["matter_id"], f"£{req['amount_pence'] / 100:,.2f}: {reason or ''}"[:200])
    return dict(db.one("SELECT * FROM payment_requests WHERE id=?", rid))
