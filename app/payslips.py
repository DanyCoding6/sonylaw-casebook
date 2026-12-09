"""Check the payslips and bank statements on a file for missing or out-of-date months.

When a payslip, bank statement or P60 arrives, the fast AI model reads its dates (pay date, pay period, statement
period, employer or bank). Only the document's text is sent, with the client's details hidden. Vellum then works out,
without AI, which months are on file and which are missing, measured against what the route needs:

- Appendix FM (partner and family visas): strict. Payslips covering the 6 months before the application (12 months
  if the person has been with their employer less than 6 months), personal bank statements for the same period, and
  the latest dated no more than 28 days before the application (Appendix FM-SE paragraphs 1(l), 2(a) and 2(c)).
- Form E in financial remedy cases: the last three payslips.
- Anything else (visit visas and other routes with no fixed list): a gentle note. If payslips are being relied on,
  a full run of 6 months and a recent one are usual, so it says what is missing and suggests asking the client.

The result is one note per employer at the top of the matter ("Worth checking"). It updates as more documents
arrive and closes itself when the gaps are filled.
"""
import datetime
import json
import re
import statistics

from . import ai, db

LOOKS_LIKE = re.compile(r"pay\s*slip|payslip|net\s+pay|gross\s+pay|tax\s+code|\bP\s?60\b|earnings|pay\s+date|"
                        r"sort\s+code|statement\s+(?:date|period)|balance\s+(?:brought|carried)|opening\s+balance|closing\s+balance|"
                        r"\bIELTS\b|Trinity|LanguageCert|\bPSI\b|Pearson|\bSELT\b|\bCEFR\b|life\s+skills|\bGESE\b|english\s+(?:language\s+)?test|"
                        r"passport|biometric\s+residence|\bBRP\b|e-?visa|tuberculosis|\bTB\s+(?:test|certificate|clearance)|"
                        r"marriage\s+certificate|certificate\s+of\s+marriage|tenancy\s+agreement", re.I)
# documents where the newest or best version matters, and two versions on file need a look
VERSIONED = {"english_test": "English language test certificate", "passport": "passport", "brp_or_evisa": "BRP or eVisa record",
             "tb_certificate": "TB test certificate", "employer_letter": "employer's letter", "tenancy": "tenancy agreement"}

SCHEMA = {"type": "object", "additionalProperties": False, "required": ["items"], "properties": {"items": {
    "type": "array", "items": {"type": "object", "additionalProperties": False,
                               "required": ["type", "issuer", "person", "level", "pay_date", "period_start", "period_end", "frequency", "gross_pay", "net_pay"],
                               "properties": {
                                   "type": {"type": "string", "enum": ["payslip", "bank_statement", "p60", "english_test", "passport",
                                                                       "brp_or_evisa", "tb_certificate", "employer_letter", "tenancy"]},
                                   "level": {"type": "string", "description": "English tests only: the CEFR level passed (A1, A2, B1, B2, C1, C2) and the test name, e.g. 'B1 IELTS Life Skills'"},
                                   "issuer": {"type": "string", "description": "employer for a payslip or P60, bank for a statement"},
                                   "person": {"type": "string", "description": "whose payslip or account it is, as written"},
                                   "pay_date": {"type": "string", "description": "YYYY-MM-DD, payslips only, else empty"},
                                   "period_start": {"type": "string", "description": "YYYY-MM-DD or empty"},
                                   "period_end": {"type": "string", "description": "YYYY-MM-DD or empty"},
                                   "frequency": {"type": "string", "enum": ["weekly", "fortnightly", "four-weekly", "monthly", "unknown"]},
                                   "gross_pay": {"type": "string", "description": "gross pay for this period as printed (not year to date), payslips only"},
                                   "net_pay": {"type": "string", "description": "as printed, payslips only"}}}}}}

PROMPT = """This document is on a UK law firm's file (document: "{name}"). List each of these it contains: payslips (one
item per payslip; a document may hold several), bank statements (one per statement period), P60s, English language
test certificates, passports (the photo page), BRPs or eVisa records, TB test certificates, employer's letters and
tenancy agreements. Copy dates exactly as YYYY-MM-DD. For a payslip give the pay date and, if shown, the pay period.
For a bank statement give the first and last date it covers. For a P60 give the tax year as period_start and
period_end. For the others, period_start is the date it was issued, taken or signed, and period_end the date it
expires (empty if none). issuer is the employer, bank, test provider or issuing country/authority. If the document
is none of these (e.g. a letter or form that only mentions them), return an empty list."""

MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
FULL = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"]


def init():
    with db.tx() as c:
        c.execute("""CREATE TABLE IF NOT EXISTS evidence_docs (
            document_id INTEGER PRIMARY KEY, matter_id INTEGER, items TEXT, checked_at TEXT, cost_gbp REAL)""")


def route(m: dict) -> str:
    from . import benefits
    if benefits.applies(m):
        return "fm"
    if m.get("area") == "family" and (m.get("matter_type") or "").lower().startswith("financial"):
        return "form_e"
    return "flexible"


def extract(text: str, name: str, client: dict) -> tuple[list[dict], float]:
    import anthropic
    msg = anthropic.Anthropic().messages.create(
        model=ai.FAST_MODEL, max_tokens=6000,
        output_config={"effort": "low", "format": {"type": "json_schema", "schema": SCHEMA}},
        messages=[{"role": "user", "content": PROMPT.format(name=name) + "\n\n<document>\n" + ai.redact(text[:60000], client) + "\n</document>"}])
    if msg.stop_reason == "refusal":
        return [], 0.0
    out = json.loads("".join(b.text for b in msg.content if getattr(b, "type", "") == "text") or "{}")
    return [{k: ai.restore(v, client) if isinstance(v, str) else v for k, v in it.items()} for it in out.get("items", [])], \
        ai.cost_gbp(ai.FAST_MODEL, msg.usage)


def scan(doc_id: int, text: str | None = None, earlier: bool = False, auto: bool = True) -> bool:
    """Read the dates in one document if it looks like a payslip or statement. True if it was one.
    earlier=True: a document on one of the client's older matters, read so a new matter can reuse what it shows.
    auto: run by itself when the document arrived, so it is skipped while the firm's monthly AI budget is used up
    (the payslip and statement checks then don't include it; an admin is told the automatic jobs are paused)."""
    d = db.one("SELECT * FROM documents WHERE id=?", doc_id)
    if not d or d.get("deleted_at") or db.one("SELECT 1 FROM evidence_docs WHERE document_id=?", doc_id):
        return False
    by = d.get("uploaded_by") or ""
    if ai.ai_made(by):
        return False
    m = db.one("SELECT * FROM matters WHERE id=?", d["matter_id"])
    if not m or (m["status"] == "Closed" and not earlier) or m["area"] not in ("immigration", "family"):
        return False
    if text is None:
        from . import search
        text = search.extract_text(d)
    if len((text or "").strip()) < 40 or not (LOOKS_LIKE.search(text) or LOOKS_LIKE.search(d["filename"])):
        return False
    if not ai.available() or (auto and not ai.automatic_ok("Checking payslips and statements")):
        return False
    client = db.one("SELECT * FROM clients WHERE id=?", m["client_id"]) or {}
    try:
        items, cost = extract(text, d["filename"], client)
    except Exception as e:
        db.audit("Vellum", "evidence_check_failed", m["id"], f"{d['filename']}: {e.__class__.__name__}")
        return False
    db.run("INSERT OR REPLACE INTO evidence_docs(document_id, matter_id, items, checked_at, cost_gbp) VALUES (?,?,?,?,?)",
           doc_id, m["id"], json.dumps(items), datetime.datetime.now().isoformat(timespec="seconds"), cost)
    if items and not earlier:
        check(m["id"])
    return bool(items)


ENGLISH_DOC = re.compile(r"\bIELTS\b|Trinity|LanguageCert|\bSELT\b|\bCEFR\b|life\s*skills|\bGESE\b|english", re.I)


def backfill(mid: int, limit: int = 25) -> int:
    """Read the English test certificates on the client's other matters, if not read yet (they may predate Vellum's
    checks, e.g. brought across from the old system)."""
    m = db.one("SELECT * FROM matters WHERE id=?", mid)
    if not m or not ai.available():
        return 0
    n = 0
    for d in db.rows("""SELECT d.* FROM documents d JOIN matters x ON x.id=d.matter_id WHERE x.client_id=? AND x.id<>? AND d.deleted_at IS NULL
                        AND COALESCE(x.restricted, 0)=0 AND NOT EXISTS (SELECT 1 FROM evidence_docs e WHERE e.document_id=d.id) ORDER BY d.id DESC""", m["client_id"], mid):
        if n >= limit:
            break
        if ENGLISH_DOC.search(d["filename"]):
            scan(d["id"], earlier=True, auto=False)     # part of writing a case summary, which the budget already allowed
            n += 1
    return n


def earlier_english(m: dict) -> list[dict]:
    """English test certificates on the client's other matters, newest first, with the matter they were on."""
    out = []
    for r in db.rows("""SELECT e.items, d.filename, d.id AS doc_id, x.ref, x.matter_type, x.title, x.status, x.created_at
                        FROM evidence_docs e JOIN documents d ON d.id=e.document_id JOIN matters x ON x.id=e.matter_id
                        WHERE x.client_id=? AND x.id<>? AND d.deleted_at IS NULL AND COALESCE(x.restricted, 0)=0""",
                     m["client_id"], m["id"]):
        for it in json.loads(r["items"] or "[]"):
            if it.get("type") == "english_test":
                out.append({**it, "filename": r["filename"], "doc_id": r["doc_id"], "ref": r["ref"],
                            "matter": r["matter_type"] or r["title"], "matter_status": r["status"]})
    out.sort(key=lambda x: (_date(x.get("period_start")) or datetime.date.min), reverse=True)
    return out


ENGLISH_ROUTES = {"Spouse / partner visa", "Family visa (child or parent)", "Visa extension", "Indefinite leave to remain",
                  "Citizenship / naturalisation"}


def _reuse(m: dict, items: list[dict]) -> list[dict]:
    if m.get("matter_type") not in ENGLISH_ROUTES and route(m) != "fm":
        return []
    before = earlier_english(m)
    if not before:
        return []
    now = [i for i in items if i["type"] == "english_test"]
    best_before = max(before, key=lambda d: _level(d.get("level")))
    if now and max(_level(i.get("level")) for i in now) >= _level(best_before.get("level")):
        return []
    lines = "; ".join(f"{d.get('level') or 'level not shown'}"
                      + (f", {_date(d['period_start']):%d %b %Y}" if _date(d.get("period_start")) else "")
                      + f" (in \"{d['filename']}\" on {d['ref']}, {d['matter'].lower()})" for d in before[:5])
    title = (f"English test used before: {best_before.get('level') or 'certificate'} on {best_before['ref']}"
             + (" (higher than the one on this file)" if now else ""))
    detail = (f"The client's earlier matters have: {lines}. If a certificate was accepted in a successful earlier application, "
              f"the client can usually rely on it again at that level or below, even if it is now more than 2 years old "
              f"(Appendix English Language). Check the earlier grant, and whether this route needs a higher level, before "
              f"asking the client for a new test.")
    return [{"key": "reuse:english", "title": title[:200], "detail": detail, "ask": [],
             "sources": [{"doc_id": d["doc_id"], "filename": d["filename"], "lines": []} for d in before[:5]]}]


# ---------- working out what is missing (no AI) ----------

def _date(s) -> datetime.date | None:
    try:
        return datetime.date.fromisoformat((s or "")[:10])
    except ValueError:
        return None


def _norm(s: str) -> str:
    s = re.sub(r"[^a-z0-9 ]", " ", (s or "").lower())
    s = re.sub(r"\b(ltd|limited|plc|llp|uk|the|t a|trading as)\b", " ", s)
    return " ".join(s.split()) or "employer"


def _mname(ym: tuple, full=False) -> str:
    return f"{(FULL if full else MONTHS)[ym[1] - 1]} {ym[0]}"


def _add(ym: tuple, n: int) -> tuple:
    i = ym[0] * 12 + ym[1] - 1 + n
    return (i // 12, i % 12 + 1)


def _list(yms: list) -> str:
    return ", ".join(_mname(x) for x in yms)


def _items(mid: int) -> list[dict]:
    out = []
    for r in db.rows("""SELECT e.document_id, e.items, d.filename FROM evidence_docs e JOIN documents d ON d.id=e.document_id
                        WHERE e.matter_id=? AND d.deleted_at IS NULL""", mid):
        for it in json.loads(r["items"] or "[]"):
            it["doc_id"], it["filename"] = r["document_id"], r["filename"]
            out.append(it)
    return out


def check(mid: int, today: datetime.date | None = None) -> list[dict]:
    """Work out the gaps and update the notes at the top of the matter. Returns the findings."""
    m = db.one("SELECT * FROM matters WHERE id=?", mid)
    today = today or datetime.date.today()
    mode = route(m)
    items = _items(mid)
    slips = [i for i in items if i["type"] == "payslip" and (_date(i["pay_date"]) or _date(i["period_end"]))]
    statements = [(_date(i["period_start"]), _date(i["period_end"])) for i in items if i["type"] == "bank_statement"]
    statements = [(a, b) for a, b in statements if a and b]
    groups = {}
    for s in slips:
        groups.setdefault(_norm(s["issuer"]), []).append(s)
    findings = []
    for key, g in groups.items():
        f = _group(m, mode, key, g, statements, today)
        if f:
            findings.append(f)
        if mode == "fm":
            f = _category(key, g, today)
            if f:
                findings.append(f)
    findings += _versions(items, today)
    findings += _reuse(m, items)
    _save(m, findings)
    return findings


def _group(m, mode, key, g, statements, today):
    dates = sorted({_date(s["pay_date"]) or _date(s["period_end"]) for s in g})
    employer = max((s["issuer"] for s in g), key=lambda x: sum(1 for s in g if s["issuer"] == x)) or "the employer"
    person = max((s["person"] for s in g), key=lambda x: sum(1 for s in g if s["person"] == x)) or ""
    freqs = [s["frequency"] for s in g if s["frequency"] != "unknown"]
    freq = max(set(freqs), key=freqs.count) if freqs else "monthly"
    if len(dates) >= 3 and not freqs:
        gap = statistics.median((b - a).days for a, b in zip(dates, dates[1:]))
        freq = "weekly" if gap <= 9 else "fortnightly" if gap <= 16 else "four-weekly" if gap <= 29 and gap >= 26 else "monthly"
    need = {"fm": 6, "form_e": 3, "flexible": 6}[mode]
    have_months = sorted({(d.year, d.month) for d in dates})
    missing, gaps, latest_missing = [], [], []
    if freq == "monthly":
        payday = int(statistics.median(d.day for d in dates))
        latest_expected = (today.year, today.month) if today.day >= min(payday + 2, 28) else _add((today.year, today.month), -1)
        window = [_add(latest_expected, -k) for k in range(need - 1, -1, -1)]
        missing = [w for w in window if w not in have_months]
        gaps = [x for x in _between(have_months) if x not in have_months and x not in missing]
        latest_missing = [w for w in missing if w > max(have_months)]
    else:
        step = {"weekly": 7, "fortnightly": 14, "four-weekly": 28}.get(freq, 7)
        for a, b in zip(dates, dates[1:]):
            if (b - a).days > step * 1.5:
                gaps.append(f"between {a:%d %b %Y} and {b:%d %b %Y}")
        span_start = today - datetime.timedelta(days=round(need * 30.4))
        if dates[0] > span_start + datetime.timedelta(days=step):
            missing.append(f"before {dates[0]:%d %b %Y}")
        if (today - dates[-1]).days > step + 3:
            latest_missing.append(f"after {dates[-1]:%d %b %Y}")
    unbanked = []
    if mode == "fm":
        for d in dates:
            if d >= today - datetime.timedelta(days=200) and not any(a <= d <= b for a, b in statements):
                unbanked.append(d)
    stale = (today - dates[-1]).days > 28 + (3 if freq == "monthly" else 0)
    if not (missing or gaps or unbanked or (mode == "fm" and stale)):
        return None
    on_file = (_list(have_months) if freq == "monthly" else f"{len(dates)} {freq} payslips, {dates[0]:%d %b %Y} to {dates[-1]:%d %b %Y}")
    whose = "" if not person else f" for {person}"
    ask = []
    if freq == "monthly":
        ask = [f"Payslip for {_mname(x, True)} ({employer})" for x in sorted(set(missing + gaps))]
    else:
        ask = [f"{employer} payslips {x}" for x in gaps + missing + latest_missing]
    if unbanked:
        ask.append("Bank statements showing the pay going in on " + ", ".join(f"{d:%d %b %Y}" for d in unbanked[:6]))
    if mode == "fm":
        bits = []
        if freq == "monthly" and (missing or gaps):
            bits.append(f"missing {_list(sorted(set(missing + gaps)))}")
        elif missing or gaps or latest_missing:
            bits.append("gaps " + "; ".join(gaps + missing + latest_missing))
        if unbanked:
            bits.append(f"no bank statement for {len(unbanked)} pay date{'s' if len(unbanked) > 1 else ''}")
        if stale and not latest_missing:
            bits.append("latest payslip more than 28 days old")
        title = f"Payslips from {employer}: " + "; ".join(bits)
        detail = (f"On file{whose}: {on_file}. Appendix FM is strict: payslips covering the 6 months before the application "
                  f"(12 months if they have been with this employer for less than 6 months), personal bank statements for the "
                  f"same period showing each payment going in, and the latest dated no more than 28 days before the application "
                  f"(Appendix FM-SE paragraphs 1(l), 2(a) and 2(c)). Assuming the application goes in now"
                  + (f", these months are missing: {_list(sorted(set(missing + gaps)))}." if freq == "monthly" and (missing or gaps) else ".")
                  + (f" No bank statement on file covers the pay on {', '.join(f'{d:%d %b %Y}' for d in unbanked[:6])}." if unbanked else "")
                  + (" Some may simply not have been uploaded: check before asking the client." if gaps else ""))
    elif mode == "form_e":
        title = f"Payslips from {employer}: Form E asks for the last three"
        detail = (f"On file{whose}: {on_file}. Form E asks for the last three payslips (and the last P60). "
                  + (f"Not on file: {_list(sorted(set(missing)))}." if freq == "monthly" and missing else ""))
    else:
        kind = (m.get("matter_type") or "this application").lower()
        n = len(have_months) if freq == "monthly" else len(dates)
        title = f"Payslips from {employer}: {n} on file. Did you want {need}?" if (missing or gaps) else f"Payslips from {employer}: latest not on file"
        detail = (f"On file{whose}: {on_file}. For a {kind} the rules don't fix how many payslips to give, so this is only a "
                  f"check. If you are relying on them, {need} months in a row is usual and the latest should be recent"
                  + (f": {_mname(latest_missing[-1], True)}'s isn't on file" if freq == "monthly" and latest_missing else "")
                  + (f". Gaps: {_list(sorted(set(gaps)))}" if freq == "monthly" and gaps else "")
                  + ". You might want to ask the client.")
    return {"key": "payslips:" + key, "title": title[:200], "detail": detail, "ask": ask[:12],
            "sources": [{"doc_id": s["doc_id"], "filename": s["filename"], "lines": []} for s in
                        {s["doc_id"]: s for s in g}.values()][:8]}


LEVELS = ["A1", "A2", "B1", "B2", "C1", "C2"]


def _level(s: str) -> int:
    mt = re.search(r"\b([ABC][12])\b", (s or "").upper())
    return LEVELS.index(mt.group(1)) if mt else -1


def _versions(items: list[dict], today: datetime.date) -> list[dict]:
    """Two or more of the same kind of document for the same person: say which is newer or better, so an old one
    isn't used by mistake when a later one came in by email."""
    out = []
    groups = {}
    for it in items:
        if it["type"] in VERSIONED:
            groups.setdefault((it["type"], _norm(it.get("person") or "")), {})
            g = groups[(it["type"], _norm(it.get("person") or ""))]
            g.setdefault(it["doc_id"], it)      # one per document
    for (typ, who), g in groups.items():
        docs = list(g.values())
        if len(docs) < 2:
            continue
        sig = {(d.get("period_start"), (d.get("level") or "").upper()[:2], _norm(d.get("issuer") or "")) for d in docs}
        if len(sig) < 2:
            continue           # the same document saved twice
        docs.sort(key=lambda d: (_date(d.get("period_start")) or datetime.date.min))
        newest = docs[-1]
        name = VERSIONED[typ]
        person = (newest.get("person") or "").strip()

        def line(d):
            bits = [d.get("level") if typ == "english_test" else "", d.get("issuer") or "",
                    f"dated {_date(d['period_start']):%d %b %Y}" if _date(d.get("period_start")) else "date not shown",
                    f"expires {_date(d['period_end']):%d %b %Y}" if _date(d.get("period_end")) else ""]
            return f"{', '.join(b for b in bits if b)} (in \"{d['filename']}\")"
        lines = "; ".join(line(d) for d in reversed(docs))
        if typ == "english_test":
            best = max(docs, key=lambda d: (_level(d.get("level")), _date(d.get("period_start")) or datetime.date.min))
            title = (f"{len(docs)} English test certificates on file: the newest is {newest.get('level') or 'undated'}"
                     + (f", the highest is {best.get('level')}" if best is not newest and best.get("level") else ""))
            detail = (f"On file{' for ' + person if person else ''}: {lines}. Check which one the application relies on. "
                      f"Usually it should be the most recent, or the one at the level the route needs (or higher). A "
                      f"certificate that isn't used now may not be usable later, and a test is normally only valid for 2 years "
                      f"unless it was accepted in an earlier application.")
        else:
            expired = [d for d in docs if _date(d.get("period_end")) and _date(d["period_end"]) < today]
            title = f"{len(docs)} {name}s on file: make sure the newest is used"
            detail = (f"On file{' for ' + person if person else ''}: {lines}. The newest is in \"{newest['filename']}\". "
                      f"Check the application and any bundle use that one." + (f" {len(expired)} of them has expired." if expired else ""))
        out.append({"key": f"versions:{typ}:{who}", "title": title[:200], "detail": detail, "ask": [],
                    "sources": [{"doc_id": d["doc_id"], "filename": d["filename"], "lines": []} for d in reversed(docs)][:8]})
    return out


THRESHOLD = 29000   # the minimum income requirement for most partner applications since 11 April 2024


def _money(s) -> float | None:
    t = re.sub(r"[^0-9.]", "", (s or "").replace(",", ""))
    try:
        v = float(t)
    except ValueError:
        return None
    return v if 0 < v < 1_000_000 else None


def _category(key, g, today):
    """Pay that changes month to month is non-salaried: Category A caps it at the 6-month average, and Category B
    (12 months) may be the better or only way to meet the threshold."""
    pays, seen = {}, set()
    for s in g:
        d, v = _date(s["pay_date"]) or _date(s["period_end"]), _money(s.get("gross_pay"))
        if d and v and (s["frequency"] in ("monthly", "unknown")) and (d, v) not in seen:
            seen.add((d, v))      # the same payslip uploaded twice counts once
            pays[(d.year, d.month)] = pays.get((d.year, d.month), 0) + v
    if len(pays) < 3:
        return None
    vals = list(pays.values())
    med = statistics.median(vals)
    if med <= 0 or (max(vals) - min(vals)) / med < 0.08:
        return None          # steady pay: salaried
    employer = g[0]["issuer"] or "the employer"
    months = sorted(pays)
    last6 = [pays[x] for x in months if x >= _add(months[-1], -5)]
    last12 = [pays[x] for x in months if x >= _add(months[-1], -11)]
    a = round(sum(last6) / len(last6) * 12)
    b = round(sum(last12)) if len(last12) >= 12 else None
    have = len(months)
    text = (f"The gross pay on the {employer} payslips changes from month to month (£{min(vals):,.0f} to £{max(vals):,.0f}), "
            f"so this looks like non-salaried pay. Under Category A the income counted is capped at the annual equivalent of "
            f"the average over the 6 months before the application (Appendix FM-SE 13(a) with 18(e)): on the payslips on "
            f"file that is about £{a:,} a year{' from only ' + str(len(last6)) + ' months' if len(last6) < 6 else ''}. "
            f"Category B (13(b) and paragraph 15) looks instead at the gross income received over the 12 months before the "
            f"application, and needs payslips and bank statements for the whole 12 months (paragraph 2(a)(ii))"
            + (f": the 12 months on file add up to £{b:,}." if b else f". There are {have} months on file.")
            + f" The threshold is £{THRESHOLD:,} for most applications (lower for some already on the route before 11 April 2024). "
            + ("The 6-month figure is short of it, so Category B may be the only way. " if a < THRESHOLD else
               "The 6-month figure is close to it, so check which category is safer. " if a < THRESHOLD * 1.1 else "")
            + "Check any employer letter or email on file too: it may say whether the pay is salaried."
            + (" If you've asked the client for 6 months, you might want to ask for 12." if have < 12 else ""))
    if a >= THRESHOLD * 1.1 and not b:
        title = f"Pay from {employer} varies: Category A should work, but check"
    else:
        title = f"Pay from {employer} varies: Category B (12 months) may be better than A"
    ask = [] if have >= 12 else [f"Payslips for the 12 months before the application ({employer}), for Category B",
                                 "Bank statements for the same 12 months"]
    return {"key": "category:" + key, "title": title, "detail": text, "ask": ask,
            "sources": [{"doc_id": s["doc_id"], "filename": s["filename"], "lines": []} for s in {s["doc_id"]: s for s in g}.values()][:8]}


def _between(yms: list) -> list:
    if not yms:
        return []
    out, cur = [], yms[0]
    while cur <= yms[-1]:
        out.append(cur)
        cur = _add(cur, 1)
    return out


def _save(m: dict, findings: list[dict]):
    from . import deadlines
    now = datetime.datetime.now().isoformat(timespec="seconds")
    keys = set()
    for f in findings:
        keys.add(f["key"])
        detail = json.dumps({"text": f["detail"], "ask": f["ask"]})
        row = db.one("SELECT * FROM matter_flags WHERE matter_id=? AND kind='evidence' AND key=?", m["id"], f["key"])
        if row:
            if row["title"] != f["title"]:
                # something changed: show it again unless staff said it wasn't relevant
                status = "open" if row["status"] in ("open", "resolved", "checked") else row["status"]
                db.run("UPDATE matter_flags SET title=?, detail=?, sources=?, status=?, closed_by=CASE WHEN ?='open' THEN NULL ELSE closed_by END "
                       "WHERE id=?", f["title"], detail, json.dumps(f["sources"]), status, status, row["id"])
            continue
        fid = db.run("INSERT INTO matter_flags(matter_id, kind, key, title, detail, sources) VALUES (?,?,?,?,?,?)",
                     m["id"], "evidence", f["key"], f["title"], detail, json.dumps(f["sources"]))
        tid = db.run("""INSERT INTO tasks(matter_id, title, due_date, assigned_to, created_by, auto, urgent, source_quote)
                        VALUES (?,?,?,?,?,?,?,?)""", m["id"], ("Check the payslips: " + f["title"].split(": ", 1)[-1])[:180],
                     datetime.date.today().isoformat(), deadlines.owner(m), "Vellum (payslip check)", 1, 0, f["detail"][:900])
        db.run("UPDATE matter_flags SET task_id=? WHERE id=?", tid, fid)
    # gaps that have been filled close themselves
    for row in db.rows("SELECT * FROM matter_flags WHERE matter_id=? AND kind='evidence' AND status='open'", m["id"]):
        if row["key"] not in keys:
            db.run("UPDATE matter_flags SET status='resolved', closed_by='Vellum', closed_at=? WHERE id=?", now, row["id"])
            if row.get("task_id"):
                db.run("UPDATE tasks SET done=1 WHERE id=? AND done=0", row["task_id"])
