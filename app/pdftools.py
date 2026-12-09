"""Everyday PDF jobs on a matter's documents: put several into one PDF, turn pages the right way up,
take pages out, and split pages off into a document of their own. Nothing leaves the server."""
import io
import threading

from pypdf import PdfReader, PdfWriter

# pdfium (used to draw pages as pictures) can only do one thing at a time in the whole server: two pages
# drawn at once (a client's browser asks for several) crashed the process. Everything that uses it goes
# through render() and page_total(), which take turns and close what they open.
PDFIUM = threading.Lock()


class PdfError(Exception):
    pass


def _reader(pdf: bytes) -> PdfReader:
    try:
        r = PdfReader(io.BytesIO(pdf))
        if r.is_encrypted:
            raise PdfError("This PDF has a password, so its pages can't be changed.")
        return r
    except PdfError:
        raise
    except Exception:
        raise PdfError("This file can't be opened as a PDF.")


def page_count(pdf: bytes) -> int:
    return len(_reader(pdf).pages)


def _pages(spec, n: int) -> list[int]:
    """Page numbers as people write them (1-based, "1-3, 7") to 0-based indexes, in order, no repeats."""
    if isinstance(spec, (list, tuple)):
        nums = [int(x) for x in spec]
    else:
        nums = []
        for part in str(spec or "").replace(" ", "").split(","):
            if not part:
                continue
            if "-" in part:
                a, b = part.split("-", 1)
                if not a.isdigit() or not b.isdigit() or int(a) > int(b):
                    raise PdfError(f'"{part}" isn\'t a page range. Write pages like 1-3, 7.')
                nums += range(int(a), int(b) + 1)
            elif part.isdigit():
                nums.append(int(part))
            else:
                raise PdfError(f'"{part}" isn\'t a page number. Write pages like 1-3, 7.')
    out = []
    for p in nums:
        if not 1 <= p <= n:
            raise PdfError(f"There is no page {p}: this document has {n} page{'' if n == 1 else 's'}.")
        if p - 1 not in out:
            out.append(p - 1)
    return out


def combine(parts: list[tuple[str, bytes]]) -> bytes:
    """One PDF from several, in the order given, with a bookmark at the start of each."""
    if len(parts) < 2:
        raise PdfError("Choose at least two documents to put together.")
    w = PdfWriter()
    for title, pdf in parts:
        start = len(w.pages)
        for pg in _reader(pdf).pages:
            w.add_page(pg)
        w.add_outline_item(title[:120], start)
    out = io.BytesIO()
    w.write(out)
    return out.getvalue()


def edit(pdf: bytes, rotate: dict | None = None, remove=None) -> bytes:
    """Turn pages (page number to 90, 180 or 270 degrees clockwise) and take pages out."""
    r = _reader(pdf)
    n = len(r.pages)
    gone = set(_pages(remove, n)) if remove else set()
    if len(gone) >= n:
        raise PdfError("That would take out every page. Delete the document instead.")
    turns = {}
    for k, deg in (rotate or {}).items():
        idx = _pages([int(k)], n)[0]
        deg = int(deg) % 360
        if deg not in (0, 90, 180, 270):
            raise PdfError("Pages turn by a quarter, a half or three quarters.")
        if deg:
            turns[idx] = deg
    if not gone and not turns:
        raise PdfError("Nothing to change: choose pages to turn or take out.")
    w = PdfWriter()
    for i, pg in enumerate(r.pages):
        if i in gone:
            continue
        if i in turns:
            pg.rotate(turns[i])
        w.add_page(pg)
    out = io.BytesIO()
    w.write(out)
    return out.getvalue()


def extract(pdf: bytes, pages) -> bytes:
    """The chosen pages, as a PDF of their own."""
    r = _reader(pdf)
    idx = _pages(pages, len(r.pages))
    if not idx:
        raise PdfError("Choose the pages to split off, for example 3-5.")
    w = PdfWriter()
    for i in idx:
        w.add_page(r.pages[i])
    out = io.BytesIO()
    w.write(out)
    return out.getvalue()


def page_total(pdf: bytes) -> int:
    import pypdfium2
    with PDFIUM:
        doc = pypdfium2.PdfDocument(pdf)
        try:
            return len(doc)
        finally:
            doc.close()


def render(pdf: bytes, n: int, scale: float | None = None, width: int | None = None, max_scale: float | None = None):
    """Page n (0-based) as a picture (PIL, RGB): at a scale, or a width in pixels (no larger than max_scale)."""
    import pypdfium2
    with PDFIUM:
        doc = pypdfium2.PdfDocument(pdf)
        try:
            if not 0 <= n < len(doc):
                raise PdfError("No such page")
            page = doc[n]
            try:
                s = scale or (width / max(page.get_width(), 1))
                if max_scale:
                    s = min(s, max_scale)
                bm = page.render(scale=s)
                try:
                    return bm.to_pil().convert("RGB")      # convert() copies, so the picture outlives the page
                finally:
                    bm.close()
            finally:
                page.close()
        finally:
            doc.close()


def thumb(pdf: bytes, n: int, width: int = 180) -> bytes:
    """A small picture of one page (0-based), to see which way up it is."""
    img = render(pdf, n, width=width)
    out = io.BytesIO()
    img.save(out, "PNG", optimize=True)
    return out.getvalue()
