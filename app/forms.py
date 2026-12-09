"""Official forms filled from the matter.

1. Fillable PDF forms (court and tribunal forms, and the Home Office forms that are still PDFs). The firm keeps each
   blank form once in the form library. Vellum reads the boxes on it and works out which detail from the file goes in
   each box: first by its own rules, then (if AI is on) by asking the AI. The AI only ever reads the blank form's box
   labels and the names of the details Vellum keeps (such as "client.surname"). It never sees a client's details.
   The result is kept with the form, so each form is worked out once and later matters fill at once; anything staff
   correct is remembered for next time. Staff check every box before saving. The filled PDF goes in the matter's
   Drafts folder and stays editable, so the rest can be finished in any PDF editor.
2. Online-only applications: an answer sheet with every detail Vellum holds, ready to copy, and a list of what the
   online form will ask that the file doesn't have yet, which can go straight on the "ask the client for" list.
"""
import datetime
import io
import json
import re

from . import crypto, db

SCHEMA = """
CREATE TABLE IF NOT EXISTS form_templates (
  id INTEGER PRIMARY KEY, name TEXT NOT NULL, filename TEXT, stored_name TEXT NOT NULL, size INTEGER,
  fields_json TEXT NOT NULL, mapping_json TEXT, mapped_by TEXT, area TEXT, source_url TEXT,
  ai_cost REAL DEFAULT 0, uploaded_by TEXT, uploaded_at TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS form_fills (
  id INTEGER PRIMARY KEY, matter_id INTEGER NOT NULL, template_id INTEGER NOT NULL, document_id INTEGER,
  client_is TEXT, typed_json TEXT, filled_by TEXT, filled_at TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE INDEX IF NOT EXISTS ix_form_fills_matter ON form_fills(matter_id);
"""

MAX_FORM_BYTES = 25 * 1024 * 1024


class FormError(ValueError):
    pass


def init():
    with db.tx() as c:
        c.executescript(SCHEMA)
        have = {r[1] for r in c.execute("PRAGMA table_info(form_templates)")}
        for col in ("code", "gov_updated"):
            if col not in have:
                c.execute(f"ALTER TABLE form_templates ADD COLUMN {col} TEXT")


# ---------- where to get the blank forms ----------

# The forms the firm uses most, each with its official gov.uk page. The first time someone fills one, the office
# server fetches the latest blank PDF from that page itself (gov.uk's own content service), so nobody downloads
# anything. Anything else can still be added by hand.
GOVUK = "https://www.gov.uk"
LIBRARY = [
    # (code, what it is, area, gov.uk page)
    ("C100", "Child arrangements, prohibited steps or specific issue order", "family",
     "/government/publications/form-c100-application-under-the-children-act-1989-for-a-child-arrangements-prohibited-steps-specific-issue-section-8-order-or-to-vary-or-discharge"),
    ("C1A", "Allegations of harm and domestic abuse (goes with a C100)", "family",
     "/government/publications/form-c1a-provide-supplemental-information-when-making-or-responding-to-allegations-of-harm-and-domestic-violence"),
    ("C2", "Application in existing proceedings about children", "family",
     "/government/publications/make-an-application-in-existing-court-proceedings-relating-to-children-form-c2"),
    ("C8", "Keeping an address or phone number private", "family",
     "/government/publications/apply-to-keep-your-contact-details-confidential-form-c8"),
    ("FM1", "Mediation meeting (MIAM) attended or exempt", "family",
     "/government/publications/give-information-for-a-family-mediation-assessment-form-fm1"),
    ("FL401", "Non-molestation or occupation order", "family",
     "/government/publications/apply-for-a-non-molestation-or-occupation-order-fl401"),
    ("Form A", "Starting a financial order application", "family",
     "/government/publications/give-notice-of-your-intention-to-proceed-with-an-application-for-a-financial-order-form-a"),
    ("Form E", "Financial statement", "family",
     "/government/publications/form-e-financial-statement-for-a-financial-order-matrimonial-causes-act-1973-civil-partnership-act-2004-for-financial-relief-after-an-overseas"),
    ("D81", "Statement of information for a consent order", "family",
     "/government/publications/form-d81-statement-of-information-for-a-consent-order-in-relation-to-a-financial-remedy"),
    ("D11", "Application notice in divorce or financial proceedings (e.g. an interim order)", "family",
     "/government/publications/form-d11-application-notice"),
    ("FP1", "Application under Part 19 of the Family Procedure Rules", "family",
     "/government/publications/form-fp1-application-under-part-19-of-the-family-procedure-rules-2010"),
    ("EX160", "Help with court and tribunal fees", "",
     "/government/publications/apply-for-help-with-court-and-tribunal-fees-form-ex160"),
    ("IAFT-5", "Permission to appeal to the Upper Tribunal (asked of the First-tier Tribunal)", "immigration",
     "/government/publications/ask-for-permission-to-appeal-to-the-upper-tribunal-immigration-and-asylum-chamber-form-iaft-5"),
    ("IAUT-1", "Permission to appeal, asked of the Upper Tribunal", "immigration",
     "/government/publications/form-iaut1-application-for-permission-to-appeal-from-first-tier-tribunal"),
]
# Lists of forms, for anything not above (opened in the browser)
MORE_FORMS = [("Family forms", "Every family court form", "family", GOVUK + "/government/collections/family-law-forms"),
              ("Upper Tribunal forms", "Upper Tribunal (Immigration and Asylum) forms, including judicial review", "immigration",
               GOVUK + "/government/collections/immigration-and-asylum-chamber-upper-tribunal-forms")]
FORM_LINKS = [(c, w, a, GOVUK + p) for c, w, a, p in LIBRARY] + MORE_FORMS
FETCH_HOSTS = {"www.gov.uk", "assets.publishing.service.gov.uk"}


def _fetch(url: str, limit: int = MAX_FORM_BYTES) -> bytes:
    """GET from gov.uk only (tests replace this)."""
    import urllib.parse
    import urllib.request
    if urllib.parse.urlparse(url).hostname not in FETCH_HOSTS or not url.startswith("https://"):
        raise FormError("Vellum only fetches forms from gov.uk.")
    req = urllib.request.Request(url, headers={"User-Agent": "Vellum case management (forms library)"})
    with urllib.request.urlopen(req, timeout=30) as r:
        data = r.read(limit + 1)
    if len(data) > limit:
        raise FormError("That form is too big (over 25 MB).")
    return data


def _pick_pdf(code: str, attachments: list) -> dict | None:
    """The form itself from a gov.uk page's attachments: a PDF, in English, not the notes or a guide."""
    best = None
    for a in attachments or []:
        url, title = a.get("url") or "", (a.get("title") or "")
        if a.get("content_type") != "application/pdf" and not url.lower().endswith(".pdf"):
            continue
        if re.search(r"welsh|cymraeg|\bnotes?\b|guid(e|ance)|leaflet|easy read", title, re.I) or re.search(r"cym|welsh", url.rsplit("/", 1)[-1], re.I):
            continue
        score = (2 if re.search(r"save|fillable", url, re.I) else 0) + (1 if code.replace(" ", "").lower() in title.replace(" ", "").lower() else 0)
        if not best or score > best[0]:
            best = (score, a)
    return best[1] if best else None


def official(code: str) -> tuple:
    for c, w, a, p in LIBRARY:
        if c.lower() == (code or "").strip().lower():
            return c, w, a, p
    raise FormError("That form isn't on the list.")


def fetch_official(code: str, who: str, use_ai: bool) -> dict:
    """Get the latest blank form from gov.uk and put it in the library (once; later calls return the one held)."""
    c, what, area, page = official(code)
    have = db.one("SELECT id FROM form_templates WHERE code=? ORDER BY id DESC LIMIT 1", c)
    if have:
        return {"id": have["id"], "name": template(have["id"])["name"], "fetched": False}
    try:
        info = json.loads(_fetch(GOVUK + "/api/content" + page, 2_000_000))
        att = _pick_pdf(c, (info.get("details") or {}).get("attachments"))
        if not att:
            raise FormError(f"gov.uk has no PDF of {c} at the moment. It may only be made online now: check {GOVUK + page}")
        data = _fetch(att["url"])
    except FormError:
        raise
    except Exception:
        raise FormError(f"Vellum couldn't reach gov.uk just now. Try again later, or download {c} from {GOVUK + page} and add it below.")
    r = add_template(att["url"].rsplit("/", 1)[-1] or f"{c}.pdf", data, who, use_ai, name=f"{c} {what}"[:80],
                     source_url=GOVUK + page, area=area)
    db.run("UPDATE form_templates SET code=?, gov_updated=? WHERE id=?", c, info.get("public_updated_at") or "", r["id"])
    return {**r, "fetched": True}


def refresh_official(tid: int, use_ai: bool) -> dict:
    """Swap in gov.uk's newest version of a form, keeping every box staff taught Vellum (where the box is still there)."""
    t = template(tid)
    if not t.get("code"):
        raise FormError("Vellum didn't get this form from gov.uk, so it can't check for a newer one.")
    c, what, area, page = official(t["code"])
    try:
        info = json.loads(_fetch(GOVUK + "/api/content" + page, 2_000_000))
        if (info.get("public_updated_at") or "") <= (t.get("gov_updated") or ""):
            return {"newer": False}
        att = _pick_pdf(c, (info.get("details") or {}).get("attachments"))
        data = _fetch(att["url"]) if att else None
    except FormError:
        raise
    except Exception:
        raise FormError("Vellum couldn't reach gov.uk just now. Try again later.")
    if not data or not data.startswith(b"%PDF"):
        raise FormError("gov.uk's page changed and has no PDF of the form now.")
    fields = read_fields(data)
    mapping, by, cost = work_out(t["name"], fields, use_ai)
    names = {f["name"] for f in fields}
    mapping.update({n: m for n, m in t["mapping"].items() if m.get("by") == "staff" and n in names})
    old = t["stored_name"]
    db.run("""UPDATE form_templates SET stored_name=?, size=?, fields_json=?, mapping_json=?, mapped_by=?, ai_cost=ai_cost+?,
              filename=?, gov_updated=? WHERE id=?""", crypto.save(data), len(data), json.dumps(fields), json.dumps(mapping), by, cost,
           att["url"].rsplit("/", 1)[-1], info.get("public_updated_at") or "", tid)
    try:
        crypto.delete(old)
    except Exception:
        pass
    return {"newer": True, "boxes": len(fields), "matched": sum(1 for m in mapping.values() if m.get("key"))}


# ---------- the details Vellum can put in a form ----------

def _uk(d):
    if not d:
        return ""
    try:
        return datetime.date.fromisoformat(str(d)[:10]).strftime("%d/%m/%Y")
    except ValueError:
        return str(d)


POSTCODE = re.compile(r"\b([A-Z]{1,2}\d[A-Z\d]?)\s*(\d[A-Z]{2})\b", re.I)
DOB_IN_NOTES = re.compile(r"(?:d\.?o\.?b\.?|date of birth|born)\s*[:\-]?\s*(\d{4}-\d{2}-\d{2}|\d{1,2}[/.\-]\d{1,2}[/.\-]\d{2,4})", re.I)


def _split_name(name):
    words = (name or "").split()
    if len(words) < 2:
        return (name or "").strip(), ""
    return " ".join(words[:-1]), words[-1]


def _split_address(addr):
    addr = (addr or "").strip()
    m = POSTCODE.search(addr)
    postcode = f"{m.group(1)} {m.group(2)}".upper() if m else ""
    rest = POSTCODE.sub("", addr) if m else addr
    parts = [p.strip(" ,") for p in re.split(r"[\n,]+", rest) if p.strip(" ,")]
    one_line = ", ".join(parts + ([postcode] if postcode else []))
    return {"address": one_line, "address_line1": parts[0] if parts else "",
            "address_line2": ", ".join(parts[1:-1]) if len(parts) > 2 else "",
            "town": parts[-1] if len(parts) > 1 else "", "postcode": postcode}


def _dob(d):
    """ISO or UK date -> (dd/mm/yyyy, day, month, year)."""
    if not d:
        return "", "", "", ""
    s = str(d).strip()
    try:
        x = datetime.date.fromisoformat(s[:10])
    except ValueError:
        m = re.match(r"(\d{1,2})[/.\-](\d{1,2})[/.\-](\d{2,4})$", s)
        if not m:
            return s, "", "", ""
        y = int(m.group(3)) + (2000 if len(m.group(3)) == 2 and int(m.group(3)) < 50 else 1900 if len(m.group(3)) == 2 else 0)
        try:
            x = datetime.date(y, int(m.group(2)), int(m.group(1)))
        except ValueError:
            return s, "", "", ""
    return x.strftime("%d/%m/%Y"), f"{x.day:02d}", f"{x.month:02d}", str(x.year)


PERSON_PARTS = [("full_name", "full name"), ("first_names", "first name(s)"), ("surname", "surname"),
                ("dob", "date of birth"), ("dob_day", "date of birth: day"), ("dob_month", "date of birth: month"),
                ("dob_year", "date of birth: year"), ("address", "address"), ("address_line1", "address line 1"),
                ("address_line2", "address line 2"), ("town", "town or city"), ("postcode", "postcode"),
                ("phone", "phone"), ("email", "email")]

# what to ask the client for when a box needs it and the file doesn't have it
ASK = {"dob": "Date of birth", "address": "Full address with postcode", "postcode": "Full address with postcode",
       "phone": "Phone number", "email": "Email address", "nationality": "Nationality", "passport_no": "Passport number",
       "ho_ref": "Home Office reference number (on any Home Office letter)", "first_names": "Full name as on passport",
       "surname": "Full name as on passport", "full_name": "Full name as on passport"}

GROUPS = [("client", "Our client"), ("other_side", "Other side"), ("other_side_solicitor", "Other side's solicitor"),
          ("sponsor", "Sponsor or partner"), ("child_1", "Child 1"), ("child_2", "Child 2"), ("child_3", "Child 3"),
          ("child_4", "Child 4"), ("matter", "This matter"), ("court", "Court or tribunal"), ("home_office", "Home Office"),
          ("firm", "Our firm"), ("solicitor", "Solicitor acting"), ("today", "Today")]


def catalogue():
    """Every detail key Vellum can fill, with a plain label. The same for every matter, so a form's mapping is too."""
    out = []
    for g, glabel in GROUPS:
        if g in ("client", "other_side", "sponsor") or g.startswith("child_"):
            parts = PERSON_PARTS if g in ("client", "other_side", "sponsor") else PERSON_PARTS[:7]
            for k, lab in parts:
                out.append((f"{g}.{k}", f"{glabel}: {lab}"))
            if g == "client":
                for k, lab in (("nationality", "nationality"), ("passport_no", "passport number"),
                               ("ho_ref", "Home Office reference"), ("language", "language"),
                               ("interpreter_needed", "needs an interpreter (Yes/No)")):
                    out.append((f"client.{k}", f"{glabel}: {lab}"))
            if g == "sponsor":
                out.append(("sponsor.nationality", "Sponsor or partner: nationality"))
        elif g == "other_side_solicitor":
            for k, lab in (("firm", "firm"), ("name", "solicitor's name"), ("address", "address"), ("postcode", "postcode"),
                           ("phone", "phone"), ("email", "email"), ("reference", "their reference")):
                out.append((f"{g}.{k}", f"{glabel}: {lab}"))
        elif g == "matter":
            for k, lab in (("ref", "our reference"), ("court_ref", "court or appeal number"), ("title", "title"),
                           ("area", "area (family or immigration)"), ("type", "type of matter"), ("represented", "client has a solicitor (Yes)")):
                out.append((f"matter.{k}", f"{glabel}: {lab}"))
        elif g == "court":
            out += [("court.name", "Court or tribunal: name"), ("court.address", "Court or tribunal: address")]
        elif g == "home_office":
            out += [("home_office.reference", "Home Office: reference")]
        elif g == "firm":
            for k, lab in (("name", "name"), ("address", "address"), ("address_line1", "address line 1"), ("town", "town"),
                           ("postcode", "postcode"), ("phone", "phone"), ("email", "email"), ("sra", "SRA number"), ("vat", "VAT number")):
                out.append((f"firm.{k}", f"{glabel}: {lab}"))
        elif g == "solicitor":
            out += [("solicitor.name", "Solicitor acting: name"), ("solicitor.first_names", "Solicitor acting: first name(s)"),
                    ("solicitor.surname", "Solicitor acting: surname"), ("solicitor.job_title", "Solicitor acting: position")]
        elif g == "today":
            out += [("today.date", "Today's date"), ("today.day", "Today: day"), ("today.month", "Today: month"), ("today.year", "Today: year")]
    return out


KEYS = {k for k, _ in catalogue()}
LABELS = dict(catalogue())

# details with a few set values: the AI may use these for tick boxes. Their values are never sent, only the choices.
CHOICES = {"client.interpreter_needed": ["Yes", "No"], "matter.represented": ["Yes"], "matter.area": ["family", "immigration"]}

# if our client is the respondent, the form's applicant boxes take the other side's details and vice versa
SWAP = {"client": "other_side", "other_side": "client"}
SWAP_FIRM = {"firm.name": "other_side_solicitor.firm", "solicitor.name": "other_side_solicitor.name",
             "firm.address": "other_side_solicitor.address", "firm.postcode": "other_side_solicitor.postcode",
             "firm.phone": "other_side_solicitor.phone", "firm.email": "other_side_solicitor.email",
             "matter.ref": "other_side_solicitor.reference"}
SWAP_FIRM.update({v: k for k, v in SWAP_FIRM.items()})


def swap_key(key, client_is):
    if client_is != "respondent" or not key:
        return key
    if key in SWAP_FIRM:
        return SWAP_FIRM[key]
    g, _, rest = key.partition(".")
    if g in SWAP:
        k2 = f"{SWAP[g]}.{rest}"
        return k2 if k2 in KEYS else ""
    return key


def _person(prefix, name, dob=None, address=None, phone=None, email=None):
    first, sur = _split_name(name)
    d, dd, mm, yy = _dob(dob)
    out = {f"{prefix}.full_name": (name or "").strip(), f"{prefix}.first_names": first, f"{prefix}.surname": sur,
           f"{prefix}.dob": d, f"{prefix}.dob_day": dd, f"{prefix}.dob_month": mm, f"{prefix}.dob_year": yy}
    if not prefix.startswith("child_"):
        a = _split_address(address)
        for k in ("address", "address_line1", "address_line2", "town", "postcode"):
            out[f"{prefix}.{k}"] = a[k]
        out[f"{prefix}.phone"] = phone or ""
        out[f"{prefix}.email"] = email or ""
    return out


def _card_dob(card):
    m = DOB_IN_NOTES.search(card.get("notes") or "")
    return m.group(1) if m else None


def facts(mid: int) -> dict:
    """Every detail the file holds, by key. Missing ones are ''."""
    m = db.one("SELECT * FROM matters WHERE id=?", mid)
    c = db.one("SELECT * FROM clients WHERE id=?", m["client_id"]) or {}
    cards = db.rows("""SELECT mc.role, mc.reference AS mref, cd.* FROM matter_cards mc JOIN cards cd ON cd.id=mc.card_id
                       WHERE mc.matter_id=? ORDER BY mc.id""", mid)
    by_role = {}
    for cd in cards:
        by_role.setdefault(cd["role"], []).append(cd)
    v = {k: "" for k in KEYS}
    v.update(_person("client", c.get("name"), c.get("dob"), c.get("address"), c.get("phone"), c.get("email")))
    lang = (c.get("language") or "").strip()
    v.update({"client.nationality": c.get("nationality") or "", "client.passport_no": c.get("passport_no") or "",
              "client.ho_ref": c.get("ho_ref") or "", "client.language": lang,
              "client.interpreter_needed": ("No" if not lang or lang.lower().startswith("english") else "Yes")})
    os_ = (by_role.get("Other side") or [None])[0]
    if os_:
        v.update(_person("other_side", os_["name"], _card_dob(os_), os_.get("address"), os_.get("phone"), os_.get("email")))
    sol = (by_role.get("Other side's solicitor") or [None])[0]
    if sol:
        a = _split_address(sol.get("address"))
        v.update({"other_side_solicitor.firm": sol.get("organisation") or sol.get("name") or "",
                  "other_side_solicitor.name": sol.get("name") if sol.get("organisation") else "",
                  "other_side_solicitor.address": a["address"], "other_side_solicitor.postcode": a["postcode"],
                  "other_side_solicitor.phone": sol.get("phone") or "", "other_side_solicitor.email": sol.get("email") or "",
                  "other_side_solicitor.reference": sol.get("mref") or sol.get("reference") or ""})
    sp = (by_role.get("Sponsor") or [None])[0]
    if sp:
        v.update(_person("sponsor", sp["name"], _card_dob(sp), sp.get("address"), sp.get("phone"), sp.get("email")))
    for i, ch in enumerate((by_role.get("Child") or [])[:4], 1):
        v.update(_person(f"child_{i}", ch["name"], _card_dob(ch)))
    court = (by_role.get("Court or tribunal") or [None])[0]
    v["court.name"] = (court.get("organisation") or court.get("name")) if court else (m.get("forum") or "")
    v["court.address"] = _split_address(court.get("address"))["address"] if court else ""
    ho = (by_role.get("Home Office") or [None])[0]
    v["home_office.reference"] = c.get("ho_ref") or (ho and (ho.get("mref") or ho.get("reference"))) or ""
    v.update({"matter.ref": m.get("ref") or "", "matter.court_ref": m.get("court_ref") or (court and court.get("mref")) or "",
              "matter.title": m.get("title") or "", "matter.area": m.get("area") or "", "matter.type": m.get("matter_type") or "",
              "matter.represented": "Yes"})
    fa = _split_address(db.setting("firm_address", ""))
    v.update({"firm.name": db.setting("firm_name", ""), "firm.address": fa["address"], "firm.address_line1": fa["address_line1"],
              "firm.town": fa["town"], "firm.postcode": fa["postcode"], "firm.phone": db.setting("firm_phone", ""),
              "firm.email": db.setting("firm_email", ""), "firm.sra": db.setting("firm_sra", ""), "firm.vat": db.setting("firm_vat", "")})
    who = m.get("person_acting") or m.get("person_responsible") or m.get("fee_earner") or ""
    staff = db.one("SELECT job_title FROM users WHERE name=?", who) if who else None
    f1, s1 = _split_name(who)
    v.update({"solicitor.name": who, "solicitor.first_names": f1, "solicitor.surname": s1,
              "solicitor.job_title": (staff or {}).get("job_title") or ""})
    t = datetime.date.today()
    v.update({"today.date": t.strftime("%d/%m/%Y"), "today.day": f"{t.day:02d}", "today.month": f"{t.month:02d}", "today.year": str(t.year)})
    return {k: ("" if x is None else str(x)) for k, x in v.items()}


# ---------- reading a blank form ----------

def _reader(data: bytes):
    from pypdf import PdfReader
    try:
        r = PdfReader(io.BytesIO(data))
        if r.is_encrypted:
            r.decrypt("")
        return r
    except Exception:
        raise FormError("Vellum couldn't open that PDF. Download the form again from gov.uk and try once more.")


def _qualified(obj):
    parts = []
    seen = 0
    while obj is not None and seen < 20:
        t = obj.get("/T")
        if t is not None:
            parts.append(str(t))
        p = obj.get("/Parent")
        obj = p.get_object() if p is not None else None
        seen += 1
    return ".".join(reversed(parts))


def tidy_name(name: str) -> str:
    """'form1[0].#subform[2].Applicant[0].FirstName[0]' -> 'Applicant › First Name'."""
    bits = []
    for b in name.split("."):
        b = re.sub(r"\[\d+\]", "", b).replace("#", "").strip()
        if not b or re.fullmatch(r"(form\d*|subform|page\d*|topmostsubform|body|main)", b, re.I):
            continue
        b = re.sub(r"(?<=[a-z])(?=[A-Z])|_+", " ", b).strip()
        bits.append(b)
    return " › ".join(bits) or name


def read_fields(data: bytes) -> list[dict]:
    """The boxes on a fillable PDF, in reading order: [{name, label, type, options, page, max_len, multiline}]."""
    r = _reader(data)
    try:
        fields = r.get_fields() or {}
    except Exception:
        fields = {}
    where = {}
    for pi, page in enumerate(r.pages, 1):
        for a in page.get("/Annots") or []:
            try:
                a = a.get_object()
                if a.get("/Subtype") != "/Widget":
                    continue
                n = _qualified(a)
                rect = [float(x) for x in a.get("/Rect") or [0, 0, 0, 0]]
                if n not in where:
                    where[n] = (pi, -round(max(rect[1], rect[3])), round(min(rect[0], rect[2])))
            except Exception:
                continue
    out = []
    for name, f in fields.items():
        ft = f.get("/FT")
        kids = f.get("/Kids") or []
        if ft is None:
            continue
        # a parent that only groups other named fields isn't a box itself
        if kids and any(k.get_object().get("/T") is not None for k in kids) and ft != "/Btn":
            continue
        ff = int(f.get("/Ff") or 0)
        label = str(f.get("/TU") or "").strip()
        row = {"name": name, "label": label or tidy_name(name), "path": tidy_name(name), "options": [], "max_len": None,
               "multiline": False}
        if ft == "/Tx":
            row["type"] = "text"
            row["multiline"] = bool(ff & 4096)
            ml = f.get("/MaxLen")
            row["max_len"] = int(ml) if ml else None
        elif ft == "/Btn":
            if ff & 65536:          # push button
                continue
            row["type"] = "radio" if ff & 32768 else "checkbox"
            row["options"] = [str(s) for s in (f.get("/_States_") or []) if str(s) != "/Off"]
        elif ft == "/Ch":
            row["type"] = "choice"
            opts = []
            for o in f.get("/Opt") or []:
                o = o.get_object() if hasattr(o, "get_object") else o
                opts.append(str(o[0]) if isinstance(o, list) and o else str(o))   # [export value, shown text] pairs
            row["options"] = opts
        else:                       # signatures and anything else: staff do those by hand
            continue
        pos = where.get(name)
        if pos is None:             # radio groups: their kids are the widgets
            pos = next((p for n, p in where.items() if n == name or n.startswith(name + ".")), (999, 0, 0))
        row["page"], row["_pos"] = pos[0], pos
        out.append(row)
    if not out:
        if "/XFA" in (r.trailer["/Root"].get("/AcroForm") or {}):
            raise FormError("This form is the kind only Adobe Reader can fill (an XFA form). Look on the same gov.uk page "
                            "for a version marked \"save\" or a plain PDF, or use the answer sheet instead.")
        raise FormError("This PDF has no boxes to type into. Download the fillable version from gov.uk "
                        "(the file often ends in \"save.pdf\"), or use an answer sheet for online forms.")
    out.sort(key=lambda x: x["_pos"])
    for x in out:
        x.pop("_pos", None)
    return out


def form_title(data: bytes, filename: str) -> str:
    try:
        t = str((_reader(data).metadata or {}).get("/Title") or "").strip()
    except Exception:
        t = ""
    base = re.sub(r"\.pdf$", "", filename or "", flags=re.I).replace("_", " ").strip()
    return (t if 3 <= len(t) <= 80 and not t.lower().startswith(("microsoft", "untitled")) else base)[:80] or "Form"


# ---------- working out which detail goes in which box ----------

def _norm(s):
    s = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", s or "")
    s = re.sub(r"\[\d+\]|#|_|\.|›", " ", s)
    return re.sub(r"\s+", " ", s.lower()).strip()


NEVER = re.compile(r"\bsign(ature|ed)?\b|statement of truth|\binitials\b|card number|security code|expiry|sort code|"
                   r"account number|court use|office use|official use|fee account|\bpba\b|seal", re.I)


def rule(field: dict) -> str:
    """The detail key for a box, from its label alone. '' if not sure: better blank than wrong."""
    s = _norm(field.get("label", "") + " " + field.get("path", ""))
    if NEVER.search(s) or field.get("type") not in ("text", "choice"):
        return ""
    who = None
    m = re.search(r"\bchild(?:ren)?\s*(?:no\.?\s*)?([1-4])\b", s)
    if m:
        who = f"child_{m.group(1)}"
    elif re.search(r"respondent|other party|other side", s):
        who = "other_side_solicitor" if re.search(r"solicitor|representative|legal rep", s) else "other_side"
    elif re.search(r"solicitor|legal representative|representative|\badviser|\badvisor|\bfirm\b", s):
        who = "firm"
    elif re.search(r"\bsponsor\b", s):
        who = "sponsor"
    elif re.search(r"applicant|appellant|claimant|\byour\b|\byou\b", s):
        who = "client"

    def has(p):
        return re.search(p, s)

    if has(r"case number|claim number|appeal (number|reference)|court reference|tribunal reference|case no\b"):
        return "matter.court_ref"
    if has(r"home office (ref|reference)|\bho ref|unique application number|\buan\b") and who in (None, "client"):
        return "client.ho_ref"
    if has(r"\byour ref(erence)?\b|\bour ref(erence)?\b|solicitor'?s? ref"):
        return "matter.ref" if who in (None, "client", "firm") else ""
    if has(r"today'?s date|date of (this )?application") and not has(r"birth"):
        return "today.date"
    if who == "firm":
        if has(r"\bsra\b|sra (id|number)"):
            return "firm.sra"
        if has(r"name of (the )?firm|firm name|firm\b|company|organisation|practice"):
            return "firm.name"
        if has(r"post ?code"):
            return "firm.postcode"
        if has(r"address"):
            return "firm.address"
        if has(r"phone|telephone|\btel\b"):
            return "firm.phone"
        if has(r"e-?mail"):
            return "firm.email"
        if has(r"reference|\bref\b"):
            return "matter.ref"
        if has(r"position|job title|role"):
            return "solicitor.job_title"
        if has(r"\bname\b"):
            return "solicitor.name"
        return ""
    if who is None:
        if has(r"^your ref|our ref|^reference$|solicitor'?s? ref"):
            return "matter.ref"
        return ""
    if who == "other_side_solicitor":
        for p, k in ((r"post ?code", "postcode"), (r"address", "address"), (r"phone|telephone", "phone"), (r"e-?mail", "email"),
                     (r"reference|\bref\b", "reference"), (r"firm|company|organisation", "firm"), (r"\bname\b", "name")):
            if has(p):
                return f"{who}.{k}"
        return ""
    child = who.startswith("child_")
    if has(r"date of birth|\bdob\b|birth date|born"):
        if has(r"\bday\b|\bdd\b"):
            return f"{who}.dob_day"
        if has(r"\bmonth\b|\bmm\b"):
            return f"{who}.dob_month"
        if has(r"\byear\b|\byyyy\b"):
            return f"{who}.dob_year"
        return f"{who}.dob"
    if has(r"first name|forename|given name|first names"):
        return f"{who}.first_names"
    if has(r"surname|last name|family name"):
        return f"{who}.surname"
    if child:
        return f"{who}.full_name" if has(r"\bname\b") and not has(r"previous|other|known as|maiden") else ""
    if has(r"post ?code"):
        return f"{who}.postcode"
    if has(r"address"):
        if has(r"e-?mail"):
            return f"{who}.email"
        if has(r"line 1|line one"):
            return f"{who}.address_line1"
        if has(r"line 2|line two"):
            return f"{who}.address_line2"
        if has(r"previous|former|service|other"):
            return ""
        return f"{who}.address"
    if has(r"\btown\b|\bcity\b"):
        return f"{who}.town"
    if has(r"phone|telephone|mobile|\btel\b"):
        return f"{who}.phone"
    if has(r"e-?mail"):
        return f"{who}.email"
    if who == "client":
        if has(r"nationality"):
            return "client.nationality"
        if has(r"passport") and has(r"number|\bno\b"):
            return "client.passport_no"
        if has(r"language|dialect"):
            return "client.language"
    if who == "sponsor" and has(r"nationality"):
        return "sponsor.nationality"
    if has(r"\bname\b") and not has(r"previous|other names|known as|maiden|former|birth name"):
        return f"{who}.full_name"
    return ""


AI_BATCH = 150


def ai_map(form_name: str, fields: list[dict]) -> tuple[dict, float]:
    """Ask the AI which detail key goes in each box. It sees the box labels and the key names only."""
    from . import ai
    import anthropic
    keys_text = "\n".join(f"{k} = {lab}" + (f" (values: {', '.join(CHOICES[k])})" if k in CHOICES else "")
                          for k, lab in catalogue())
    schema = {"type": "object", "additionalProperties": False, "required": ["boxes"], "properties": {"boxes": {
        "type": "array", "items": {"type": "object", "additionalProperties": False, "required": ["i", "key", "when", "state"],
                                   "properties": {"i": {"type": "integer"}, "key": {"type": "string"},
                                                  "when": {"type": "string"}, "state": {"type": "string"}}}}}}
    out, cost = {}, 0.0
    client = anthropic.Anthropic()
    for start in range(0, len(fields), AI_BATCH):
        chunk = fields[start:start + AI_BATCH]
        lines = []
        for i, f in enumerate(chunk, start):
            opt = f" options: {' | '.join(f['options'])}" if f.get("options") else ""
            lines.append(f"{i} | p{f.get('page', '?')} | {f['type']} | {f['label']} | {f['path']}{opt}")
        prompt = (
            f"These are the boxes on a blank official UK form: {form_name}. A law firm's case system will fill them in. "
            "For each box give the key of the detail that belongs in it, or an empty key if none fits or you are unsure. "
            "Rules:\n"
            "- Use only keys from the list. Never make one up.\n"
            "- Assume the firm's client is the applicant or appellant (the system swaps sides itself when the client is the respondent). "
            "'You' and 'your' mean the applicant. Boxes about the applicant's solicitor or legal representative take the firm and solicitor keys.\n"
            "- Work out whose detail a box wants from its label and its path (section names such as Applicant, Respondent 1, Child 2).\n"
            "- Leave blank: signatures, statements of truth, payment and fee account boxes, anything for court or office use, "
            "and any question the listed details can't answer (reasons, history, yes/no questions about facts not listed).\n"
            "- Tick boxes and option buttons: only map one when a listed detail with set values decides it. Put that detail's key, "
            "in 'when' the value that means this box is ticked or this option chosen, and in 'state' the option to pick from the "
            "box's options. Otherwise leave key, when and state empty.\n"
            "- For text boxes leave when and state empty.\n\n"
            f"<keys>\n{keys_text}\n</keys>\n\n<boxes>\nindex | page | type | label | path\n" + "\n".join(lines) + "\n</boxes>")
        msg = client.messages.create(
            model=ai.STANDARD_MODEL, max_tokens=16000,
            output_config={"effort": "low", "format": {"type": "json_schema", "schema": schema}},
            messages=[{"role": "user", "content": prompt}])
        cost += ai.cost_gbp(ai.STANDARD_MODEL, msg.usage)
        if msg.stop_reason == "refusal":
            raise RuntimeError("The AI declined this request")
        text = "".join(b.text for b in msg.content if getattr(b, "type", "") == "text")
        try:
            boxes = json.loads(text).get("boxes") or []
        except ValueError:
            continue
        for b in boxes:
            i = b.get("i")
            if not isinstance(i, int) or not (start <= i < start + len(chunk)):
                continue
            f = fields[i]
            key = (b.get("key") or "").strip()
            if key and key not in KEYS:          # a made-up key counts as no answer: the rule's match stands
                continue
            if not key or NEVER.search(_norm(f["label"] + " " + f["path"])):
                out[f["name"]] = {"key": "", "by": "ai"}
                continue
            if f["type"] in ("checkbox", "radio"):
                state = (b.get("state") or "").strip()
                if not state.startswith("/"):
                    state = "/" + state
                when = (b.get("when") or "").strip()
                if key not in CHOICES or state not in f["options"] or not when:
                    out[f["name"]] = {"key": "", "by": "ai"}
                    continue
                out[f["name"]] = {"key": key, "when": when, "state": state, "by": "ai"}
            else:
                out[f["name"]] = {"key": key, "by": "ai"}
    return out, cost


def work_out(form_name: str, fields: list[dict], use_ai: bool) -> tuple[dict, str, float]:
    """The mapping for a form: {field name: {key, when?, state?, by}}."""
    mapping = {f["name"]: {"key": rule(f), "by": "rule"} for f in fields}
    by, cost = "rules", 0.0
    if use_ai:
        try:
            got, cost = ai_map(form_name, fields)
            for name, m in got.items():
                if m.get("key") or not mapping[name]["key"]:
                    mapping[name] = m
                elif mapping[name]["key"] and not m.get("key"):
                    # the AI left it blank: trust that unless the rule is about a plain, unmistakable box
                    if not mapping[name]["key"].startswith(("matter.court_ref", "client.ho_ref", "firm.")):
                        mapping[name] = m
            by = "ai"
        except Exception:
            by = "rules"
    return mapping, by, cost


# ---------- the form library ----------

def add_template(filename: str, data: bytes, who: str, use_ai: bool, name: str = "", source_url: str = "", area: str = "") -> dict:
    if not data.startswith(b"%PDF"):
        raise FormError("That isn't a PDF. Download the form from gov.uk as a PDF.")
    if len(data) > MAX_FORM_BYTES:
        raise FormError("That form is too big (over 25 MB).")
    fields = read_fields(data)
    name = (name or form_title(data, filename)).strip()[:80]
    mapping, by, cost = work_out(name, fields, use_ai)
    stored = crypto.save(data)
    tid = db.run("""INSERT INTO form_templates(name, filename, stored_name, size, fields_json, mapping_json, mapped_by, area,
                    source_url, ai_cost, uploaded_by) VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                 name, filename, stored, len(data), json.dumps(fields), json.dumps(mapping), by, area or "",
                 (source_url or "")[:500], cost, who)
    return {"id": tid, "name": name, "boxes": len(fields), "matched": sum(1 for m in mapping.values() if m.get("key")),
            "mapped_by": by, "cost_gbp": round(cost, 4)}


def templates() -> list[dict]:
    out = []
    for t in db.rows("SELECT * FROM form_templates ORDER BY name COLLATE NOCASE"):
        mp = json.loads(t["mapping_json"] or "{}")
        used = db.one("SELECT COUNT(*) AS n, MAX(filled_at) AS last FROM form_fills WHERE template_id=?", t["id"])
        out.append({"id": t["id"], "name": t["name"], "filename": t["filename"], "area": t["area"], "source_url": t["source_url"], "code": t["code"],
                    "boxes": len(json.loads(t["fields_json"])), "matched": sum(1 for m in mp.values() if m.get("key")),
                    "mapped_by": t["mapped_by"], "uploaded_by": t["uploaded_by"], "uploaded_at": t["uploaded_at"],
                    "used": used["n"], "last_used": used["last"]})
    return out


def template(tid: int) -> dict:
    t = db.one("SELECT * FROM form_templates WHERE id=?", tid)
    if not t:
        raise FormError("That form isn't in the library any more.")
    t["fields"] = json.loads(t["fields_json"])
    t["mapping"] = json.loads(t["mapping_json"] or "{}")
    return t


def rename_template(tid: int, name: str, source_url: str | None = None, area: str | None = None):
    template(tid)
    db.run("UPDATE form_templates SET name=? WHERE id=?", name.strip()[:80] or "Form", tid)
    if source_url is not None:
        db.run("UPDATE form_templates SET source_url=? WHERE id=?", source_url.strip()[:500], tid)
    if area is not None:
        db.run("UPDATE form_templates SET area=? WHERE id=?", area if area in ("family", "immigration") else "", tid)


def remap(tid: int, use_ai: bool) -> dict:
    t = template(tid)
    staff = {n: m for n, m in t["mapping"].items() if m.get("by") == "staff"}
    mapping, by, cost = work_out(t["name"], t["fields"], use_ai)
    mapping.update(staff)                    # never lose what staff taught it
    db.run("UPDATE form_templates SET mapping_json=?, mapped_by=?, ai_cost=ai_cost+? WHERE id=?", json.dumps(mapping), by, cost, tid)
    return {"matched": sum(1 for m in mapping.values() if m.get("key")), "mapped_by": by, "cost_gbp": round(cost, 4)}


def delete_template(tid: int):
    t = template(tid)
    db.run("DELETE FROM form_templates WHERE id=?", tid)
    try:
        crypto.delete(t["stored_name"])
    except Exception:
        pass


# ---------- filling a form for a matter ----------

def _value_for(f, m, fx, client_is):
    key = swap_key(m.get("key") or "", client_is)
    if not key:
        return key, ""
    val = fx.get(key, "")
    if f["type"] in ("checkbox", "radio"):
        if val and m.get("when") and val.strip().lower() == m["when"].strip().lower() and m.get("state") in f["options"]:
            return key, m["state"]
        return key, ""
    if f["type"] == "choice":
        hit = next((o for o in f["options"] if o.strip().lower() == val.strip().lower()), "")
        return key, hit
    if f.get("max_len") and len(val) > f["max_len"]:
        val = val[:f["max_len"]]
    return key, val


def proposal(tid: int, mid: int, client_is: str = "applicant") -> dict:
    """What Vellum would put in each box for this matter, for staff to check."""
    t = template(tid)
    fx = facts(mid)
    last = db.one("SELECT * FROM form_fills WHERE matter_id=? AND template_id=? ORDER BY id DESC LIMIT 1", mid, tid)
    typed = json.loads(last["typed_json"] or "{}") if last else {}
    rows, missing = [], {}
    for f in t["fields"]:
        m = t["mapping"].get(f["name"]) or {}
        key, val = _value_for(f, m, fx, client_is)
        row = {k: f.get(k) for k in ("name", "label", "path", "type", "options", "page", "max_len", "multiline")}
        row.update({"key": key, "value": val, "by": m.get("by") or "", "typed": False})
        if f["name"] in typed:
            row.update({"value": typed[f["name"]], "typed": True})
        elif key and not val and f["type"] == "text":
            g, _, part = key.partition(".")
            if g == "client" and part in ASK or (g.startswith("child_") and part.startswith("dob")):
                ask = ASK.get(part) if g == "client" else f"Date of birth of {fx.get(g + '.full_name') or 'each child'}"
                if ask:
                    missing[ask] = True
            row["missing"] = True
        rows.append(row)
    return {"template": {"id": t["id"], "name": t["name"], "source_url": t["source_url"]}, "client_is": client_is,
            "rows": rows, "filled": sum(1 for r in rows if r["value"]), "boxes": len(rows),
            "ask": list(missing), "keys": [{"key": k, "label": lab} for k, lab in catalogue()],
            "facts": fx, "last_filled": last["filled_at"] if last else None}


def fill_pdf(data: bytes, values: dict) -> bytes:
    """Put the values in the boxes. Tick boxes take their option name ('/Yes'). The result stays editable."""
    from pypdf import PdfWriter
    from pypdf.generic import NameObject, BooleanObject
    r = _reader(data)
    w = PdfWriter(clone_from=r)
    root = w._root_object
    if "/Perms" in root:            # "extended features" seal: any change breaks it and Reader would complain
        del root[NameObject("/Perms")]
    af = root.get("/AcroForm")
    if af is not None:
        af = af.get_object()
        if "/XFA" in af:
            del af[NameObject("/XFA")]
        af[NameObject("/NeedAppearances")] = BooleanObject(True)
    vals = {k: v for k, v in values.items() if v not in (None, "")}
    for page in w.pages:
        try:
            w.update_page_form_field_values(page, vals, auto_regenerate=False)
        except Exception:
            # one odd box shouldn't stop the rest
            for k, v in vals.items():
                try:
                    w.update_page_form_field_values(page, {k: v}, auto_regenerate=False)
                except Exception:
                    continue
    w.set_need_appearances_writer(True)
    out = io.BytesIO()
    w.write(out)
    return out.getvalue()


def _auto(f, m, key, fx):
    """What Vellum itself would put in a box for this (already swapped) key."""
    if not key:
        return ""
    return _value_for(f, {**m, "key": key}, fx, "applicant")[1]


def save_fill(tid: int, mid: int, client_is: str, rows: list[dict], who: dict, store) -> dict:
    """rows: [{name, key, value, changed}] as staff left them. Fills the PDF, files it in Drafts, and learns from any
    box where staff picked a different detail."""
    t = template(tid)
    fx = facts(mid)
    by_name = {f["name"]: f for f in t["fields"]}
    values, typed, learned = {}, {}, 0
    mapping = t["mapping"]
    for r in rows:
        f = by_name.get(r.get("name"))
        if not f:
            continue
        val = str(r.get("value") or "")[:4000]
        key = (r.get("key") or "").strip()
        if key and key not in KEYS:
            key = ""
        if f["type"] in ("checkbox", "radio", "choice") and val and val not in f["options"]:
            val = ""
        if f.get("max_len") and len(val) > f["max_len"]:
            val = val[:f["max_len"]]
        if val:
            values[f["name"]] = val
        m = mapping.get(f["name"]) or {}
        if r.get("changed") is True and f["type"] in ("text", "choice"):
            base_key = swap_key(key, client_is)          # kept as if the client were the applicant
            if key and not base_key:
                base_key = m.get("key") or ""
            if base_key != (m.get("key") or ""):
                mapping[f["name"]] = m = {"key": base_key, "by": "staff"}
                learned += 1
        if val != _auto(f, m, key, fx):
            typed[f["name"]] = val
    if not values:
        raise FormError("Nothing to put in the form yet.")
    pdf = fill_pdf(crypto.load(t["stored_name"]), values)
    if learned:
        db.run("UPDATE form_templates SET mapping_json=? WHERE id=?", json.dumps(mapping), tid)
    d = datetime.date.today()
    stamp = f"{d.day} {d:%b %Y}"
    fn = re.sub(r'[\\/:*?"<>|]+', " ", f"{t['name']} (filled {stamp}).pdf")
    doc = store(mid, fn, pdf, "application/pdf", who["name"], who["username"], "Drafts")
    db.run("INSERT INTO form_fills(matter_id, template_id, document_id, client_is, typed_json, filled_by) VALUES (?,?,?,?,?,?)",
           mid, tid, doc["id"], client_is, json.dumps(typed), who["name"])
    return {"document_id": doc["id"], "filename": fn, "filled": len(values), "learned": learned}


def fills(mid: int) -> list[dict]:
    return db.rows("""SELECT ff.id, ff.template_id, t.name, ff.document_id, ff.filled_by, ff.filled_at FROM form_fills ff
                      LEFT JOIN form_templates t ON t.id=ff.template_id WHERE ff.matter_id=? ORDER BY ff.id DESC""", mid)


# ---------- answer sheets for online-only applications ----------

ONLINE = [
    {"id": "flr_m", "need": ["client.dob", "client.address", "client.phone", "client.email", "client.nationality", "client.passport_no"],
     "name": "Partner visa extension in the UK (FLR(M))", "area": "immigration",
     "url": "https://www.gov.uk/uk-family-visa/extend-your-family-visa",
     "groups": ["client", "sponsor", "child_1", "child_2", "firm", "solicitor"],
     "gather": ["Partner's passport (and any previous passports)", "Date you met, when the relationship began, and date and place of the marriage or civil partnership",
                "Addresses you have lived at together, with dates", "Any earlier marriages or civil partnerships for either of you, and how they ended",
                "Details of any children of either of you", "Jobs or other income for both of you, with payslips and bank statements for the last 6 months",
                "English language test certificate or degree taught in English", "Previous UK visas, refusals and immigration history",
                "Trips outside the UK, with dates and reasons", "Any criminal convictions, cautions or court cases, anywhere",
                "Where you live: who owns or rents it, number of bedrooms, and who else lives there"]},
    {"id": "set_m", "need": ["client.dob", "client.address", "client.phone", "client.email", "client.nationality", "client.passport_no"],
     "name": "Settlement as a partner (SET(M))", "area": "immigration",
     "url": "https://www.gov.uk/uk-family-visa/apply-for-settlement",
     "groups": ["client", "sponsor", "child_1", "child_2", "firm", "solicitor"],
     "gather": ["Life in the UK test pass reference", "English language test certificate or degree taught in English",
                "Partner's passport and proof they are settled or British", "Proof you have lived together (letters to you both at the same address over the period)",
                "Jobs or other income for both of you, with payslips and bank statements for the last 6 months",
                "Time spent outside the UK during the qualifying period, with dates and reasons",
                "Any criminal convictions, cautions or court cases, anywhere", "Current visa or eVisa details"]},
    {"id": "an", "need": ["client.dob", "client.address", "client.phone", "client.email", "client.nationality", "client.passport_no"],
     "name": "British citizenship by naturalisation (form AN)", "area": "immigration",
     "url": "https://www.gov.uk/apply-citizenship-indefinite-leave-to-remain",
     "groups": ["client", "sponsor", "firm", "solicitor"],
     "gather": ["Life in the UK test pass reference", "English language test certificate or degree taught in English",
                "Proof of indefinite leave to remain or settled status, and the date it was given",
                "Every trip outside the UK in the last 5 years, with dates", "Addresses for the last 5 years",
                "Parents' full names, dates and places of birth", "Spouse or partner's details, if any",
                "Two referees who meet the Home Office's rules (names, addresses, phone numbers, occupations)",
                "Any criminal convictions, cautions, fines or immigration breaches, anywhere",
                "Which council should hold the citizenship ceremony"]},
    {"id": "ftt", "need": ["client.dob", "client.address", "client.phone", "client.email", "client.nationality", "client.ho_ref"],
     "name": "Appeal to the First-tier Tribunal (online)", "area": "immigration",
     "url": "https://www.gov.uk/immigration-asylum-tribunal",
     "groups": ["client", "sponsor", "home_office", "firm", "solicitor"],
     "gather": ["The Home Office decision letter and the date it was sent", "How the decision was sent (post, email or by hand)",
                "Whether the client is in the UK or outside it, and whether they are detained",
                "Language and dialect for an interpreter, if needed", "Dates the client and witnesses can't attend",
                "Names of any witnesses", "Any medical or other needs at the hearing"]},
    {"id": "c100", "need": ["client.dob", "client.address", "client.phone", "client.email"],
     "name": "Child arrangements application (C100 online)", "area": "family",
     "url": "https://www.gov.uk/looking-after-children-divorce/apply-for-court-order",
     "groups": ["client", "other_side", "child_1", "child_2", "child_3", "child_4", "firm", "solicitor"],
     "gather": ["MIAM certificate from the mediator, or the reason a MIAM exemption applies, with evidence",
                "Each child's full name and date of birth, and who they live with now",
                "The other parent's address, phone, email and date of birth", "Any earlier or current court cases about the children",
                "Any safety concerns or abuse (the court will need a C1A)", "Whether the client's address must be kept from the other side (C8)",
                "Which order the client wants and why", "Interpreter or other help needed at court"]},
    {"id": "divorce", "need": ["client.dob", "client.address", "client.phone", "client.email"],
     "name": "Divorce or dissolution application (online)", "area": "family",
     "url": "https://www.gov.uk/divorce",
     "groups": ["client", "other_side", "firm", "solicitor"],
     "gather": ["Marriage or civil partnership certificate (original or certified copy, with a certified translation if not in English)",
                "Names exactly as on the certificate, and any change of name since",
                "The other party's postal address and email address", "Date and place of the marriage or civil partnership",
                "Whether the client wants a financial order"]},
    {"id": "form_e", "need": ["client.dob", "client.address", "client.phone", "client.email"],
     "name": "Financial statement (Form E): what to collect", "area": "family",
     "url": "https://www.gov.uk/government/publications/form-e-financial-statement-for-a-financial-order-matrimonial-causes-act-1973-civil-partnership-act-2004-for-financial-relief-after-an-overseas",
     "groups": ["client", "other_side", "child_1", "child_2", "child_3", "child_4", "firm", "solicitor"],
     "gather": ["Property valuations and mortgage statements", "Bank statements for every account for the last 12 months",
                "Pension valuations (cash equivalent transfer values)", "Last 3 payslips and the latest P60",
                "Tax returns and accounts for any business for the last 2 years", "Debts: credit cards, loans, money owed to family",
                "Car, investments, shares, insurance policies with a value", "Monthly outgoings now and needs after separation"]},
]


SHEET_SKIP = {"dob_day", "dob_month", "dob_year", "address_line1", "address_line2", "town", "day", "month", "year"}
SHEET_LABEL = {"interpreter_needed": "Needs an interpreter", "ho_ref": "Home Office reference", "sra": "SRA number",
               "vat": "VAT number", "full_name": "Full name", "first_names": "First name(s)"}


def sheet(sid: str, mid: int) -> dict:
    s = next((x for x in ONLINE if x["id"] == sid), None)
    if not s:
        raise FormError("No answer sheet with that name.")
    fx = facts(mid)
    groups = []
    labels = dict(GROUPS)
    for g in s["groups"]:
        items = [{"key": k, "label": SHEET_LABEL.get(k.split(".", 1)[1], lab.split(": ", 1)[-1].capitalize()), "value": fx.get(k, "")}
                 for k, lab in catalogue() if k.startswith(g + ".") and k.split(".", 1)[1] not in SHEET_SKIP]
        if g.startswith("child_") and not fx.get(g + ".full_name"):
            continue
        if g in ("sponsor", "other_side") and not any(i["value"] for i in items):
            items = items[:1]
        groups.append({"group": g, "label": labels.get(g, g), "items": items})
    ask = []
    for k in s.get("need", ()):
        if not fx.get(k):
            a = ASK.get(k.split(".", 1)[1])
            if a and a not in ask:
                ask.append(a)
    have = {n["item"].lower() for n in db.rows("SELECT item FROM client_needs WHERE matter_id=? AND received_at IS NULL", mid)}
    return {"id": s["id"], "name": s["name"], "url": s["url"], "groups": groups,
            "ask": [{"item": a, "listed": a.lower() in have} for a in ask],
            "gather": [{"item": a, "listed": a.lower() in have} for a in s["gather"]]}
