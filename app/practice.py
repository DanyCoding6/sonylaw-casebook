"""Day-to-day practice features: tasks and deadlines, time recording,
invoices, and Word letter templates."""
import io
import re
from datetime import date, timedelta

from . import db, crypto


def ukdate(d, short=False):
    """8 December 2026 (strftime's %-d doesn't work on Windows)."""
    return f"{d.day} {d.strftime('%b %Y' if short else '%B %Y')}"

# ---------- deadlines ----------

def working_days_before(d: date, n: int, cal: str = "office") -> date:
    """Counts back n working days, skipping weekends and England and Wales bank holidays."""
    from . import workflows
    return workflows.add_working_days(d, -n, cal)


def standard_deadlines(area: str, hearing: date):
    if area == "family":   # FPR PD27A (from 2 March 2026)
        return [
            ("Agree bundle contents with other parties (PD27A)", working_days_before(hearing, 7, "family")),
            ("File and serve the bundle (PD27A)", working_days_before(hearing, 5, "family")),
            ("Preliminary documents by 11am (PD27A)", working_days_before(hearing, 1, "family")),
        ]
    # Tribunal deadlines come from each case's directions; these are reminders only.
    return [
        ("Check tribunal directions for bundle and skeleton deadlines", working_days_before(hearing, 15, "ftt")),
        ("Bundle and skeleton argument ready (check directions date)", working_days_before(hearing, 7, "ftt")),
    ]


# ---------- invoices ----------

def firm():
    return {k: db.setting(k) for k in ("firm_name", "firm_address", "firm_sra", "firm_vat", "firm_bank", "hourly_rate")}


def next_invoice_number():
    n = db.one("SELECT COUNT(*) AS n FROM invoices")["n"] + int(db.setting("invoice_start", "1000") or 1000) + 1
    while db.one("SELECT 1 FROM invoices WHERE number=?", str(n)):
        n += 1
    return str(n)


def money(p):
    return f"£{p / 100:,.2f}"


def invoice_pdf(inv: dict, matter: dict, client: dict, lines: list[dict]) -> bytes:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle
    from xml.sax.saxutils import escape as e
    f = firm()
    st = getSampleStyleSheet()
    buf = io.BytesIO()
    story = [Paragraph(e(f["firm_name"] or "Sony Law"), st["Title"])]
    if f["firm_address"]:
        story.append(Paragraph(e(f["firm_address"]).replace("\n", "<br/>"), st["Normal"]))
    if f["firm_sra"]:
        story.append(Paragraph(f"Authorised and regulated by the Solicitors Regulation Authority, SRA number {e(f['firm_sra'])}", st["Normal"]))
    story += [Spacer(1, 8 * mm), Paragraph(f"<b>INVOICE {e(inv['number'])}</b>", st["Heading2"]),
              Paragraph(f"Date: {ukdate(date.fromisoformat(inv['issue_date']))}", st["Normal"]),
              Paragraph(f"To: {e(client['name'])}" + (f"<br/>{e(client['address'])}" if client.get("address") else ""), st["Normal"]),
              Paragraph(f"Our ref: {e(matter['ref'])} · {e(matter['title'])}", st["Normal"]), Spacer(1, 6 * mm)]
    rows = [["Date", "Work done", "Time", "Amount"]]
    for l in lines:
        rows.append([l.get("date", ""), Paragraph(e(l["description"]), st["Normal"]), l.get("time", ""), money(l["amount"])])
    rows.append(["", "Professional fees", "", money(inv["net_pence"])])
    if inv["vat_pence"]:
        rows.append(["", "VAT at 20%", "", money(inv["vat_pence"])])
    if inv["disb_pence"]:
        rows.append(["", "Disbursements (no VAT)", "", money(inv["disb_pence"])])
    rows.append(["", "TOTAL DUE", "", money(inv["net_pence"] + inv["vat_pence"] + inv["disb_pence"])])
    t = Table(rows, colWidths=[25 * mm, 100 * mm, 20 * mm, 30 * mm])
    t.setStyle(TableStyle([("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"), ("LINEBELOW", (0, 0), (-1, 0), 0.5, colors.grey),
                           ("ALIGN", (3, 0), (3, -1), "RIGHT"), ("VALIGN", (0, 0), (-1, -1), "TOP"),
                           ("FONTNAME", (0, -1), (-1, -1), "Helvetica-Bold"), ("LINEABOVE", (0, -1), (-1, -1), 0.5, colors.black)]))
    story.append(t)
    story.append(Spacer(1, 8 * mm))
    if f["firm_vat"]:
        story.append(Paragraph(f"VAT number: {e(f['firm_vat'])}", st["Normal"]))
    if f["firm_bank"]:
        story.append(Paragraph("Please pay by bank transfer to: " + e(f["firm_bank"]).replace("\n", "<br/>") +
                               f"<br/>Please quote {e(inv['number'])}. We will never email you to change our bank details; "
                               "if you get such an email, call us before paying.", st["Normal"]))
    SimpleDocTemplate(buf, pagesize=A4, title=f"Invoice {inv['number']}").build(story)
    return buf.getvalue()


# ---------- Word letter templates ----------

FIELDS = {
    "client_name": "Client's full name", "client_first_name": "Client's first name", "client_address": "Client's address",
    "client_email": "Client's email", "client_dob": "Client's date of birth", "client_nationality": "Nationality",
    "home_office_ref": "Home Office ref", "matter_ref": "Our ref", "matter_title": "Matter description",
    "court_ref": "Court / appeal ref", "court": "Court / tribunal", "fee_earner": "Fee earner",
    "next_date": "Next key date", "today": "Today's date", "firm_name": "Firm name",
    "recipient_name": "Who the letter is to", "recipient_organisation": "Their organisation",
    "recipient_address": "Their address", "recipient_email": "Their email", "recipient_reference": "Their reference",
}


def merge_values(matter: dict, client: dict, recipient: dict | None = None) -> dict:
    def ukd(s):
        try:
            return ukdate(date.fromisoformat(s)) if s else ""
        except ValueError:
            return s or ""
    return {
        "client_name": client.get("name") or "", "client_first_name": (client.get("name") or "").split(" ")[0],
        "client_address": client.get("address") or "", "client_email": client.get("email") or "",
        "client_dob": ukd(client.get("dob")), "client_nationality": client.get("nationality") or "",
        "home_office_ref": client.get("ho_ref") or "", "matter_ref": matter.get("ref") or "",
        "matter_title": matter.get("title") or "", "court_ref": matter.get("court_ref") or "",
        "court": matter.get("forum") or "", "fee_earner": matter.get("fee_earner") or "",
        "next_date": ukd(matter.get("next_date")), "today": ukdate(date.today()),
        "firm_name": db.setting("firm_name", "Sony Law"),
        # the person or organisation the letter is to (a card on the matter); the client if none chosen
        "recipient_name": (recipient or {}).get("name") or client.get("name") or "",
        "recipient_organisation": (recipient or {}).get("organisation") or "",
        "recipient_address": (recipient or {}).get("address") or client.get("address") or "",
        "recipient_email": (recipient or {}).get("email") or client.get("email") or "",
        "recipient_reference": (recipient or {}).get("matter_reference") or (recipient or {}).get("reference") or "",
    }


PLACEHOLDER = re.compile(r"\{\{\s*(\w+)\s*\}\}")


def _fill_paragraph(p, values):
    text = "".join(r.text for r in p.runs)
    if "{{" not in text:
        return
    new = PLACEHOLDER.sub(lambda m: values.get(m.group(1).lower(), m.group(0)), text)
    if new == text or not p.runs:
        return
    # keep the first run's formatting; Word often splits {{ }} across runs
    p.runs[0].text = new
    for r in p.runs[1:]:
        r.text = ""


def fill_template(docx_bytes: bytes, values: dict) -> bytes:
    import docx
    d = docx.Document(io.BytesIO(docx_bytes))

    def walk(container):
        for p in container.paragraphs:
            _fill_paragraph(p, values)
        for t in getattr(container, "tables", []):
            for row in t.rows:
                for cell in row.cells:
                    walk(cell)
    walk(d)
    for s in d.sections:
        for part in (s.header, s.footer):
            walk(part)
    out = io.BytesIO()
    d.save(out)
    return out.getvalue()


def template_fields(docx_bytes: bytes) -> list[str]:
    import docx
    d = docx.Document(io.BytesIO(docx_bytes))
    text = "\n".join(p.text for p in d.paragraphs)
    for t in d.tables:
        for row in t.rows:
            for cell in row.cells:
                text += "\n" + cell.text
    return sorted(set(m.group(1).lower() for m in PLACEHOLDER.finditer(text)))


def sample_template() -> bytes:
    """A starter client care letter showing how fields work."""
    import docx
    d = docx.Document()
    for line in ["{{firm_name}}", "", "{{today}}", "", "{{client_name}}", "{{client_address}}", "",
                 "Our ref: {{matter_ref}}", "", "Dear {{client_first_name}},", "",
                 "Re: {{matter_title}}", "",
                 "Thank you for instructing us. {{fee_earner}} will be dealing with your matter.", "",
                 "[Write the rest of the letter here. Anything in double curly brackets is filled in automatically.]", "",
                 "Yours sincerely,", "", "{{fee_earner}}", "{{firm_name}}"]:
        d.add_paragraph(line)
    out = io.BytesIO()
    d.save(out)
    return out.getvalue()


# Matter types: pick the area, then the type.
MATTER_TYPES = {
    "immigration": {
        "label": "Immigration & asylum", "hint": "Visas, asylum, appeals, citizenship",
        "types": [
            ("Asylum claim", "Home Office"), ("Asylum appeal", "First-tier Tribunal (IAC)"),
            ("Human rights claim", "Home Office"), ("Human rights appeal", "First-tier Tribunal (IAC)"),
            ("Upper Tribunal appeal", "Upper Tribunal (IAC)"), ("Fresh claim", "Home Office"),
            ("Spouse / partner visa", "Home Office"), ("Family visa (child or parent)", "Home Office"),
            ("Visa extension", "Home Office"), ("Indefinite leave to remain", "Home Office"),
            ("Citizenship / naturalisation", "Home Office"), ("EU Settlement Scheme", "Home Office"),
            ("Visit visa", "Home Office"), ("Student visa", "Home Office"), ("Skilled worker visa", "Home Office"),
            ("Judicial review", "Upper Tribunal (IAC)"), ("Deportation", "Home Office"),
            ("Detention and bail", "First-tier Tribunal (IAC)"), ("Other immigration", ""),
        ]},
    "family": {
        "label": "Family", "hint": "Divorce, children, finances, protection",
        "types": [
            ("Divorce", "Family Court"), ("Financial remedy", "Family Court"), ("Child arrangements", "Family Court"),
            ("Prohibited steps / specific issue", "Family Court"), ("Non-molestation / occupation order", "Family Court"),
            ("Care proceedings", "Family Court"), ("Special guardianship / adoption", "Family Court"),
            ("Separation agreement", ""), ("Cohabitation dispute", "County Court"), ("Other family", "Family Court"),
        ]},
    "other": {
        "label": "Other", "hint": "Wills, probate, employment, civil",
        "types": [("Wills", ""), ("Probate", ""), ("Employment", "Employment Tribunal"),
                  ("Civil dispute", "County Court"), ("General advice", ""), ("Other", "")],
    },
}
FUNDING = ("Private: hourly rate", "Private: fixed fee", "Pro bono")


def funds_request_pdf(matter: dict, client: dict, amount_pence: int, reason: str, due: str | None, number: str) -> bytes:
    """Letter asking the client for money on account."""
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer
    from xml.sax.saxutils import escape as e
    f = firm()
    st = getSampleStyleSheet()
    buf = io.BytesIO()
    story = [Paragraph(e(f["firm_name"] or "Sony Law"), st["Title"])]
    if f["firm_address"]:
        story.append(Paragraph(e(f["firm_address"]).replace("\n", "<br/>"), st["Normal"]))
    story += [Spacer(1, 8 * mm), Paragraph(ukdate(date.today()), st["Normal"]), Spacer(1, 4 * mm),
              Paragraph(e(client["name"]) + (f"<br/>{e(client['address'])}" if client.get("address") else ""), st["Normal"]),
              Spacer(1, 6 * mm), Paragraph(f"<b>Request for payment on account: {e(number)}</b>", st["Heading3"]),
              Paragraph(f"Our ref: {e(matter['ref'])} · {e(matter['title'])}", st["Normal"]), Spacer(1, 4 * mm),
              Paragraph(f"Dear {e(client['name'])},", st["Normal"]), Spacer(1, 3 * mm),
              Paragraph(f"Please pay <b>{money(amount_pence)}</b> on account" + (f" for {e(reason)}" if reason else "") +
                        (f" by <b>{ukdate(date.fromisoformat(due))}</b>" if due else "") + ".", st["Normal"]),
              Spacer(1, 3 * mm),
              Paragraph("We will hold this money in our client account and use it only for your matter. "
                        "We will send you a bill before using any of it for our fees, and return anything not used.", st["Normal"])]
    if f["firm_bank"]:
        story += [Spacer(1, 3 * mm), Paragraph("Please pay by bank transfer to:<br/>" + e(f["firm_bank"]).replace("\n", "<br/>") +
                                               f"<br/>quoting <b>{e(matter['ref'])}</b>.", st["Normal"]),
                  Spacer(1, 2 * mm), Paragraph("<b>We will never email you to change our bank details.</b> If you receive such an "
                                               "email, call us on a number you already know before paying.", st["Normal"])]
    story += [Spacer(1, 6 * mm), Paragraph("Yours sincerely,", st["Normal"]), Spacer(1, 10 * mm),
              Paragraph(e(f["firm_name"] or "Sony Law"), st["Normal"])]
    SimpleDocTemplate(buf, pagesize=A4, title=f"Request for funds {number}").build(story)
    return buf.getvalue()
