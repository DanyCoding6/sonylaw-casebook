"""Meeting and call notes.

Staff record a meeting in the room, a phone call on speaker, or an online meeting on the PC (the computer's own
sound is recorded along with the microphone). The recording comes in short parts while the meeting goes on and each
part is typed out on Vellum's own server, so the sound never leaves it. When the meeting ends, the AI turns the
typed-out words (and anything staff typed during the meeting) into an attendance note in the firm's style, and
suggests the time to record, to-dos, key dates and documents to ask the client for.

Nothing goes on the file until a person reads the note, ticks what they want and presses Save. The sound is
deleted once the note is saved or thrown away, unless they choose to keep it on the file.
"""
import json
import re
import io
import threading
from datetime import date, datetime

from . import ai, crypto, db, problems, voice

SCHEMA = """
CREATE TABLE IF NOT EXISTS meetings (
  id INTEGER PRIMARY KEY, user_id INTEGER, user_name TEXT, username TEXT, matter_id INTEGER,
  kind TEXT, status TEXT DEFAULT 'recording', error TEXT, started_local TEXT, seconds INTEGER DEFAULT 0,
  languages TEXT, typed_notes TEXT DEFAULT '', transcript TEXT, title TEXT, present TEXT, body TEXT,
  client_summary TEXT, suggestions TEXT, suggested_matter_id INTEGER, cost_gbp REAL DEFAULT 0,
  note_doc_id INTEGER, saved_matter_id INTEGER, source TEXT DEFAULT 'live', parts_expected INTEGER,
  created_at TEXT DEFAULT CURRENT_TIMESTAMP, finished_at TEXT, saved_at TEXT);
CREATE TABLE IF NOT EXISTS meeting_parts (
  id INTEGER PRIMARY KEY, meeting_id INTEGER NOT NULL, seq INTEGER NOT NULL, start_s REAL DEFAULT 0, seconds REAL,
  ext TEXT, stored_name TEXT, status TEXT DEFAULT 'waiting', text TEXT, language TEXT, lang_prob REAL,
  UNIQUE(meeting_id, seq));
"""

KINDS = {"meeting": ("Meeting", "Meeting in person"), "call": ("Call", "Telephone call"),
         "video": ("Video call", "Video call"), "note": ("Spoken note", "Spoken file note")}
_wake = threading.Event()
_progress = {}          # meeting id -> (seconds typed out, seconds in all) while a long upload is typed out
_writing = set()
_lock = threading.Lock()


def init():
    with db.tx() as c:
        c.executescript(SCHEMA)
        for table, col in (("meetings", "speakers"), ("meetings", "said"), ("meetings", "tldr"), ("meeting_parts", "layout")):
            if col not in [r[1] for r in c.execute(f"PRAGMA table_info({table})")]:
                c.execute(f"ALTER TABLE {table} ADD COLUMN {col} TEXT")
    db.run("UPDATE meeting_parts SET status='waiting' WHERE status='working'")      # server stopped part-way
    threading.Thread(target=_worker, daemon=True, name="meeting-typing").start()
    for m in db.rows("SELECT id FROM meetings WHERE status IN ('transcribing','writing')"):
        db.run("UPDATE meetings SET status='transcribing' WHERE id=?", m["id"])
        _maybe_write(m["id"])
    tidy()


def tidy(days: int = 30):
    """Recordings nobody filed or threw away are deleted after a month."""
    for m in db.rows("SELECT id FROM meetings WHERE status NOT IN ('saved','recording') AND created_at < datetime('now', ?)",
                     f"-{days} days"):
        discard(m["id"])
    for m in db.rows("SELECT id FROM meetings WHERE status='recording' AND created_at < datetime('now', '-2 days')"):
        discard(m["id"])


# ---------- recording ----------

def start(u, kind: str, matter_id: int | None, started_local: str, source: str = "live") -> int:
    if kind not in KINDS:
        kind = "meeting"
    return db.run("""INSERT INTO meetings(user_id, user_name, username, matter_id, kind, started_local, source)
                     VALUES (?,?,?,?,?,?,?)""", u["id"], u["name"], u["username"], matter_id, kind,
                  (started_local or datetime.now().strftime("%Y-%m-%dT%H:%M"))[:16], source)


def add_part(meeting_id: int, seq: int, start_s: float, data: bytes, ext: str, layout: str = ""):
    """layout 'me-them': a two-channel recording of an online call, microphone left and the call's sound right."""
    if db.one("SELECT 1 FROM meeting_parts WHERE meeting_id=? AND seq=?", meeting_id, seq):
        return                                              # the browser sent it twice (retry after a blip)
    stored = crypto.save(data)
    db.run("INSERT INTO meeting_parts(meeting_id, seq, start_s, ext, stored_name, layout) VALUES (?,?,?,?,?,?)",
           meeting_id, seq, max(0.0, float(start_s or 0)), (ext or ".webm")[:8], stored,
           "me-them" if layout == "me-them" else None)
    _wake.set()


def finish(meeting_id: int, seconds: int | None = None, parts: int | None = None):
    db.run("""UPDATE meetings SET status='transcribing', finished_at=CURRENT_TIMESTAMP, seconds=COALESCE(?, seconds),
              parts_expected=? WHERE id=? AND status='recording'""", None if seconds is None else int(seconds), parts, meeting_id)
    _maybe_write(meeting_id)


def _worker():
    while True:
        _wake.clear()
        p = db.one("SELECT * FROM meeting_parts WHERE status='waiting' ORDER BY meeting_id, seq LIMIT 1")
        if not p:
            _wake.wait(30)
            continue
        try:
            _type_out(p)
        except Exception as e:                              # one bad part mustn't stop the rest
            db.run("UPDATE meeting_parts SET status='failed', text=? WHERE id=?",
                   f"[{voice._stamp(p['start_s'])} this part couldn't be typed out: {e.__class__.__name__}]", p["id"])
        _maybe_write(p["meeting_id"])


def _type_out(p):
    db.run("UPDATE meeting_parts SET status='working' WHERE id=?", p["id"])
    if not voice.available():
        raise RuntimeError("speech typing isn't installed on this server")
    raw = crypto.load(p["stored_name"])                     # decrypted in memory only, never on disk
    audio = voice.decode(io.BytesIO(raw))
    sides = voice.decode_sides(io.BytesIO(raw)) if p.get("layout") == "me-them" else None
    total = len(audio) / 16000
    prev = db.one("SELECT text FROM meeting_parts WHERE meeting_id=? AND seq<? AND status='done' ORDER BY seq DESC LIMIT 1",
                  p["meeting_id"], p["seq"])
    lines, langs = [], []
    if total >= 0.5:
        model = voice._get_model()
        window = 16000 * 300                                # long uploads go in 5-minute pieces so progress shows
        for at in range(0, len(audio), window):
            hint = (voice.hint() + " " + re.sub(r"\[\d+:\d+\]\s*(\{\w+\}\s*)?", "", (prev or {}).get("text") or "")[-200:]).strip()
            segs, info = model.transcribe(audio[at:at + window], beam_size=3, vad_filter=True,
                                          condition_on_previous_text=False, initial_prompt=hint)
            got = [(s.start, getattr(s, "end", s.start), s.text.strip()) for s in segs if s.text.strip()]
            off = p["start_s"] + at / 16000
            for st, en, t in got:
                who = voice.side(sides, at / 16000 + st, at / 16000 + en)      # louder on the mic or on the call?
                lines.append(f"{voice._stamp(off + st)} " + (f"{{{who}}} " if who else "") + t)
            got = [(st, t) for st, en, t in got]
            if got:
                langs.append((info.language, info.language_probability))
                prev = {"text": got[-1][1]}
            _progress[p["meeting_id"]] = (min(total, (at + window) / 16000), total)
    lang, prob = max(langs, key=lambda x: x[1]) if langs else (None, None)
    db.run("UPDATE meeting_parts SET status='done', text=?, seconds=?, language=?, lang_prob=? WHERE id=?",
           "\n".join(lines), total, lang, prob, p["id"])
    _progress.pop(p["meeting_id"], None)


def _maybe_write(meeting_id: int, now: bool = False):
    """Write the note once every part has arrived and been typed out (or straight away if asked)."""
    m = db.one("SELECT status, parts_expected FROM meetings WHERE id=?", meeting_id)
    if not m or m["status"] != "transcribing":
        return
    left = db.one("SELECT COUNT(*) n FROM meeting_parts WHERE meeting_id=? AND status IN ('waiting','working')", meeting_id)["n"]
    have = db.one("SELECT COUNT(*) n FROM meeting_parts WHERE meeting_id=?", meeting_id)["n"]
    if left or (not now and m["parts_expected"] and have < m["parts_expected"]):
        return
    with _lock:
        if meeting_id in _writing:
            return
        _writing.add(meeting_id)
    db.run("UPDATE meetings SET status='writing' WHERE id=?", meeting_id)
    threading.Thread(target=_write_safe, args=(meeting_id,), daemon=True).start()


def from_text(u, kind, matter_id, started_local, transcript: str, typed_notes: str = "") -> int:
    """Someone pasted a transcript (e.g. one Teams or Zoom made) instead of recording."""
    mid = start(u, kind, matter_id, started_local, source="pasted")
    db.run("UPDATE meetings SET transcript=?, typed_notes=?, status='transcribing', finished_at=CURRENT_TIMESTAMP WHERE id=?",
           transcript[:400_000], typed_notes[:20_000], mid)
    _maybe_write(mid)
    return mid


# ---------- writing the note ----------

NOTE_SYSTEM = """You write attendance notes for {firm}, a law firm in England. Today is {today}.
An attendance note is the firm's record of a meeting or call: regulators, insurers and other lawyers rely on it,
so it must be accurate, complete on the points that matter, and never say anything that wasn't said.

You get an automatic transcript (which may have mistakes and may mix languages: translate everything into English)
and sometimes notes the solicitor typed during the meeting. Trust the solicitor's typed notes over the transcript
where they differ. Each transcript line starts with its line number. Some lines already name the speaker before a
colon: those names are reliable, except "Other side", which only means someone on the call who isn't the note
taker. For the rest, work out who is speaking from what they say; if unsure, write "it was said that" rather than
guess.

Write the note body in plain British English Markdown with exactly these headings, leaving out any with nothing to say:
## Summary            (2 to 4 sentences: why the meeting happened and the outcome)
## What was discussed (the facts the client gave, in order, with names, dates, places and amounts)
## Advice given       (what the solicitor advised, including risks, options, costs and timescales mentioned)
## Instructions       (what the client decided or asked the firm to do)
## Action points      (bullets starting "Us:" or "Client:" with who and by when)
## Key dates          (bullets with dates in the form 9 December 2026)
Use short paragraphs and bullets. No other bold text, no tables. Mark anything unclear in the recording with
[unclear] and anything you inferred with [CHECK]. Never add law, cases or advice that wasn't given in the meeting.

Also return:
- title: 3 to 8 words saying what the meeting was about, e.g. "Spouse visa: documents and next steps"
- present: each person present with their role, e.g. "Sonia Ahmed (solicitor)", "the client", "an Urdu interpreter"
- client_summary: a short, friendly recap the solicitor could send the client: what was agreed and what they need to
  send or do, in plain words, no legal jargon. No greeting or sign-off.
- todos: things the FIRM agreed to do. person is one of the staff names given (default: the note taker). due_date as
  YYYY-MM-DD if a date or timescale was agreed (work it out from today's date), else "".
- key_dates: deadlines, hearings and appointments mentioned, date as YYYY-MM-DD; kind deadline, hearing or appointment.
- ask_client_for: documents or information the CLIENT agreed to send, each a short item like "Last 6 months' payslips".
- stage: if the matter clearly moved on, the new stage name exactly as listed; else "".
- time_description: one line for the time record, e.g. "Meeting with client: took instructions and advised on evidence".
- tldr: one or two sentences, under 40 words: what the meeting was about and what happens next.
- speakers: who said the lines that have no speaker name or say "Other side", as ranges of line numbers
  (from_line to to_line). Use a name from present where you can tell (e.g. "Sonia Ahmed"), else a role such as
  "Client", "Interpreter" or "Home Office". Leave out lines you can't tell. Return [] if every line is named.
- matter_id: {matter_rule}
"""

SCHEMA_OUT = {
    "type": "object",
    "properties": {
        "matter_id": {"type": ["integer", "null"]},
        "title": {"type": "string"},
        "present": {"type": "array", "items": {"type": "string"}},
        "body": {"type": "string"},
        "client_summary": {"type": "string"},
        "todos": {"type": "array", "items": {"type": "object", "properties": {
            "title": {"type": "string"}, "due_date": {"type": "string"}, "person": {"type": "string"},
            "urgent": {"type": "boolean"}}, "required": ["title", "due_date", "person", "urgent"], "additionalProperties": False}},
        "key_dates": {"type": "array", "items": {"type": "object", "properties": {
            "title": {"type": "string"}, "date": {"type": "string"}, "kind": {"type": "string", "enum": ["deadline", "hearing", "appointment"]}},
            "required": ["title", "date", "kind"], "additionalProperties": False}},
        "ask_client_for": {"type": "array", "items": {"type": "string"}},
        "stage": {"type": "string"},
        "time_description": {"type": "string"},
        "tldr": {"type": "string"},
        "speakers": {"type": "array", "items": {"type": "object", "properties": {
            "from_line": {"type": "integer"}, "to_line": {"type": "integer"}, "name": {"type": "string"}},
            "required": ["from_line", "to_line", "name"], "additionalProperties": False}},
    },
    "required": ["matter_id", "title", "present", "body", "client_summary", "todos", "key_dates", "ask_client_for",
                 "stage", "time_description", "tldr", "speakers"],
    "additionalProperties": False,
}


def _iso(s):
    try:
        return date.fromisoformat((s or "")[:10]).isoformat()
    except ValueError:
        return ""


def _matter(mid):
    return db.one("""SELECT m.*, c.name AS client, c.id AS cid FROM matters m JOIN clients c ON c.id=m.client_id
                     WHERE m.id=?""", mid) if mid else None


def _write_safe(meeting_id):
    try:
        write(meeting_id)
    except Exception as e:
        db.run("UPDATE meetings SET status='failed', error=? WHERE id=?",
               "Couldn't write the note. " + problems.background("Meeting note", e), meeting_id)
    finally:
        with _lock:
            _writing.discard(meeting_id)


def _transcript(meeting_id):
    parts = db.rows("SELECT text, language, lang_prob FROM meeting_parts WHERE meeting_id=? ORDER BY seq", meeting_id)
    langs = {}
    for p in parts:
        if p["language"] and (p["lang_prob"] or 0) >= 0.6 and (p["text"] or "").strip():
            langs[p["language"]] = langs.get(p["language"], 0) + 1
    return "\n".join(p["text"] for p in parts if (p["text"] or "").strip()), [voice.LANGS.get(k, k) for k in sorted(langs, key=langs.get, reverse=True)]


LINE = re.compile(r"^\[(\d+):(\d{2})\]\s?(.*)$")


def _who_at(track, t: float) -> str:
    """The speaker at a moment, from the call's captions. A caption shows a second or two after the words begin."""
    near = [x for x in track if t - 2 <= x[0] <= t + 6]
    if near:
        return near[0][1]
    before = [x for x in track if x[0] <= t]
    return before[-1][1] if before else ""


def _named(text: str, m) -> tuple[str, set]:
    """Put speaker names on the typed-out lines where Vellum knows them for certain: the notetaker's captions in
    an online call, or which side was louder in a two-channel recording. Returns the text and the line numbers named."""
    track = sorted(json.loads(m.get("speakers") or "[]"))
    out, fixed = [], set()
    for i, ln in enumerate(text.splitlines(), 1):
        mm = LINE.match(ln)
        if not mm:
            out.append(ln)
            continue
        rest = mm.group(3)
        side = re.match(r"^\{(me|them)\}\s*", rest)
        if side:
            rest = rest[side.end():]
        name = ""
        if track:
            name = _who_at(track, int(mm.group(1)) * 60 + int(mm.group(2)))
        elif side:
            name = m["user_name"] if side.group(1) == "me" else "Other side"
        if name and name != "Other side":
            fixed.add(i)
        out.append(f"[{mm.group(1)}:{mm.group(2)}] {name}: {rest}" if name else f"[{mm.group(1)}:{mm.group(2)}] {rest}")
    return "\n".join(out), fixed


def _apply_speakers(text: str, ranges, fixed: set) -> str:
    """The AI's best guess at who said the lines Vellum couldn't name itself."""
    lines = text.splitlines()
    for r in ranges or []:
        name = re.sub(r"[\r\n:]", " ", str(r.get("name") or "")).strip()[:60]
        if not name:
            continue
        for i in range(max(1, int(r.get("from_line") or 0)), min(len(lines), int(r.get("to_line") or 0)) + 1):
            mm = LINE.match(lines[i - 1])
            if i in fixed or not mm:
                continue
            rest = re.sub(r"^Other side:\s*", "", mm.group(3))
            lines[i - 1] = f"[{mm.group(1)}:{mm.group(2)}] {name}~: {rest}"     # ~ marks a guess
    return "\n".join(lines)


def _from_captions(m) -> str:
    """If the sound couldn't be typed out, the call's own captions are better than nothing."""
    out = []
    for t, name, said in sorted(json.loads(m.get("said") or "[]")):
        out.append(f"{voice._stamp(t)} {name}: {said}")
    return "\n".join(out)


def write(meeting_id: int):
    from . import clientcare, playbook
    m = db.one("SELECT * FROM meetings WHERE id=?", meeting_id)
    fixed = set()
    if m["source"] == "pasted":
        text, langs = m["transcript"] or "", []
    else:
        text, langs = _transcript(meeting_id)
        if not text.strip() and m.get("said"):
            text = _from_captions(m)
        text, fixed = _named(text, m)
    db.run("UPDATE meetings SET transcript=?, languages=? WHERE id=?", text, ", ".join(langs), meeting_id)
    if not text.strip() and not (m["typed_notes"] or "").strip():
        db.run("UPDATE meetings SET status='failed', error=? WHERE id=?",
               "No speech was picked up. Check the microphone was on and close enough, or upload the recording instead.", meeting_id)
        return
    minutes = max(1, -(-int(m["seconds"] or 0) // 60)) if m["seconds"] else 0
    if not ai.available():
        db.run("""UPDATE meetings SET status='ready', title=?, present='[]', body=?, client_summary='', suggestions=?
                  WHERE id=?""", KINDS[m["kind"]][1], "## Typed-out recording\n\n" + (text or "") +
               (f"\n\n## Notes taken during the meeting\n\n{m['typed_notes']}" if m["typed_notes"] else ""),
               json.dumps(_suggest({}, m, minutes, None)), meeting_id)
        return

    import anthropic
    matter = _matter(m["matter_id"])
    staff = [r["name"] for r in db.rows("SELECT name FROM users ORDER BY name")]
    ctx = [f"Note taker: {m['user_name']}", f"Kind: {KINDS[m['kind']][1]}", f"Started: {m['started_local'].replace('T', ' ')}",
           f"Length: about {minutes} minutes" if minutes else "", f"Staff names: {', '.join(staff)}",
           f"Languages heard: {', '.join(langs)}" if langs else ""]
    client = {}
    if matter:
        client = dict(db.one("SELECT * FROM clients WHERE id=?", matter["cid"]) or {})
        needs = clientcare.needs(matter["id"], open_only=True)
        ctx += [f"Matter: {matter['ref']} for {matter['client']}: {matter['title']} ({matter.get('matter_type') or matter['area']})",
                f"Stage now: {matter.get('stage') or 'not set'}. Stages: {', '.join(clientcare.stage_names(matter))}",
                "Already asked the client for: " + ("; ".join(n["item"] for n in needs) or "nothing")]
        rule = f"always {matter['id']} (already chosen)"
    else:
        rows = db.rows("""SELECT m.id, m.ref, m.title, c.name FROM matters m JOIN clients c ON c.id=m.client_id
                          WHERE m.status='Open' ORDER BY m.id DESC LIMIT 400""")
        ctx.append("Open matters (pick the one this meeting is about):\n" + "\n".join(
            f"- id={r['id']} {r['ref']} {r['name']}: {r['title']}" for r in rows))
        rule = "the id of the open matter this is clearly about (client named or described), else null"
    house = playbook.text_for(matter["area"] if matter else None, matter.get("matter_type") if matter else None, with_examples=False)
    system = NOTE_SYSTEM.format(firm=db.setting("firm_name", "the firm"), today=f"{date.today():%A %d %B %Y}",
                                matter_rule=rule) + ai.redact(house, client)
    content = ai.redact("\n".join(x for x in ctx if x) + "\n\n"
                        + (f"<typed_notes>\n{m['typed_notes']}\n</typed_notes>\n\n" if (m["typed_notes"] or "").strip() else "")
                        + "<transcript>\n" + "\n".join(f"{i} {ln}" for i, ln in enumerate(text.splitlines(), 1))
                        + "\n</transcript>", client)
    model = ai.STANDARD_MODEL
    with anthropic.Anthropic().beta.messages.stream(
            model=model, max_tokens=16000, system=system, thinking={"type": "adaptive"},
            output_config={"effort": "medium", "format": {"type": "json_schema", "schema": SCHEMA_OUT}},
            messages=[{"role": "user", "content": content}], **ai._extra(model)) as s:
        msg = s.get_final_message()
    if msg.stop_reason == "refusal":
        raise RuntimeError("the AI declined. Write this note by hand from the transcript")
    out = json.loads(ai.restore("".join(b.text for b in msg.content if getattr(b, "type", "") == "text"), client))
    sug_mid = None if matter else (out.get("matter_id") if _matter(out.get("matter_id")) else None)
    if m["source"] != "pasted":
        text = _apply_speakers(text, out.get("speakers"), fixed)
    db.run("""UPDATE meetings SET status='ready', title=?, present=?, body=?, client_summary=?, suggestions=?,
              suggested_matter_id=?, cost_gbp=cost_gbp+?, tldr=?, transcript=? WHERE id=?""",
           (out["title"] or KINDS[m["kind"]][1])[:120], json.dumps(out["present"][:20]), out["body"],
           out["client_summary"], json.dumps(_suggest(out, m, minutes, matter or _matter(sug_mid))), sug_mid,
           ai.cost_gbp(model, msg.usage), (out.get("tldr") or "")[:400], text, meeting_id)
    db.audit(m["username"], "meeting_note_written", m["matter_id"] or sug_mid, out["title"][:120])


def _suggest(out, m, minutes, matter):
    """Things the note taker can tick to do along with filing the note."""
    from . import ask, clientcare
    s = []
    if minutes and m["kind"] != "note":
        s.append({"kind": "time", "on": True, "minutes": -(-minutes // 6) * 6,
                  "description": (out.get("time_description") or KINDS[m["kind"]][1])[:300]})
    for t in out.get("todos") or []:
        if t.get("title"):
            s.append({"kind": "todo", "on": True, "title": t["title"][:200], "due_date": _iso(t.get("due_date")),
                      "person": ask._person(t.get("person"), m["user_name"]) if t.get("person") else m["user_name"],
                      "urgent": bool(t.get("urgent"))})
    for k in out.get("key_dates") or []:
        if k.get("title") and _iso(k.get("date")):
            s.append({"kind": "keydate", "on": True, "title": k["title"][:200], "due_date": _iso(k["date"]), "type": k.get("kind") or "deadline"})
    items = [str(x).strip()[:200] for x in out.get("ask_client_for") or [] if str(x).strip()]
    if items:
        s.append({"kind": "need", "on": True, "items": items[:15]})
    if out.get("stage") and matter and out["stage"] in clientcare.stage_names(matter) and out["stage"] != matter.get("stage"):
        s.append({"kind": "stage", "on": False, "stage": out["stage"]})
    return s


# ---------- the finished note ----------

def _when(m):
    try:
        st = datetime.fromisoformat(m["started_local"])
    except (TypeError, ValueError):
        return ""
    out = f"{st:%A} {st.day} {st:%B %Y}, {st:%H:%M}"
    if m["seconds"]:
        from datetime import timedelta
        mins = max(1, round(m["seconds"] / 60))
        end = st + timedelta(minutes=mins)
        out += f" to {end:%H:%M} ({mins} minute{'s' if mins != 1 else ''})"
    return out


def full_note(m, matter=None) -> str:
    """The note with its heading lines, for the matter chosen now."""
    present = json.loads(m["present"] or "[]")
    head = ["# Attendance note", ""]
    if matter:
        head.append(f"**Matter:** {matter['ref']}, {matter['client']}: {matter['title']}")
    head += [f"**Date:** {_when(m)}", f"**Type:** {KINDS[m['kind']][1]}"]
    if present:
        head.append(f"**Present:** {'; '.join(present)}")
    head.append(f"**Note by:** {m['user_name']}")
    if m["languages"] and m["languages"] != "English":
        head.append(f"**Languages:** {m['languages']}")
    return "\n".join(head) + "\n\n" + (m["body"] or "").strip() + "\n"


def view(meeting_id: int) -> dict:
    m = db.one("SELECT * FROM meetings WHERE id=?", meeting_id)
    parts = db.rows("SELECT seq, status, text FROM meeting_parts WHERE meeting_id=? ORDER BY seq", meeting_id)
    done = sum(1 for p in parts if p["status"] in ("done", "failed"))
    live = "\n".join(p["text"] for p in parts if p["status"] == "done" and (p["text"] or "").strip())
    mid = m["saved_matter_id"] or m["matter_id"] or m["suggested_matter_id"]
    matter = _matter(mid)
    out = {k: m[k] for k in ("id", "kind", "status", "error", "started_local", "seconds", "title", "client_summary",
                             "matter_id", "suggested_matter_id", "saved_matter_id", "note_doc_id", "cost_gbp", "source",
                             "typed_notes", "languages", "tldr")}
    out.update(kind_label=KINDS[m["kind"]][1], parts=len(parts), parts_expected=m["parts_expected"], parts_done=done, live=live[-20000:],
               progress=_progress.get(meeting_id), when=_when(m),
               transcript=m["transcript"] if m["status"] in ("ready", "saved", "failed") else None,
               suggestions=json.loads(m["suggestions"] or "[]"),
               matter={"id": matter["id"], "ref": matter["ref"], "client": matter["client"], "title": matter["title"]} if matter else None,
               note=full_note(m, matter) if m["body"] else "")
    if m["source"] == "notetaker":
        ev = db.one("SELECT id, bot_status, bot_error, title FROM cal_events WHERE meeting_id=?", meeting_id)
        out["notetaker"] = dict(ev) if ev else None
    return out


def _replace_matter_line(note: str, matter) -> str:
    line = f"**Matter:** {matter['ref']}, {matter['client']}: {matter['title']}"
    if re.search(r"^\*\*Matter:\*\*.*$", note, flags=re.M):
        return re.sub(r"^\*\*Matter:\*\*.*$", line.replace("\\", "\\\\"), note, count=1, flags=re.M)
    return re.sub(r"^(# Attendance note\n\n?)", lambda x: x.group(1) + line + "\n", note, count=1)


def join_audio(meeting_id: int) -> bytes | None:
    """All the parts as one small recording (Opus, about 11 MB an hour)."""
    import av
    import numpy as np
    parts = db.rows("SELECT * FROM meeting_parts WHERE meeting_id=? AND stored_name IS NOT NULL ORDER BY seq", meeting_id)
    if not parts:
        return None
    buf = io.BytesIO()
    with av.open(buf, "w", format="ogg") as out:
        st = out.add_stream("libopus", rate=48000)
        st.layout = "mono"
        st.bit_rate = 24000
        for p in parts:
            pcm = voice.decode(io.BytesIO(crypto.load(p["stored_name"])))
            if not len(pcm):
                continue
            pcm48 = np.repeat((pcm * 32767).clip(-32768, 32767).astype(np.int16), 3).reshape(1, -1)
            fr = av.AudioFrame.from_ndarray(pcm48, format="s16", layout="mono")
            fr.sample_rate = 48000
            for pk in st.encode(fr):
                out.mux(pk)
        for pk in st.encode(None):
            out.mux(pk)
    return buf.getvalue()


def _drop_audio(meeting_id: int):
    for p in db.rows("SELECT id, stored_name FROM meeting_parts WHERE meeting_id=? AND stored_name IS NOT NULL", meeting_id):
        try:
            crypto.delete(p["stored_name"])
        except Exception:
            pass
        db.run("UPDATE meeting_parts SET stored_name=NULL WHERE id=?", p["id"])


def discard(meeting_id: int):
    _drop_audio(meeting_id)
    db.run("DELETE FROM meeting_parts WHERE meeting_id=?", meeting_id)
    db.run("DELETE FROM meetings WHERE id=?", meeting_id)


def save(meeting_id: int, matter_id: int, note: str, picks: list[dict], keep_transcript: bool, keep_audio: bool, u) -> dict:
    """File the checked note on the matter and do what was ticked."""
    from . import ask, clientcare, search
    from .assistant import md_to_docx
    from .main import store_document
    m = db.one("SELECT * FROM meetings WHERE id=?", meeting_id)
    matter = _matter(matter_id)
    if not matter:
        raise ValueError("Choose the matter this note goes on")
    note = _replace_matter_line(note.strip() or full_note(m, matter), matter)
    st = (m["started_local"] or date.today().isoformat())[:10]
    try:
        nice = f"{date.fromisoformat(st):%d %b %Y}"
    except ValueError:
        nice = st
    short, _ = KINDS[m["kind"]]
    base = re.sub(r"\s+", " ", re.sub(r'[\\/:*?"<>|\r\n]+', " ", f"Attendance note {nice} - {short.lower()} - {m['title'] or matter['client']}"))[:140].strip()
    stamp = (f"\n\n---\nWritten with AI from {'a pasted transcript' if m['source'] == 'pasted' else 'a recording'}, "
             f"then checked and saved by {u['name']} on {date.today():%d %B %Y}.")
    doc = store_document(matter["id"], base + ".docx", md_to_docx(note + stamp),
                         "application/vnd.openxmlformats-officedocument.wordprocessingml.document", u["name"], u["username"],
                         "Attendance notes")
    db.run("UPDATE documents SET checked_by=?, checked_at=?, summary=? WHERE id=?", u["name"], date.today().isoformat(),
           f"{KINDS[m['kind']][1]} on {nice}: {(m['title'] or '')[:150]}", doc["id"])
    made = [doc]
    if keep_transcript and (m["transcript"] or "").strip():
        made.append(store_document(matter["id"], base + " (typed-out recording).txt",
                                   (f"Typed out automatically on Vellum's own server from the recording of {_when(m)}. "
                                    "It may contain mistakes. Speaker names marked ~ were worked out by the AI from what was "
                                    "said, so check them; the others come from the call itself.\n\n" + m["transcript"]).encode("utf-8"),
                                   "text/plain", u["name"], u["username"], "Attendance notes"))
    if keep_audio:
        try:
            snd = join_audio(meeting_id)
        except Exception:
            snd = None
        if snd:
            rec = store_document(matter["id"], base + " (recording).ogg", snd, "audio/ogg", u["name"], u["username"], "Attendance notes")
            db.run("UPDATE documents SET ocr_status='done', summary=? WHERE id=?", "Recording of the meeting. The note and typed-out "
                   "recording are saved beside it.", rec["id"])
            made.append(rec)
    for d in made:
        try:
            search.index_document(d["id"])
        except Exception:
            pass
    did = []
    via_u = {**u}
    for p in picks:
        k = p.get("kind")
        if k == "time" and int(p.get("minutes") or 0) > 0:
            mins = -(-int(p["minutes"]) // 6) * 6
            from .main import user_rate
            db.run("""INSERT INTO time_entries(matter_id, user_name, entry_date, minutes, description, rate_pence, source)
                      VALUES (?,?,?,?,?,?,?)""", matter["id"], u["name"], st, mins, (p.get("description") or short)[:300],
                   user_rate(u["name"]), "meeting")
            did.append(f"Recorded {mins} minutes")
        elif k in ("todo", "keydate") and (p.get("title") or "").strip():
            a = {"matter_id": matter["id"], "title": p["title"], "due_date": _iso(p.get("due_date")) or None,
                 "person": p.get("person") or u["name"], "urgent": p.get("urgent")}
            if k == "keydate":
                a["kind"] = p.get("type") if p.get("type") in ("deadline", "hearing", "appointment") else "deadline"
            ask.do("add_todo", a, via_u, via=f"{u['name']} (meeting note)")
            did.append(("Key date: " if k == "keydate" else "To-do: ") + p["title"][:80])
        elif k == "need" and p.get("items"):
            ask.do("ask_client_for", {"matter_id": matter["id"], "items": p["items"]}, via_u, via=f"{u['name']} (meeting note)")
            did.append(f"Asked the client for {len(p['items'])} thing{'s' if len(p['items']) != 1 else ''}")
        elif k == "stage" and p.get("stage") in clientcare.stage_names(matter):
            clientcare.set_stage(matter["id"], p["stage"], u["name"])
            did.append(f"Moved to {p['stage']}")
    if m["kind"] in ("meeting", "call", "video"):
        db.run("INSERT INTO client_contacts(matter_id, kind, channel, summary, by) VALUES (?,?,?,?,?)", matter["id"], "meeting",
               {"meeting": "in person", "call": "phone", "video": "video call"}[m["kind"]], (m["title"] or "")[:300], u["name"])
        db.run("UPDATE matters SET last_update_at=? WHERE id=?", date.today().isoformat(), matter["id"])
    _drop_audio(meeting_id)
    # Once filed, the word-for-word record only lives on the matter (encrypted) if staff chose to keep it.
    db.run("DELETE FROM meeting_parts WHERE meeting_id=?", meeting_id)
    db.run("""UPDATE meetings SET status='saved', saved_at=CURRENT_TIMESTAMP, saved_matter_id=?, note_doc_id=?, body=?,
              transcript=NULL, typed_notes=NULL, suggestions=NULL WHERE id=?""", matter["id"], doc["id"], note, meeting_id)
    db.audit(u["username"], "meeting_note_saved", matter["id"], doc["filename"])
    return {"ok": True, "document_id": doc["id"], "matter_id": matter["id"], "done": did}


def waiting_for(u) -> list[dict]:
    """Notes this person hasn't filed yet (shown on Today)."""
    return db.rows("""SELECT id, kind, status, title, started_local FROM meetings WHERE user_id=? AND status IN
                      ('transcribing','writing','ready','failed') ORDER BY id DESC LIMIT 10""", u["id"])
