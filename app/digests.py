"""Reports that come to you: the firm's figures on Today every Monday (for last week) or on the 1st (for last month).
Only partners and admins get them, as they're the firm's figures. If an admin also ticks "email them to me", the
same figures go to that admin's own mailbox, sent from it. Nothing is ever emailed to anyone else."""
import datetime
import os
import threading
import time

from . import db

SCHEMA = """
CREATE TABLE IF NOT EXISTS report_subs (
  user_id INTEGER PRIMARY KEY, every TEXT NOT NULL, email INTEGER DEFAULT 0, seen TEXT, emailed TEXT);
"""
EVERY = {"week": "Every Monday, for last week", "month": "On the 1st, for last month"}
H = {"reports": None}        # main.reports(start, end) -> the Reports page's figures


def init():
    with db.tx() as c:
        c.executescript(SCHEMA)


def period(every: str, today: datetime.date) -> tuple[str, str, str]:
    if every == "month":
        end = today.replace(day=1) - datetime.timedelta(days=1)
        start = end.replace(day=1)
        return start.isoformat(), end.isoformat(), start.strftime("%B %Y")
    end = today - datetime.timedelta(days=today.weekday() + 1)         # last Sunday
    start = end - datetime.timedelta(days=6)
    return start.isoformat(), end.isoformat(), f"{start.day} {start:%b} to {end.day} {end:%b}"


def sub(uid: int) -> dict:
    return db.one("SELECT * FROM report_subs WHERE user_id=?", uid) or {"every": "", "email": 0}


def save(uid: int, every: str, email: bool):
    if every not in EVERY:
        db.run("DELETE FROM report_subs WHERE user_id=?", uid)
        return
    db.run("""INSERT INTO report_subs(user_id, every, email) VALUES (?,?,?)
              ON CONFLICT(user_id) DO UPDATE SET every=excluded.every, email=excluded.email""", uid, every, 1 if email else 0)


def figures(start: str, end: str) -> dict:
    r = H["reports"](start, end)
    debt = sorted(r["debtors"], key=lambda d: -d["unpaid"])
    return {"billed": r["vat"]["sales_net"], "paid": sum(x["amount_pence"] for x in r["payments"]),
            "owed": sum(x["unpaid"] for x in r["debtors"]), "owed_90": sum(x["unpaid"] for x in r["debtors"] if x.get("days", 0) > 90),
            "unbilled": sum(x["value"] for x in r["wip_matters"]), "client_money": sum(x["held"] for x in r["client_money"]),
            "time": [{"name": p["name"], "minutes": p["minutes"]} for p in r["time_people"]],
            "quiet": len(r["quiet"]), "over_estimate": len(r["over_estimate"]),
            "biggest_debts": [{"matter_id": d["matter_id"], "client": d.get("client"), "unpaid": d["unpaid"], "days": d.get("days")} for d in debt[:3]]}


def due(u: dict, today: datetime.date | None = None) -> dict | None:
    """This person's report, if one is due and they haven't put it away yet."""
    if u.get("role") != "admin":
        return None
    s = sub(u["id"])
    if s["every"] not in EVERY:
        return None
    start, end, label = period(s["every"], today or datetime.date.today())
    if s.get("seen") == start:
        return None
    return {"every": s["every"], "start": start, "end": end, "label": label, **figures(start, end)}


def put_away(uid: int, start: str):
    db.run("UPDATE report_subs SET seen=? WHERE user_id=?", start, uid)


def _pounds(p):
    return f"£{p / 100:,.2f}"


def email_text(firm: str, d: dict) -> str:
    lines = [f"{firm}: {'weekly' if d['every'] == 'week' else 'monthly'} figures, {d['label']}", "",
             f"Billed (before VAT): {_pounds(d['billed'])}", f"Paid to us: {_pounds(d['paid'])}",
             f"Owed to us now: {_pounds(d['owed'])}" + (f" ({_pounds(d['owed_90'])} for over 90 days)" if d["owed_90"] else ""),
             f"Unbilled time now: {_pounds(d['unbilled'])}", f"Client money held now: {_pounds(d['client_money'])}"]
    if d["time"]:
        lines += ["", "Time recorded:"] + [f"  {t['name']}: {t['minutes'] // 60}h {t['minutes'] % 60:02d}m" for t in d["time"]]
    if d["quiet"] or d["over_estimate"]:
        lines += ["", f"Files with no work for 30 days: {d['quiet']}", f"Files near or over the fee estimate: {d['over_estimate']}"]
    lines += ["", "The full report is in Vellum under Reports. Client names are left out of this email on purpose."]
    return "\n".join(lines)


def deliver(today: datetime.date | None = None, send=None) -> int:
    """Email each admin who asked for it their own report, once per period, to their own mailbox only."""
    from email.message import EmailMessage
    from email.utils import make_msgid
    from . import mailsync
    n = 0
    for s in db.rows("SELECT s.*, u.name, u.username, u.role FROM report_subs s JOIN users u ON u.id=s.user_id WHERE s.email=1"):
        if s["role"] != "admin":
            continue
        start, end, label = period(s["every"], today or datetime.date.today())
        if s.get("emailed") == start:
            continue
        mb = mailsync.mailbox_for(s["user_id"])
        if not mb or not mb.get("address"):
            continue
        d = {"every": s["every"], "start": start, "end": end, "label": label, **figures(start, end)}
        msg = EmailMessage()
        msg["From"] = msg["To"] = mb["address"]            # to themselves, never anyone else
        msg["Subject"] = f"Vellum figures, {label}"
        msg["Message-ID"] = make_msgid()
        msg.set_content(email_text(db.setting("firm_name") or "The firm", d))
        try:
            (send or _send)(mb, msg)
        except Exception as e:
            db.audit("system", "report_email_failed", None, f"{s['name']}: {str(e)[:150]}")
            continue
        db.run("UPDATE report_subs SET emailed=? WHERE user_id=?", start, s["user_id"])
        db.audit("system", "report_emailed", None, f"{label} figures to {s['name']}'s own mailbox")
        n += 1
    return n


def _send(mb, msg):
    from . import mailsync
    s = mailsync._smtp(mb)
    try:
        s.send_message(msg)
    finally:
        try:
            s.quit()
        except Exception:
            pass


def start():
    if os.environ.get("CASEBOOK_NO_MAILSYNC") == "1":
        return

    def loop():
        while True:
            if datetime.datetime.now().hour >= 7:
                try:
                    deliver()
                except Exception as e:
                    db.audit("system", "report_email_failed", None, str(e)[:150])
            time.sleep(3600)
    threading.Thread(target=loop, daemon=True).start()
