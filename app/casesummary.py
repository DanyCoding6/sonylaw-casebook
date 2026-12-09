"""The case summary at the top of every matter.

As soon as documents go onto a new matter, Vellum reads the whole file and writes: what the case is, the
client's immigration (or case) history, their position today, every key date (deadlines worked out from the
rules, e.g. an appeal or judicial review time limit, visa expiries, hearings), the options open to them with the
one that looks best, points worth checking, and what is missing for a full review. Key dates go on the to-do
list straight away, so a deadline is known on the day the papers arrive, not when someone gets round to them.

It runs once the documents have been read (after OCR), a minute or so after the last one arrives, so a file
dropped in as many documents is read in one go. It runs by itself for matters opened after this feature was
added, and for files taken over from another firm; staff can ask for it on any matter. Later documents don't
trigger a new summary unless five or more arrive (three on a file taken over); the summary says how many
documents have come in since, with a button to update it.

The client's details are hidden from the AI as for every other AI task. A solicitor checks it before relying on it.

Speed: while a person is waiting (a summary they asked for, or the first one on a new file) the AI writes at fast
speed where the firm allows it (Settings › AI), and each part of the summary appears on screen as soon as it is
written, so the overview is readable well before the last key date is done.

Keeping the cost down: an automatic update (not the first summary, and not one a person asked for) goes as a batch,
which costs half and comes back within the day (usually well within the hour); a person can still press Update now.
Automatic summaries wait while the firm's monthly AI budget is used up. A document whose words are exactly the same
as another one on the file is listed but not sent twice.
"""
import datetime
import hashlib
import json
import os
import threading
import time
import traceback

from . import ai, db, problems, search, voice

DELAY = 30                      # seconds after the last document is read (files dropped in together are read in one go)
REFRESH_AFTER = 5               # new documents that bring the summary up to date by itself
REFRESH_AFTER_TAKEOVER = 3
TEXT_BUDGET = 600_000           # characters of document text sent in one go (about 150,000 tokens)
BATCH_CHECK = 60                # seconds between checks on automatic updates sent as a batch
LIVE_EFFORT = "medium"          # someone is waiting: the model's own default amount of thinking
BATCH_EFFORT = "high"           # nobody is waiting (half-price queue): it can take longer over it
SAVE_EVERY = 1.5                # seconds between saving what has been written so far, for the screen
matter_record = None            # set by main: everything known about the matter apart from its documents

_pending: dict[int, float] = {}
_plock = threading.Lock()
_run_lock = threading.Lock()    # one summary at a time, so the office PC stays responsive

KINDS = ["deadline", "expiry", "hearing", "milestone", "missed"]
PROSPECTS = ["strong", "arguable", "weak", "unclear"]
ASK = ["client", "previous representatives", "Home Office", "tribunal or court", "other"]

SCHEMA = {"type": "object", "additionalProperties": False,
          "required": ["route", "points", "history", "current_status", "key_dates", "options", "recommended",
                       "worth_checking", "missing", "file_complete", "file_complete_note", "advice_date", "rule_changes", "route_detail", "type_check"],
          "properties": {
              "route": {"type": "string", "description": "One line: what kind of case this is and the stage it is at"},
              "points": {"type": "array", "items": {"type": "string"},
                         "description": "The main points at a glance: 4 to 8 short bullets, each one line"},
              "history": {"type": "array", "items": {"type": "object", "additionalProperties": False,
                                                      "required": ["date", "event", "source"],
                                                      "properties": {"date": {"type": "string"}, "event": {"type": "string"},
                                                                     "source": {"type": "string"}}}},
              "current_status": {"type": "string", "description": "One short sentence"},
              "key_dates": {"type": "array", "items": {"type": "object", "additionalProperties": False,
                            "required": ["date", "what", "kind", "how_worked_out", "source", "rule", "counted_from"],
                            "properties": {"date": {"type": "string", "description": "YYYY-MM-DD"},
                                           "what": {"type": "string"}, "kind": {"type": "string", "enum": KINDS},
                                           "how_worked_out": {"type": "string"}, "source": {"type": "string"},
                                           "rule": {"type": "string", "description": "a rule key from the list, or none"},
                                           "counted_from": {"type": "string", "description": "YYYY-MM-DD the rule counts from, or empty"}}}},
              "options": {"type": "array", "items": {"type": "object", "additionalProperties": False,
                          "required": ["title", "what_it_involves", "requirements", "deadline", "prospects", "risks"],
                          "properties": {"title": {"type": "string"}, "what_it_involves": {"type": "string"},
                                         "requirements": {"type": "string", "description": "Which requirements look met on the file and which don't"},
                                         "deadline": {"type": "string"}, "prospects": {"type": "string", "enum": PROSPECTS},
                                         "risks": {"type": "string"}}}},
              "recommended": {"type": "object", "additionalProperties": False, "required": ["option", "why"],
                              "properties": {"option": {"type": "string", "description": "The title of the option that looks best"},
                                             "why": {"type": "string"}}},
              "worth_checking": {"type": "array", "items": {"type": "object", "additionalProperties": False,
                                 "required": ["point", "why", "source"],
                                 "properties": {"point": {"type": "string"}, "why": {"type": "string"}, "source": {"type": "string"}}}},
              "missing": {"type": "array", "items": {"type": "object", "additionalProperties": False,
                          "required": ["item", "why", "ask"],
                          "properties": {"item": {"type": "string"}, "why": {"type": "string"}, "ask": {"type": "string", "enum": ASK}}}},
              "file_complete": {"type": "string", "enum": ["yes", "no", "unclear"]},
              "file_complete_note": {"type": "string"},
              "route_detail": {"type": "object", "additionalProperties": False, "required": ["route", "stage", "requirements", "basis"],
                               "properties": {"route": {"type": "string", "description": "The exact route and category, e.g. 'Appendix FM partner, 5-year route'"},
                                              "stage": {"type": "string", "description": "Where the client is on it and what the next application is"},
                                              "requirements": {"type": "array", "items": {"type": "string"}, "description": "The main requirements of that next application"},
                                              "basis": {"type": "string", "description": "What on the file shows this (grant letters, earlier forms, cover letters)"}}},
              "type_check": {"type": "object", "additionalProperties": False, "required": ["fits", "note"],
                             "properties": {"fits": {"type": "string", "enum": ["yes", "no", "unclear"]},
                                            "note": {"type": "string", "description": "If the matter type doesn't match the file, what the file shows instead"}}},
              "advice_date": {"type": "string", "description": "YYYY-MM-DD: the date the next application or appeal will be made, which the advice applies the rules for"},
              "rule_changes": {"type": "string", "description": "Changes to the rules between today and advice_date that affect this case, or empty"}}}

INSTRUCTION = """Review this whole file for the solicitor, as an experienced {area_word} solicitor would at the start of a case,
and fill in the case summary. The firm has just received these documents{takeover}. Use the matter record and every
document. Today is {today}.

- route: what kind of case it is and where it stands, in one line (e.g. "Spouse visa: client has overstayed since
  3 May 2026, nothing pending", "Asylum appeal: First-tier Tribunal hearing listed").
- points: the main points at a glance, for a solicitor who has 20 seconds. 4 to 8 bullets, each one line of under
  20 words, in plain words, no padding and nothing said twice. Cover, where they apply: {points_word}
  The detail behind each point goes in the sections below, not here.
- history: {history_word}, oldest first: {history_items}. Name the document each comes from in source.
- current_status: {status_word}
- route_detail: {route_word}
- type_check: compare the matter type and title in the matter record with what the documents show. If they don't
  match, set fits to no and say what the file shows instead (e.g. "Set up as a visa extension, but the cover letter
  and grant letters show 5 years completed on the partner route: this is a settlement (ILR) application").
- key_dates: EVERY date that matters from today on. Include dates the documents state (hearings, directions, decision
  deadlines, leave and visa expiry, passport or BRP expiry) AND dates that follow from the law even though nobody has
  written them down. {date_examples} Work them out from the rules in force today and say how in how_worked_out
  (e.g. "Decision sent 3 December 2026 + 14 days, client in the UK"). Use kind missed for a time limit that has
  already passed in the last 6 months (say whether it can still be done late, and how). Use kind milestone for
  dates that change the options (e.g. 10 years' continuous lawful residence, 20 years' residence, a child turning 7
  or 18, 5 years on a route). Where one of the rules below sets the date, give its key in rule and the date it
  counts from in counted_from; Vellum then counts it exactly. Otherwise rule is none and counted_from is empty.
  If the date is only approximate, give your best date and say so in how_worked_out.
- options: every realistic option open to the client now, including doing nothing where that matters (e.g. an
  extension application; a partner or parent route under Appendix FM; private life; a human rights claim;
  an appeal, administrative review, judicial review or fresh claim; for family cases, negotiation, mediation or
  an application to court). For each: what it involves, which requirements look met on the file and which don't,
  the deadline, prospects (strong / arguable / weak / unclear) and the risks and costs, each in a phrase or one
  short sentence.
- recommended: the option that looks best on the file and why, in one or two short sentences. This is a draft view for
  the solicitor, not advice to the client.
- worth_checking: points a busy solicitor could miss. For example: a sponsor receiving PIP, DLA, Carer's Allowance,
  Attendance Allowance or another benefit listed in Appendix FM E-ECP.3.3 / E-LTRP.3.3 (then the minimum income
  requirement doesn't apply and adequate maintenance applies instead); whether the financial requirement should be
  met under Category A or Category B (e.g. pay that varies month to month, or under 6 months with the employer, and
  what any employer letter or email says), and so whether 6 or 12 months of payslips are needed; other income or
  savings on file that could be relied on; a newer or better version of a document elsewhere on the file (e.g. a
  later English test certificate at a higher level sent in an email, a new passport) when an older one looks to be
  the one in use; evidence used in the client's earlier applications that can be reused (e.g. an English test
  accepted in an earlier successful application can usually be relied on again at that level even if it is more
  than 2 years old); figures or dates that don't match between documents; children whose best interests matter;
  time limits the previous representatives missed or got wrong; anything in a decision that looks wrong.
- missing: what isn't on file but is needed for a full review, e.g. the Home Office decisions and the applications
  they decided, appeal determinations, grants of leave, passports, BRP or eVisa details, previous representatives'
  attendance notes and letters, court orders. Say who to ask for each.
- file_complete: does this look like the whole file? Explain in file_complete_note in one sentence.
- advice_date and rule_changes: the advice must be for the rules that will apply when the next application or appeal
  is actually made. That is today unless the matter record gives a planned date, or the documents say when the client
  will apply (e.g. "I will submit in April"). Put that date in advice_date. If the Immigration Rules, fees, forms or
  guidance change between today and then (a statement of changes or new guidance coming into force before that date),
  apply the rules that will be in force on that date throughout (requirements, English level, financial threshold,
  evidence), and say in rule_changes what changes, when, and what it means for this client. If you can't confirm what
  will be in force then, say so with [CHECK: rules in force on <date>]. Leave rule_changes empty if nothing changes.
- The English language requirement (where the route has one): the level this route needs on the advice date, the
  evidence used before (on this file or the client's earlier matters), whether it can be reused, whether an exemption
  may apply (e.g. age, a physical or mental condition, or exceptional circumstances; check the route's rules), and if
  the earlier evidence isn't on file, say so and whether to ask the client for it or for a new test. Put this in
  worth_checking or missing as fits.

Keep every section short: phrases and short sentences, no padding, no repeating one section in another. Being brief
must not mean leaving anything out: every point above still gets its place.
Only state facts found in the material, naming the document. Where something is unclear, say so and add [CHECK].
Rules Vellum can count exactly:
{rules}"""

TAKEOVER_EXTRA = (" from the client's previous solicitors or advisers: this is a file the firm is taking over, so also "
                  "say what the previous representatives did, anything they left undone, and any time limit at risk")

AREA_TEXT = {
    "immigration": dict(
        area_word="UK immigration and asylum",
        history_word="the client's full immigration history",
        history_items=("each entry to the UK, visa or leave granted (type and dates), application made (type and date), "
                       "decision (date and outcome), appeal or review and its result, periods of overstaying, detention, "
                       "removal or deportation steps, and asylum or protection claims"),
        points_word=("the route and stage (e.g. Appendix FM partner 5-year or 10-year route, months completed); status today "
                     "and when leave ends; the next application and the earliest date it can go in; the nearest deadline; the "
                     "option that looks best; the biggest risk or gap (e.g. the financial requirement: Category A or B, or a "
                     "specified benefit so adequate maintenance applies instead; the English test level and whether earlier "
                     "evidence can be reused; a newer document elsewhere on file); what key evidence is missing; a matter type "
                     "that doesn't fit the file."),
        status_word=("the client's immigration status today in one short sentence (e.g. leave until a date; 3C leave "
                     "while an application or appeal is pending; overstayer since a date; appeal rights exhausted)."),
        route_word=("the exact route and category the client is on, worked out from grant letters, earlier application forms "
                    "and cover letters, and the next application on it. Routes that sound alike have different rules, so name "
                    "the category: e.g. Appendix FM partner 5-year route (FLR(M) grants, then settlement after 60 months, with "
                    "the financial, English, relationship and accommodation requirements) or the partner or parent 10-year route "
                    "(FLR(FP), extensions every 30 months, settlement after 120 months, different requirements); parent 5-year "
                    "vs 10-year; settlement on long residence (10 years' continuous lawful residence) vs settlement as a partner "
                    "vs other categories, each with its own requirements; private life. Count the months completed on the route "
                    "and say when the client can apply for the next stage. List the main requirements of that next application "
                    "(on the advice date) and what on the file shows the route in basis."),
        date_examples=("For example: an appeal, permission to appeal or administrative review deadline counted from a "
                       "decision; the judicial review time limit (promptly and in any event within 3 months of the "
                       "decision) where there is no right of appeal; the last day to apply before leave runs out (to keep "
                       "3C leave); the 14 days to apply after leave ends so that overstaying is disregarded.")),
    "family": dict(
        area_word="family law",
        history_word="the history of the relationship and the case",
        history_items=("marriage or cohabitation, separation, births, court applications, hearings, orders, "
                       "undertakings, MIAMs and mediation, police or social services involvement"),
        points_word=("the type of proceedings and the stage; what the client wants; the next hearing or step and its date; "
                     "the nearest deadline (e.g. in directions); the option that looks best; the biggest risk (e.g. safeguarding, "
                     "non-disclosure, delay); what key documents are missing; a matter type that doesn't fit the file."),
        status_word="where the case stands today in one short sentence (e.g. proceedings issued, next hearing, order in force).",
        route_word=("the type of proceedings and the stage (e.g. child arrangements under the Children Act 1989 s.8, at the "
                    "FHDRA stage; financial remedy at First Appointment), the next step and what it requires, and what on the "
                    "file shows this in basis."),
        date_examples=("For example: deadlines in court directions, the 20 weeks before a conditional order can be "
                       "applied for, the 6 weeks and 1 day before a final order, Form E exchange, appeal time limits, "
                       "and when an order ends.")),
}


def init():
    with db.tx() as c:
        c.execute("""CREATE TABLE IF NOT EXISTS case_summaries (
            id INTEGER PRIMARY KEY, matter_id INTEGER NOT NULL, status TEXT NOT NULL, trigger TEXT, started_by TEXT,
            created_at TEXT, finished_at TEXT, docs_count INTEGER, last_doc_id INTEGER, data TEXT, cost_gbp REAL,
            model TEXT, error TEXT, checked_by TEXT, checked_at TEXT, tasks_added INTEGER DEFAULT 0)""")
        cols = [r[1] for r in c.execute("PRAGMA table_info(matters)")]
        if "taken_over" not in cols:
            c.execute("ALTER TABLE matters ADD COLUMN taken_over INTEGER")
        if "apply_on" not in cols:      # the date the next application is planned to go in, if not straight away
            c.execute("ALTER TABLE matters ADD COLUMN apply_on TEXT")
        # an automatic update sent as a batch (half price, back within the day): its id, and what it was sent with
        scols = [r[1] for r in c.execute("PRAGMA table_info(case_summaries)")]
        for col in ("batch_id", "batch_meta", "progress"):
            if col not in scols:
                c.execute(f"ALTER TABLE case_summaries ADD COLUMN {col} TEXT")
        # summaries run by themselves only for matters opened from today; older ones have a button
        c.execute("INSERT OR IGNORE INTO settings(key, value) VALUES ('case_summary_since', ?)", (_now(),))
        c.execute("UPDATE case_summaries SET status='failed', error='Vellum restarted while this was being written. Try again.' "
                  "WHERE status='working' AND batch_id IS NULL")     # a batch carries on: it is collected after the restart
    if not os.environ.get("CASEBOOK_NO_AUTOSUMMARY"):
        threading.Thread(target=_worker, daemon=True).start()


def _now() -> str:
    return datetime.datetime.now().isoformat(timespec="seconds")


# ---------- which documents and matters ----------

def _usable(d: dict) -> bool:
    by = d.get("uploaded_by") or ""
    return not d.get("deleted_at") and not ai.ai_made(by) \
        and not voice.is_audio(d["filename"], d.get("mime"))


def _docs(mid: int) -> list[dict]:
    return [d for d in db.rows("SELECT * FROM documents WHERE matter_id=? AND deleted_at IS NULL ORDER BY uploaded_at, id", mid)
            if _usable(d)]


def new_client(m: dict) -> bool:
    """No earlier matter for this client: likely a new instruction or a file taken over."""
    return not db.one("SELECT 1 FROM matters WHERE client_id=? AND id<>? AND created_at<=?", m["client_id"], m["id"], m["created_at"])


def automatic(m: dict) -> bool:
    if not m or m.get("status") != "Open" or not ai.available() or db.setting("case_summary_auto", "1") != "1":
        return False
    return (m.get("created_at") or "") >= db.setting("case_summary_since", "9999")[:19].replace("T", " ") \
        or (m.get("created_at") or "").replace(" ", "T") >= db.setting("case_summary_since", "9999") \
        or m.get("taken_over") == 1


def latest(mid: int) -> dict | None:
    s = db.one("SELECT * FROM case_summaries WHERE matter_id=? ORDER BY id DESC LIMIT 1", mid)
    if not s:
        return None
    if s["status"] != "done":
        last_done = db.one("SELECT * FROM case_summaries WHERE matter_id=? AND status='done' ORDER BY id DESC LIMIT 1", mid)
        if last_done:
            last_done["now"] = {"status": s["status"], "error": s["error"], "id": s["id"], "started_by": s["started_by"],
                                "queued": bool(s.get("batch_id")) and s["status"] == "working"}
            s = last_done
    s["data"] = json.loads(s["data"]) if s.get("data") else None
    s["new_docs"] = len([d for d in _docs(mid) if d["id"] > (s["last_doc_id"] or 0)]) if s["status"] == "done" else 0
    return s


def view(mid: int) -> dict:
    m = db.one("SELECT * FROM matters WHERE id=?", mid)
    s = latest(mid)
    nc = new_client(m)
    return {"summary": s, "docs": len(_docs(mid)), "ai": ai.available(), "taken_over": m.get("taken_over"),
            "new_client": nc, "automatic": automatic(m), "live": live(m),
            "ask_takeover": nc and m.get("taken_over") is None and m.get("status") == "Open" and not s}


def live(m: dict) -> dict | None:
    """The summary being written now: what stage it is at, and the parts already finished."""
    w = db.one("SELECT id, created_at, progress FROM case_summaries WHERE matter_id=? AND status='working' AND batch_id IS NULL "
               "ORDER BY id DESC LIMIT 1", m["id"])
    if not w:
        return None
    p = json.loads(w["progress"]) if w.get("progress") else {}
    client = db.one("SELECT * FROM clients WHERE id=?", m["client_id"]) or {}
    try:
        secs = int((datetime.datetime.now() - datetime.datetime.fromisoformat(w["created_at"])).total_seconds())
    except (TypeError, ValueError):
        secs = 0
    return {"stage": p.get("stage") or "reading", "data": _restore(ai.partial_json(p.get("text") or ""), client),
            "seconds": max(0, secs)}


# ---------- when it runs ----------

def document_arrived(doc_id: int):
    """Called once a new document has been read. Schedules a summary if the matter needs one."""
    d = db.one("SELECT * FROM documents WHERE id=?", doc_id)
    if not d or not _usable(d):
        return
    m = db.one("SELECT * FROM matters WHERE id=?", d["matter_id"])
    if not automatic(m):
        return
    s = latest(m["id"])
    if s and s.get("now", {}).get("status") == "working" or (s and s["status"] == "working"):
        schedule(m["id"])          # more arrived while it was being written: bring it up to date afterwards
        return
    if s and s["status"] == "failed" and not s.get("data"):
        return
    if s and s["status"] == "done" and s["new_docs"] < _refresh_after(m):
        return
    schedule(m["id"])


def _refresh_after(m: dict) -> int:
    return REFRESH_AFTER_TAKEOVER if m.get("taken_over") == 1 else REFRESH_AFTER


def _wanted(m: dict) -> bool:
    """Is an automatic summary worth writing now? Yes if there is none yet, or enough new documents have come in since
    the last one. (Documents that arrive while one is being written are counted towards the next update, not sent
    straight back for a whole new reading of the file.)"""
    s = latest(m["id"])
    if not s:
        return True
    if s["status"] != "done":
        return False
    return s["new_docs"] >= _refresh_after(m)


def schedule(mid: int, delay: float = DELAY):
    with _plock:
        _pending[mid] = time.time() + delay


def _busy(mid: int) -> bool:
    from . import ocr
    ids = list(ocr.PENDING)
    if not ids:
        return False
    return bool(db.one(f"SELECT 1 FROM documents WHERE matter_id=? AND id IN ({','.join('?' * len(ids))})", mid, *ids))


def _worker():
    checked = 0.0
    while True:
        time.sleep(10)
        try:
            now = time.time()
            if now - checked >= BATCH_CHECK:
                checked = now
                try:
                    collect_batches()
                except Exception:
                    traceback.print_exc()
            with _plock:
                due = [mid for mid, t in _pending.items() if t <= now]
            for mid in due:
                if _busy(mid) or db.one("SELECT 1 FROM case_summaries WHERE matter_id=? AND status='working'", mid):
                    schedule(mid, 30)
                    continue
                with _plock:
                    _pending.pop(mid, None)
                auto_start(mid)
        except Exception:
            traceback.print_exc()


def auto_start(mid: int) -> int | None:
    """Start an automatic summary if the matter still needs one and the monthly AI budget allows."""
    m = db.one("SELECT * FROM matters WHERE id=?", mid)
    if not automatic(m) or not _wanted(m) or not ai.automatic_ok("Case summary"):
        return None
    return start(mid, "auto", "Vellum")


def _batch_ok(trigger: str, mid: int) -> bool:
    """An automatic update of a summary that already exists can wait for the half-price batch queue."""
    return trigger == "auto" and db.setting("case_summary_batch", "1") == "1" \
        and bool(db.one("SELECT 1 FROM case_summaries WHERE matter_id=? AND status='done'", mid))


def start(mid: int, trigger: str, who: str, wait: bool = False) -> int:
    if not ai.available():
        raise RuntimeError("AI is switched off: no ANTHROPIC_API_KEY set on the server.")
    if not _docs(mid):
        raise ValueError("Add some documents first: the summary is written from the file.")
    w = db.one("SELECT id, batch_id FROM case_summaries WHERE matter_id=? AND status='working'", mid)
    if w and not (w["batch_id"] and trigger != "auto"):
        return w["id"]
    if w:
        # an automatic update is waiting in the batch queue, and a person wants it now: write it straight away instead
        _cancel_batch(w["batch_id"])
        db.run("UPDATE case_summaries SET batch_id=NULL, batch_meta=NULL, trigger=?, started_by=?, created_at=? WHERE id=?",
               trigger, who, _now(), w["id"])
        sid = w["id"]
    else:
        sid = db.run("INSERT INTO case_summaries(matter_id, status, trigger, started_by, created_at) VALUES (?,?,?,?,?)",
                     mid, "working", trigger, who, _now())
    batch = _batch_ok(trigger, mid)
    if wait:
        _run(sid, mid, batch)
    else:
        threading.Thread(target=_run, args=(sid, mid, batch), daemon=True).start()
    return sid


# ---------- writing it ----------

def _payloads(docs: list[dict], budget: int = TEXT_BUDGET) -> tuple[list[dict], list[str]]:
    from . import crypto
    texts, out, notes, scans = {}, [], [], 0
    seen: dict[str, str] = {}      # the same words (or the same scan) filed twice, e.g. one attachment on several emails
    for d in docs:
        texts[d["id"]] = search.extract_text(d) or ""
    key = lambda t: hashlib.sha256(" ".join(t.split()).encode()).hexdigest()
    total = sum(len(t) for t in {key(t): t for t in texts.values()}.values())
    cap = None
    if total > budget:   # share the budget out, so one huge bundle doesn't crowd out the letters
        cap = max(6000, budget // max(1, len(docs)))
    for d in docs:
        t = texts[d["id"]]
        label = f"{d['filename']} (added {str(d.get('uploaded_at') or '')[:10]})"
        if len(t.strip()) >= 40:
            k = key(t)
            if k in seen:
                out.append({"filename": label, "text": f"(Word for word the same as {seen[k]}, given above.)"})
                continue
            seen[k] = label
            if cap and len(t) > cap:
                t = t[:cap] + "\n[... the rest of this long document was not read for the summary]"
                notes.append(d["filename"])
            out.append({"filename": label, "text": t})
            continue
        low, mime = d["filename"].lower(), d.get("mime") or ""
        picture = mime.startswith("image/") and mime != "image/svg+xml"
        if scans < 8 and (d.get("size") or 0) < (6_000_000 if low.endswith(".pdf") else 25_000_000) and (low.endswith(".pdf") or picture):
            try:
                data = crypto.load(d.get("ocr_name") or d["stored_name"])
                k = hashlib.sha256(data).hexdigest()
                if k in seen:
                    out.append({"filename": label, "text": f"(The same file as {seen[k]}, given above.)"})
                    continue
                seen[k] = label
                out.append({"filename": label, "pdf": data} if low.endswith(".pdf") else {"filename": label, "image": (data, mime)})
                scans += 1
                continue
            except Exception:
                pass
        out.append({"filename": label, "text": "(Vellum couldn't read the words in this document.)"})
    return out, notes


def _restore(x, client):
    if isinstance(x, str):
        return ai.restore(x, client)
    if isinstance(x, list):
        return [_restore(i, client) for i in x]
    if isinstance(x, dict):
        return {k: _restore(v, client) for k, v in x.items()}
    return x


def _run(sid: int, mid: int, batch: bool = False):
    with _run_lock:
        _guarded(sid, lambda: _write(sid, mid, batch))


def _guarded(sid: int, job):
    """Run one piece of summary work; if it fails, the summary says why (in plain words)."""
    try:
        s = db.one("SELECT status FROM case_summaries WHERE id=?", sid)
        if s and s["status"] != "working":
            return                  # already finished (an update was collected while this waited its turn)
        job()
    except Exception as e:
        if not isinstance(e, (RuntimeError, ValueError)):
            traceback.print_exc()
        msg = str(e) if isinstance(e, (RuntimeError, ValueError)) else problems.background("Case summary", e)
        db.run("UPDATE case_summaries SET status='failed', error=?, finished_at=?, batch_id=NULL, progress=NULL WHERE id=?", msg[:400], _now(), sid)


def _write(sid: int, mid: int, batch: bool = False):
    from . import benefits, lawupdates, playbook, workflows
    m = db.one("SELECT * FROM matters WHERE id=?", mid)
    client = db.one("SELECT * FROM clients WHERE id=?", m["client_id"]) or {}
    docs = _docs(mid)
    payloads, cut = _payloads(docs)
    area = m["area"] if m["area"] in AREA_TEXT else "immigration"
    rules = "\n".join(f"- {r['key']}: {r['label']} (counts from: {r['start'].lower()})" for r in workflows.rules_for(area)
                      if not r["key"].startswith("custom") and not r.get("start2"))
    takeover = m.get("taken_over") == 1 or (m.get("taken_over") is None and new_client(m))
    instruction = INSTRUCTION.format(today=f"{datetime.date.today():%A %d %B %Y}", rules=rules,
                                     takeover=TAKEOVER_EXTRA if m.get("taken_over") == 1 else
                                     (" (it may be a file taken over from previous representatives: if so, also say what they did "
                                      "and anything they left undone)" if takeover else ""), **AREA_TEXT[area])
    record = matter_record(mid) if matter_record else ""
    from . import payslips
    try:
        payslips.backfill(mid)
        payslips.check(mid)
    except Exception:
        traceback.print_exc()
    record += _earlier(m)
    fl = benefits.flags(mid)
    if fl:
        record += "\nVellum's word search found these on the file: " + "; ".join(
            f"{f['title']} ({', '.join(s['filename'] for s in f['sources'])})" for f in fl)
    content = ai.doc_blocks(payloads, client)
    content.append({"type": "text", "text": ai.redact(record, client) + "\n\n" + instruction})
    house = playbook.text_for(m["area"], m.get("matter_type"), with_examples=False)
    system = (ai.GROUND_RULES + f"\n- Today is {datetime.date.today():%A %d %B %Y}." + ai.redact(house, client)
              + lawupdates.context(m["area"], days=240))
    model = ai.MODEL
    later = False
    try:
        later = bool(m.get("apply_on")) and datetime.date.fromisoformat(m["apply_on"][:10]) > datetime.date.today() + datetime.timedelta(days=14)
    except ValueError:
        pass
    meta = {"docs": len(docs), "last_doc_id": max(d["id"] for d in docs), "cut": cut}
    if batch and not later:
        try:
            _send_batch(sid, model, system, content, meta)
            return
        except Exception:
            traceback.print_exc()   # the batch queue couldn't take it: write it the ordinary way
    msg, cost = _call(model, system, content, later, progress=_progress(sid))
    _finish(sid, m, client, meta, msg, cost)


def _progress(sid: int):
    """Saves the stage and the text written so far every SAVE_EVERY seconds, so the screen can show each part
    of the summary as soon as it is finished."""
    st = {"stage": "reading", "parts": [], "saved": 0.0}

    def save():
        st["saved"] = time.time()
        db.run("UPDATE case_summaries SET progress=? WHERE id=? AND status='working'",
               json.dumps({"stage": st["stage"], "text": "".join(st["parts"])}), sid)

    def on_event(ev):
        kind = getattr(ev, "type", "")
        if kind == "message_start":
            st["parts"] = []            # a fresh answer (after a pause in the searching, or at normal speed after fast)
        elif kind == "content_block_start":
            stage = {"server_tool_use": "searching", "text": "writing"}.get(getattr(ev.content_block, "type", ""), "")
            if stage and stage != st["stage"]:
                st["stage"] = stage
                save()
        elif kind == "text":
            st["parts"].append(ev.text)
            if time.time() - st["saved"] >= SAVE_EVERY:
                save()
    save()
    return on_event


def _finish(sid: int, m: dict, client: dict, meta: dict, msg, cost: float):
    """The AI's answer: check it came back whole, put the client's details back, add the key dates, save it."""
    if msg.stop_reason == "refusal":
        raise RuntimeError("The AI declined to summarise this file. Please review it by hand.")
    if msg.stop_reason == "max_tokens":
        raise RuntimeError("The file was too long to summarise in one go. Try again, or ask for a summary of part of it.")
    data = json.loads("".join(b.text for b in msg.content if getattr(b, "type", "") == "text"))
    data = _restore(data, client)
    data["not_fully_read"] = meta["cut"]
    tasks = _key_dates(m, data, sid)
    db.run("""UPDATE case_summaries SET status='done', finished_at=?, docs_count=?, last_doc_id=?, data=?, cost_gbp=?, model=?,
              tasks_added=?, error=NULL, batch_id=NULL, batch_meta=NULL, progress=NULL WHERE id=?""", _now(), meta["docs"], meta["last_doc_id"],
           json.dumps(data), cost, msg.model, tasks, sid)
    db.audit("Vellum", "case_summary_written", m["id"], f"{meta['docs']} documents, {tasks} dates added (£{cost:.2f})")


# ---------- automatic updates sent as a batch (half the cost; back within the day) ----------

def _send_batch(sid: int, model: str, system: str, content: list, meta: dict):
    import anthropic
    params = dict(model=model, max_tokens=32000, system=system, thinking={"type": "adaptive"},
                  output_config={"effort": BATCH_EFFORT, "format": {"type": "json_schema", "schema": SCHEMA}},
                  messages=[{"role": "user", "content": content}])
    b = anthropic.Anthropic().messages.batches.create(requests=[{"custom_id": f"summary-{sid}", "params": params}])
    db.run("UPDATE case_summaries SET batch_id=?, batch_meta=? WHERE id=?", b.id, json.dumps(meta), sid)


def _cancel_batch(batch_id: str):
    try:
        import anthropic
        anthropic.Anthropic().messages.batches.cancel(batch_id)
    except Exception:
        pass                        # it may have finished already; the result is simply not used


def collect_batches():
    """Pick up automatic updates whose batch has come back. One that failed, ran out of time or was declined is
    written the ordinary way instead (only that way can a declined request be passed to the back-up model)."""
    rows = db.rows("SELECT * FROM case_summaries WHERE status='working' AND batch_id IS NOT NULL")
    if not rows or not ai.available():
        return
    import anthropic
    client = anthropic.Anthropic()
    for s in rows:
        try:
            b = client.messages.batches.retrieve(s["batch_id"])
            if b.processing_status != "ended":
                continue
            res = next((r for r in client.messages.batches.results(s["batch_id"]) if r.custom_id == f"summary-{s['id']}"), None)
        except Exception:
            traceback.print_exc()   # the batch service didn't answer: look again next time
            continue
        msg = res.result.message if res is not None and getattr(res.result, "type", "") == "succeeded" else None
        cost = ai.cost_gbp(msg.model or ai.MODEL, msg.usage, batch=True) if msg is not None else 0.0
        with _run_lock:
            now = db.one("SELECT batch_id FROM case_summaries WHERE id=? AND status='working'", s["id"])
            if not now or now["batch_id"] != s["batch_id"]:
                continue            # a person asked for it in the meantime and it was written straight away
            if msg is None or msg.stop_reason == "refusal":
                db.run("UPDATE case_summaries SET batch_id=NULL, batch_meta=NULL WHERE id=?", s["id"])
                _guarded(s["id"], lambda: _write(s["id"], s["matter_id"]))
                continue
            m = db.one("SELECT * FROM matters WHERE id=?", s["matter_id"])
            client_row = db.one("SELECT * FROM clients WHERE id=?", m["client_id"]) or {}
            _guarded(s["id"], lambda: _finish(s["id"], m, client_row, json.loads(s["batch_meta"]), msg, cost))


def _earlier(m: dict) -> str:
    """The client's other matters at the firm: what was applied for before, and the evidence used then."""
    from . import payslips
    # restricted matters stay out: this summary is shown to everyone who can open this matter
    rows = db.rows("SELECT * FROM matters WHERE client_id=? AND id<>? AND COALESCE(restricted, 0)=0 ORDER BY created_at",
                   m["client_id"], m["id"])
    if not rows:
        return "\nThe client has no other matters at the firm."
    out = ["\n<client_earlier_matters>"]
    for x in rows:
        out.append(f"{x['ref']}: {x.get('matter_type') or x['title']} ({x['title']}), opened {str(x['created_at'])[:10]}, "
                   f"{x['status']}{' ' + str(x.get('closed_at'))[:10] if x.get('closed_at') else ''}.")
        s = db.one("SELECT data FROM case_summaries WHERE matter_id=? AND status='done' ORDER BY id DESC LIMIT 1", x["id"])
        if s:
            d = json.loads(s["data"])
            out.append(f"  Its case summary: {d.get('route')}. {d.get('current_status')}")
        names = [r["filename"] for r in db.rows("SELECT filename FROM documents WHERE matter_id=? AND deleted_at IS NULL "
                                                 "ORDER BY uploaded_at DESC LIMIT 60", x["id"])]
        if names:
            out.append("  Documents on it: " + "; ".join(names))
    for e in payslips.earlier_english(m):
        out.append(f"English test on {e['ref']}: {e.get('level') or 'level not shown'}, {e.get('issuer') or ''}, "
                   f"dated {e.get('period_start') or 'unknown'} (\"{e['filename']}\")")
    out.append("</client_earlier_matters>")
    return "\n".join(out)


LOOKUP_NOTE = ("\n\nThe application is planned for later. Use web_search on GOV.UK and legislation.gov.uk to check for "
               "statements of changes to the Immigration Rules, fee changes or guidance coming into force between today and "
               "that date, and read the ones that matter before answering.")


def _call(model: str, system: str, content: list, later: bool, schema: dict | None = None, note: str | None = None,
          progress=None):
    """One request, written while a person waits (see ai.stream); when the application is planned for later, with
    GOV.UK search so changes coming in before then can be read. Falls back to no search if the search can't be used.
    progress sees the answer as it is written. Returns the answer and what it cost in pounds (every request counted,
    including the ones that carry on after a pause)."""
    import anthropic
    client = anthropic.Anthropic()
    kwargs = dict(model=model, max_tokens=32000, system=system, thinking={"type": "adaptive"},
                  output_config={"effort": LIVE_EFFORT, "format": {"type": "json_schema", "schema": schema or SCHEMA}}, **ai._extra(model))
    cost = 0.0
    if later:
        try:
            # the file is marked for the cache: each search and each carry-on after a pause re-reads it at a twentieth of the price
            last = {"type": "text", "text": content[-1]["text"] + (LOOKUP_NOTE if note is None else note), "cache_control": {"type": "ephemeral"}}
            msgs = [{"role": "user", "content": content[:-1] + [last]}]
            tools = [{"type": "web_search_20260318", "name": "web_search", "max_uses": 6,
                      "allowed_domains": ["gov.uk", "legislation.gov.uk"]}]
            container = None
            for _ in range(4):
                extra = {"container": container} if container else {}
                msg = ai.stream(client, progress, messages=msgs, tools=tools, **kwargs, **extra)
                cost += ai.cost_gbp(model, msg.usage, getattr(getattr(msg.usage, "server_tool_use", None), "web_search_requests", 0) or 0)
                if getattr(msg, "container", None):
                    container = msg.container.id
                if msg.stop_reason != "pause_turn":
                    break
                msgs.append({"role": "assistant", "content": msg.content})
            return msg, round(cost, 4)
        except anthropic.BadRequestError:
            traceback.print_exc()
            content = content[:-1] + [{"type": "text", "text": content[-1]["text"] + "\n\nYou can't look anything up: "
                                       "mark anything that may change before the application date [CHECK: rules in force on that date]."}]
    msg = ai.stream(client, progress, messages=[{"role": "user", "content": content}], **kwargs)
    return msg, round(cost + ai.cost_gbp(model, msg.usage), 4)


def _key_dates(m: dict, data: dict, sid: int) -> int:
    """Key dates go on the to-do list and calendar of the person running the case, like dates found in letters."""
    from . import deadlines, workflows
    today = datetime.date.today()
    who = deadlines.owner(m)
    added = 0
    for k in data.get("key_dates", []):
        rule, start = k.get("rule") or "none", (k.get("counted_from") or "")[:10]
        if rule in workflows.RULE and not rule.startswith("custom") and start:
            try:
                r = workflows.work_out(rule, start)
                k["date"] = r["due"]
                k["how_worked_out"] = (k.get("how_worked_out") or "") + " [Counted by Vellum: " + " ".join(r["steps"]) + f" {r['authority']}]"
            except ValueError:
                pass
        try:
            d = datetime.date.fromisoformat((k.get("date") or "")[:10])
        except ValueError:
            k["date"] = ""
            continue
        k["date"] = d.isoformat()
        if k["kind"] == "milestone" or d > today + datetime.timedelta(days=4000):
            continue
        if k["kind"] == "missed":
            if d < today - datetime.timedelta(days=183) or d >= today:
                continue
            title, due, urgent = f"Time limit passed on {d:%d %b %Y}: {k['what']}. Check if it can still be done late", today, True
        elif d < today:
            continue
        else:
            title, due, urgent = k["what"], d, (d - today).days <= 7
        title = title[:180]
        same = db.rows("SELECT id, title FROM tasks WHERE matter_id=? AND due_date=? AND done=0", m["id"], due.isoformat())
        if any(deadlines._similar(s["title"], title) for s in same):
            continue
        db.run("""INSERT INTO tasks(matter_id, title, due_date, assigned_to, created_by, auto, urgent, source_quote, kind)
                  VALUES (?,?,?,?,?,?,?,?,?)""", m["id"], title, due.isoformat(), who, "Vellum (case summary)", 1, 1 if urgent else 0,
               f"{k.get('how_worked_out') or ''} Source: {k.get('source') or ''}"[:900],
               "hearing" if k["kind"] == "hearing" else "deadline")
        added += 1
        if k["kind"] in ("hearing", "deadline") and d >= today:
            cur = db.one("SELECT next_date FROM matters WHERE id=?", m["id"])["next_date"]
            if not cur or cur < today.isoformat() or d.isoformat() < cur:
                db.run("UPDATE matters SET next_date=?, next_date_note=? WHERE id=?", d.isoformat(), k["what"][:120], m["id"])
    return added


# ---------- after it is written ----------

def set_taken_over(mid: int, yes: bool, who: str) -> dict:
    db.run("UPDATE matters SET taken_over=? WHERE id=?", 1 if yes else 0, mid)
    db.audit(who, "matter_taken_over" if yes else "matter_not_taken_over", mid, "")
    started = None
    if yes and ai.available() and _docs(mid) and not latest(mid):
        schedule(mid, 20)
        started = "soon"
    return {"ok": True, "started": started}


def mark_checked(sid: int, who: str) -> dict:
    s = db.one("SELECT * FROM case_summaries WHERE id=?", sid)
    if not s or s["status"] != "done":
        raise LookupError("Not found")
    db.run("UPDATE case_summaries SET checked_by=?, checked_at=? WHERE id=?", who, _now(), sid)
    db.audit(who, "case_summary_checked", s["matter_id"], "")
    return {"ok": True}


def to_markdown(s: dict, m: dict, client_name: str) -> str:
    d = s["data"]
    hist = "Immigration history" if m["area"] == "immigration" else "History"
    out = [f"# Case summary: {client_name}, {m['title']}", "",
           f"Ref {m['ref']}. Written by AI on {s['finished_at'][:10]} from {s['docs_count']} documents"
           + (f"; checked by {s['checked_by']} on {s['checked_at'][:10]}" if s.get("checked_by") else "; not yet checked by a solicitor") + ".",
           "", f"**{d['route']}**", "", *([f"- {x}" for x in d["points"]] if d.get("points") else [d.get("summary") or ""]), "",
           *([f"**The matter type may be wrong:** {d['type_check']['note']}", ""] if d.get("type_check", {}).get("fits") == "no" else []),
           "## Position today", "", d["current_status"], "",
           *(["## Route", "", f"{d['route_detail']['route']}. {d['route_detail']['stage']}", "",
              *[f"- {r}" for r in d['route_detail']['requirements']], "", f"Shown by: {d['route_detail']['basis']}", ""] if d.get("route_detail") else []),
           *([f"Advice for an application made on {d.get('advice_date')}. {d.get('rule_changes') or ''}", ""] if d.get("rule_changes") else []),
           "## Key dates", "", "| Date | What | How it was worked out |", "|---|---|---|"]
    out += [f"| {k['date'] or '?'} | {('MISSED: ' if k['kind'] == 'missed' else '') + k['what']} | {k['how_worked_out']} ({k['source']}) |"
            for k in d["key_dates"]]
    out += ["", f"## {hist}", "", "| Date | What happened | Source |", "|---|---|---|"]
    out += [f"| {h['date']} | {h['event']} | {h['source']} |" for h in d["history"]]
    out += ["", "## Options", ""]
    for o in d["options"]:
        out += [f"### {o['title']} (prospects: {o['prospects']})", "", o["what_it_involves"], "",
                f"Requirements: {o['requirements']}", "", f"Deadline: {o['deadline'] or 'none'}", "", f"Risks: {o['risks']}", ""]
    out += ["## Recommended", "", f"**{d['recommended']['option']}.** {d['recommended']['why']}", ""]
    if d["worth_checking"]:
        out += ["## Worth checking", ""] + [f"- **{w['point']}** {w['why']} ({w['source']})" for w in d["worth_checking"]] + [""]
    if d["missing"]:
        out += ["## Missing for a full review", ""] + [f"- {x['item']} (ask: {x['ask']}). {x['why']}" for x in d["missing"]] + [""]
    out += [f"Is this the whole file? {d['file_complete']}. {d['file_complete_note']}"]
    return "\n".join(out)


def destroy(mid: int):
    db.run("DELETE FROM case_summaries WHERE matter_id=?", mid)
