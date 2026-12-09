"""Makes scanned PDFs and photos searchable (both bundle rule sets require
text-searchable bundles). Runs on the office server using Tesseract, so no
document leaves the building. If Tesseract isn't installed, it is skipped."""
import traceback
import io
import os
import shutil
import threading

from pypdf import PdfReader, PdfWriter

from . import db, crypto, bundles


def tesseract_cmd():
    p = os.environ.get("CASEBOOK_TESSERACT") or shutil.which("tesseract")
    import sys
    bundled = os.path.join(os.path.dirname(sys.executable), "tesseract", "tesseract.exe")
    if not p and getattr(sys, "frozen", False) and os.path.exists(bundled):
        return bundled
    win = r"C:\Program Files\Tesseract-OCR\tesseract.exe"
    if not p and os.path.exists(win):
        p = win
    return p


def available():
    return bool(tesseract_cmd())


def needs_ocr(pdf: bytes) -> bool:
    r = PdfReader(io.BytesIO(pdf))
    return any(len((p.extract_text() or "").strip()) < 25 for p in r.pages)


def make_searchable(pdf: bytes) -> bytes:
    import pypdfium2
    import pytesseract
    pytesseract.pytesseract.tesseract_cmd = tesseract_cmd()
    reader = PdfReader(io.BytesIO(pdf))
    doc = pypdfium2.PdfDocument(pdf)
    out = PdfWriter()
    for i, page in enumerate(reader.pages):
        if len((page.extract_text() or "").strip()) >= 25:
            out.add_page(page)        # already has text: keep as is
            continue
        img = doc[i].render(scale=200 / 72).to_pil()
        ocr_pdf = pytesseract.image_to_pdf_or_hocr(img, extension="pdf", config="--dpi 200")
        new = PdfReader(io.BytesIO(ocr_pdf)).pages[0]
        # keep the original page size
        new.scale_to(float(page.mediabox.width), float(page.mediabox.height))
        out.add_page(new)
    buf = io.BytesIO()
    out.write(buf)
    return buf.getvalue()


PENDING: set = set()      # documents waiting to be read; the case summary waits for these


def process(doc_id: int, scan: bool = False):
    from . import search, voice
    d = db.one("SELECT filename, mime FROM documents WHERE id=?", doc_id)
    if d and voice.is_audio(d["filename"], d["mime"]):
        if voice.available():
            voice.transcribe(doc_id)
        return
    try:
        _ocr(doc_id)
    finally:
        try:
            search.index_document(doc_id)   # make the words searchable (after OCR if it ran)
        except Exception:
            pass
        if scan:
            from . import benefits, casesummary, deadlines, payslips
            for step in (deadlines.scan,          # put any deadlines or hearings on the to-do list
                         benefits.scan,           # PIP and other benefits that change the income rule
                         payslips.scan,           # missing payslip months, Category A or B
                         casesummary.document_arrived):   # the case summary at the top of the matter
                try:
                    step(doc_id)
                except Exception:
                    traceback.print_exc()   # the log shows it; each check runs on its own so one failure doesn't stop the rest
        PENDING.discard(doc_id)


def _ocr(doc_id: int):
    d = db.one("SELECT * FROM documents WHERE id=?", doc_id)
    if not d or d.get("ocr_name") or not available():
        return
    try:
        data = crypto.load(d["stored_name"])
        pdf = bundles.to_pdf(data, d["filename"], d["mime"]) if not d["filename"].lower().endswith(
            (".doc", ".docx", ".odt", ".rtf", ".txt", ".eml", ".msg", ".xlsx", ".csv")) else None
        if pdf is None or not needs_ocr(pdf):
            db.run("UPDATE documents SET ocr_status='not needed' WHERE id=?", doc_id)
            return
        db.run("UPDATE documents SET ocr_status='working' WHERE id=?", doc_id)
        name = crypto.save(make_searchable(pdf))
        db.run("UPDATE documents SET ocr_name=?, ocr_status='done' WHERE id=?", name, doc_id)
    except Exception as e:  # never break an upload because OCR failed
        db.run("UPDATE documents SET ocr_status=? WHERE id=?", f"failed: {e}"[:200], doc_id)


_lock = threading.Lock()


def process_later(doc_ids, scan: bool = False):
    """scan=True: also look for deadlines (new emails and uploads, not imports or our own drafts)."""
    doc_ids = list(doc_ids)
    PENDING.update(doc_ids)

    def run():
        with _lock:               # one at a time so the office PC stays responsive
            for i in doc_ids:
                try:
                    process(i, scan)
                finally:
                    PENDING.discard(i)
    threading.Thread(target=run, daemon=True).start()
