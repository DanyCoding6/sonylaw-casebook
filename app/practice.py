"""Day-to-day practice features: tasks and deadlines, time recording,
invoices, and Word letter templates."""
import io
import math
import re
from datetime import date

from . import db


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
    from . import billing
    return billing.next_number()


def money(p):
    return f"£{p / 100:,.2f}"


def invoice_pdf(inv: dict, matter: dict, client: dict, lines: list[dict] | None = None, draft: bool = False) -> bytes:
    """A bill or credit note. Lines come from the bill itself (fees, time and disbursements, each
    disbursement with or without VAT)."""
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle
    from xml.sax.saxutils import escape as e
    f = firm()
    st = getSampleStyleSheet()
    buf = io.BytesIO()
    credit = inv.get("kind") == "credit"
    lines = lines if lines is not None else (inv.get("lines") or [])
    story = [Paragraph(e(f["firm_name"] or ""), st["Title"])] if f["firm_name"] else []
    if f["firm_address"]:
        story.append(Paragraph(e(f["firm_address"]).replace("\n", "<br/>"), st["Normal"]))
    if f["firm_sra"]:
        story.append(Paragraph(f"Authorised and regulated by the Solicitors Regulation Authority, SRA number {e(f['firm_sra'])}", st["Normal"]))
    title = ("DRAFT BILL (not yet issued)" if draft else f"CREDIT NOTE {e(inv['number'])}" if credit else f"INVOICE {e(inv['number'])}")
    story += [Spacer(1, 8 * mm), Paragraph(f"<b>{title}</b>", st["Heading2"]),
              Paragraph(f"Date: {ukdate(date.fromisoformat(inv['issue_date']))}", st["Normal"]),
              Paragraph(f"To: {e(client['name'])}" + (f"<br/>{e(client['address'])}" if client.get("address") else ""), st["Normal"]),
              Paragraph(f"Our ref: {e(matter['ref'])} · {e(matter['title'])}", st["Normal"])]
    if credit and inv.get("original"):
        story.append(Paragraph(f"Against invoice {e(inv['original']['number'])} dated "
                               f"{ukdate(date.fromisoformat(inv['original']['issue_date']))}", st["Normal"]))
    story.append(Spacer(1, 6 * mm))
    by = any(l.get("who") for l in lines)      # who did the work, by initials, when the bill says
    rows = [["Date"] + (["By"] if by else []) + ["Description", "Units", "Amount"]]

    def units(l):
        # time lines keep "1h 12m"; bills show 6-minute units, as the firm records them
        m = re.match(r"(\d+)h (\d+)m", l.get("time") or "")
        return f"{math.ceil((int(m[1]) * 60 + int(m[2])) / 6)}" if m else ""

    def initials(n):
        return "".join(w[0] for w in (n or "").split()[:3]).upper()
    if credit:
        rows.append([""] + ([""] if by else []) + [Paragraph(e(inv.get("reason") or "Reduction"), st["Normal"]), "", ""])
    def ld(l):
        try:
            return date.fromisoformat(l["date"]).strftime("%d/%m/%Y") if l.get("date") else ""
        except ValueError:
            return l.get("date") or ""
    fee_lines = [l for l in lines if l.get("type", "fee") != "disb"]
    disb_lines = [l for l in lines if l.get("type") == "disb"]
    for l in fee_lines:
        rows.append([ld(l)] + ([initials(l.get("who"))] if by else []) + [Paragraph(e(l["description"]), st["Normal"]), units(l), money(l["amount"])])
    for l in disb_lines:
        rows.append([""] + ([""] if by else []) + [Paragraph(e(l["description"]) + (" (plus VAT)" if l.get("vat") else " (no VAT)"), st["Normal"]), "", money(l["amount"])])
    pad = [""] if by else []
    sign = -1 if credit else 1
    mv = lambda v: money(sign * v)
    if inv["net_pence"]:
        rows.append(["", *pad, "Professional fees", "", mv(inv["net_pence"])])
    vat_disb = inv.get("vat_disb_pence") or 0
    if vat_disb:
        rows.append(["", *pad, "Expenses we charge VAT on", "", mv(vat_disb)])
    if inv["vat_pence"]:
        rows.append(["", *pad, "VAT at 20%", "", mv(inv["vat_pence"])])
    if inv["disb_pence"] - vat_disb:
        rows.append(["", *pad, "Disbursements (no VAT)", "", mv(inv["disb_pence"] - vat_disb)])
    total = inv["net_pence"] + inv["vat_pence"] + inv["disb_pence"]
    rows.append(["", *pad, "TOTAL CREDITED" if credit else "TOTAL DUE", "", money(sign * total)])
    widths = [22 * mm, 12 * mm, 94 * mm, 17 * mm, 30 * mm] if by else [25 * mm, 103 * mm, 17 * mm, 30 * mm]
    t = Table(rows, colWidths=widths)
    t.setStyle(TableStyle([("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"), ("LINEBELOW", (0, 0), (-1, 0), 0.5, colors.grey),
                           ("ALIGN", (-1, 0), (-1, -1), "RIGHT"), ("ALIGN", (-2, 0), (-2, -1), "RIGHT"), ("VALIGN", (0, 0), (-1, -1), "TOP"),
                           ("FONTNAME", (0, -1), (-1, -1), "Helvetica-Bold"), ("LINEABOVE", (0, -1), (-1, -1), 0.5, colors.black)]))
    story.append(t)
    story.append(Spacer(1, 8 * mm))
    if f["firm_vat"]:
        story.append(Paragraph(f"VAT number: {e(f['firm_vat'])}", st["Normal"]))
    if f["firm_bank"] and not credit:
        story.append(Paragraph("Please pay by bank transfer to: " + e(f["firm_bank"]).replace("\n", "<br/>") +
                               f"<br/>Please quote {e(inv['number']) if not draft else 'the invoice number'}. We will never email you to change our bank details; "
                               "if you get such an email, call us before paying.", st["Normal"]))

    def watermark(c, d):
        if draft:
            c.saveState()
            c.setFont("Helvetica-Bold", 70)
            c.setFillColor(colors.Color(0.8, 0.1, 0.1, alpha=0.12))
            c.translate(A4[0] / 2, A4[1] / 2)
            c.rotate(40)
            c.drawCentredString(0, 0, "DRAFT")
            c.restoreState()
    SimpleDocTemplate(buf, pagesize=A4, title=("Draft bill" if draft else f"{'Credit note' if credit else 'Invoice'} {inv['number']}")
                      ).build(story, onFirstPage=watermark, onLaterPages=watermark)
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
    "dear": "Greeting (Dear Amina / Dear Sir or Madam)",
    "client_phone": "Client's phone", "client_passport": "Client's passport number", "client_language": "Client's language",
    "matter_type": "Type of matter", "opened": "Date the matter was opened", "fee_estimate": "Fee estimate given",
    "person_acting": "Person dealing with the matter", "person_acting_title": "Their job title",
    "person_responsible": "Person responsible (supervising)", "other_side": "Other side",
    "other_side_solicitor": "Other side's solicitor", "documents_needed": "Documents still needed from the client (a list)",
    "client_money_held": "Client money we hold", "amount_owed": "Amount the client owes us",
    "firm_address": "Firm's address", "firm_phone": "Firm's phone", "firm_email": "Firm's email",
    "firm_sra": "Firm's SRA number", "retention_years": "Years we keep closed files",
    "yours": "Sign-off (Yours sincerely / Yours faithfully)", "firm_regulated": "Line saying who regulates the firm",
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
        "firm_name": db.setting("firm_name", ""),
        # the person or organisation the letter is to (a card on the matter); the client if none chosen
        "recipient_name": (recipient or {}).get("name") or client.get("name") or "",
        "recipient_organisation": (recipient or {}).get("organisation") or "",
        "recipient_address": (recipient or {}).get("address") or client.get("address") or "",
        "recipient_email": (recipient or {}).get("email") or client.get("email") or "",
        "recipient_reference": (recipient or {}).get("matter_reference") or (recipient or {}).get("reference") or "",
        **_more_values(matter, client, recipient),
    }


def _more_values(matter: dict, client: dict, recipient: dict | None) -> dict:
    """The rest of the letter fields: people on the matter, money, what the client still has to send, the firm."""
    from . import accounts, clientcare
    mid = matter.get("id")
    cards = db.rows("""SELECT mc.role, mc.reference AS matter_reference, c.* FROM matter_cards mc JOIN cards c ON c.id=mc.card_id
                       WHERE mc.matter_id=? ORDER BY mc.id""", mid) if mid else []
    def card(*roles):
        return next((c for c in cards if (c["role"] or "").lower() in roles), None)
    other = card("other side")
    their_sol = card("other side's solicitor", "other side solicitor", "their solicitor")
    acting = matter.get("person_acting") or matter.get("person_responsible") or matter.get("fee_earner") or ""
    title = db.one("SELECT job_title FROM users WHERE name=?", acting) if acting else None
    if recipient:
        org = recipient.get("kind") == "organisation" or (recipient.get("organisation") and not recipient.get("name"))
        dear = "Dear Sir or Madam" if org or recipient.get("organisation") else f"Dear {recipient.get('name')}"
    else:
        dear = f"Dear {(client.get('name') or '').split(' ')[0]}".rstrip()
    try:
        needs = [n["item"] for n in clientcare.needs(mid, open_only=True)] if mid else []
    except Exception:
        needs = []
    if not needs and mid:
        try:
            needs = clientcare.usual_needs(matter)
        except Exception:
            needs = []
    summary = accounts.matter_summary(mid) if mid else {"client_money": 0, "owed": 0}
    def opened(s):
        try:
            return ukdate(date.fromisoformat((s or "")[:10])) if s else ""
        except ValueError:
            return ""
    return {
        "dear": dear, "client_phone": client.get("phone") or "", "client_passport": client.get("passport_no") or "",
        "client_language": client.get("language") or "", "matter_type": matter.get("matter_type") or matter.get("title") or "",
        "opened": opened(matter.get("created_at")),
        "fee_estimate": money(matter["fee_estimate_pence"]) if matter.get("fee_estimate_pence") else "",
        "person_acting": acting, "person_acting_title": (title or {}).get("job_title") or "",
        "person_responsible": matter.get("person_responsible") or matter.get("fee_earner") or "",
        "other_side": (other or {}).get("name") or "",
        "other_side_solicitor": " of ".join(x for x in ((their_sol or {}).get("name"), (their_sol or {}).get("organisation")) if x),
        "documents_needed": "\n".join("- " + n for n in needs),
        "client_money_held": money(summary["client_money"]), "amount_owed": money(max(0, summary["owed"])),
        "firm_address": db.setting("firm_address", ""), "firm_phone": db.setting("firm_phone", ""),
        "firm_email": db.setting("firm_email", ""), "firm_sra": db.setting("firm_sra", ""),
        "retention_years": db.setting("retention_years", "6") or "6",
        "yours": "Yours faithfully" if dear == "Dear Sir or Madam" else "Yours sincerely",
        "firm_regulated": (f"Authorised and regulated by the Solicitors Regulation Authority, SRA number {db.setting('firm_sra', '')}"
                           if db.setting("firm_sra", "") else ""),
    }


PLACEHOLDER = re.compile(r"\{\{\s*(\w+)\s*\}\}")


def _fill_paragraph(p, values):
    text = "".join(r.text for r in p.runs)
    if "{{" not in text:
        return
    new = PLACEHOLDER.sub(lambda m: values.get(m.group(1).lower(), m.group(0)), text)
    if new == text or not p.runs:
        return
    known = [m.group(1).lower() for m in PLACEHOLDER.finditer(text)]
    if all(k in values and not values[k] for k in known):
        # every field on this line is empty: a line that was only those fields (or "Your ref: {{...}}") goes
        bare = PLACEHOLDER.sub("", text).strip(" ·,-:\t")
        if len(bare) <= 20 and (not bare or text.strip().endswith("}}")):
            el = p._element
            parent = el.getparent()
            # a header, footer or table cell must keep at least one paragraph: empty it instead
            if parent is not None and len(parent.findall(el.tag)) > 1:
                parent.remove(el)
                return
            new = ""
    new = re.sub(r"( · )+$|^( · )+", "", new.strip()) if " · " in new else new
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
        "label": "Other", "hint": "General advice and anything else",
        "types": [("General advice", ""), ("Other", "")],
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
    story = [Paragraph(e(f["firm_name"] or ""), st["Title"])]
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
              Paragraph(e(f["firm_name"] or ""), st["Normal"])]
    SimpleDocTemplate(buf, pagesize=A4, title=f"Request for funds {number}").build(story)
    return buf.getvalue()
