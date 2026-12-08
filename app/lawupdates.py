"""Daily check, at about 4am UK time, for new immigration and family law material.

Reads only public sources and sends nothing about clients:
  * GOV.UK search API (UK Visas and Immigration guidance, Home Office policy,
    statements of changes to the Immigration Rules, family procedure updates)
  * Find Case Law atom feeds (Upper Tribunal IAC, Family Court, Family Division)

New items are listed on the Today page as "Law updates". Nothing is analysed in bulk:
Vellum only lists titles and links so a lawyer can open and read them.
"""
import datetime
import json
import re
import threading
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

from . import db

UA = "Vellum law-updates checker"
GOVUK = "https://www.gov.uk/api/search.json"
CASELAW = "https://caselaw.nationalarchives.gov.uk/atom.xml"



IMM_WORDS = re.compile(r"immigra|visa|asylum|refugee|nationality|citizenship|settlement|sponsor|biometric|evisa|e-visa|"
                       r"leave to remain|deport|removal|detention|human rights|brp|eu settlement|ilr|appendix|"
                       r"statement of changes|immigration rules|trafficking|modern slavery|country policy|cpin|ukvi", re.I)
FAM_WORDS = re.compile(r"family|child|divorce|dissolution|financial remed|domestic abuse|non-molestation|cafcass|"
                       r"adoption|care proceedings|practice direction|procedure rules|matrimonial|parental|"
                       r"special guardianship|legal aid|mediation|forced marriage|fgm", re.I)

NOT_OURS = re.compile(r"criminal|crime|prison|probation|sex offence|youth justice|magistrates", re.I)

# (label, GOV.UK search parameters, words a result must contain, or None to keep everything)
GOVUK_SEARCHES = [
    ("Immigration guidance", {"filter_organisations": "uk-visas-and-immigration"}, None),
    ("Home Office immigration", {"filter_organisations": "home-office"}, IMM_WORDS),
    ("Family law", {"filter_organisations": ["ministry-of-justice", "hm-courts-and-tribunals-service", "cafcass",
                                             "legal-aid-agency", "family-justice-council"]}, FAM_WORDS),
]
CASE_FEEDS = [
    ("Upper Tribunal (IAC)", "ukut/iac"),
    ("Family Court", "ewfc"),
    ("High Court (Family)", "ewhc/fam"),
]

SCHEMA = """
CREATE TABLE IF NOT EXISTS law_updates (
  id INTEGER PRIMARY KEY, source TEXT, kind TEXT, title TEXT, link TEXT UNIQUE,
  summary TEXT, published TEXT, found_at TEXT DEFAULT CURRENT_TIMESTAMP, seen INTEGER DEFAULT 0
);
"""


def init():
    with db.tx() as c:
        c.executescript(SCHEMA)


def _get(url, timeout=30):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json, application/atom+xml"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def govuk(params, since, words=None):
    q = {"order": "-public_timestamp", "count": "100",
         "fields": "title,link,public_timestamp,description,format",
         "filter_public_timestamp": f"from:{since}"}
    q.update(params)
    data = json.loads(_get(GOVUK + "?" + urllib.parse.urlencode(q, doseq=True)))
    out = []
    for r in data.get("results", []):
        link = r.get("link") or ""
        if link.startswith("/"):
            link = "https://www.gov.uk" + link
        if not link.startswith("https://"):
            continue
        blob = f"{r.get('title') or ''} {r.get('description') or ''}"
        if words and (not words.search(blob) or NOT_OURS.search(r.get("title") or "")):
            continue
        out.append({"title": (r.get("title") or "").strip(), "link": link,
                    "summary": (r.get("description") or "").strip()[:400],
                    "published": (r.get("public_timestamp") or "")[:10],
                    "kind": (r.get("format") or "").replace("_", " ")})
    return out


def caselaw(court):
    raw = _get(CASELAW + "?" + urllib.parse.urlencode({"court": court, "order": "-date", "per_page": "25"}))
    ns = {"a": "http://www.w3.org/2005/Atom"}
    root = ET.fromstring(raw)
    out = []
    for e in root.findall("a:entry", ns):
        title = (e.findtext("a:title", "", ns) or "").strip()
        link = ""
        for l in e.findall("a:link", ns):
            if l.get("rel") in (None, "alternate") and (l.get("type") in (None, "text/html")):
                link = l.get("href") or ""
                break
        if not link:
            link = (e.findtext("a:id", "", ns) or "")
        if not link.startswith("https://"):
            continue
        pub = (e.findtext("a:published", "", ns) or e.findtext("a:updated", "", ns) or "")[:10]
        out.append({"title": title, "link": link, "summary": "", "published": pub, "kind": "judgment"})
    return out


def check(days=7):
    """Fetch everything published in the last few days and store what is new. Returns count added."""
    since = (datetime.date.today() - datetime.timedelta(days=days)).isoformat()
    added, errors = 0, []
    batches = []
    for label, params, words in GOVUK_SEARCHES:
        try:
            batches.append((label, govuk(params, since, words)))
        except Exception as e:
            errors.append(f"{label}: {e}")
    for label, court in CASE_FEEDS:
        try:
            batches.append((label, [i for i in caselaw(court) if i["published"] >= since]))
        except Exception as e:
            errors.append(f"{label}: {e}")
    with db.tx() as c:
        for label, items in batches:
            for i in items:
                if not i["title"]:
                    continue
                cur = c.execute("INSERT OR IGNORE INTO law_updates(source, kind, title, link, summary, published) "
                                "VALUES (?,?,?,?,?,?)", (label, i["kind"], i["title"][:300], i["link"],
                                                         i["summary"], i["published"]))
                added += cur.rowcount
        c.execute("INSERT OR REPLACE INTO settings(key, value) VALUES ('law_updates_checked', ?)",
                  (datetime.datetime.now().isoformat(timespec="minutes"),))
        c.execute("INSERT OR REPLACE INTO settings(key, value) VALUES ('law_updates_errors', ?)",
                  ("; ".join(errors)[:1000],))
    db.audit("system", "law_updates", None, f"{added} new" + (f"; {len(errors)} source(s) failed" if errors else ""))
    return added, errors


def recent(limit=40):
    return db.rows("SELECT * FROM law_updates ORDER BY published DESC, id DESC LIMIT ?", limit)


def start_daily():
    """Check at about 4am UK time, and on start-up if the last check is over a day old."""
    def due():
        last = db.setting("law_updates_checked")
        if not last:
            return True
        try:
            age = datetime.datetime.now() - datetime.datetime.fromisoformat(last)
        except ValueError:
            return True
        now = datetime.datetime.now()
        return age > datetime.timedelta(hours=26) or (now.hour == 4 and age > datetime.timedelta(hours=3))

    def loop():
        time.sleep(60)
        while True:
            try:
                if due():
                    check(days=14 if not db.setting("law_updates_checked") else 7)
            except Exception as e:
                db.audit("system", "law_updates_failed", None, str(e)[:200])
            time.sleep(900)
    threading.Thread(target=loop, daemon=True).start()


FAM = ("family", "child", "cafcass", "divorce", "domestic", "financial remedy", "ewfc", "fam")
IMM = ("immigra", "visa", "asylum", "home office", "uk visas", "nationality", "citizenship", "settlement", "ukut", "iac", "deport", "refugee")


def context(area: str = "", days: int = 60, limit: int = 25) -> str:
    """Recent changes to the law and guidance, for the AI's instructions, so it knows what has moved lately."""
    since = (datetime.date.today() - datetime.timedelta(days=days)).isoformat()
    rows = db.rows("SELECT source, title, link, published FROM law_updates WHERE published>=? ORDER BY published DESC", since)
    words = FAM if area == "family" else IMM if area == "immigration" else FAM + IMM
    rows = [r for r in rows if any(w in (r["source"] + " " + r["title"]).lower() for w in words)][:limit]
    if not rows:
        return ""
    return ("\n\nRecent changes to law and guidance (from Vellum's daily check of GOV.UK and the National Archives). "
            "If any could affect this work, read it with web_fetch where available, or flag it with [CHECK: recent change]:\n" +
            "\n".join(f"- {r['published'][:10]} {r['title']} ({r['link']})" for r in rows))
