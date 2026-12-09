"""Reuse earlier work: take part of a document from another matter (say, the suitability section of a cover letter
written for another client years ago), bring the law up to date and rewrite it for this client.

The earlier document is only read. Nothing is copied onto this matter except the new draft, which goes to Drafts
and waits in To check. The earlier client's details are hidden from the AI and kept out of the draft. Every rule the
earlier text relies on is checked against GOV.UK and legislation.gov.uk as in force on the planned application date
(or today), because paragraphs get replaced and renumbered.
"""
import datetime
import json
import re

from . import ai, assistant, casesummary, db

SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["found_part", "filename", "heading", "text", "law_changes", "tailored", "left_out", "to_check", "note"],
    "properties": {
        "found_part": {"type": "boolean", "description": "False if the earlier document has no such part."},
        "filename": {"type": "string", "description": "Short name for the new draft, without the earlier client's name."},
        "heading": {"type": "string"},
        "text": {"type": "string", "description": "The new section in simple Markdown, ready to go into this client's document."},
        "law_changes": {"type": "array", "items": {
            "type": "object", "additionalProperties": False, "required": ["before", "now", "source"],
            "properties": {"before": {"type": "string"}, "now": {"type": "string"}, "source": {"type": "string"}}}},
        "tailored": {"type": "array", "items": {
            "type": "object", "additionalProperties": False, "required": ["point", "from_file"],
            "properties": {"point": {"type": "string"}, "from_file": {"type": "string"}}}},
        "left_out": {"type": "array", "items": {"type": "string"}},
        "to_check": {"type": "array", "items": {"type": "string"}},
        "note": {"type": "string", "description": "Two or three plain sentences for the person who asked."},
    },
}

INSTRUCTION = """{who} wants to reuse earlier work from the firm's own files. The earlier document is in <earlier_document>.
It was written for a different client ([EARLIER_CLIENT_...] tags hide their details). This client's file is in <this_client_file>.

Take this part of the earlier document: {part}
{extra}
Write that part again for THIS client, as at {when}:
1. Law first. The earlier text may be years old. Use web_search on GOV.UK and legislation.gov.uk to check every rule,
   paragraph number, guidance and threshold it relies on, as in force on {when}. Rules get replaced and renumbered (for
   example, Part 9 grounds for refusal, and Appendix FM's own suitability paragraphs, were replaced by Part Suitability
   from 11 November 2025). Use the current wording and numbering. List each change in law_changes, with the GOV.UK page.
   If you can't confirm something, keep it and add [CHECK: ...] beside it and in to_check.
2. Facts from this file only. Use this client's own history, convictions, immigration breaches, debts, dates and
   circumstances from <this_client_file>. List each fact you used and the document it came from in tailored. Where the
   file doesn't say, write [CHECK: ...] rather than guess.
3. Don't copy blindly. Keep the earlier text's structure and good arguments where they still fit, drop what doesn't
   apply to this client or is outdated (say what in left_out), and add what this client's facts need.
4. Nothing of the earlier client: no names, dates, references, family details or facts. Never write an [EARLIER_...] tag.
5. Cite only real UK authorities and rules. Never invent a case: write [authority needed].
6. Match the earlier document's tone (it is the firm's own style). Plain British English.
If the earlier document has no such part, set found_part to false, leave text empty and say so in note."""


def _tags(client: dict, prefix: str) -> list:
    return [(real, tag.replace("[", "[" + prefix)) for real, tag in ai._pairs(client)]


def _hide(text: str, pairs: list) -> str:
    for real, tag in pairs:
        text = re.sub(r"(?<!\w)" + re.escape(real) + r"(?!\w)", tag, text, flags=re.I)
    return text


def _show(x, pairs: list):
    if isinstance(x, str):
        for real, tag in pairs:
            x = x.replace(tag, real)
        return x
    if isinstance(x, list):
        return [_show(i, pairs) for i in x]
    if isinstance(x, dict):
        return {k: _show(v, pairs) for k, v in x.items()}
    return x


def _blocks(payloads: list, pairs: list, wrap: str) -> list:
    """Document payloads as content, details hidden, wrapped in a named tag."""
    out = [{"type": "text", "text": f"<{wrap}>"}]
    for d in payloads:
        if d.get("text") is not None:
            out.append({"type": "text", "text": f"<document name=\"{_hide(d['filename'], pairs)}\">\n{_hide(d['text'], pairs)}\n</document>"})
        else:
            out += ai.doc_blocks([d], {})
    out.append({"type": "text", "text": f"</{wrap}>"})
    return out


def adapt(source_id: int, mid: int, part: str, extra: str, who: str, hidden: set = frozenset()) -> dict:
    if not ai.available():
        raise RuntimeError("AI is switched off on this server.")
    src = db.one("SELECT * FROM documents WHERE id=? AND deleted_at IS NULL", source_id)
    if not src:
        raise ValueError("That earlier document isn't on file (or was deleted).")
    if src["matter_id"] in hidden or mid in hidden:
        raise PermissionError("That matter is restricted to named people.")
    m = db.one("SELECT * FROM matters WHERE id=?", mid)
    if not m:
        raise ValueError("No such matter.")
    sm = db.one("SELECT m.*, c.name AS client FROM matters m JOIN clients c ON c.id=m.client_id WHERE m.id=?", src["matter_id"])
    client = db.one("SELECT * FROM clients WHERE id=?", m["client_id"]) or {}
    earlier = db.one("SELECT * FROM clients WHERE id=?", sm["client_id"]) or {}
    mine = _tags(client, "")
    theirs = [] if earlier.get("id") == client.get("id") else _tags(earlier, "EARLIER_")
    pairs = sorted(mine + theirs, key=lambda p: -len(p[0]))

    when = datetime.date.today()
    try:
        if m.get("apply_on"):
            when = max(when, datetime.date.fromisoformat(m["apply_on"][:10]))
    except ValueError:
        pass
    when_text = f"{when:%d %B %Y}" + (" (the planned application date)" if when > datetime.date.today() else " (today)")

    src_pay, _ = casesummary._payloads([src])
    docs = [d for d in casesummary._docs(mid) if d["id"] != source_id]
    mine_pay, cut = casesummary._payloads(docs, budget=300_000)
    record = casesummary.matter_record(mid) if casesummary.matter_record else ""
    s = casesummary.latest(mid)
    if s and s.get("data"):
        d = s["data"]
        record += "\n\nVellum's case summary of this file:\n" + json.dumps(
            {k: d.get(k) for k in ("route", "summary", "history", "current_status", "route_detail")}, ensure_ascii=False)

    content = _blocks(src_pay, pairs, "earlier_document")
    content += _blocks(mine_pay, pairs, "this_client_file")
    content.append({"type": "text", "text": _hide(record, pairs) + "\n\n" + INSTRUCTION.format(
        who=who, part=part.strip() or "the whole document", when=when_text,
        extra=f"Also: {extra.strip()}\n" if extra and extra.strip() else "")})

    from . import lawupdates, playbook
    house = playbook.text_for(m["area"], m.get("matter_type"), with_examples=False)
    system = (ai.GROUND_RULES + f"\n- Today is {datetime.date.today():%A %d %B %Y}." + _hide(house, pairs)
              + lawupdates.context(m["area"], days=400))
    model = ai.MODEL
    msg, searches = casesummary._call(model, system, content, True, schema=SCHEMA,
                                      note="\n\nCheck the current rules on GOV.UK and legislation.gov.uk before writing.")
    if msg.stop_reason == "refusal":
        raise RuntimeError("The AI declined to do this one. Please adapt it by hand.")
    if msg.stop_reason == "max_tokens":
        raise RuntimeError("That part was too long to rewrite in one go. Ask for a smaller part.")
    data = json.loads("".join(b.text for b in msg.content if getattr(b, "type", "") == "text"))
    data = _show(data, mine)
    cost = ai.cost_gbp(model, msg.usage, searches)

    # the earlier client must not appear in this client's draft
    leaks = []
    blob = json.dumps(data, ensure_ascii=False)
    for real, tag in theirs:
        if tag in blob or (len(real) >= 4 and re.search(r"(?<!\w)" + re.escape(real) + r"(?!\w)", blob, re.I)
                           and not any(real.lower() == r.lower() for r, _ in mine)):
            leaks.append(real)
    if leaks:
        data = _show(data, [(f"[CHECK: remove the earlier client's details]", t) for _, t in theirs])
        data["to_check"].insert(0, "The draft still mentions the earlier client's details. Remove them before using it.")

    db.audit(who, "earlier_work_read", sm["id"], f"document {source_id} read to reuse on {m['ref']} (not copied)")
    if not data.get("found_part"):
        db.audit(who, "earlier_work_reused", mid, f"nothing to reuse: {part[:80]} not in {sm['ref']} document {source_id} (£{cost:.2f})")
        return {"found": False, "note": data.get("note") or "That part isn't in the earlier document.", "cost": cost,
                "source": {"id": src["id"], "filename": src["filename"], "ref": sm["ref"]}}

    body = [f"# {data['heading']}", "", data["text"].strip(), "", "---", "",
            "## For checking (delete before use)", "",
            f"Adapted from the firm's earlier work on {sm['ref']} (\"{src['filename']}\"), for the law as at {when_text}."]
    if cut:
        body.append(f"Not read in full on this file: {', '.join(cut[:8])}.")
    if data["law_changes"]:
        body += ["", "**What changed in the law**", ""] + [f"- Before: {x['before']}. Now: {x['now']} ({x['source']})" for x in data["law_changes"]]
    if data["tailored"]:
        body += ["", "**This client's facts used**", ""] + [f"- {x['point']} ({x['from_file']})" for x in data["tailored"]]
    if data["left_out"]:
        body += ["", "**Left out of the earlier text**", ""] + [f"- {x}" for x in data["left_out"]]
    if data["to_check"]:
        body += ["", "**To check**", ""] + [f"- {x}" for x in data["to_check"]]
    fn = re.sub(r'[\\/:*?"<>|\r\n]+', " ", data.get("filename") or "Adapted section").strip()[:110] or "Adapted section"
    if not fn.lower().endswith(".docx"):
        fn += ".docx"
    r = assistant._store(mid, fn, assistant.md_to_docx("\n".join(body)),
                         "application/vnd.openxmlformats-officedocument.wordprocessingml.document", who, "Drafts")
    db.audit(who, "earlier_work_reused", mid, f"{fn} from {sm['ref']} document {source_id}: "
             f"{len(data['law_changes'])} change(s) in law, {len(data['to_check'])} to check (£{cost:.2f})")
    return {"found": True, "id": r["id"], "filename": fn, "matter_id": mid, "note": data["note"], "law_changes": data["law_changes"],
            "to_check": data["to_check"], "cost": cost, "source": {"id": src["id"], "filename": src["filename"], "ref": sm["ref"]}}
