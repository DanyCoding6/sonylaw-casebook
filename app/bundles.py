"""Court/tribunal e-bundle builder.

Two numbering styles, following the published rules (checked Dec 2026):

* family  - FPR PD27A (new version in force 2 March 2026): sections lettered,
            pages numbered within each section (A1, A2 ... B1 ...), so later
            additions go at the end of a section without renumbering.
            Index is NOT paginated. Every section and document bookmarked.
* tribunal - UTIAC CE-File / e-bundle guidance (and FtT IAC practice):
            every page numbered in one ascending run that matches the PDF
            page number, index pages included. A1-style numbering is NOT
            allowed. Hyperlinked index, bookmarks, single PDF <= 50 MB.

OCR of scanned pages is not done yet (needs Tesseract) - see README.
"""
import io
import os
import shutil
import subprocess
import tempfile

from pypdf import PdfReader, PdfWriter, PageObject
from pypdf.generic import Fit
from pypdf.annotations import Link
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.pdfgen import canvas
from PIL import Image

PRESETS = {
    "family": {
        "label": "Family court",
        "numbering": "section",
        "sections": [
            ("A", "Preliminary documents"),
            ("B", "Applications and orders"),
            ("C", "Statements and affidavits"),
            ("D", "Expert reports"),
            ("E", "Other documents"),
        ],
        "page_limit": 350,
    },
    "tribunal": {
        "label": "Immigration tribunal",
        "numbering": "continuous",
        # Guess: the guidance does not fix an order; this is a common layout.
        "sections": [
            ("A", "Decision under appeal and grounds"),
            ("B", "Appellant's statements"),
            ("C", "Identity and relationship evidence"),
            ("D", "Other evidence"),
            ("E", "Country background evidence"),
        ],
        "page_limit": None,
        "size_limit_mb": 50,
    },
}

ROWS_PER_INDEX_PAGE = 30
W, H = A4


# ---------- converting uploads to PDF ----------

def to_pdf(data: bytes, filename: str, mime: str | None) -> bytes:
    name = filename.lower()
    if name.endswith(".pdf") or mime == "application/pdf":
        return data
    if name.endswith((".eml", ".msg")):
        from . import emails
        return emails.to_pdf(emails.parse_msg(data) if name.endswith(".msg") else emails.parse_eml(data))
    if name.endswith((".png", ".jpg", ".jpeg", ".gif", ".bmp", ".tif", ".tiff", ".webp", ".heic")):
        img = Image.open(io.BytesIO(data))
        img = img.convert("RGB")
        # keep within ~250 dpi on A4 to respect size guidance
        max_px = (2067, 2923)
        img.thumbnail(max_px)
        if img.width > img.height:          # landscape -> rotate 90 clockwise (UTIAC rule)
            img = img.rotate(-90, expand=True)
        out = io.BytesIO()
        img.save(out, "PDF", resolution=250)
        return out.getvalue()
    if name.endswith((".doc", ".docx", ".rtf")) and os.name == "nt":
        pdf = _word_to_pdf(data, os.path.splitext(name)[1])
        if pdf:
            return pdf
    if name.endswith((".doc", ".docx", ".odt", ".rtf", ".txt")) and shutil.which("soffice"):
        with tempfile.TemporaryDirectory() as d:
            src = os.path.join(d, "in" + os.path.splitext(name)[1])
            with open(src, "wb") as f:
                f.write(data)
            subprocess.run(["soffice", "--headless", "--convert-to", "pdf", "--outdir", d, src],
                           check=True, capture_output=True, timeout=120)
            with open(os.path.join(d, "in.pdf"), "rb") as f:
                return f.read()
    raise ValueError(f"Can't turn {filename} into PDF here. Open it in Word, save as PDF, and upload that.")


def _word_to_pdf(data: bytes, ext: str):
    """Use the copy of Microsoft Word already on the office PC."""
    try:
        import pythoncom
        import win32com.client
    except ImportError:
        return None
    pythoncom.CoInitialize()
    word = None
    try:
        with tempfile.TemporaryDirectory() as d:
            src, dst = os.path.join(d, "in" + ext), os.path.join(d, "out.pdf")
            with open(src, "wb") as f:
                f.write(data)
            word = win32com.client.DispatchEx("Word.Application")
            word.Visible = False
            word.DisplayAlerts = 0
            # Documents come from clients and email: never let their macros run (3 = force disable).
            # Word allows macros by default when another program opens a file, so this must be set first.
            word.AutomationSecurity = 3
            doc = word.Documents.Open(src, ReadOnly=True, AddToRecentFiles=False, ConfirmConversions=False)
            doc.SaveAs(dst, FileFormat=17)   # 17 = PDF
            doc.Close(False)
            with open(dst, "rb") as f:
                return f.read()
    except Exception:
        return None
    finally:
        if word is not None:
            try:
                word.Quit()
            except Exception:
                pass
        pythoncom.CoUninitialize()


def page_count(pdf: bytes) -> int:
    return len(PdfReader(io.BytesIO(pdf)).pages)


# ---------- building ----------

def _label(numbering, section_letter, n_in_section, absolute):
    return f"{section_letter}{n_in_section}" if numbering == "section" else str(absolute)


def build(title: str, subtitle: str, preset_key: str, sections: list[dict]) -> tuple[bytes, dict]:
    """sections: [{letter, title, items: [{label, date, pdf: bytes}]}]
    Returns (pdf_bytes, report)."""
    preset = PRESETS[preset_key]
    numbering = preset["numbering"]

    # Pass 1: index rows and page maths
    entries = []
    for s in sections:
        entries.append(("section", s))
        for it in s["items"]:
            entries.append(("doc", it, s))
    n_index_pages = max(1, -(-len(entries) // ROWS_PER_INDEX_PAGE))

    cursor = n_index_pages           # PDF page index where content starts
    abs_page = n_index_pages + 1     # continuous numbering counts index pages too
    labels = [None] * n_index_pages  # page labels for each PDF page
    if numbering == "continuous":
        labels = [str(i + 1) for i in range(n_index_pages)]
    else:
        labels = [f"Index {i + 1}" for i in range(n_index_pages)]

    plan = []
    for s in sections:
        in_sec = 1
        sec_start = cursor
        sec_first_label = None
        for it in s["items"]:
            n = page_count(it["pdf"])
            first = _label(numbering, s["letter"], in_sec, abs_page)
            last = _label(numbering, s["letter"], in_sec + n - 1, abs_page + n - 1)
            sec_first_label = sec_first_label or first
            plan.append({"section": s, "item": it, "start": cursor, "n": n, "first": first, "last": last})
            for k in range(n):
                labels.append(_label(numbering, s["letter"], in_sec + k, abs_page + k))
            cursor += n
            abs_page += n
            in_sec += n
        s["_start"] = sec_start if s["items"] else None
        s["_first"] = sec_first_label

    total_pages = cursor

    # Pass 2: draw index pages, remembering where each row sits for hyperlinks
    idx_buf = io.BytesIO()
    c = canvas.Canvas(idx_buf, pagesize=A4)
    link_boxes = []  # (index_page_no, rect, target_page)
    row_h = 7.5 * mm
    i = 0
    plan_iter = iter(plan)
    for page_no in range(n_index_pages):
        y = H - 25 * mm
        c.setFont("Helvetica-Bold", 14)
        c.drawString(20 * mm, y, title)
        y -= 7 * mm
        c.setFont("Helvetica", 11)
        c.drawString(20 * mm, y, subtitle + ("" if page_no == 0 else "  (index continued)"))
        y -= 10 * mm
        c.setFont("Helvetica-Bold", 11)
        c.drawString(20 * mm, y, "Document")
        c.drawString(140 * mm, y, "Date")
        c.drawRightString(190 * mm, y, "Pages")
        y -= 3 * mm
        c.line(20 * mm, y, 190 * mm, y)
        y -= 6 * mm
        for _ in range(ROWS_PER_INDEX_PAGE):
            if i >= len(entries):
                break
            e = entries[i]
            if e[0] == "section":
                s = e[1]
                c.setFont("Helvetica-Bold", 11)
                c.drawString(20 * mm, y, f"Section {s['letter']}: {s['title']}")
                if s["_start"] is not None:
                    link_boxes.append((page_no, (18 * mm, y - 2 * mm, 192 * mm, y + 5 * mm), s["_start"]))
            else:
                pl = next(plan_iter)
                c.setFont("Helvetica", 11)
                c.setFillColorRGB(0.05, 0.25, 0.6)
                c.drawString(25 * mm, y, (pl["item"]["label"] or "")[:70])
                c.setFillColorRGB(0, 0, 0)
                c.drawString(140 * mm, y, pl["item"].get("date") or "")
                rng = pl["first"] if pl["n"] == 1 else f"{pl['first']}-{pl['last']}"
                c.drawRightString(190 * mm, y, rng)
                link_boxes.append((page_no, (23 * mm, y - 2 * mm, 192 * mm, y + 5 * mm), pl["start"]))
            y -= row_h
            i += 1
        if numbering == "continuous":
            c.setFont("Helvetica", 10)
            c.drawCentredString(W / 2, 10 * mm, str(page_no + 1))
        c.showPage()
    c.save()

    writer = PdfWriter()
    for pg in PdfReader(io.BytesIO(idx_buf.getvalue())).pages:
        writer.add_page(pg)

    # Pass 3: append documents, stamping page numbers
    for pl in plan:
        reader = PdfReader(io.BytesIO(pl["item"]["pdf"]))
        for k, pg in enumerate(reader.pages):
            if pg.get("/Rotate"):
                pg.transfer_rotation_to_content()
            writer.add_page(pg)
            target = writer.pages[-1]
            _stamp(target, labels[pl["start"] + k])

    # Hyperlinks from index rows
    for page_no, rect, target in link_boxes:
        writer.add_annotation(page_number=page_no,
                              annotation=Link(rect=rect, target_page_index=target))

    # Bookmarks: index, sections, documents
    writer.add_outline_item("Index", 0)
    for s in sections:
        if s["_start"] is None:
            continue
        parent = writer.add_outline_item(f"{s['letter']}. {s['title']}", s["_start"])
        for pl in plan:
            if pl["section"] is s:
                rng = pl["first"] if pl["n"] == 1 else f"{pl['first']}-{pl['last']}"
                writer.add_outline_item(f"{pl['item']['label']} ({rng})", pl["start"], parent=parent,
                                        fit=Fit.xyz(zoom=1))

    # Page labels so the viewer's page box shows the bundle page number
    if numbering == "continuous":
        writer.set_page_label(0, total_pages - 1, style="/D", start=1)
    else:
        writer.set_page_label(0, n_index_pages - 1, style="/r", prefix="Index ", start=1)
        for s in sections:
            if s["_start"] is not None:
                n = sum(pl["n"] for pl in plan if pl["section"] is s)
                writer.set_page_label(s["_start"], s["_start"] + n - 1, style="/D",
                                      prefix=s["letter"], start=1)

    writer.page_mode = "/UseOutlines"
    # open at page 1, 100% zoom (both rule sets ask for 100% default view)
    from pypdf.generic import ArrayObject, NameObject, NullObject, NumberObject
    writer._root_object[NameObject("/OpenAction")] = ArrayObject([
        writer.pages[0].indirect_reference, NameObject("/XYZ"), NullObject(), NullObject(), NumberObject(1)])
    writer.add_metadata({"/Title": f"{title} - {subtitle}"})
    writer.compress_identical_objects()
    out = io.BytesIO()
    writer.write(out)
    pdf = out.getvalue()

    report = {"total_pages": total_pages, "index_pages": n_index_pages,
              "size_mb": round(len(pdf) / 1e6, 2), "warnings": []}
    content_pages = total_pages - n_index_pages
    if preset.get("page_limit") and content_pages > preset["page_limit"]:
        report["warnings"].append(
            f"Bundle is {content_pages} pages; PD27A limit is {preset['page_limit']} without the court's permission.")
    if preset.get("size_limit_mb") and report["size_mb"] > preset["size_limit_mb"]:
        report["warnings"].append(
            f"Bundle is {report['size_mb']} MB; the tribunal limit is {preset['size_limit_mb']} MB per PDF. Split it.")
    return pdf, report


def _stamp(page: PageObject, label: str):
    w = float(page.mediabox.width)
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=(w, float(page.mediabox.height)))
    c.setFont("Helvetica-Bold", 11)
    tw = c.stringWidth(label, "Helvetica-Bold", 11)
    c.setFillColorRGB(1, 1, 1)
    c.rect(w - 18 * mm - tw, 6 * mm, tw + 6 * mm, 7 * mm, fill=1, stroke=0)
    c.setFillColorRGB(0, 0, 0)
    c.drawRightString(w - 15 * mm, 8 * mm, label)
    c.save()
    page.merge_page(PdfReader(io.BytesIO(buf.getvalue())).pages[0])
