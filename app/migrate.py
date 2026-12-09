"""Moving from another system.

Most case management systems can export a matter list, client details and
matter balances as CSV/Excel, and documents matter by matter. Column names
differ from system to system, so Vellum guesses which column is which
and lets you correct it with dropdowns before anything is saved.
Running an import twice doesn't duplicate matters: existing matter numbers
are skipped."""
import csv
import difflib
import io
import re
from datetime import date, datetime

from . import db

TARGETS = {
    "matters": [
        ("ref", "Matter number", True, ["matter number", "matter no", "matter id", "file number", "matter", "number", "ref"]),
        ("client", "Client name", True, ["client", "client name", "clients", "card", "debtor"]),
        ("title", "Matter description", False, ["description", "matter description", "short description", "matter name", "title"]),
        ("type", "Matter type", False, ["matter type", "type", "area", "category", "practice area", "work type"]),
        ("status", "Status", False, ["status", "matter status", "archived"]),
        ("fee_earner", "Person acting", False, ["person acting", "responsible", "staff", "fee earner", "person responsible", "acting"]),
        ("opened", "Date opened", False, ["date opened", "opened", "instructed", "created", "open date"]),
        ("court_ref", "Court / Home Office ref", False, ["court ref", "case number", "court number", "home office ref", "reference", "their ref"]),
    ],
    "contacts": [
        ("name", "Full name", False, ["full name", "name", "card name", "display name", "client name"]),
        ("first", "First name", False, ["first name", "given name", "forename", "first"]),
        ("last", "Last name", False, ["last name", "surname", "family name", "last"]),
        ("email", "Email", False, ["email", "e-mail", "email address"]),
        ("phone", "Phone", False, ["mobile", "phone", "telephone", "mobile phone", "home phone"]),
        ("address", "Address", False, ["address", "street", "address line 1", "postal address"]),
        ("dob", "Date of birth", False, ["date of birth", "dob", "birth date"]),
        ("nationality", "Nationality", False, ["nationality", "citizenship"]),
    ],
    "balances": [
        ("ref", "Matter number", True, ["matter number", "matter no", "matter", "number", "ref"]),
        ("owed", "Amount owed (unpaid bills)", False, ["receivables inc tax", "receivables", "debtors", "outstanding", "unpaid", "owed", "balance due"]),
        ("client_money", "Client money held", False, ["client account", "client money", "trust", "trust balance", "client balance"]),
    ],
}


def read_table(filename: str, data: bytes):
    name = filename.lower()
    if name.endswith((".xlsx", ".xlsm")):
        import openpyxl
        wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        rows = [[("" if v is None else (v.date().isoformat() if isinstance(v, datetime) else str(v))) for v in r]
                for r in wb.active.iter_rows(values_only=True)]
    else:
        text = data.decode("utf-8-sig", "replace")
        try:
            dialect = csv.Sniffer().sniff(text[:4000], delimiters=",;\t")
        except csv.Error:
            dialect = csv.excel
        rows = list(csv.reader(io.StringIO(text), dialect))
    rows = [r for r in rows if any(c.strip() for c in r)]
    if not rows:
        raise ValueError("That file looks empty.")
    # the header is the first row with several non-empty text cells (reports sometimes start with a title)
    h = next((i for i, r in enumerate(rows[:10]) if sum(1 for c in r if c.strip()) >= 2), 0)
    header = [c.strip() for c in rows[h]]
    body = [r + [""] * (len(header) - len(r)) for r in rows[h + 1:]]
    return header, body


def guess_mapping(kind: str, header: list[str]) -> dict:
    out, used = {}, set()
    low = [h.lower().strip() for h in header]
    # exact header names first, so "Matter Type" isn't taken as the description
    for key, _label, _req, hints in TARGETS[kind]:
        for i, h in enumerate(low):
            if i not in used and key not in out and h in hints:
                out[key] = i
                used.add(i)
    for key, _label, _req, hints in TARGETS[kind]:
        if key in out:
            continue
        best, score = None, 0.0
        for i, h in enumerate(low):
            if i in used:
                continue
            for hint in hints:
                s = 1.0 if h == hint else difflib.SequenceMatcher(None, h, hint).ratio()
                if hint in h and len(hint) > 3:
                    s = max(s, 0.85)
                if s > score:
                    best, score = i, s
        if best is not None and score >= 0.72:
            out[key] = best
            used.add(best)
    return out


def _get(row, mapping, key):
    i = mapping.get(key)
    return row[i].strip() if i is not None and i != "" and int(i) < len(row) else ""


def _date(s: str):
    s = s.strip()
    for cand in (s, s.split(" ")[0], s.split("T")[0]):
        for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d/%m/%y", "%d-%m-%Y", "%d %b %Y", "%d %B %Y", "%d.%m.%Y"):
            try:
                return datetime.strptime(cand, fmt).date().isoformat()
            except ValueError:
                continue
    try:
        return datetime.fromisoformat(s).date().isoformat()
    except ValueError:
        return None


def _money(s: str) -> int:
    s = s.replace("£", "").replace(",", "").strip()
    neg = s.startswith("(") and s.endswith(")")
    s = s.strip("()")
    try:
        v = round(float(s) * 100)
    except ValueError:
        return 0
    return -v if neg else v


def _area(text: str) -> str:
    t = text.lower()
    fam = ["family", "child", "divorce", "financial remed", "c100", "contact", "custody", "domestic", "matrimonial", "care proceed"]
    return "family" if any(w in t for w in fam) else "immigration"


def _client_id(name: str) -> int:
    c = db.one("SELECT id FROM clients WHERE lower(name)=lower(?)", name)
    if c:
        return c["id"]
    return db.run("INSERT INTO clients(name) VALUES (?)", name)


def run(kind: str, header, body, mapping: dict, username: str) -> dict:
    mapping = {k: int(v) for k, v in mapping.items() if v not in ("", None)}
    for key, label, req, _ in TARGETS[kind]:
        if req and key not in mapping:
            raise ValueError(f"Choose which column is the {label}.")
    added = skipped = updated = 0
    problems = []
    for n, row in enumerate(body, start=2):
        try:
            if kind == "matters":
                ref, client = _get(row, mapping, "ref"), _get(row, mapping, "client")
                if not ref or not client:
                    skipped += 1
                    continue
                if db.one("SELECT 1 FROM matters WHERE ref=?", ref):
                    skipped += 1
                    continue
                title = _get(row, mapping, "title") or _get(row, mapping, "type") or "Matter"
                status = _get(row, mapping, "status").lower()
                status = "Closed" if any(w in status for w in ("archiv", "closed", "complete", "yes")) else "Open"
                db.run("""INSERT INTO matters(ref, client_id, title, area, forum, court_ref, fee_earner, status, created_at, notes)
                          VALUES (?,?,?,?,?,?,?,?,?,?)""",
                       ref, _client_id(client), title, _area(title + " " + _get(row, mapping, "type")), None,
                       _get(row, mapping, "court_ref") or None, _get(row, mapping, "fee_earner") or None, status,
                       _date(_get(row, mapping, "opened")) or date.today().isoformat(), "Imported from the previous system")
                added += 1
            elif kind == "contacts":
                name = _get(row, mapping, "name") or " ".join(
                    x for x in (_get(row, mapping, "first"), _get(row, mapping, "last")) if x)
                if not name:
                    skipped += 1
                    continue
                vals = {"email": _get(row, mapping, "email"), "phone": _get(row, mapping, "phone"),
                        "address": _get(row, mapping, "address"), "dob": _date(_get(row, mapping, "dob")),
                        "nationality": _get(row, mapping, "nationality")}
                vals = {k: v for k, v in vals.items() if v}
                c = db.one("SELECT * FROM clients WHERE lower(name)=lower(?)", name)
                if c:   # fill in gaps only; never overwrite what's already in Vellum
                    gaps = {k: v for k, v in vals.items() if not c.get(k)}
                    if gaps:
                        db.run(f"UPDATE clients SET {', '.join(k + '=?' for k in gaps)} WHERE id=?", *gaps.values(), c["id"])
                        updated += 1
                    else:
                        skipped += 1
                else:
                    cols = ["name"] + list(vals)
                    db.run(f"INSERT INTO clients({','.join(cols)}) VALUES ({','.join('?' * len(cols))})", name, *vals.values())
                    added += 1
            elif kind == "balances":
                ref = _get(row, mapping, "ref")
                m = db.one("SELECT id FROM matters WHERE ref=?", ref) if ref else None
                if not m:
                    skipped += 1
                    continue
                if db.one("SELECT 1 FROM invoices WHERE number=?", f"OPEN-{ref}") or \
                        db.one("SELECT 1 FROM transactions WHERE matter_id=? AND description='Opening balance from the previous system'", m["id"]):
                    skipped += 1
                    continue
                owed, cm = _money(_get(row, mapping, "owed")), _money(_get(row, mapping, "client_money"))
                today = date.today().isoformat()
                if owed > 0:   # unpaid bills carried over as one opening bill, so payments can be set against it
                    db.run("""INSERT INTO invoices(matter_id, number, issue_date, net_pence, vat_pence, disb_pence, created_by, status, kind,
                              sent_at, fee_vat) VALUES (?,?,?,?,?,?,?,'issued','bill',?,0)""",
                           m["id"], f"OPEN-{ref}", today, owed, 0, 0, "Import", today)
                if cm > 0:
                    from . import accounts
                    accounts.record("client_receipt", m["id"], cm, today, "Opening balance from the previous system", "Import")
                added += 1 if (owed > 0 or cm > 0) else 0
                skipped += 0 if (owed > 0 or cm > 0) else 1
        except Exception as e:
            if "bank account first" in str(e):
                raise ValueError(str(e))
            problems.append(f"Row {n}: {e}")
    db.audit(username, f"import_{kind}", None, f"added {added}, updated {updated}, skipped {skipped}")
    return {"added": added, "updated": updated, "skipped": skipped, "problems": problems[:20]}


def match_folder(path: str):
    """Which matter does a document in this exported folder belong to?
    Looks for a matter number in the folder names, then a client's name."""
    parts = [p for p in re.split(r"[\\/]", path)[:-1] if p]
    matters = db.rows("SELECT m.id, m.ref, c.name FROM matters m JOIN clients c ON c.id=m.client_id")
    def variants(ref):
        r = ref.lower()
        return {r} | {r.replace("/", x) for x in ("-", "_", " ", ".", "")}

    for part in reversed(parts):
        p = part.lower()
        hits = [m for m in matters if m["ref"] and any(
            re.search(r"(?<![\w])" + re.escape(v) + r"(?![\w])", p) for v in variants(m["ref"]))]
        if len(hits) == 1:
            return hits[0]["id"]
    for part in reversed(parts):
        p = part.lower()
        hits = [m for m in matters if m["name"].lower() in p]
        if len(hits) == 1:
            return hits[0]["id"]
    return None
