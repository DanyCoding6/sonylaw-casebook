"""Ask Vellum: one box at the top of Vellum where staff ask a question or say what they'd like done.

It looks things up across the firm's matters, to-do lists, calendar and money, and it can do everyday
jobs: add or move to-dos, record time, add notes, move a matter to its next stage, ask the client for
documents, log an enquiry. Every change waits for the person to press Approve (once, or for the rest of the
conversation). Drafts it writes go to To check. It never sends anything to anyone and never deletes anything.

Runs in the background; the browser polls for progress.
"""
import datetime
import json
import re
import threading
import traceback

from . import ai, assistant, clientcare, db, playbook, problems, workspace

SCHEMA = """
CREATE TABLE IF NOT EXISTS ask_chats (
  id INTEGER PRIMARY KEY, user_id INTEGER, matter_id INTEGER, title TEXT, status TEXT DEFAULT 'idle',
  pending TEXT, auto INTEGER DEFAULT 0, cost_gbp REAL DEFAULT 0, error TEXT,
  created_at TEXT DEFAULT CURRENT_TIMESTAMP, updated_at TEXT
);
CREATE TABLE IF NOT EXISTS ask_msgs (
  id INTEGER PRIMARY KEY, chat_id INTEGER, role TEXT, content TEXT, shown TEXT, extra TEXT,
  created_at TEXT DEFAULT CURRENT_TIMESTAMP
);
"""
PROGRESS = {}     # chat id -> step labels while working
LIVE = {}         # chat id -> {"text": the reply so far, "doing": what is happening now}, while working
MAX_ROUNDS = 24

# The instructions in two parts: the rules (the same for every chat at the firm, so the AI's cache serves them to everyone
# at a fraction of the time and price) and who is asking, today's date and the matter (which differ).
SYSTEM = """You are Ask Vellum, the assistant built into Vellum, the case management system of {firm}, a high-street law firm
in England. Who you are helping, today's date and the staff are given at the end.

Answer questions and do everyday jobs using the tools. Work like a capable, careful colleague:
- Look things up with the tools; never guess what is on a file. Matters, to-dos, deadlines, money and time all live in Vellum.
- To change anything (add, move or tick off a to-do, record time, add a note, change a matter's stage or key date, ask the
  client for documents, log an enquiry), call the tool straight away. Vellum shows them an Approve button before anything
  changes, so don't ask "shall I?" in text first. If something essential is missing (which matter, which date), ask briefly.
- Dates: work out real dates from words like "Friday" or "next week" (YYYY-MM-DD). Time is recorded in 6-minute units.
- When someone says "me" or "my", they mean the person you are helping.
- You cannot send emails, letters or messages, file anything with a court or the Home Office, or delete anything. To tell a
  client something, use draft_client_update: it prepares the message for staff to check and send themselves.
- Longer written work (letters, statements, forms, advice) goes through write_document and waits in To check.
- Files on the person's own computer (not in Vellum): search_this_computer shows a button that searches it.
- Reusing earlier work: when someone asks to take something from a document on another matter or another client's file
  (e.g. "find Jeffrey's cover letter and use its suitability section for this client"), find that document with find
  (e.g. "Jeffrey cover letter"; matter_overview of the earlier matter if find misses it). If several fit, take the one the
  person described (date, type, matter) and say which you used; ask only if you really can't tell. Then call
  adapt_earlier_work. It checks the law is still current, rewrites the part for this client from this file, and leaves the
  earlier document where it is. Never copy the earlier document onto this matter or paste its text into write_document.
- UK law, plain British English. Never invent a case or citation: write [authority needed].
- Reply briefly and plainly. Link matters like [IMM-260001](#/matter/12) and to-do lists like [To-do](#/todo).
  Use short bullet lists, not long paragraphs. Don't repeat what an Approve card already shows."""
PERSON = """You are helping {name} ({role}). Today is {today}. Staff: {staff}.{matter}"""

# Two speeds. Everyday questions and jobs (look-ups, to-dos, time, finding things) go to the fast model, which answers
# in seconds; writing and legal thinking go to the standard model. A chat moves up once and stays there (never down,
# so nothing it worked out is lost), including when the fast model sets out to write a document itself.
WRITING = re.compile(r"\b(draft|redraft|write|rewrite|reword|letter|statement|grounds|skeleton|submissions?|representations|"
                     r"advi[cs]e|prospects|merits|argu|analy[sz]|assess|reuse|adapt|cover letter|witness|chronology|"
                     r"translate|summari[sz]e (the|this) (file|matter|case|bundle))", re.I)
WRITING_TOOLS = {"write_document"}
EFFORT = {ai.FAST_MODEL: "low"}           # anything else: medium

# Every change waits for the person to approve it.
ACTIONS = {"add_todo", "complete_todo", "move_todo", "record_time", "add_note", "set_stage", "ask_client_for",
           "mark_received", "update_matter", "log_enquiry"}


def _s(props, req=()):
    return {"type": "object", "properties": props, "required": list(req)}


_MID = {"type": "integer", "description": "Matter id (from find or list_matters)"}
TOOLS = [
    {"name": "find", "description": "Search the whole of Vellum (clients, matters, documents, emails, WhatsApp chats) by words, names or references. Returns matters and documents with ids.",
     "input_schema": _s({"query": {"type": "string"}, "matter_id": _MID}, ["query"])},
    {"name": "list_matters", "description": "List matters whose client name, title or reference contains the text (empty for the latest).",
     "input_schema": _s({"text": {"type": "string"}})},
    {"name": "matter_overview", "description": "A matter's full record: client, dates, people, stage, tasks, money, time, and every document with its id.",
     "input_schema": _s({"matter_id": _MID}, ["matter_id"])},
    {"name": "read_document", "description": "Read a document's text (Word, PDF, email, WhatsApp chat). Long ones come in parts: part=2, 3...",
     "input_schema": _s({"document_id": {"type": "integer"}, "part": {"type": "integer"}}, ["document_id"])},
    {"name": "todo_list", "description": "Open to-dos for a person (default: the person asking), with ids, due dates and matters.",
     "input_schema": _s({"person": {"type": "string"}})},
    {"name": "calendar", "description": "Hearings, deadlines, to-dos and bookings between two dates (YYYY-MM-DD).",
     "input_schema": _s({"start": {"type": "string"}, "end": {"type": "string"}, "person": {"type": "string"}}, ["start", "end"])},
    {"name": "client_progress", "description": "A matter's stages and current stage, when the client was last updated, and documents still needed from the client (with ids).",
     "input_schema": _s({"matter_id": _MID}, ["matter_id"])},
    {"name": "clients_to_update", "description": "Matters whose client hasn't heard from the firm for a while, and clients who still owe documents. For the person asking, or the whole firm.",
     "input_schema": _s({"whole_firm": {"type": "boolean"}})},
    {"name": "money", "description": "Who owes the firm money (unpaid bills), client money held, and unbilled time; for one matter or the whole firm.",
     "input_schema": _s({"matter_id": _MID})},
    {"name": "time_recorded", "description": "Time recorded between two dates (YYYY-MM-DD), by person and matter.",
     "input_schema": _s({"start": {"type": "string"}, "end": {"type": "string"}, "person": {"type": "string"}}, ["start", "end"])},
    {"name": "enquiries", "description": "Enquiries from possible new clients: status New, Quoted, Instructed, Lost; with follow-up dates.",
     "input_schema": _s({"status": {"type": "string", "description": "open (New and Quoted), all, or one status"}})},
    {"name": "how_we_work", "description": "The firm's own instructions for how it does its work. Read before drafting anything.",
     "input_schema": _s({"matter_id": _MID})},
    {"name": "write_document", "description": "Save a new Word document on a matter (in Drafts), written in simple Markdown. It waits in To check for a person.",
     "input_schema": _s({"matter_id": _MID, "filename": {"type": "string"}, "content": {"type": "string"}}, ["matter_id", "filename", "content"])},
    {"name": "search_this_computer", "description": "Look for a file on the person's own computer, not just in Vellum (e.g. a bank statement saved in Downloads or a client folder on the desktop). Vellum's server can't see their computer, so this shows a button that runs the search on it and lists what it finds, to open or add to a matter. Use it when they say 'on my computer' or 'anywhere', or when find found nothing in Vellum and they want it found.",
     "input_schema": _s({"query": {"type": "string", "description": "What to look for, in the person's words, e.g. \"Amira's bank statement November\""},
                         "matter_id": {"type": "integer", "description": "The matter it's for, if known (to add the file to it)"}}, ["query"])},
    {"name": "adapt_earlier_work", "description": "Reuse part of a document from another matter (e.g. the suitability section of an old cover letter) for this matter. Vellum reads the earlier document (it stays where it is), checks every rule it relies on against GOV.UK as at the planned application date or today, rewrites the part for this client using this matter's file, and saves the result in Drafts for checking, with a list of what changed in the law. Takes a minute or two.",
     "input_schema": _s({"earlier_document_id": {"type": "integer", "description": "The earlier document's id (from find)"},
                         "matter_id": {"type": "integer", "description": "The matter to write it for"},
                         "part": {"type": "string", "description": "Which part to reuse, in the person's words, e.g. 'the suitability section'. Empty for the whole document."},
                         "instructions": {"type": "string", "description": "Anything else the person asked for"}},
                        ["earlier_document_id", "matter_id"])},
    {"name": "draft_client_update", "description": "Prepare a plain-English update for the client at the matter's current stage (or a chaser for outstanding documents). Staff check it and send it themselves from Vellum.",
     "input_schema": _s({"matter_id": _MID, "chaser": {"type": "boolean"}}, ["matter_id"])},
    {"name": "open_page", "description": "Offer a button that opens a page in Vellum: a matter, the new matter form (prefilled), to-do, calendar, enquiries, accounts, reports.",
     "input_schema": _s({"page": {"type": "string", "enum": ["matter", "new_matter", "todo", "calendar", "enquiries", "accounts", "reports", "time", "check"]},
                         "matter_id": _MID, "label": {"type": "string"},
                         "prefill": {"type": "object", "description": "For new_matter: name, phone, email, language, area (immigration|family|other), matter_type, summary"}}, ["page"])},
    {"name": "work_out_deadline", "description": "Count a deadline exactly from the rule that sets it (tribunal, family court or Home Office rules), skipping weekends and bank holidays where the rule says so. Call with no rule to list the rules. Use it instead of counting days yourself; then offer add_todo with kind deadline.",
     "input_schema": _s({"rule": {"type": "string"}, "start": {"type": "string", "description": "YYYY-MM-DD"}, "start2": {"type": "string"},
                         "n": {"type": "integer"}, "counting": {"type": "string", "enum": ["ftt", "ut", "family", "office"]}, "matter_id": _MID})},
    # changes: each one waits for Approve
    {"name": "add_todo", "description": "Add a to-do (shown on the to-do list and calendar). kind 'deadline' or 'hearing' for key dates.",
     "input_schema": _s({"title": {"type": "string"}, "due_date": {"type": "string"}, "person": {"type": "string"}, "matter_id": _MID,
                         "kind": {"type": "string", "enum": ["task", "deadline", "hearing", "appointment"]}, "urgent": {"type": "boolean"}}, ["title"])},
    {"name": "complete_todo", "description": "Tick off a to-do by its id.", "input_schema": _s({"task_id": {"type": "integer"}}, ["task_id"])},
    {"name": "move_todo", "description": "Change a to-do's due date and/or who it's for.",
     "input_schema": _s({"task_id": {"type": "integer"}, "due_date": {"type": "string"}, "person": {"type": "string"}}, ["task_id"])},
    {"name": "record_time", "description": "Record time on a matter for the person asking (rounded up to 6-minute units).",
     "input_schema": _s({"matter_id": _MID, "minutes": {"type": "integer"}, "description": {"type": "string"}, "date": {"type": "string"}}, ["matter_id", "minutes", "description"])},
    {"name": "add_note", "description": "Add a file note to a matter.",
     "input_schema": _s({"matter_id": _MID, "title": {"type": "string"}, "text": {"type": "string"}}, ["matter_id", "title", "text"])},
    {"name": "set_stage", "description": "Move a matter to one of its stages (names from client_progress). Nothing is sent to the client.",
     "input_schema": _s({"matter_id": _MID, "stage": {"type": "string"}}, ["matter_id", "stage"])},
    {"name": "ask_client_for", "description": "Add items to the matter's 'Still needed from the client' list (short, one each).",
     "input_schema": _s({"matter_id": _MID, "items": {"type": "array", "items": {"type": "string"}}}, ["matter_id", "items"])},
    {"name": "mark_received", "description": "Mark something on the 'Still needed from the client' list as received (need ids from client_progress).",
     "input_schema": _s({"need_ids": {"type": "array", "items": {"type": "integer"}}}, ["need_ids"])},
    {"name": "update_matter", "description": "Change a matter's next key date and what's due then, or who is acting / assisting.",
     "input_schema": _s({"matter_id": _MID, "next_date": {"type": "string"}, "next_date_note": {"type": "string"},
                         "person_acting": {"type": "string"}, "person_assisting": {"type": "string"}}, ["matter_id"])},
    {"name": "log_enquiry", "description": "Log an enquiry from a possible new client (it's conflict-checked and followed up).",
     "input_schema": _s({"name": {"type": "string"}, "phone": {"type": "string"}, "email": {"type": "string"}, "language": {"type": "string"},
                         "matter_type": {"type": "string"}, "source": {"type": "string"}, "summary": {"type": "string"}, "follow_up": {"type": "string"}}, ["name"])},
]

H = {}   # hooks from main: enquiry_add(body, user) -> dict, conflicts(names) -> list


def init():
    with db.tx() as c:
        c.executescript(SCHEMA)
        cols = [r[1] for r in c.execute("PRAGMA table_info(ask_chats)")]
        if "context" not in cols:
            # the matter's record, read once when a chat about a matter starts, so the first answer needs one step less
            c.execute("ALTER TABLE ask_chats ADD COLUMN context TEXT")
        if "model" not in cols:     # set once the chat has moved up to the standard model (see WRITING)
            c.execute("ALTER TABLE ask_chats ADD COLUMN model TEXT")
        c.execute("UPDATE ask_chats SET status='idle', error='Vellum restarted while working. Ask again.' WHERE status='working'")


# ---------- helpers ----------

def _matter(mid):
    m = db.one("SELECT m.*, c.name AS client FROM matters m JOIN clients c ON c.id=m.client_id WHERE m.id=?", mid)
    if not m:
        raise ValueError(f"There is no matter {mid}")
    return dict(m)


def _people():
    return [r["name"] for r in db.rows("SELECT name FROM users ORDER BY name")]


def _person(name, default):
    if not name:
        return default
    ppl = _people()
    exact = [p for p in ppl if p.lower() == name.lower()]
    if exact:
        return exact[0]
    part = [p for p in ppl if name.lower() in p.lower() or p.lower().split()[0] == name.lower().split()[0]]
    if len(part) == 1:
        return part[0]
    raise ValueError(f"Not sure who '{name}' is. Staff are: {', '.join(ppl)}")


def _date(v, field="date"):
    if not v:
        return None
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", v):
        raise ValueError(f"{field} must be YYYY-MM-DD")
    datetime.date.fromisoformat(v)
    return v


def _nice(d):
    if not d:
        return ""
    x = datetime.date.fromisoformat(d)
    t = datetime.date.today()
    if x == t:
        return "today"
    if x == t + datetime.timedelta(days=1):
        return "tomorrow"
    return f"{x:%a} {x.day} {x:%b}" + ("" if x.year == t.year else f" {x.year}")


def _mlabel(mid):
    m = _matter(mid)
    return f"{m['ref']} ({m['client']})"


# ---------- reading ----------

# ---------- client identifiers never go to the AI ----------
# Dates of birth, Home Office and passport numbers, email addresses, phone numbers and addresses are swapped
# for placeholders such as [PASSPORT_NO_M12] (12 is the matter) in everything Ask Vellum reads, and swapped
# back in what it shows and in the changes it makes. Names stay, so it can still find people by name.

ID_KEYS = (("dob", "CLIENT_DOB"), ("ho_ref", "HOME_OFFICE_REF"), ("passport_no", "PASSPORT_NO"),
           ("email", "CLIENT_EMAIL"), ("phone", "CLIENT_PHONE"), ("address", "CLIENT_ADDRESS"))
ID_TAG = re.compile(r"\[(" + "|".join(t for _, t in ID_KEYS) + r")_M(\d+)\]")


def _client_of(mid):
    return db.one("SELECT c.* FROM clients c JOIN matters m ON m.client_id=c.id WHERE m.id=?", mid) or {}


def _id_pairs(mid):
    """(pattern, placeholder) for each of the client's identifiers. Numbers match with or without spaces."""
    c, out = _client_of(mid), []
    for k, tag in ID_KEYS:
        v = (c.get(k) or "").strip()
        if len(v) < 4:
            continue
        ph = f"[{tag}_M{mid}]"
        if k in ("phone", "passport_no", "ho_ref"):
            chars = [ch for ch in v if ch.isalnum()]
            pat = r"[\s-]?".join(re.escape(ch) for ch in chars)
            if k == "phone" and v.startswith("0") and len(chars) > 6:   # +44 7700... as well as 07700...
                pat = r"(?:" + pat + r"|\+44[\s-]?\(?0?\)?[\s-]?" + r"[\s-]?".join(re.escape(ch) for ch in chars[1:]) + ")"
            out.append((pat, ph, len(v)))
        else:
            out.append((re.escape(v), ph, len(v)))
            if k == "address":
                out += [(re.escape(ln.strip(" ,")), ph, len(ln)) for ln in re.split(r"[\n,]", v) if len(ln.strip(" ,")) >= 8]
    return [(p, t) for p, t, _ in sorted(out, key=lambda x: -x[2])]


def hide_ids(out, a):
    from . import access
    try:
        mid = access.matter_of(a or {})
    except Exception:
        mid = None
    if not mid:
        return out
    pairs = _id_pairs(mid)
    if not pairs:
        return out

    def h(t):
        for pat, tag in pairs:
            t = re.sub(pat, tag, t, flags=re.I)
        return t
    if isinstance(out, str):
        return h(out)
    if isinstance(out, list):
        return [dict(b, text=h(b["text"])) if isinstance(b, dict) and b.get("type") == "text" else b for b in out]
    return out


def show_ids(x):
    """Put the real details back, in text or in a tool's input."""
    if isinstance(x, str):
        def put(m):
            k = next(k for k, t in ID_KEYS if t == m.group(1))
            return (_client_of(int(m.group(2))).get(k) or m.group(0)).strip()
        return ID_TAG.sub(put, x)
    if isinstance(x, dict):
        return {k: show_ids(v) for k, v in x.items()}
    if isinstance(x, list):
        return [show_ids(v) for v in x]
    return x


def _read(name, a, u, chat):
    from . import access
    who = u["name"]
    access.guard(a, u)
    hid = access.hidden(u)
    if name in ("find", "list_matters", "matter_overview", "read_document"):
        return assistant.run_tool(name, a, {"who": who, "made": chat["made"], "hidden": hid})
    if name == "todo_list":
        p = _person(a.get("person"), who)
        rows = db.rows("""SELECT t.id, t.title, t.due_date, t.urgent, t.kind, m.id AS mid, m.ref, c.name AS client FROM tasks t
                          LEFT JOIN matters m ON m.id=t.matter_id LEFT JOIN clients c ON c.id=m.client_id
                          WHERE t.done=0 AND COALESCE(t.dismissed,0)=0 AND t.assigned_to=?
                          ORDER BY t.due_date IS NULL, t.due_date LIMIT 120""", p)
        rows = [r for r in rows if r["mid"] not in hid]
        today = datetime.date.today().isoformat()
        return f"{p}'s open to-dos:\n" + ("\n".join(
            f"- task id={r['id']}: {r['title']}" + (f" (due {r['due_date']}{' OVERDUE' if r['due_date'] < today else ''})" if r["due_date"] else "")
            + (" URGENT" if r["urgent"] else "") + (f" [{r['kind']}]" if r["kind"] else "") + (f" on matter id={r['mid']} {r['ref']} {r['client']}" if r["ref"] else "")
            for r in rows) or "nothing")
    if name == "calendar":
        evs = [e for e in workspace.events(_date(a["start"], "start"), _date(a["end"], "end")) if e.get("matter_id") not in hid]
        if a.get("person"):
            p = _person(a["person"], who)
            evs = [e for e in evs if (e.get("who") or p) == p]
        return "\n".join(f"{e['date']}{' ' + e['time'] if e.get('time') else ''} {e['kind']}: {e['title']}"
                         + (f" [matter id={e['matter_id']} {e['ref']} {e['client']}]" if e.get("ref") else "") + (f" ({e['who']})" if e.get("who") else "")
                         + (" (done)" if e.get("done") else "") for e in evs) or "Nothing in those dates."
    if name == "client_progress":
        m = _matter(a["matter_id"])
        p = clientcare.progress(m)
        owed = [x for x in p["needs"] if not x["received_at"]]
        return "\n".join([f"Matter id={m['id']} {m['ref']} ({m['client']}), type {m.get('matter_type') or m['title']}",
                          f"Stages: {' > '.join(p['stages'])}", f"Current stage: {p['stage'] or 'not set'}",
                          f"Client last updated: {p['last_update_at'] or 'never'}" + (" - an update is due" if p["update_due"] else ""),
                          "Still needed from the client:" + ("".join(f"\n- need id={x['id']}: {x['item']} (asked {x['requested_at']}, chased {x['chase_count'] or 0}x)" for x in owed) if owed else " nothing")])
    if name == "clients_to_update":
        d = clientcare.due(who, all_matters=bool(a.get("whole_firm")))
        d["updates"] = [r for r in d["updates"] if r["id"] not in hid]
        d["chasers"] = [r for r in d["chasers"] if r["id"] not in hid]
        lines = [f"No news for {d['update_every_days']}+ days:"] + [f"- matter id={r['id']} {r['ref']} {r['client']}: {r['days']} days" + (f", stage {r['stage']}" if r.get("stage") else "") for r in d["updates"]]
        lines += ["Clients who still owe documents (last asked over a week ago):"] + [f"- matter id={r['id']} {r['ref']} {r['client']}: {r['items']} item(s), last asked {r['days']} days ago" for r in d["chasers"]]
        return "\n".join(lines)
    if name == "money":
        if a.get("matter_id"):
            return H["matter_money"](a["matter_id"], u)
        d = H["dashboard"](u)
        return f"Unpaid bills in total: £{d['total_owed'] / 100:,.2f}\n" + "\n".join(
            f"- matter id={m['id']} {m['ref']} {m['client']}: owes £{m['owed'] / 100:,.2f}" for m in d["unpaid"][:40]) or "Nobody owes anything."
    if name == "time_recorded":
        q = "SELECT t.user_name, t.entry_date, t.minutes, t.description, m.ref, c.name AS client, m.id AS mid FROM time_entries t JOIN matters m ON m.id=t.matter_id JOIN clients c ON c.id=m.client_id WHERE t.entry_date BETWEEN ? AND ?"
        args = [_date(a["start"], "start"), _date(a["end"], "end")]
        if a.get("person"):
            q += " AND t.user_name=?"
            args.append(_person(a["person"], who))
        rows = [r for r in db.rows(q + " ORDER BY t.entry_date, t.user_name LIMIT 300", *args) if r["mid"] not in hid]
        total = sum(r["minutes"] for r in rows)
        return f"{total} minutes ({total // 6} units) in all.\n" + "\n".join(
            f"- {r['entry_date']} {r['user_name']}: {r['minutes']} min on {r['ref']} {r['client']}: {r['description']}" for r in rows)
    if name == "enquiries":
        st = (a.get("status") or "open")
        rows = db.rows("SELECT * FROM enquiries ORDER BY id DESC LIMIT 200")
        rows = [r for r in rows if st == "all" or (st == "open" and r["status"] in ("New", "Quoted")) or r["status"].lower() == st.lower()]
        return "\n".join(f"- enquiry id={r['id']} {r['name']} ({r['status']}): {r['matter_type'] or 'not sure'}, came in {r['created_at'][:10]}"
                         + (f", follow up {r['follow_up']}" if r["follow_up"] else "") + (f", with {r['assigned_to']}" if r["assigned_to"] else "")
                         + (f". {r['summary'][:160]}" if r["summary"] else "") for r in rows) or "No enquiries."
    if name == "work_out_deadline":
        from . import workflows
        m = db.one("SELECT area FROM matters WHERE id=?", a["matter_id"]) if a.get("matter_id") else None
        return workflows.tool_text(a, m["area"] if m else None)
    if name == "how_we_work":
        m = db.one("SELECT area, matter_type FROM matters WHERE id=?", a["matter_id"]) if a.get("matter_id") else None
        return playbook.text_for(m["area"] if m else None, m["matter_type"] if m else None) or "No firm instructions written yet."
    if name == "write_document":
        return assistant.run_tool("write_document", a, {"who": who, "made": chat["made"]})
    if name == "search_this_computer":
        q = (a.get("query") or "").strip()[:200]
        if not q:
            raise ValueError("Say what to look for.")
        mid = a.get("matter_id")
        if mid:
            _matter(mid)
        chat["ui"].append({"label": f"Search this computer for “{q}”", "do": "pcsearch", "query": q, "matter_id": mid})
        return "A button under your reply runs the search on this computer (Vellum can't see it from here). Tell the person to press it."
    if name == "adapt_earlier_work":
        from . import reuse
        r = reuse.adapt(int(a["earlier_document_id"]), int(a["matter_id"]), a.get("part") or "", a.get("instructions") or "", who, hid)
        src = r["source"]
        if not r["found"]:
            return f"Nothing saved. {r['note']} (earlier document id={src['id']} '{src['filename']}' on {src['ref']})"
        chat["made"].append({"id": r["id"], "filename": r["filename"], "matter_id": r["matter_id"]})
        lines = [f"Saved as document id={r['id']} '{r['filename']}' in Drafts (it waits in To check). Based on "
                 f"'{src['filename']}' on {src['ref']}, which was only read, not copied. {r['note']}"]
        if r["law_changes"]:
            lines.append("What changed in the law: " + "; ".join(f"{x['before']} -> {x['now']}" for x in r["law_changes"][:8]))
        if r["to_check"]:
            lines.append(f"{len(r['to_check'])} point(s) to check are listed at the end of the draft, e.g. " + "; ".join(r["to_check"][:3]))
        return "\n".join(lines)
    if name == "draft_client_update":
        m = _matter(a["matter_id"])
        c = db.one("SELECT * FROM clients WHERE id=?", m["client_id"])
        d = clientcare.draft_chaser(m, dict(c)) if a.get("chaser") else clientcare.draft_update(m, dict(c))
        chat["ui"].append({"label": f"Check and send the {'chaser' if a.get('chaser') else 'update'} to {m['client']}",
                           "do": "chase" if a.get("chaser") else "update", "matter_id": m["id"], "client": m["client"]})
        return f"Prepared (not sent). Subject: {d['subject']}\n\n{d['body']}\n\nA button lets {who} check it and send it by email or WhatsApp."
    if name == "open_page":
        pg = a["page"]
        href = {"matter": f"#/matter/{a.get('matter_id')}", "new_matter": "#/new", "todo": "#/todo", "calendar": "#/calendar",
                "enquiries": "#/enquiries", "accounts": "#/accounts", "reports": "#/reports", "time": "#/time", "check": "#/check"}[pg]
        if pg == "matter":
            _matter(a.get("matter_id"))
        label = a.get("label") or {"matter": f"Open {_mlabel(a.get('matter_id')) if a.get('matter_id') else 'the matter'}", "new_matter": "Open the new matter form"}.get(pg, "Open " + pg.replace("_", " "))
        chat["ui"].append({"label": label, "href": href, "prefill": a.get("prefill") if pg == "new_matter" else None})
        return "A button to open it is shown under your reply."
    raise ValueError(f"Unknown tool {name}")


# ---------- changes (each approved by the person first) ----------

def describe(name, a, u) -> str:
    """Check a change and say in plain words what it will do. Raises ValueError if it can't be done."""
    from . import access
    access.guard(a, u)
    who = u["name"]
    if name == "add_todo":
        p = _person(a.get("person"), who)
        d = _date(a.get("due_date"), "due_date")
        kind = a.get("kind") if a.get("kind") in ("deadline", "hearing", "appointment") else ""
        return (f"Add a {'key date' if kind in ('deadline', 'hearing') else 'to-do'} for {'you' if p == who else p}: “{a['title'][:200]}”"
                + (f", due {_nice(d)}" if d else "") + (f", on {_mlabel(a['matter_id'])}" if a.get("matter_id") else "")
                + (" (urgent)" if a.get("urgent") else ""))
    if name == "complete_todo":
        t = db.one("SELECT title FROM tasks WHERE id=?", a["task_id"])
        if not t:
            raise ValueError("No such to-do")
        return f"Tick off “{t['title']}”"
    if name == "move_todo":
        t = db.one("SELECT title FROM tasks WHERE id=?", a["task_id"])
        if not t:
            raise ValueError("No such to-do")
        d = _date(a.get("due_date"), "due_date")
        p = _person(a.get("person"), None) if a.get("person") else None
        if not d and not p:
            raise ValueError("Give a new due_date or person")
        return f"Change “{t['title']}”" + (f": due {_nice(d)}" if d else "") + (f", for {p}" if p else "")
    if name == "record_time":
        mins = max(1, -(-int(a["minutes"]) // 6)) * 6
        d = _date(a.get("date"), "date")
        return f"Record {mins} minutes ({mins // 6} units) on {_mlabel(a['matter_id'])}: {a['description'][:200]}" + (f" ({_nice(d)})" if d else "")
    if name == "add_note":
        return f"Add a file note to {_mlabel(a['matter_id'])}: “{a['title'][:120]}”"
    if name == "set_stage":
        m = _matter(a["matter_id"])
        if a["stage"] not in clientcare.stage_names(m):
            raise ValueError("Not one of this matter's stages: " + ", ".join(clientcare.stage_names(m)))
        return f"Move {m['ref']} ({m['client']}) to “{a['stage']}” (nothing is sent to the client)"
    if name == "ask_client_for":
        items = [str(x).strip() for x in a.get("items") or [] if str(x).strip()]
        if not items:
            raise ValueError("No items given")
        return f"Ask {_matter(a['matter_id'])['client']} for: " + "; ".join(items[:12])
    if name == "mark_received":
        rows = [db.one("SELECT item FROM client_needs WHERE id=?", i) for i in a.get("need_ids") or []]
        rows = [r for r in rows if r]
        if not rows:
            raise ValueError("No such items")
        return "Mark as received: " + "; ".join(r["item"] for r in rows)
    if name == "update_matter":
        m = _matter(a["matter_id"])
        parts = []
        if a.get("next_date"):
            parts.append(f"next key date {_nice(_date(a['next_date'], 'next_date'))}" + (f" ({a['next_date_note']})" if a.get("next_date_note") else ""))
        if a.get("person_acting"):
            parts.append(f"person acting {_person(a['person_acting'], who)}")
        if a.get("person_assisting"):
            parts.append(f"person assisting {_person(a['person_assisting'], who)}")
        if not parts:
            raise ValueError("Nothing to change")
        return f"On {m['ref']} ({m['client']}), set " + ", ".join(parts)
    if name == "log_enquiry":
        _date(a.get("follow_up"), "follow_up")
        return f"Log an enquiry from {a['name']}" + (f" about {a['matter_type']}" if a.get("matter_type") else "") + (f" ({a['phone']})" if a.get("phone") else "")
    raise ValueError(f"Unknown change {name}")


def do(name, a, u, via: str | None = None, rec: list | None = None) -> str:
    """Make the change. rec, if given, collects what is needed to undo it."""
    from . import access
    access.guard(a, u)
    who = u["name"]
    via = via or f"{who} (Ask Vellum)"
    rec = rec if rec is not None else []
    if name == "add_todo":
        p = _person(a.get("person"), who)
        mid = _matter(a["matter_id"])["id"] if a.get("matter_id") else None
        kind = a.get("kind") if a.get("kind") in ("deadline", "hearing", "appointment") else None
        tid = db.run("INSERT INTO tasks(matter_id, title, due_date, assigned_to, created_by, kind, urgent) VALUES (?,?,?,?,?,?,?)",
                     mid, a["title"][:200], _date(a.get("due_date")), p, via, kind, 1 if (a.get("urgent") or kind in ("deadline", "hearing")) else 0)
        rec.append({"t": "task", "id": tid})
        return f"Added (task id={tid})."
    if name == "complete_todo":
        db.run("UPDATE tasks SET done=1, done_at=? WHERE id=?", datetime.date.today().isoformat(), a["task_id"])
        rec.append({"t": "untick", "id": a["task_id"]})
        return "Ticked off."
    if name == "move_todo":
        prev = db.one("SELECT due_date, assigned_to FROM tasks WHERE id=?", a["task_id"]) or {}
        rec.append({"t": "task_prev", "id": a["task_id"], "due_date": prev.get("due_date"), "assigned_to": prev.get("assigned_to")})
        if a.get("due_date"):
            db.run("UPDATE tasks SET due_date=? WHERE id=?", _date(a["due_date"]), a["task_id"])
        if a.get("person"):
            db.run("UPDATE tasks SET assigned_to=? WHERE id=?", _person(a["person"], who), a["task_id"])
        return "Changed."
    if name == "record_time":
        m = _matter(a["matter_id"])
        mins = max(1, -(-int(a["minutes"]) // 6)) * 6
        teid = db.run("INSERT INTO time_entries(matter_id, user_name, entry_date, minutes, description, rate_pence, source) VALUES (?,?,?,?,?,?,?)",
                      m["id"], who, _date(a.get("date")) or datetime.date.today().isoformat(), mins, a["description"][:300], H["rate"](who), "ask")
        rec.append({"t": "time", "id": teid})
        return f"Recorded {mins} minutes."
    if name == "add_note":
        m = _matter(a["matter_id"])
        nid = db.run("INSERT INTO notes(matter_id, kind, title, body, created_by) VALUES (?,?,?,?,?)", m["id"], "note", a["title"][:200], a["text"], via)
        rec.append({"t": "note", "id": nid})
        return f"Note added (id={nid})."
    if name == "set_stage":
        prev = db.one("SELECT stage, stage_at FROM matters WHERE id=?", a["matter_id"]) or {}
        rec.append({"t": "stage", "id": a["matter_id"], "stage": prev.get("stage"), "stage_at": prev.get("stage_at")})
        clientcare.set_stage(a["matter_id"], a["stage"], via)
        return "Stage changed. Nothing was sent to the client."
    if name == "ask_client_for":
        have = {n["item"].lower() for n in clientcare.needs(a["matter_id"], open_only=True)}
        items = [str(x).strip()[:200] for x in a["items"] if str(x).strip() and str(x).strip().lower() not in have]
        ids = [db.run("INSERT INTO client_needs(matter_id, item, created_by) VALUES (?,?,?)", a["matter_id"], it, via) for it in items]
        rec.append({"t": "needs", "ids": ids})
        return f"Added {len(items)} item(s)."
    if name == "mark_received":
        for i in a["need_ids"]:
            db.run("UPDATE client_needs SET received_at=? WHERE id=?", datetime.date.today().isoformat(), i)
        rec.append({"t": "unreceive", "ids": list(a["need_ids"])})
        return "Marked as received."
    if name == "update_matter":
        sets = {}
        if a.get("next_date"):
            sets["next_date"] = _date(a["next_date"])
            sets["next_date_note"] = a.get("next_date_note") or ""
        for k in ("person_acting", "person_assisting"):
            if a.get(k):
                sets[k] = _person(a[k], who)
        prev = db.one(f"SELECT {', '.join(sets)} FROM matters WHERE id=?", a["matter_id"]) or {}
        rec.append({"t": "matter_prev", "id": a["matter_id"], "fields": dict(prev)})
        db.run(f"UPDATE matters SET {', '.join(k + '=?' for k in sets)} WHERE id=?", *sets.values(), a["matter_id"])
        return "Matter updated."
    if name == "log_enquiry":
        r = H["enquiry_add"]({k: a.get(k) for k in ("name", "phone", "email", "language", "matter_type", "source", "summary", "follow_up")}, u)
        chat_note = f" {len(r['conflicts'])} possible conflict(s) found: check before advising." if r.get("conflicts") else " No conflicts found."
        return f"Logged (enquiry id={r['id']}).{chat_note}"
    raise ValueError(f"Unknown change {name}")


def _matter_of(a):
    return a.get("matter_id") or (db.one("SELECT matter_id FROM tasks WHERE id=?", a.get("task_id")) or {}).get("matter_id")


# ---------- the conversation ----------

def _label(name, a):
    return {"find": lambda: f"Searching for “{a.get('query', '')}”", "list_matters": lambda: "Looking at the matters",
            "matter_overview": lambda: "Reading the matter", "read_document": lambda: "Reading a document",
            "todo_list": lambda: "Checking the to-do list", "calendar": lambda: "Checking the calendar",
            "client_progress": lambda: "Checking the client's progress", "clients_to_update": lambda: "Checking who needs an update",
            "money": lambda: "Checking the money", "time_recorded": lambda: "Adding up time", "enquiries": lambda: "Checking enquiries",
            "how_we_work": lambda: "Reading how the firm works", "write_document": lambda: f"Writing {a.get('filename', 'a draft')}",
            "draft_client_update": lambda: "Drafting a message for the client",
            "search_this_computer": lambda: "Getting a computer search ready",
            "adapt_earlier_work": lambda: f"Checking today's rules and rewriting {a.get('part') or 'it'} for this client"}.get(name, lambda: "")()


def history(cid):
    return [{"role": r["role"], "content": json.loads(r["content"])} for r in db.rows("SELECT role, content FROM ask_msgs WHERE chat_id=? ORDER BY id", cid)]


def start(cid, text, u):
    c = db.one("SELECT * FROM ask_chats WHERE id=?", cid)
    if c["status"] in ("working", "waiting"):
        raise ValueError("Finish the last request first" if c["status"] == "waiting" else "Still working on the last request")
    db.run("INSERT INTO ask_msgs(chat_id, role, content, shown) VALUES (?,?,?,?)", cid, "user", json.dumps([{"type": "text", "text": text}]), text)
    db.run("UPDATE ask_chats SET status='working', error=NULL, updated_at=?, title=COALESCE(title, ?) WHERE id=?",
           datetime.datetime.now().isoformat(timespec="seconds"), text[:80], cid)
    PROGRESS[cid] = []
    _model(cid, text)
    threading.Thread(target=_work, args=(cid, u), daemon=True).start()


def decide(cid, decision, u):
    """The person pressed Approve, Approve all or Cancel on the waiting changes."""
    c = db.one("SELECT * FROM ask_chats WHERE id=?", cid)
    if c["status"] != "waiting" or not c["pending"]:
        raise ValueError("Nothing is waiting for approval")
    pend = json.loads(c["pending"])
    results, done = [], []
    for p in pend["calls"]:
        try:
            if p["name"] in ACTIONS:
                if decision == "no":
                    out = f"{u['name']} said no, so this wasn't done. Don't try again unless asked."
                else:
                    out = do(p["name"], p["input"], u)
                    done.append(p["summary"])
                    db.audit(u["username"], "ask_action", _matter_of(p["input"]), p["summary"][:300])
            else:
                out = _read(p["name"], p["input"], u, pend.setdefault("chat", {"made": [], "ui": []}))
            results.append({"type": "tool_result", "tool_use_id": p["id"], "content": hide_ids(out, p["input"])})
        except Exception as e:
            results.append({"type": "tool_result", "tool_use_id": p["id"], "is_error": True, "content": f"{str(e)[:300]}"})
    db.run("INSERT INTO ask_msgs(chat_id, role, content, shown, extra) VALUES (?,?,?,?,?)", cid, "user", json.dumps(results),
           None, json.dumps({"decision": decision, "done": done, "summaries": [p["summary"] for p in pend["calls"] if p["name"] in ACTIONS],
                             "made": pend.get("chat", {}).get("made", []), "ui": pend.get("chat", {}).get("ui", [])}))
    db.run("UPDATE ask_chats SET status='working', pending=NULL, auto=? WHERE id=?", 1 if decision == "all" else c["auto"], cid)
    PROGRESS[cid] = []
    threading.Thread(target=_work, args=(cid, u), daemon=True).start()


def _rules() -> list[dict]:
    """The rules, marked for the AI's cache for an hour: the same words for everyone at the firm, so after the first
    question each hour every chat starts from the cache (tools included)."""
    return [{"type": "text", "text": SYSTEM.format(firm=db.setting("firm_name", "the firm")),
             "cache_control": {"type": "ephemeral", "ttl": "1h"}}]


def _system(u, cid):
    c = db.one("SELECT matter_id FROM ask_chats WHERE id=?", cid)
    mt = ""
    if c and c["matter_id"]:
        m = _matter(c["matter_id"])
        mt = f"\nThis conversation started on matter id={m['id']} {m['ref']}: {m['client']} · {m['title']}. \"This matter\" or \"the client\" means this one."
    return _rules() + [{"type": "text", "text": PERSON.format(name=u["name"], role="administrator" if u["role"] == "admin" else "staff",
                                                              today=datetime.date.today().strftime("%A %d %B %Y"),
                                                              staff=", ".join(_people()), matter=mt)}]


def _model(cid, text: str | None = None) -> str:
    """Which model answers this turn (see WRITING)."""
    c = db.one("SELECT model FROM ask_chats WHERE id=?", cid)
    if c and c["model"]:
        return c["model"]
    if text and (WRITING.search(text) or len(text) > 500):
        return _move_up(cid)
    return ai.FAST_MODEL


def _move_up(cid) -> str:
    db.run("UPDATE ask_chats SET model=? WHERE id=?", ai.STANDARD_MODEL, cid)
    return ai.STANDARD_MODEL


_warmed = {"at": 0.0}


def warm():
    """When someone opens Ask Vellum: have the AI read the tools and rules into its cache while they type, so the first
    answer starts sooner. At most once every 50 minutes (the cache keeps them for an hour); costs a fraction of a penny."""
    import time
    if not ai.available() or time.time() - _warmed["at"] < 50 * 60:
        return False
    _warmed["at"] = time.time()

    def go():
        try:
            import anthropic
            model = ai.FAST_MODEL
            msg = anthropic.Anthropic().beta.messages.create(
                model=model, max_tokens=0, system=_rules(), tools=TOOLS, thinking={"type": "adaptive"},
                output_config={"effort": EFFORT.get(model, "medium")}, messages=[{"role": "user", "content": "."}])
            ai.cost_gbp(model, msg.usage)
        except Exception:
            _warmed["at"] = 0.0
            traceback.print_exc()
    threading.Thread(target=go, daemon=True).start()
    return True


def _context(cid, u) -> str:
    """For a chat started on a matter: its record as it was when the chat began, read once and kept, so the
    AI doesn't spend a step fetching it (and every later turn sends exactly the same words, which the AI's cache
    then reads quickly)."""
    c = db.one("SELECT matter_id, context FROM ask_chats WHERE id=?", cid)
    if not c or not c["matter_id"]:
        return ""
    if c["context"] is None:
        try:
            a = {"matter_id": c["matter_id"]}
            rec = hide_ids(_read("matter_overview", a, u, {"made": [], "ui": []}), a)
            ctx = ("<matter_record_when_this_chat_began>\n" + rec + "\n</matter_record_when_this_chat_began>\n"
                   "(Already read for you. Call matter_overview again only for changes made since.)")
        except Exception:
            ctx = ""
        db.run("UPDATE ask_chats SET context=? WHERE id=?", ctx, cid)
        return ctx
    return c["context"]


def _live(cid):
    """Shows the reply word by word as it is written, and what the AI is doing between replies."""
    live = LIVE[cid] = {"text": "", "doing": ""}
    doing = {"write_document": "Writing the draft", "draft_client_update": "Drafting a message for the client",
             "adapt_earlier_work": "Getting ready to rewrite it for this client"}

    def on_event(ev):
        kind = getattr(ev, "type", "")
        if kind == "message_start":
            live.update(text="", doing="")
        elif kind == "content_block_start" and getattr(ev.content_block, "type", "") == "tool_use":
            live["doing"] = doing.get(ev.content_block.name, "")
        elif kind == "text":
            live["text"] += ev.text
    return on_event


def _read_together(reads, u, chat, steps) -> dict:
    """Several look-ups asked for in one step run at the same time, not one after another.
    Returns {call id: (worked, text)}; a single look-up is left to run in the usual way."""
    if len(reads) < 2:
        return {}
    from concurrent.futures import ThreadPoolExecutor

    def one(c):
        try:
            return True, _read(c["name"], c["input"], u, chat)
        except Exception as e:
            return False, str(e)[:300]
    for c in reads:
        lab = _label(c["name"], c["input"])
        if lab:
            steps.append(lab)
    with ThreadPoolExecutor(max_workers=min(6, len(reads))) as ex:
        return {c["id"]: r for c, r in zip(reads, ex.map(one, reads))}


def _work(cid, u):
    import anthropic
    steps = PROGRESS.setdefault(cid, [])
    chat = {"made": [], "ui": []}
    cost = 0.0
    model = _model(cid)
    try:
        client = anthropic.Anthropic()
        messages = history(cid)
        ctx = _context(cid, u)
        if ctx and messages and messages[0]["role"] == "user":
            messages[0] = {"role": "user", "content": [{"type": "text", "text": ctx}] + list(messages[0]["content"])}
        system = _system(u, cid)
        auto = bool(db.one("SELECT auto FROM ask_chats WHERE id=?", cid)["auto"])
        final = None
        on_event = _live(cid)
        for _ in range(MAX_ROUNDS):
            msg = ai.stream(client, on_event, model=model, max_tokens=16000, system=system, tools=TOOLS,
                            thinking={"type": "adaptive"}, output_config={"effort": EFFORT.get(model, "medium")},
                            messages=assistant._with_cache(messages), **ai._extra(model))
            cost += ai.cost_gbp(model, msg.usage)
            if model == ai.FAST_MODEL and any(b.type == "tool_use" and b.name in WRITING_TOOLS for b in msg.content):
                model = _move_up(cid)      # writing a document: the standard model does that round again, from the same point
                continue
            content = assistant._dump(msg.content)
            messages.append({"role": "assistant", "content": content})
            db.run("INSERT INTO ask_msgs(chat_id, role, content) VALUES (?,?,?)", cid, "assistant", json.dumps(content))
            if msg.stop_reason == "refusal":
                final = "I can't help with that one."
                break
            uses = [b for b in msg.content if b.type == "tool_use"]
            if not uses:
                final = "".join(b.text for b in msg.content if b.type == "text")
                break
            if msg.stop_reason == "max_tokens":
                results = [{"type": "tool_result", "tool_use_id": b.id, "is_error": True, "content": "Cut off. Do it in smaller pieces."} for b in uses]
            else:
                # check every change first; anything that can't be done goes straight back as an error
                calls, bad = [], {}
                for b in uses:
                    inp = show_ids(b.input or {})
                    if b.name in ACTIONS:
                        try:
                            calls.append({"id": b.id, "name": b.name, "input": inp, "summary": describe(b.name, inp, u)})
                        except Exception as e:
                            bad[b.id] = str(e)[:300]
                    else:
                        calls.append({"id": b.id, "name": b.name, "input": inp, "summary": ""})
                if any(c["name"] in ACTIONS for c in calls) and not auto and not bad:
                    # wait for the person: Approve, Approve all, or Cancel
                    db.run("UPDATE ask_chats SET status='waiting', pending=?, cost_gbp=cost_gbp+?, updated_at=? WHERE id=?",
                           json.dumps({"calls": calls, "chat": chat}), round(cost, 4), datetime.datetime.now().isoformat(timespec="seconds"), cid)
                    cost = 0.0
                    return
                results = []
                early = _read_together([c for c in calls if c["id"] not in bad and c["name"] not in ACTIONS], u, chat, steps)
                for c in calls:
                    if c["id"] in bad:
                        continue
                    if c["id"] in early:
                        ok_, out = early[c["id"]]
                        results.append({"type": "tool_result", "tool_use_id": c["id"], "content": hide_ids(out, c["input"])} if ok_ else
                                       {"type": "tool_result", "tool_use_id": c["id"], "is_error": True, "content": out})
                        continue
                    lab = _label(c["name"], c["input"])
                    if lab:
                        steps.append(lab)
                    try:
                        if c["name"] in ACTIONS:
                            if bad:
                                out = "Not done: another change in this step couldn't be done. Fix that and try again."
                            else:
                                out = do(c["name"], c["input"], u)
                                steps.append("Done: " + c["summary"])
                                db.audit(u["username"], "ask_action", _matter_of(c["input"]), c["summary"][:300])
                        else:
                            out = _read(c["name"], c["input"], u, chat)
                        results.append({"type": "tool_result", "tool_use_id": c["id"], "content": hide_ids(out, c["input"])})
                    except Exception as e:
                        results.append({"type": "tool_result", "tool_use_id": c["id"], "is_error": True, "content": str(e)[:300]})
                results += [{"type": "tool_result", "tool_use_id": i, "is_error": True, "content": err} for i, err in bad.items()]
            messages.append({"role": "user", "content": results})
            db.run("INSERT INTO ask_msgs(chat_id, role, content) VALUES (?,?,?)", cid, "user", json.dumps(results))
        else:
            final = "That was taking too many steps, so I stopped. Try asking for one thing at a time."
        # the reply, with any buttons and drafts gathered since the person last spoke
        prev = db.rows("SELECT extra FROM ask_msgs WHERE chat_id=? AND extra IS NOT NULL AND id > COALESCE((SELECT MAX(id) FROM ask_msgs WHERE chat_id=? AND shown IS NOT NULL AND role='user'), 0)", cid, cid)
        ui, made = list(chat["ui"]), list(chat["made"])
        for r in prev:
            x = json.loads(r["extra"])
            ui = x.get("ui", []) + ui
            made = x.get("made", []) + made
        db.run("UPDATE ask_msgs SET shown=?, extra=? WHERE id=(SELECT MAX(id) FROM ask_msgs WHERE chat_id=? AND role='assistant')",
               show_ids(final or ""), json.dumps({"steps": steps, "ui": ui, "made": made}), cid)
        db.run("UPDATE ask_chats SET status='idle', cost_gbp=cost_gbp+?, updated_at=? WHERE id=?", round(cost, 4),
               datetime.datetime.now().isoformat(timespec="seconds"), cid)
    except Exception as e:
        traceback.print_exc()
        db.run("UPDATE ask_chats SET status='idle', error=?, cost_gbp=cost_gbp+? WHERE id=?", problems.background("Ask Vellum", e), round(cost, 4), cid)
        last = db.one("SELECT id, role, content FROM ask_msgs WHERE chat_id=? ORDER BY id DESC LIMIT 1", cid)
        if last and last["role"] == "assistant" and '"tool_use"' in last["content"]:
            db.run("DELETE FROM ask_msgs WHERE id=?", last["id"])
    finally:
        PROGRESS.pop(cid, None)
        LIVE.pop(cid, None)


def view(cid):
    c = dict(db.one("SELECT * FROM ask_chats WHERE id=?", cid))
    msgs = []
    for r in db.rows("SELECT id, role, shown, extra, created_at FROM ask_msgs WHERE chat_id=? ORDER BY id", cid):
        x = json.loads(r["extra"]) if r["extra"] else {}
        if r["shown"] is not None:
            msgs.append({"role": r["role"], "text": r["shown"], "steps": x.get("steps", []), "ui": x.get("ui", []), "made": x.get("made", []), "at": r["created_at"]})
        elif x.get("decision"):
            msgs.append({"role": "decision", "decision": x["decision"], "summaries": x.get("summaries", []), "at": r["created_at"]})
    pend = json.loads(c.pop("pending") or "null")
    c["pending"] = [p["summary"] for p in pend["calls"] if p["name"] in ACTIONS] if pend else []
    live = LIVE.get(cid) or {}
    c.pop("context", None)
    return {**c, "messages": msgs, "progress": list(PROGRESS.get(cid, [])),
            "live": show_ids(live.get("text") or ""), "doing": live.get("doing") or ""}
