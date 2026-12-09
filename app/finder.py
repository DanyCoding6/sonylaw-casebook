"""Search the person's own computer, not just Vellum: "find Amira's bank statement".

Vellum's server can't see a staff member's computer, so a small helper runs on each PC (vellum_finder.py, built as
VellumFinder.exe). The page asks Vellum here to turn the request into a search plan (which client, what kind of
document, words that mean the same thing), then asks the helper on that computer to run it. Files found stay on the
computer unless the person presses "Add to matter". Nothing about the computer's files is stored by Vellum.
"""
import re
from urllib.parse import urlsplit

from . import db, search

PORT = 8766
# the builds are published under the tag "latest" (as a pre-release, which /releases/latest/ never points at)
RELEASE_URL = "https://github.com/DanyCoding6/sonylaw-casebook/releases/download/latest/VellumFinder.exe"
DESKTOP_URL = "https://github.com/DanyCoding6/sonylaw-casebook/releases/download/latest/Vellum-Setup.exe"

BANKS = ["barclays", "hsbc", "lloyds", "natwest", "santander", "nationwide", "halifax", "monzo", "starling", "tsb",
         "revolut", "metro bank", "first direct", "virgin money", "co-op", "rbs", "bank of scotland", "chase", "kroo"]
IMAGES = [".jpg", ".jpeg", ".png", ".heic", ".gif", ".webp", ".tif", ".tiff", ".bmp"]

# what people call a document -> words its file or folder name (or its contents) is likely to contain
KINDS = [
    (["bank statements", "bank statement", "statements", "statement", "bank"], "bank statement", ["statement", "bank"] + BANKS),
    (["payslips", "payslip", "pay slips", "pay slip", "wage slips", "wage slip", "salary slips"], "payslip",
     ["payslip", "pay slip", "wage slip", "salary", "payroll", "pay advice"]),
    (["p60s", "p60"], "P60", ["p60"]), (["p45"], "P45", ["p45"]),
    (["sa302", "tax return", "tax calculation", "tax year overview"], "tax document", ["sa302", "tax return", "tax calculation", "tax year overview", "hmrc"]),
    (["passports", "passport"], "passport", ["passport"]),
    (["brp", "residence permit", "evisa", "e-visa", "share code"], "BRP or eVisa", ["brp", "residence permit", "evisa", "e visa", "share code"]),
    (["english test", "english certificate", "english language", "ielts", "selt", "languagecert"], "English test",
     ["ielts", "selt", "trinity", "gesel", "pte", "languagecert", "english", "toeic", "b1", "a2", "b2"]),
    (["marriage certificate", "nikah", "marriage"], "marriage certificate", ["marriage", "nikah"]),
    (["birth certificates", "birth certificate"], "birth certificate", ["birth"]),
    (["divorce", "final order", "decree absolute", "conditional order"], "divorce papers", ["divorce", "decree", "final order", "conditional order"]),
    (["tenancy agreement", "tenancy", "lease"], "tenancy", ["tenancy", "lease", "landlord", "ast"]),
    (["council tax"], "council tax", ["council tax"]),
    (["utility bills", "utility bill", "bills", "bill"], "bill", ["bill", "utility", "gas", "electric", "water", "council tax", "broadband"]),
    (["refusal letter", "refusal", "decision letter"], "refusal letter", ["refusal", "refused", "decision"]),
    (["grant letter", "grant"], "grant letter", ["grant", "approval", "decision"]),
    (["cover letter", "covering letter", "representations"], "cover letter", ["cover", "covering", "representations"]),
    (["witness statement"], "witness statement", ["witness", "statement", "ws"]),
    (["skeleton argument", "skeleton"], "skeleton argument", ["skeleton"]),
    (["tb certificate", "tb test"], "TB certificate", ["tb", "tuberculosis"]),
    (["employer letter", "employment letter", "contract of employment", "employment contract", "job letter"], "employment letter",
     ["employer", "employment", "contract", "job"]),
    (["medical report", "medical", "gp letter", "doctor"], "medical document", ["medical", "gp", "doctor", "hospital", "nhs", "psychiatric"]),
    (["court order", "order"], "court order", ["order"]),
    (["form e"], "Form E", ["form e"]),
    (["photos", "photo", "pictures", "picture"], "photo", []),
]
MONTHS = ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december"]
FILLER = set(search.FILLER) | {"computer", "pc", "laptop", "search", "look", "locate", "this", "everywhere", "somewhere", "drive",
                               "folder", "folders", "from", "their", "his", "her", "its", "copy", "copies", "latest", "recent",
                               "last", "new", "old", "and", "or", "any", "all", "had", "has", "saved", "put", "i", "we", "it"}


def _kind(q: str):
    """Longest phrase first, so 'witness statement' isn't read as a bank statement."""
    low = " " + re.sub(r"[^\w\s\-]", " ", q.lower()) + " "
    best = None
    for phrases, label, terms in KINDS:
        for p in phrases:
            if f" {p} " in low and (not best or len(p) > len(best[0])):
                best = (p, label, terms)
    if not best:
        return None, low
    return best, low.replace(f" {best[0]} ", " ", 1)


def roots() -> list[str]:
    return [ln.strip() for ln in (db.setting("finder_roots", "") or "").splitlines() if ln.strip()][:20]


def plan(q: str, matter_id: int | None = None, hidden: set = frozenset()) -> dict:
    q = (q or "").strip()[:200]
    kind, rest = _kind(q)
    words = [w for w in search._words(rest) if w not in FILLER and len(w) > 1]
    must, names, boost, label = [], [], [], []
    exts = IMAGES if kind and kind[1] == "photo" else []

    # which client? names typed, matched against Vellum's clients
    clients = db.rows("SELECT id, name FROM clients")
    if hidden:   # clients this person only has restricted matters for aren't named
        seen = {r["client_id"] for r in db.rows("SELECT id, client_id FROM matters") if r["id"] not in hidden}
        clients = [c for c in clients if c["id"] in seen]
    typed = [w for w in words if len(w) > 2 and any(w in c["name"].lower().split() for c in clients)]
    words = [w for w in words if w not in typed]
    add_to = None
    if typed:
        hits = [c for c in clients if all(t in c["name"].lower().split() for t in typed)]
        alts = list(typed)
        if len(hits) == 1:
            c = hits[0]
            parts = [p for p in re.findall(r"[a-zA-Z'\-]+", c["name"].lower()) if len(p) > 2]
            alts += [p for p in parts if p not in alts]
            refs = [r for r in db.rows("SELECT id, ref, status FROM matters WHERE client_id=? ORDER BY id DESC", c["id"]) if r["id"] not in hidden]
            alts += [r["ref"].lower() for r in refs if r.get("ref")]
            names = parts
            label.append(c["name"])
            open_ = [r for r in refs if r["status"] == "Open"]
            if len(open_) == 1:
                add_to = {"id": open_[0]["id"], "ref": open_[0]["ref"], "client": c["name"]}
        else:
            names = list(typed)
            label.append(" ".join(t.title() for t in typed))
        must.append(alts)
    elif matter_id:
        m = db.one("SELECT m.id, m.ref, c.name FROM matters m JOIN clients c ON c.id=m.client_id WHERE m.id=?", matter_id)
        if m:   # on a matter page: this client's files come first, but others still show
            names = [p for p in re.findall(r"[a-zA-Z'\-]+", m["name"].lower()) if len(p) > 2]
            boost += names + [m["ref"].lower()]

    if matter_id and not add_to:
        m = db.one("SELECT m.id, m.ref, c.name FROM matters m JOIN clients c ON c.id=m.client_id WHERE m.id=?", matter_id)
        if m:
            add_to = {"id": m["id"], "ref": m["ref"], "client": m["name"]}

    if kind:
        label.append(kind[1])
        if kind[2]:
            must.append(list(kind[2]))
    for w in words:
        if w in MONTHS:
            boost += [w, w[:3]]
            label.append(w.title())
        elif re.fullmatch(r"(19|20)\d\d", w):
            boost.append(w)
            label.append(w)
        else:
            must.append([w] + ([w[:-1]] if w.endswith("s") and len(w) > 4 else []))
            label.append(w)
    if not must:
        raise ValueError("Say what to look for, e.g. \"Amira's bank statement\" or \"Khan passport\".")
    return {"q": q, "must": must, "names": names, "boost": boost, "exts": exts, "roots": roots(), "limit": 40, "budget": 4,
            "label": " · ".join(label) or q, "add_to": add_to, "port": PORT}


def origins(base: str) -> list[str]:
    out = [base.rstrip("/")]
    for k in ("phone_url", "public_url"):
        v = (db.setting(k, "") or "").strip()
        if v.startswith("https://"):
            u = urlsplit(v)
            out.append(f"https://{u.netloc}")
    return list(dict.fromkeys(out))


def installer_cmd(base: str) -> str:
    """A double-click set-up for one person on one PC: no administrator needed."""
    base = base.rstrip("/")
    lines = ["@echo off",
             "echo Setting up Vellum computer search on this PC...",
             'set "DEST=%LOCALAPPDATA%\\Vellum"',
             'if not exist "%DEST%" mkdir "%DEST%"',
             'taskkill /im VellumFinder.exe /f >nul 2>&1',
             f'powershell -NoProfile -Command "Invoke-WebRequest -UseBasicParsing -Uri \'{base}/finder/VellumFinder.exe\' -OutFile \'%DEST%\\VellumFinder.exe\'"',
             'if errorlevel 1 (echo Could not download it from Vellum. Check this PC can open Vellum, then try again. & pause & exit /b 1)',
             '(']
    lines += [f"echo {o}" for o in origins(base)]
    lines += [') > "%DEST%\\finder-origins.txt"',
              'powershell -NoProfile -Command "$s=(New-Object -ComObject WScript.Shell).CreateShortcut([Environment]::GetFolderPath(\'Startup\')+\'\\Vellum computer search.lnk\'); $s.TargetPath=$env:LOCALAPPDATA+\'\\Vellum\\VellumFinder.exe\'; $s.Save()"',
              'start "" "%DEST%\\VellumFinder.exe"',
              "echo.",
              "echo Done. In Vellum, search for a file and choose 'Search this computer'.",
              "echo If the browser asks to let Vellum look at devices on this computer, press Allow.",
              "pause", ""]
    return "\r\n".join(lines)
