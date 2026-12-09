"""Send the accounts to Xero automatically.

Staff keep entering money in Vellum as now (that's where the SRA Accounts Rules are enforced). Every few
minutes Vellum sends the new entries to the firm's Xero, so Xero's bank feed from Barclays finds a match for
each line and reconciling in Xero becomes "OK, OK, OK".

What goes across (only entries made on or after the date Xero was connected, so nothing is sent twice):
  * a bill                              -> a sales invoice (fees at 20% VAT, disbursements with no VAT)
  * client paid our bill (office)       -> a payment on that invoice into the office bank account
  * money received into client account  -> "receive money" in the client bank account, coded to client money held
  * payment out of client account       -> "spend money" in the client bank account, coded to client money held
  * transfer from client account for a bill -> "spend money" from the client bank account (client money held)
                                           and a payment on the invoice into the office bank account
  * payment from office account         -> "spend money" in the office bank account, coded to disbursements
  * transfer between two clients        -> nothing (no money leaves the bank)
  * a correction                        -> the opposite entry; corrections of bill payments are flagged to do by hand

Connection: the firm creates a free "web app" at developer.xero.com, pastes its client id and secret into
Vellum, and clicks Connect (OAuth 2.0 with refresh tokens; tokens are stored encrypted).
"""
import base64
import datetime
import json
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from . import crypto, db

AUTH_URL = "https://login.xero.com/identity/connect/authorize"
TOKEN_URL = "https://identity.xero.com/connect/token"
API = "https://api.xero.com/api.xro/2.0"
SCOPES = ("openid offline_access accounting.invoices accounting.payments accounting.banktransactions "
          "accounting.contacts accounting.settings.read")
SCHEMA = """
CREATE TABLE IF NOT EXISTS xero_sync (
  id INTEGER PRIMARY KEY, kind TEXT NOT NULL, local_id INTEGER NOT NULL, xero_id TEXT, status TEXT,
  error TEXT, at TEXT DEFAULT CURRENT_TIMESTAMP, UNIQUE(kind, local_id)
);
"""
MAP_KEYS = ("xero_code_client_bank", "xero_code_office_bank", "xero_code_fees", "xero_code_disb",
            "xero_code_client_liability", "xero_code_office_spend")
_lock = threading.Lock()
STATE: dict[str, str] = {}


def init():
    with db.tx() as c:
        c.executescript(SCHEMA)


def _set(k, v):
    db.run("INSERT INTO settings(key, value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", k, v)


def _enc(s):
    return crypto._fernet().encrypt(s.encode()).decode()


def _dec(s):
    return crypto._fernet().decrypt(s.encode()).decode() if s else ""


def configured() -> bool:
    return bool(db.setting("xero_client_id") and db.setting("xero_client_secret"))


def connected() -> bool:
    return bool(db.setting("xero_refresh") and db.setting("xero_tenant"))


def status():
    rows = db.rows("SELECT status, COUNT(*) AS n FROM xero_sync GROUP BY status")
    return {"configured": configured(), "connected": connected(), "org": db.setting("xero_org"),
            "since": db.setting("xero_since"), "last": db.setting("xero_last_sync"),
            "counts": {r["status"]: r["n"] for r in rows},
            "mapping": {k: db.setting(k) for k in MAP_KEYS}, "mapped": all(db.setting(k) for k in MAP_KEYS),
            "problems": db.rows("SELECT * FROM xero_sync WHERE status IN ('failed','manual') ORDER BY id DESC LIMIT 30")}


# ---------- OAuth ----------

def save_app(client_id: str, client_secret: str):
    _set("xero_client_id", client_id.strip())
    if client_secret.strip():
        _set("xero_client_secret", _enc(client_secret.strip()))


def connect_url(redirect_uri: str) -> str:
    st = secrets.token_urlsafe(16)
    STATE[st] = redirect_uri
    return AUTH_URL + "?" + urllib.parse.urlencode({"response_type": "code", "client_id": db.setting("xero_client_id"),
                                                     "redirect_uri": redirect_uri, "scope": SCOPES, "state": st})


def _token_request(data: dict) -> dict:
    basic = base64.b64encode(f"{db.setting('xero_client_id')}:{_dec(db.setting('xero_client_secret'))}".encode()).decode()
    req = urllib.request.Request(TOKEN_URL, data=urllib.parse.urlencode(data).encode(),
                                 headers={"Authorization": "Basic " + basic, "Content-Type": "application/x-www-form-urlencoded"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read())


def _store_tokens(t: dict):
    _set("xero_access", _enc(t["access_token"]))
    _set("xero_access_until", str(time.time() + int(t.get("expires_in", 1800)) - 60))
    if t.get("refresh_token"):
        _set("xero_refresh", _enc(t["refresh_token"]))


def finish(code: str, state: str):
    redirect = STATE.pop(state, None)
    if not redirect:
        raise ValueError("That Xero sign-in has expired. Click Connect again.")
    _store_tokens(_token_request({"grant_type": "authorization_code", "code": code, "redirect_uri": redirect}))
    conns = _call("GET", "https://api.xero.com/connections", tenant=False)
    orgs = [c for c in conns if c.get("tenantType") == "ORGANISATION"]
    if not orgs:
        raise ValueError("No Xero organisation was chosen.")
    _set("xero_tenant", orgs[0]["tenantId"])
    _set("xero_org", orgs[0].get("tenantName") or "")
    if not db.setting("xero_since"):
        _set("xero_since", datetime.date.today().isoformat())


def disconnect():
    for k in ("xero_access", "xero_refresh", "xero_tenant", "xero_org", "xero_access_until"):
        _set(k, "")


def _access() -> str:
    if time.time() < float(db.setting("xero_access_until") or 0):
        return _dec(db.setting("xero_access"))
    t = _token_request({"grant_type": "refresh_token", "refresh_token": _dec(db.setting("xero_refresh"))})
    _store_tokens(t)
    return t["access_token"]


def _call(method: str, url: str, body=None, tenant=True):
    if not url.startswith("http"):
        url = API + url
    headers = {"Authorization": "Bearer " + _access(), "Accept": "application/json"}
    if tenant:
        headers["Xero-tenant-id"] = db.setting("xero_tenant")
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", "replace")[:600]
        try:
            j = json.loads(detail)
            msgs = [v["Message"] for el in j.get("Elements", []) for v in el.get("ValidationErrors", [])]
            detail = "; ".join(msgs) or j.get("Message") or j.get("Detail") or detail
        except Exception:
            pass
        raise RuntimeError(f"Xero said: {detail}") from None


def accounts_list():
    """Xero's chart of accounts, for the mapping dropdowns."""
    acc = _call("GET", "/Accounts").get("Accounts", [])
    return [{"code": a.get("Code") or "", "name": a["Name"], "type": a["Type"], "bank": a["Type"] == "BANK",
             "id": a["AccountID"]} for a in acc if a.get("Status") == "ACTIVE" and (a.get("Code") or a["Type"] == "BANK")]


# ---------- sending ----------

def _money(p):
    return round(p / 100, 2)


def _bank_ref(code):
    """Bank accounts in Xero may have no code: then the setting holds the AccountID."""
    return {"Code": code} if len(code) < 20 else {"AccountID": code}


def _contact(matter_id):
    m = db.one("SELECT m.ref, c.name, c.email FROM matters m JOIN clients c ON c.id=m.client_id WHERE m.id=?", matter_id)
    return ({"Name": f"{m['name']} ({m['ref']})", **({"EmailAddress": m["email"]} if m.get("email") else {})}, m["ref"]) if m else ({"Name": db.setting("firm_name") or "Office"}, "")


def _mark(kind, local_id, status, xero_id=None, error=None):
    db.run("""INSERT INTO xero_sync(kind, local_id, xero_id, status, error) VALUES (?,?,?,?,?)
              ON CONFLICT(kind, local_id) DO UPDATE SET xero_id=excluded.xero_id, status=excluded.status,
              error=excluded.error, at=CURRENT_TIMESTAMP""", kind, local_id, xero_id, status, error)


def _invoice_xero_id(invoice_id):
    r = db.one("SELECT xero_id FROM xero_sync WHERE kind='invoice' AND local_id=? AND status='sent'", invoice_id)
    return r["xero_id"] if r else None


def send_invoice(inv):
    contact, ref = _contact(inv["matter_id"])
    vat_disb = inv.get("vat_disb_pence") or 0
    fee_vat = inv.get("fee_vat") if inv.get("fee_vat") is not None else bool(inv["vat_pence"])
    lines = [{"Description": f"Professional charges, matter {ref}", "Quantity": 1, "UnitAmount": _money(inv["net_pence"]),
              "AccountCode": db.setting("xero_code_fees"), "TaxType": "OUTPUT2" if fee_vat else "NONE"}]
    if vat_disb:
        lines.append({"Description": "Expenses (VAT charged)", "Quantity": 1, "UnitAmount": _money(vat_disb),
                      "AccountCode": db.setting("xero_code_disb"), "TaxType": "OUTPUT2"})
    if inv["disb_pence"] - vat_disb:
        lines.append({"Description": "Disbursements", "Quantity": 1, "UnitAmount": _money(inv["disb_pence"] - vat_disb),
                      "AccountCode": db.setting("xero_code_disb"), "TaxType": "NONE"})
    due = (datetime.date.fromisoformat(inv["issue_date"]) + datetime.timedelta(days=30)).isoformat()
    r = _call("PUT", "/Invoices", {"Invoices": [{"Type": "ACCREC", "Contact": contact, "Date": inv["issue_date"], "DueDate": due,
                                                 "InvoiceNumber": inv["number"], "Reference": ref, "LineAmountTypes": "Exclusive",
                                                 "Status": "AUTHORISED", "LineItems": lines}]})
    x = r["Invoices"][0]
    if abs(float(x.get("Total", 0)) - _money(inv["net_pence"] + inv["vat_pence"] + inv["disb_pence"])) > 0.02:
        raise RuntimeError(f"Xero worked out a different total (£{x.get('Total')}). Check the VAT settings in Xero.")
    return x["InvoiceID"]


def _payment(t, bank_code, invoice_xid):
    r = _call("PUT", "/Payments", {"Payments": [{"Invoice": {"InvoiceID": invoice_xid}, "Account": _bank_ref(bank_code),
                                                 "Date": t["tx_date"], "Amount": _money(abs(t["amount_pence"])),
                                                 "Reference": (t.get("reference") or t.get("description") or "")[:255]}]})
    return r["Payments"][0]["PaymentID"]


def _banktx(t, kind, bank_code, line_code, contact):
    r = _call("PUT", "/BankTransactions", {"BankTransactions": [{
        "Type": kind, "Contact": contact, "Date": t["tx_date"], "BankAccount": _bank_ref(bank_code), "LineAmountTypes": "NoTax",
        "Reference": (t.get("reference") or "")[:255],
        "LineItems": [{"Description": (t.get("description") or "")[:4000] or "Client money", "Quantity": 1,
                       "UnitAmount": _money(abs(t["amount_pence"])), "AccountCode": line_code, "TaxType": "NONE"}]}]})
    return r["BankTransactions"][0]["BankTransactionID"]


def send_tx(t):
    """Returns (status, xero_id, note)."""
    cb, ob = db.setting("xero_code_client_bank"), db.setting("xero_code_office_bank")
    liab, spend = db.setting("xero_code_client_liability"), db.setting("xero_code_office_spend")
    contact = _contact(t["matter_id"])[0] if t.get("matter_id") else {"Name": t.get("payee") or db.setting("firm_name") or "Office"}
    k = t["kind"]
    if k in ("client_to_client", "client_from_client"):
        return "skip", None, "No money left the bank"
    if k == "client_receipt":
        return "sent", _banktx(t, "RECEIVE", cb, liab, contact), None
    if k == "client_payment":
        payee = {"Name": t["payee"]} if t.get("payee") else contact
        return "sent", _banktx(t, "SPEND", cb, liab, payee), None
    if k == "transfer_out":
        return "sent", _banktx(t, "SPEND", cb, liab, contact), None
    if k in ("transfer_in", "office_receipt"):
        if not t.get("invoice_id"):
            return "manual", None, "Money into the office account without a bill: enter it in Xero by hand"
        xid = _invoice_xero_id(t["invoice_id"])
        if not xid:
            return "wait", None, "Waiting for the bill to reach Xero"
        return "sent", _payment(t, ob, xid), None
    if k == "office_payment":
        payee = {"Name": t["payee"]} if t.get("payee") else contact
        return "sent", _banktx(t, "SPEND", ob, spend, payee), None
    if k == "reversal":
        orig = db.one("SELECT * FROM transactions WHERE id=?", t["reverses_id"])
        o = db.one("SELECT * FROM xero_sync WHERE kind='tx' AND local_id=?", orig["id"]) if orig else None
        if not o or o["status"] == "skip":
            return "skip", None, "The original entry wasn't in Xero"
        if orig["kind"] in ("transfer_in", "office_receipt"):
            return "manual", None, "Correction of a bill payment: remove that payment in Xero by hand"
        bank = cb if orig["kind"] in ("client_receipt", "client_payment", "transfer_out") else ob
        line = liab if bank == cb else spend
        opposite = "SPEND" if orig["amount_pence"] > 0 else "RECEIVE"
        return "sent", _banktx({**t, "description": t["description"], "amount_pence": t["amount_pence"]}, opposite, bank, line, contact), None
    return "skip", None, f"Not sent: {k}"


def sync() -> dict:
    """Send everything new. Safe to run often; each entry is sent once."""
    if not (connected() and all(db.setting(k) for k in MAP_KEYS)):
        return {"sent": 0, "note": "Xero isn't connected and set up yet"}
    since = db.setting("xero_since") or datetime.date.today().isoformat()
    sent = failed = 0
    with _lock:
        for inv in db.rows("""SELECT * FROM invoices WHERE issue_date>=? AND status='issued' AND COALESCE(kind,'bill')='bill' AND id NOT IN
                              (SELECT local_id FROM xero_sync WHERE kind='invoice' AND status IN ('sent','skip','manual'))""", since):
            try:
                _mark("invoice", inv["id"], "sent", send_invoice(inv))
                sent += 1
            except Exception as e:
                _mark("invoice", inv["id"], "failed", error=str(e)[:500])
                failed += 1
        for t in db.rows("""SELECT * FROM transactions WHERE tx_date>=? AND date(created_at)>=? AND id NOT IN
                            (SELECT local_id FROM xero_sync WHERE kind='tx' AND status IN ('sent','skip','manual'))
                            ORDER BY id""", since, since):
            try:
                st, xid, note = send_tx(t)
                if st == "wait":
                    continue
                _mark("tx", t["id"], st, xid, note)
                sent += st == "sent"
            except Exception as e:
                _mark("tx", t["id"], "failed", error=str(e)[:500])
                failed += 1
    _set("xero_last_sync", datetime.datetime.now().strftime("%Y-%m-%d %H:%M"))
    return {"sent": sent, "failed": failed}


def retry(kind, local_id):
    db.run("DELETE FROM xero_sync WHERE kind=? AND local_id=? AND status='failed'", kind, local_id)


def start():
    def loop():
        while True:
            time.sleep(300)
            try:
                sync()
            except Exception:
                pass
    threading.Thread(target=loop, daemon=True).start()
