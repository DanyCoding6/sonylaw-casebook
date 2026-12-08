"""Address lookup for address boxes: type part of an address, pick it from the list.

With an Ideal Postcodes key (Settings, admin) it finds full Royal Mail addresses as you type.
Searching is free; picking an address uses one lookup credit (about 4p).
Without a key it falls back to the free postcodes.io service, which completes the postcode only
(and shows the area so you can check it). Only the words typed into the box are sent, nothing else.
"""
import json
import re
import urllib.parse
import urllib.request

from . import db

IDEAL = "https://api.ideal-postcodes.co.uk/v1"
FREE = "https://api.postcodes.io"
# a UK postcode, whole or partly typed, at the end of the box: "AL1", "AL1 3", "AL1 3JS"
TAIL_PC = re.compile(r"(?:^|[\s,])([A-Z]{1,2}\d[A-Z\d]?(?:\s*\d[A-Z]{0,2})?)\s*$", re.I)


def _get(url, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, headers={"User-Agent": "Vellum", "Accept": "application/json",
                                                         **({"Content-Type": "application/json"} if data else {})})
    with urllib.request.urlopen(req, timeout=6) as r:
        return json.loads(r.read())


def _key():
    return (db.setting("address_api_key") or "").strip()


def _town(s):
    # Royal Mail post towns come in capitals: "ST. ALBANS" -> "St Albans", "STRATFORD-UPON-AVON" -> "Stratford-upon-Avon"
    s = (s or "").replace(".", "").strip()
    if not s.isupper():
        return s
    small = {"on", "upon", "le", "by", "the", "in", "under", "en", "de"}
    def word(w):
        parts = w.lower().split("-")
        return "-".join(p if (i and p in small) else p.capitalize() for i, p in enumerate(parts))
    return " ".join(word(w) for w in s.split())


def _pc(p):
    p = re.sub(r"\s+", "", (p or "").upper())
    return p[:-3] + " " + p[-3:] if len(p) > 4 else p


def suggest(q):
    q = (q or "").strip()
    key = _key()
    if key and len(q) >= 3:
        d = _get(f"{IDEAL}/autocomplete/addresses?" + urllib.parse.urlencode({"api_key": key, "query": q, "limit": 8}))
        hits = (d.get("result") or {}).get("hits") or []
        return {"full": True, "items": [{"id": str(h.get("udprn") or h.get("id")), "label": h.get("suggestion", "")} for h in hits if h.get("suggestion")]}
    m = TAIL_PC.search(q)
    if not m:
        return {"full": False, "items": []}
    part = re.sub(r"\s+", "", m.group(1).upper())
    found = (_get(f"{FREE}/postcodes/{urllib.parse.quote(part)}/autocomplete?limit=8").get("result") or [])
    if not found:
        return {"full": False, "items": []}
    info = {}
    for r in (_get(f"{FREE}/postcodes", {"postcodes": found}).get("result") or []):
        res = r.get("result") or {}
        area = "London" if res.get("region") == "London" else res.get("admin_district") or ""
        info[r.get("query")] = ", ".join(x for x in (area, res.get("admin_county")) if x)
    return {"full": False, "items": [{"id": pc, "label": pc, "hint": info.get(pc, "")} for pc in found]}


def pick(item_id, typed=""):
    """The full address for a chosen suggestion, as one line, plus its parts."""
    key = _key()
    if key and item_id.isdigit():
        r = (_get(f"{IDEAL}/udprn/{item_id}?" + urllib.parse.urlencode({"api_key": key})).get("result") or {})
        lines = [r.get(k) for k in ("line_1", "line_2", "line_3") if r.get(k)]
        town, pc = _town(r.get("post_town")), _pc(r.get("postcode"))
        return {"address": ", ".join(lines + [town]) + (" " + pc if pc else ""), "lines": lines, "town": town, "postcode": pc}
    # free postcode: keep what was typed before the postcode and add the tidy postcode
    pc = _pc(item_id)
    m = TAIL_PC.search(typed or "")
    before = (typed[:m.start(1)] if m else typed).rstrip(" ,")
    return {"address": (before + ", " if before else "") + pc, "lines": [], "town": "", "postcode": pc}
