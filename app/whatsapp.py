"""WhatsApp chats saved to a matter.

On the phone: open the chat > ⋮ (or the contact's name on iPhone) > More > Export chat >
Include media, then email or save the file and drop it on the matter. Vellum accepts the
.zip (with photos, documents and voice notes) or just the .txt.

Vellum saves:
  * a readable PDF of the whole conversation, with dates and who said what (good for bundles)
  * the text itself, so every message can be found with Find anything and by the Assistant
  * each photo, document and voice note as its own document; voice notes are typed out
"""
import datetime
import io
import re
import zipfile

LINE_ANDROID = re.compile(r"^(\d{1,2}/\d{1,2}/\d{2,4}),? (\d{1,2}:\d{2}(?::\d{2})?(?:\s?[ap]\.?m\.?)?) - (.*)$", re.I)
LINE_IOS = re.compile(r"^‎?\[(\d{1,2}/\d{1,2}/\d{2,4}),? (\d{1,2}:\d{2}(?::\d{2})?(?:\s?[ap]\.?m\.?)?)\] (.*)$", re.I)
ATTACH = re.compile(r"<attached: ([^>]+)>|^‎?(.+\.\w{2,5}) \(file attached\)$", re.I)


def is_whatsapp(filename: str, data: bytes) -> bool:
    low = filename.lower()
    if low.endswith(".zip"):
        try:
            names = zipfile.ZipFile(io.BytesIO(data)).namelist()
        except zipfile.BadZipFile:
            return False
        return any(n.lower().endswith("_chat.txt") or ("whatsapp chat" in n.lower() and n.lower().endswith(".txt")) for n in names)
    if low.endswith(".txt"):
        head = data[:4000].decode("utf-8", "replace").lstrip("﻿").splitlines()[:8]
        return "whatsapp" in low or sum(bool(LINE_ANDROID.match(l) or LINE_IOS.match(l)) for l in head) >= 2
    return False


def unpack(filename: str, data: bytes):
    """Returns (chat text, [(media filename, bytes)])."""
    if not filename.lower().endswith(".zip"):
        return data.decode("utf-8", "replace").lstrip("﻿"), []
    z = zipfile.ZipFile(io.BytesIO(data))
    chat, media = "", []
    for info in z.infolist():
        if info.is_dir() or info.file_size > 100 * 1024 * 1024:
            continue
        name = info.filename.rsplit("/", 1)[-1]
        if name.startswith(".") or "__MACOSX" in info.filename:
            continue
        if name.lower().endswith(".txt") and (name.lower().endswith("_chat.txt") or "whatsapp chat" in name.lower()) and not chat:
            chat = z.read(info).decode("utf-8", "replace").lstrip("﻿")
        else:
            media.append((name, z.read(info)))
    return chat, media


def _when(d: str, t: str) -> str:
    t = t.replace(".", "").upper().replace(" ", " ")
    for fmt in ("%d/%m/%Y %H:%M", "%d/%m/%Y %H:%M:%S", "%d/%m/%y %H:%M", "%d/%m/%y %H:%M:%S",
                "%d/%m/%Y %I:%M %p", "%d/%m/%Y %I:%M:%S %p", "%d/%m/%y %I:%M %p", "%d/%m/%y %I:%M:%S %p"):
        try:
            return datetime.datetime.strptime(f"{d} {t}", fmt).isoformat(timespec="minutes")
        except ValueError:
            pass
    return f"{d} {t}"


def parse(text: str) -> list[dict]:
    msgs = []
    for raw in text.replace("\r\n", "\n").split("\n"):
        line = raw.replace("‎", "").replace(" ", " ")
        m = LINE_IOS.match(line) or LINE_ANDROID.match(line)
        if m:
            date, time_, rest = m.groups()
            who, sep, body = rest.partition(": ")
            if not sep:                          # system line, e.g. "Messages are end-to-end encrypted"
                who, body = "", rest
            att = ATTACH.search(body.strip())
            msgs.append({"when": _when(date, time_), "who": who.strip(), "text": body.strip(),
                         "attachment": (att.group(1) or att.group(2)).strip() if att else None})
        elif msgs and line.strip():
            msgs[-1]["text"] += "\n" + line
            att = ATTACH.search(line.strip())
            if att and not msgs[-1]["attachment"]:
                msgs[-1]["attachment"] = (att.group(1) or att.group(2)).strip()
    return msgs


def title_for(msgs: list[dict], filename: str) -> str:
    people = []
    for m in msgs:
        if m["who"] and m["who"] not in people:
            people.append(m["who"])
    name = re.sub(r"(?i)^whatsapp chat (with|-)\s*|\.(txt|zip)$", "", filename).strip() or ", ".join(people[:3])
    dates = [m["when"][:10] for m in msgs if re.match(r"\d{4}-", m["when"])]
    span = "" if not dates else f" ({dates[0]})" if dates[0] == dates[-1] else f" ({dates[0]} to {dates[-1]})"
    return f"WhatsApp chat - {name}{span}"[:150]


def as_text(msgs: list[dict], title: str) -> str:
    lines = [title, ""]
    for m in msgs:
        when = m["when"].replace("T", " ")
        lines.append(f"{when}  {m['who'] or '(WhatsApp)'}: {m['text']}")
    return "\n".join(lines)


def to_pdf(msgs: list[dict], title: str) -> bytes:
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    from reportlab.lib import colors
    from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer
    from xml.sax.saxutils import escape
    st = getSampleStyleSheet()
    meta = ParagraphStyle("meta", parent=st["Normal"], fontSize=8, textColor=colors.grey, spaceBefore=6)
    body = ParagraphStyle("body", parent=st["Normal"], fontSize=10, leading=13)
    day = None
    story = [Paragraph(escape(title), st["Heading2"]),
             Paragraph("Exported from WhatsApp and saved in Vellum. Times are as shown on the phone that exported the chat.", meta)]
    for m in msgs:
        d = m["when"][:10]
        if d != day:
            day = d
            story += [Spacer(1, 8), Paragraph(f"<b>{escape(d)}</b>", st["Normal"])]
        story.append(Paragraph(f"{escape(m['when'][11:16] if 'T' in m['when'] else m['when'])} · <b>{escape(m['who'] or 'WhatsApp')}</b>", meta))
        story.append(Paragraph(escape(m["text"]).replace("\n", "<br/>") or "&nbsp;", body))
    buf = io.BytesIO()
    SimpleDocTemplate(buf, pagesize=A4, title=title, leftMargin=50, rightMargin=50).build(story)
    return buf.getvalue()
