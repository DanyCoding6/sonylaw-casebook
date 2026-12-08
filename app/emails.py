"""Saving emails into a matter: drag an email from Outlook (.msg) or any
mail program (.eml) onto the matter's documents. Vellum reads the
sender, date, subject and text, and saves any attachments as their own
documents on the same matter."""
import email
import email.policy
import io
import re
from email.utils import parsedate_to_datetime


def _html_to_text(h: str) -> str:
    h = re.sub(r"(?is)<(script|style).*?</\1>", "", h)
    h = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</tr>", "\n", h)
    h = re.sub(r"<[^>]+>", "", h)
    import html
    return re.sub(r"\n{3,}", "\n\n", html.unescape(h)).strip()


def parse_eml(data: bytes) -> dict:
    m = email.message_from_bytes(data, policy=email.policy.default)
    body = m.get_body(preferencelist=("plain", "html"))
    text = ""
    if body is not None:
        text = body.get_content()
        if body.get_content_type() == "text/html":
            text = _html_to_text(text)
    atts = []
    for part in m.iter_attachments():
        name = part.get_filename()
        if name:
            atts.append((name, part.get_payload(decode=True) or b"", part.get_content_type()))
    date = ""
    try:
        date = parsedate_to_datetime(m["date"]).date().isoformat()
    except Exception:
        pass
    return {"from": str(m["from"] or ""), "to": str(m["to"] or ""), "subject": str(m["subject"] or ""),
            "date": date, "text": text, "attachments": atts}


def parse_msg(data: bytes) -> dict:
    """Outlook .msg files (no extra software needed)."""
    import olefile
    ole = olefile.OleFileIO(io.BytesIO(data))

    def s(prop, root=""):
        for suffix, enc in (("001F", "utf-16-le"), ("001E", "latin-1")):
            name = f"{root}__substg1.0_{prop}{suffix}"
            if ole.exists(name):
                return ole.openstream(name).read().decode(enc, "replace").rstrip("\x00")
        return ""

    headers = s("007D")
    date = ""
    m = re.search(r"^Date:\s*(.+)$", headers, re.M)
    if m:
        try:
            date = parsedate_to_datetime(m.group(1).strip()).date().isoformat()
        except Exception:
            pass
    text = s("1000")
    if not text and ole.exists("__substg1.0_10130102"):
        text = _html_to_text(ole.openstream("__substg1.0_10130102").read().decode("utf-8", "replace"))
    sender = s("0C1A")
    addr = s("5D01") or s("0C1F")
    atts = []
    for entry in ole.listdir(storages=True, streams=False):
        if len(entry) == 1 and entry[0].startswith("__attach_version1.0_"):
            root = entry[0] + "/"
            name = s("3707", root) or s("3704", root) or "attachment"
            if ole.exists(root + "__substg1.0_37010102"):
                atts.append((name, ole.openstream(root + "__substg1.0_37010102").read(), None))
    return {"from": f"{sender} <{addr}>" if addr else sender, "to": s("0E04"), "subject": s("0037"),
            "date": date, "text": text, "attachments": atts}


def eml_text(data: bytes) -> str:
    try:
        e = parse_eml(data)
        return f"From: {e['from']}\nTo: {e['to']}\nDate: {e['date']}\nSubject: {e['subject']}\n\n{e['text']}"
    except Exception:
        return ""


def to_pdf(e: dict) -> bytes:
    """A readable PDF copy of the email, so it can go straight into a bundle."""
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer
    from xml.sax.saxutils import escape
    st = getSampleStyleSheet()
    buf = io.BytesIO()
    story = [Paragraph(escape(e["subject"] or "(no subject)"), st["Heading2"])]
    for k in ("from", "to", "date"):
        if e.get(k):
            story.append(Paragraph(f"<b>{k.title()}:</b> {escape(e[k])}", st["Normal"]))
    if e["attachments"]:
        story.append(Paragraph("<b>Attachments:</b> " + escape(", ".join(a[0] for a in e["attachments"])), st["Normal"]))
    story.append(Spacer(1, 12))
    for para in (e["text"] or "").split("\n"):
        story.append(Paragraph(escape(para) or "&nbsp;", st["Normal"]))
    SimpleDocTemplate(buf, pagesize=A4, title=e["subject"] or "Email").build(story)
    return buf.getvalue()
