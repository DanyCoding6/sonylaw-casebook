"""Bills: drafted, checked, then issued with the next number.

* A draft can be changed freely: take lines out, change wording or amounts, add a fee or a
  disbursement. Time put on a draft can't go on another bill; taking it off frees it again.
* Issuing gives the bill the next number in the sequence, today's date and a PDF in Documents.
  If Settings says bills need a manager's approval, only an admin can issue one.
* Each disbursement says whether VAT is charged on it (court and Home Office fees: no;
  a translator or counsel who charged us VAT: yes).
* Once issued, nothing is changed or deleted. A credit note or a write-off reduces what is owed,
  and both stay on the record of bills (SRA Accounts Rules 8.4).
* Client money can only pay a bill once the bill has been given to the client (rule 4.3), so a
  bill records when it was sent.
"""
import json
import re
import secrets
from datetime import date

from . import db

VAT_RATE = 0.2
TYPES = ("time", "fee", "disb")

WRITEOFF_SCHEMA = """
CREATE TABLE IF NOT EXISTS bill_writeoffs (
  id INTEGER PRIMARY KEY, invoice_id INTEGER NOT NULL REFERENCES invoices(id), matter_id INTEGER NOT NULL,
  amount_pence INTEGER NOT NULL, reason TEXT NOT NULL, on_date TEXT NOT NULL, written_off_by TEXT,
  created_at TEXT DEFAULT CURRENT_TIMESTAMP
);
"""


class BillError(ValueError):
    pass


def init():
    with db.tx() as c:
        cols = [r[1] for r in c.execute("PRAGMA table_info(invoices)")]
        for col, typ in (("status", "TEXT DEFAULT 'issued'"), ("kind", "TEXT DEFAULT 'bill'"), ("lines_json", "TEXT"),
                         ("sent_at", "TEXT"), ("sent_by", "TEXT"), ("approved_by", "TEXT"), ("approved_at", "TEXT"),
                         ("credit_of", "INTEGER"), ("reason", "TEXT"), ("fee_vat", "INTEGER DEFAULT 1"),
                         ("vat_disb_pence", "INTEGER DEFAULT 0")):
            if col not in cols:
                c.execute(f"ALTER TABLE invoices ADD COLUMN {col} {typ}")
        if "sent_at" not in cols:
            # bills made before drafts existed went to the client when they were made
            c.execute("UPDATE invoices SET sent_at=issue_date WHERE sent_at IS NULL")
            c.execute("UPDATE invoices SET fee_vat=CASE WHEN vat_pence>0 THEN 1 ELSE 0 END")
        c.executescript(WRITEOFF_SCHEMA)


def money(p: int) -> str:
    return f"£{p / 100:,.2f}"


def _clean_lines(lines: list) -> list[dict]:
    out = []
    for l in lines or []:
        t = l.get("type")
        if t not in TYPES:
            raise BillError("Each line must be time, a fee or a disbursement.")
        desc = " ".join(str(l.get("description") or "").split())[:300]
        if not desc:
            raise BillError("Every line needs a description.")
        try:
            amt = int(l.get("amount"))
        except (TypeError, ValueError):
            raise BillError(f"Check the amount for “{desc[:40]}”.")
        if t == "disb" and amt <= 0:
            raise BillError(f"Disbursements must be more than £0 (“{desc[:40]}”).")
        out.append({"type": t, "description": desc, "amount": amt, "vat": bool(l.get("vat")) if t == "disb" else None,
                    "date": str(l.get("date") or "")[:10], "time": str(l.get("time") or "")[:12],
                    "time_entry_id": int(l["time_entry_id"]) if t == "time" and l.get("time_entry_id") else None,
                    "tx_id": int(l["tx_id"]) if t == "disb" and l.get("tx_id") else None})
    return out


VAGUE = re.compile(r"^(work( done)?|x+|misc\w*|admin\w*|call|email|emails|letter|file|file note|attendance|research|-+|\.+)$", re.I)


def checks(inv: dict, client_held: int) -> dict:
    """What a careful partner looks at before a bill goes out: money we paid out for the client that isn't on any
    bill yet, a total that goes past the estimate the client was given, lines that say little about the work, and
    client money that could pay it."""
    mid = inv["matter_id"]
    on_bills = set()
    for r in db.rows("SELECT lines_json FROM invoices WHERE matter_id=? AND status IN ('draft','issued') AND lines_json LIKE '%tx_id%'", mid):
        on_bills |= {l.get("tx_id") for l in json.loads(r["lines_json"]) if l.get("tx_id")}
    on_bills |= {l.get("tx_id") for l in inv.get("lines", []) if l.get("tx_id")}
    disb = [dict(r) for r in db.rows("""SELECT t.id, t.tx_date, -t.amount_pence AS amount, COALESCE(NULLIF(t.description,''), t.payee, 'Payment') AS description, t.payee
                                       FROM transactions t JOIN bank_accounts a ON a.id=t.bank_account_id
                                       WHERE a.kind='office' AND t.kind='office_payment' AND t.matter_id=?
                                       AND NOT EXISTS (SELECT 1 FROM transactions r WHERE r.reverses_id=t.id) ORDER BY t.tx_date""", mid)
            if r["id"] not in on_bills and r["amount"] > 0]
    m = db.one("SELECT fee_estimate_pence FROM matters WHERE id=?", mid) or {}
    est = m.get("fee_estimate_pence") or 0
    fees_now = sum(l["amount"] for l in inv.get("lines", []) if l["type"] in ("time", "fee"))
    billed = db.one("""SELECT COALESCE(SUM(net_pence),0) AS n FROM invoices WHERE matter_id=? AND status='issued' AND id!=?""", mid, inv["id"])["n"]
    vague = [l["description"] for l in inv.get("lines", []) if l["type"] == "time" and (VAGUE.match(l["description"].strip()) or len(l["description"].strip()) < 5)]
    out = {"disbursements": disb, "vague": vague, "client_held": max(0, client_held)}
    if est and billed + fees_now > est:
        out["over_estimate"] = {"estimate": est, "billed_before": billed, "this_bill": fees_now, "over_by": billed + fees_now - est}
    return out


def totals(lines: list[dict], fee_vat: bool) -> dict:
    fees = sum(l["amount"] for l in lines if l["type"] in ("time", "fee"))
    disb = sum(l["amount"] for l in lines if l["type"] == "disb")
    vat_disb = sum(l["amount"] for l in lines if l["type"] == "disb" and l.get("vat"))
    if fees < 0:
        raise BillError("The fees can't come to less than £0. Make the discount smaller.")
    vat = (round(fees * VAT_RATE) if fee_vat else 0) + round(vat_disb * VAT_RATE)
    return {"net_pence": fees, "disb_pence": disb, "vat_disb_pence": vat_disb, "vat_pence": vat, "total": fees + disb + vat}


def _save_totals(iid: int, lines: list[dict], fee_vat: bool):
    t = totals(lines, fee_vat)
    db.run("""UPDATE invoices SET lines_json=?, fee_vat=?, net_pence=?, vat_pence=?, disb_pence=?, vat_disb_pence=? WHERE id=?""",
           json.dumps(lines), 1 if fee_vat else 0, t["net_pence"], t["vat_pence"], t["disb_pence"], t["vat_disb_pence"], iid)
    return t


def time_line(t: dict, rate_for) -> dict:
    amt = round(t["minutes"] / 60 * (t["rate_pence"] or rate_for(t["user_name"])))
    return {"type": "time", "description": t["description"] or "Work done", "amount": amt,
            "date": t["entry_date"], "time": f"{t['minutes'] // 60}h {t['minutes'] % 60:02d}m", "time_entry_id": t["id"],
            "who": t["user_name"]}


def draft(mid: int, u: dict, rate_for, include_time=True, fixed_fee_pence=0, fixed_description="",
          disbursements=(), fee_vat=True, time_ids=None) -> dict:
    """A draft bill. Nothing goes to the client and no number is used until it is issued.
    time_ids limits the time to those entries (a bill for a period); otherwise all unbilled time."""
    with db.write_lock():
        lines = []
        time_rows = db.rows("SELECT * FROM time_entries WHERE matter_id=? AND invoice_id IS NULL ORDER BY entry_date, id", mid) \
            if include_time else []
        if time_ids is not None:
            keep = {int(i) for i in time_ids}
            time_rows = [t for t in time_rows if t["id"] in keep]
        lines += [time_line(t, rate_for) for t in time_rows]
        if fixed_fee_pence:
            lines.append({"type": "fee", "description": fixed_description or "Agreed fixed fee", "amount": int(fixed_fee_pence)})
        # money the firm paid out for this client (court and Home Office fees, translations) that isn't on a bill yet
        for d in checks({"id": 0, "matter_id": mid, "lines": []}, 0)["disbursements"]:
            lines.append({"type": "disb", "description": d["description"], "amount": d["amount"], "vat": False,
                          "date": d["tx_date"], "tx_id": d["id"]})
        for d in disbursements:
            lines.append({"type": "disb", "description": d.get("description") or "Disbursement", "amount": int(d["amount"]),
                          "vat": bool(d.get("vat"))})
        clean = _clean_lines(lines)
        for a, b in zip(clean, lines):
            if b.get("who"):
                a["who"] = b["who"]
        if not clean:
            raise BillError("There's nothing to bill: no unbilled time, fee or disbursements. "
                            "If you've recorded time, check the hourly rate is set in Settings.")
        iid = db.run("""INSERT INTO invoices(matter_id, number, issue_date, net_pence, vat_pence, disb_pence, created_by, status, kind)
                        VALUES (?,?,?,0,0,0,?,'draft','bill')""", mid, "DRAFT-" + secrets.token_hex(5), date.today().isoformat(), u["name"])
        for t in time_rows:
            db.run("UPDATE time_entries SET invoice_id=? WHERE id=?", iid, t["id"])
        _save_totals(iid, clean, fee_vat)
        db.audit(u["username"], "bill_drafted", mid, money(totals(clean, fee_vat)["total"]))
    return get(iid)


def get(iid: int) -> dict:
    inv = db.one("SELECT * FROM invoices WHERE id=?", iid)
    if not inv:
        raise BillError("That bill doesn't exist.")
    inv["lines"] = json.loads(inv["lines_json"]) if inv.get("lines_json") else []
    inv["total"] = inv["net_pence"] + inv["vat_pence"] + inv["disb_pence"]
    inv["writeoffs"] = db.rows("SELECT * FROM bill_writeoffs WHERE invoice_id=? ORDER BY id", iid)
    inv["credits"] = db.rows("SELECT id, number, issue_date, net_pence+vat_pence+disb_pence AS total, reason, document_id "
                             "FROM invoices WHERE credit_of=? ORDER BY id", iid)
    return inv


def _draft(iid: int) -> dict:
    inv = get(iid)
    if inv["status"] != "draft":
        raise BillError("This bill has been issued, so it can't be changed. Use a credit note instead.")
    return inv


def update_draft(iid: int, lines: list, fee_vat: bool, u: dict) -> dict:
    with db.write_lock():
        inv = _draft(iid)
        clean = _clean_lines(lines)
        if not clean:
            raise BillError("A bill needs at least one line. To start again, discard the draft.")
        old_ids = {l["time_entry_id"] for l in inv["lines"] if l.get("time_entry_id")}
        new_ids = {l["time_entry_id"] for l in clean if l.get("time_entry_id")}
        if new_ids - old_ids:
            raise BillError("Time can only be added to a bill from the matter's unbilled time.")
        who = {l["time_entry_id"]: l.get("who") for l in inv["lines"] if l.get("time_entry_id")}
        for l in clean:
            if l.get("time_entry_id"):
                l["who"] = who.get(l["time_entry_id"])
        for tid in old_ids - new_ids:
            db.run("UPDATE time_entries SET invoice_id=NULL WHERE id=? AND invoice_id=?", tid, iid)
        _save_totals(iid, clean, fee_vat)
        db.audit(u["username"], "bill_draft_changed", inv["matter_id"], "")
    return get(iid)


def discard(iid: int, u: dict):
    with db.write_lock():
        inv = _draft(iid)
        db.run("UPDATE time_entries SET invoice_id=NULL WHERE invoice_id=?", iid)
        db.run("DELETE FROM invoices WHERE id=?", iid)
        db.audit(u["username"], "bill_draft_discarded", inv["matter_id"], "")


def approval_needed() -> bool:
    return db.setting("bills_need_approval", "") == "1"


def can_issue(u: dict) -> tuple[bool, str]:
    if approval_needed() and u.get("role") != "admin":
        return False, "Bills need a manager's approval before they're issued (Settings). A manager can issue this one."
    return True, ""


def next_number() -> str:
    start = int(db.setting("invoice_start", "1000") or 1000)
    n = db.one("SELECT COUNT(*) AS n FROM invoices WHERE status='issued' AND COALESCE(kind,'bill')='bill'")["n"] + start + 1
    while db.one("SELECT 1 FROM invoices WHERE number=?", str(n)):
        n += 1
    return str(n)


def _next_credit_number() -> str:
    n = db.one("SELECT COUNT(*) AS n FROM invoices WHERE kind='credit'")["n"] + 1
    while db.one("SELECT 1 FROM invoices WHERE number=?", f"CN{n:04d}"):
        n += 1
    return f"CN{n:04d}"


def issue(iid: int, u: dict, make_pdf, store) -> dict:
    """Give the draft its number and date, make the PDF and file it. make_pdf(inv) -> bytes;
    store(matter_id, filename, pdf) -> document id."""
    ok, why = can_issue(u)
    if not ok:
        raise BillError(why)
    with db.write_lock():
        inv = _draft(iid)
        number, today = next_number(), date.today().isoformat()
        db.run("""UPDATE invoices SET number=?, issue_date=?, status='issued', approved_by=?, approved_at=CURRENT_TIMESTAMP
                  WHERE id=?""", number, today, u["name"], iid)
        inv = get(iid)
        did = store(inv["matter_id"], f"Invoice {number}.pdf", make_pdf(inv))
        db.run("UPDATE invoices SET document_id=? WHERE id=?", did, iid)
        db.audit(u["username"], "invoice_created", inv["matter_id"], number)
    return get(iid)


def mark_sent(iid: int, on: str, u: dict) -> dict:
    inv = get(iid)
    if inv["status"] != "issued":
        raise BillError("Issue the bill before sending it.")
    on = (on or date.today().isoformat())[:10]
    if on > date.today().isoformat() or on < inv["issue_date"]:
        raise BillError("The date it was sent must be between the bill's date and today.")
    db.run("UPDATE invoices SET sent_at=?, sent_by=? WHERE id=?", on, u["name"], iid)
    db.audit(u["username"], "bill_sent", inv["matter_id"], f"{inv['number']} on {on}")
    return get(iid)


def credit(iid: int, amount_pence: int, reason: str, u: dict, unpaid_now, make_pdf, store) -> dict:
    """A credit note against an issued bill, for up to what is still unpaid. Fees (and their VAT) are credited
    first; a bill of only disbursements has those credited."""
    reason = " ".join((reason or "").split())[:300]
    if not reason:
        raise BillError("Say why the bill is being reduced (it goes on the credit note).")
    with db.write_lock():
        inv = get(iid)
        if inv["status"] != "issued" or inv.get("kind") == "credit":
            raise BillError("Credit notes can only be made against an issued bill.")
        left = unpaid_now(iid)
        if amount_pence <= 0 or amount_pence > left:
            raise BillError(f"A credit note can reduce this bill by up to {money(left)} (what's still unpaid). "
                            "If the client has paid, record a refund instead.")
        fee_part = inv["net_pence"] + (round(inv["net_pence"] * VAT_RATE) if inv["fee_vat"] else 0)
        if fee_part > 0:
            net = round(amount_pence / (1 + VAT_RATE)) if inv["fee_vat"] else amount_pence
            vat, disb = amount_pence - net, 0
        else:
            net, vat, disb = 0, 0, amount_pence
        number = _next_credit_number()
        cid = db.run("""INSERT INTO invoices(matter_id, number, issue_date, net_pence, vat_pence, disb_pence, created_by, status, kind,
                        credit_of, reason, fee_vat, approved_by, approved_at, sent_at)
                        VALUES (?,?,?,?,?,?,?,'issued','credit',?,?,?,?,CURRENT_TIMESTAMP,NULL)""",
                     inv["matter_id"], number, date.today().isoformat(), -net, -vat, -disb, u["name"], iid, reason,
                     inv["fee_vat"], u["name"])
        cn = get(cid)
        cn["original"] = inv
        did = store(inv["matter_id"], f"Credit note {number}.pdf", make_pdf(cn))
        db.run("UPDATE invoices SET document_id=? WHERE id=?", did, cid)
        db.audit(u["username"], "credit_note", inv["matter_id"], f"{number} against {inv['number']}: {money(amount_pence)} ({reason})")
    return get(cid)


def write_off(iid: int, amount_pence: int, reason: str, u: dict, unpaid_now) -> dict:
    """Stop chasing some or all of what's unpaid. Kept on record; the bill itself doesn't change."""
    if u.get("role") != "admin":
        raise BillError("Only a manager can write off a bill.")
    reason = " ".join((reason or "").split())[:300]
    if not reason:
        raise BillError("Say why it's being written off (kept on record).")
    with db.write_lock():
        inv = get(iid)
        if inv["status"] != "issued" or inv.get("kind") == "credit":
            raise BillError("Only an issued bill can be written off.")
        left = unpaid_now(iid)
        if amount_pence <= 0 or amount_pence > left:
            raise BillError(f"Up to {money(left)} of this bill can be written off.")
        db.run("INSERT INTO bill_writeoffs(invoice_id, matter_id, amount_pence, reason, on_date, written_off_by) VALUES (?,?,?,?,?,?)",
               iid, inv["matter_id"], amount_pence, reason, date.today().isoformat(), u["name"])
        db.audit(u["username"], "bill_written_off", inv["matter_id"], f"{inv['number']}: {money(amount_pence)} ({reason})")
    return get(iid)
