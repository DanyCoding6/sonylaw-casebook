"""Agents: hand a whole job on a matter to Vellum.

The fee earner picks a ready-made agent (or one of the firm's own, or just describes the job). Vellum reads the file
and writes a step plan; the fee earner edits and approves it; then the agent works through the plan on its own:
reading documents, putting questions to many documents at once (review tables), drafting letters, statements and
schedules, filling forms, adding to-dos, key dates, file notes and items to ask the client for.

Safety, by design:
- It works on one matter only, and only after a person has approved its plan.
- It stops to ask when it needs a judgment call, and (if the person chose) before each change.
- Every change is listed on the job page with an Undo button; drafts wait in To check.
- It never sends anything to anyone, never files anything, never touches client money and never deletes anything.
- The client's details and the other people on the matter are swapped for placeholders before anything goes to
  the AI, and swapped back in what it writes.
- Every case it cites in a draft is looked up on the official case law sites before anyone relies on it.
- It stops and asks before it spends more than the firm's limit for one job.
"""
import datetime
import json
import re
import threading
import traceback

from . import ai, ask, assistant, clientcare, db, lawupdates, playbook, problems, review

SCHEMA = """
CREATE TABLE IF NOT EXISTS agent_defs (
  id INTEGER PRIMARY KEY, name TEXT NOT NULL, area TEXT, description TEXT, instructions TEXT NOT NULL,
  careful INTEGER DEFAULT 1, shared INTEGER DEFAULT 0, created_by TEXT, created_by_id INTEGER, approved_by TEXT,
  archived INTEGER DEFAULT 0, created_at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS agent_jobs (
  id INTEGER PRIMARY KEY, matter_id INTEGER NOT NULL, user_id INTEGER NOT NULL, user_name TEXT, agent TEXT, title TEXT,
  brief TEXT, instructions TEXT, careful INTEGER DEFAULT 1, plan TEXT, extra TEXT, mode TEXT DEFAULT 'plan',
  status TEXT DEFAULT 'planning', pending TEXT, summary TEXT, next_steps TEXT, made TEXT DEFAULT '[]',
  changes TEXT DEFAULT '[]', ui TEXT DEFAULT '[]', checks TEXT, cost_gbp REAL DEFAULT 0, cap_gbp REAL, error TEXT,
  created_at TEXT DEFAULT CURRENT_TIMESTAMP, updated_at TEXT, finished_at TEXT
);
CREATE TABLE IF NOT EXISTS agent_msgs (id INTEGER PRIMARY KEY, job_id INTEGER NOT NULL, role TEXT, content TEXT);
CREATE TABLE IF NOT EXISTS agent_events (
  id INTEGER PRIMARY KEY, job_id INTEGER NOT NULL, at TEXT DEFAULT CURRENT_TIMESTAMP, step INTEGER, kind TEXT, text TEXT
);
"""

H = {}            # hooks from main: store_document(mid, filename, data, mime, who, username, folder) -> {id}
STOP = set()      # job ids someone asked to stop
MAX_ROUNDS = 70
OFFICIAL_SITES = ["gov.uk", "legislation.gov.uk", "caselaw.nationalarchives.gov.uk", "tribunalsdecisions.service.gov.uk",
                  "judiciary.uk", "justice.gov.uk", "bailii.org", "refworld.org", "ecoi.net",
                  "euaa.europa.eu", "unhcr.org", "sra.org.uk", "lawsociety.org.uk"]

# Ready-made agents. areas: which kinds of matter they're offered on ("*" = all).
PREBUILT = [
    {"key": "catch_up", "name": "Catch me up", "areas": ["*"], "careful": False,
     "description": "Reads the whole file and tells you where it stands, what's due, what's missing and what to do next, with links to the documents.",
     "instructions": "Read the matter record and every document that matters. Then finish with a briefing for the fee earner: "
                     "1) where the matter stands in two or three sentences; 2) the key dates coming up; 3) what is outstanding and from whom "
                     "(client, other side, court, Home Office, third parties); 4) anything missing, inconsistent or risky on the file; "
                     "5) the next three things to do. Link each fact to its document like [name](#/doc/ID). Don't change anything on the matter "
                     "unless a key date clearly isn't on the to-do list yet: then add it."},
    {"key": "latest_letter", "name": "Deal with the latest letter", "areas": ["*"], "careful": True,
     "description": "Works out what the newest letter, email or order asks for and by when, puts the deadlines in, drafts the reply and a note for the client.",
     "instructions": "Find the most recent incoming letter, email, order or direction on the file. Work out exactly what it requires, "
                     "from whom and by when. Add every deadline as a key date (add_todo kind 'deadline', with the real date and how you "
                     "worked it out). Draft the reply or the document it asks for (write_document). If the client needs to know or do "
                     "something, prepare a client update or ask the client for the items needed. Finish with what you did and what the "
                     "fee earner must check."},
    {"key": "hearing_prep", "name": "Get ready for a hearing", "areas": ["immigration", "family"], "careful": True,
     "description": "Chronology, issues, an evidence check across the documents, what's missing, and dated to-dos up to the hearing.",
     "instructions": "Prepare the fee earner for the next hearing. Find the hearing date and any directions. Make a chronology "
                     "(write_document). List the issues the court or tribunal will decide and, for each, the evidence on file for and "
                     "against (use review_documents over the key evidence). List what is missing and who must provide it. Add to-dos with "
                     "dates for every direction and for the bundle, working back from the hearing. Ask the client for missing items. "
                     "Draft a short letter to the client about the hearing: date, place, what to bring, what happens."},
    {"key": "refusal", "name": "Answer a Home Office refusal", "areas": ["immigration"], "careful": True,
     "description": "Every reason for refusal against the evidence on file, the appeal or review deadline, grounds in outline, evidence to get, and a plain-English email for the client.",
     "instructions": "Read the refusal decision in full. Note the decision date, how it was sent, the route (appeal, administrative "
                     "review, fresh claim or none) and work out the deadline with work_out_deadline (say how it was counted). Add it as a "
                     "key date. Use "
                     "review_documents to test each reason for refusal against the evidence on file. Draft (write_document) a refusal "
                     "review: each reason, the legal test, the evidence that answers it, how strong the point is. Then draft grounds of "
                     "appeal or review in outline. Add the evidence still needed to the list to ask the client for. Prepare a plain-English "
                     "client update setting out every option and what happens next. Never cite a case you are not certain of."},
    {"key": "app_ready", "name": "Check an application is ready", "areas": ["immigration"], "careful": True,
     "description": "Goes through each requirement of the route against the evidence on file and lists exactly what's missing before you submit.",
     "instructions": "Work out the route applied for from the file. List each requirement of that route (Immigration Rules and "
                     "the relevant Appendix; mark [CHECK: current version] where you are not certain the rule is current). Use "
                     "review_documents on the evidence to check dates, names, amounts and periods. Draft a requirements checklist "
                     "(write_document): requirement, evidence relied on, any problem. Ask the client for what is missing, with dates if "
                     "documents from abroad take time. Note any money in other currencies needing the OANDA rate."},
    {"key": "disclosure", "name": "Review financial disclosure", "areas": ["family"], "careful": True,
     "description": "Bank statements, payslips and pension papers into one schedule, with gaps, unexplained payments and questions for the other side.",
     "instructions": "Find the financial disclosure on the file (Form E, bank statements, payslips, pension and property "
                     "valuations, mortgage statements). Use review_documents to pull the figures from each. Draft (write_document) a "
                     "schedule of assets, liabilities and income for each party with the source of every figure, a list of gaps and "
                     "periods missing, unexplained large payments, and a draft questionnaire for the other side. Add to-dos for the "
                     "disclosure deadlines on the file."},
    {"key": "statement", "name": "Draft a witness statement", "areas": ["family", "immigration"], "careful": True,
     "description": "A first draft in the client's own words from the attendance notes and documents, with gaps marked for the client to fill.",
     "instructions": "Read the attendance notes, meeting notes, the client's own documents and any directions about statements. "
                     "If there is a Home Office refusal, a review or a judge's decision, list every point held against the client, "
                     "above all credibility points and alleged inconsistencies. For each point that relies on an interview (screening "
                     "or substantive) or an earlier statement, read the record at the questions cited AND the questions before and "
                     "after them (use review_documents on the interview record), and what the client has said about it elsewhere "
                     "(attendance notes, earlier statements, letters). Work out the most likely reason for the apparent problem: a "
                     "mistranslation or a word with two meanings (e.g. 'separated' when the client meant 'divorced'), an interpreter's "
                     "dialect, a question the client misunderstood or answered differently, a date in another calendar, or a point "
                     "taken out of context. Then draft the witness statement for the client (write_document) in the first person, in "
                     "numbered paragraphs, in the order the court or tribunal will need: the client's account, then an answer to each "
                     "point in turn, quoting the refusal paragraph and the interview question numbers, with the suggested answer the "
                     "file supports written in, not left blank. Mark each suggested explanation [SUGGESTED: check with the client] and "
                     "every other gap or uncertain fact [CLIENT TO CONFIRM: ...]. Use only facts from the file. For a family matter there may "
                     "be no refusal: follow FPR Part 22 and Practice Direction 22A (heading with the court, case number and parties; "
                     "whose statement it is; numbered paragraphs in date order; documents referred to as exhibits; the client's "
                     "address left out if it must stay confidential on Form C8). For child arrangements, organise the account around "
                     "the welfare checklist in section 1(3) of the Children Act 1989. For a non-molestation or occupation order "
                     "(FL401), set out each incident with its date, what happened, any injury, police or medical involvement, and the "
                     "effect on the client and the children. End with the correct statement of truth (FPR Practice Direction 17A for "
                     "family proceedings). After the statement, for the solicitor only, add a table: refusal paragraph | the point | "
                     "interview questions | what the record actually says | suggested answer | evidence that would back it up. Add a "
                     "to-do to go through it with the client before the deadline."},
    {"key": "article8", "name": "Build the human rights case", "areas": ["immigration"], "careful": True,
     "description": "Family and private life, the children's best interests and every public interest factor, set out from the evidence, with the gaps.",
     "instructions": "Build the Article 8 case from the file. Set out the family life and private life relied on, with the evidence for each "
                     "(use review_documents over the relationship, residence, children's and medical evidence). Deal with the best interests "
                     "of any children (section 55 of the Borders, Citizenship and Immigration Act 2009) and each public interest consideration "
                     "in section 117B (and 117C if there is a conviction) of the Nationality, Immigration and Asylum Act 2002. Say whether the "
                     "case is put within the Rules (Appendix FM / private life) or outside them, and why. Draft it as a note of argument "
                     "(write_document), list the evidence still needed and ask the client for it. Never cite a case you are not certain of."},
    {"key": "country", "name": "Research the country evidence", "areas": ["immigration"], "careful": True,
     "description": "Finds the current country policy notes, country guidance cases and reports on official sites for the risks this client faces.",
     "instructions": "Work out from the file the client's country, profile and the risks claimed. Search official and recognised sources "
                     "(GOV.UK country policy and information notes, country guidance decisions of the Upper Tribunal, UNHCR, EUAA, Refworld, "
                     "ecoi.net) for the most recent material on each risk. Draft a country evidence note (write_document): for each issue, "
                     "what each source says, with its date, title and link, and which way it cuts. Flag anything older than two years and "
                     "any country guidance case that may have been replaced. Add the key reports to download as to-dos."},
    {"key": "fresh_claim", "name": "Prepare further submissions", "areas": ["immigration"], "careful": True,
     "description": "Compares the new evidence with what was decided before and drafts further submissions on the 'realistic prospect' test.",
     "instructions": "Read the previous refusal and any appeal determination, then the new evidence on file. Use review_documents to list "
                     "each new item: what it shows, its date, whether it was available before and whether it was already considered. Draft "
                     "further submissions (write_document) explaining why the new material is significantly different and, taken with the "
                     "earlier material, has a realistic prospect of success (paragraph 353 of the Immigration Rules; [CHECK: current version]). "
                     "List the evidence still needed and ask the client for it."},
    {"key": "position", "name": "Draft a position statement", "areas": ["family"], "careful": True,
     "description": "Before a family hearing: the background, what the client wants and why, the issues and what the court is asked to order.",
     "instructions": "Read the application, orders, Cafcass and safeguarding letters, statements and attendance notes. Draft a position "
                     "statement for the client (write_document) for the next hearing: the parties and children, short background, the "
                     "orders made so far, the client's position on each issue with reasons tied to the welfare checklist where it is about "
                     "children, safeguarding points, and the orders sought. Keep it short and factual. Add a to-do to file it in time for "
                     "the hearing, working back from the hearing date."},
    {"key": "chase", "name": "Chase what's outstanding", "areas": ["*"], "careful": False,
     "description": "Everything the client, the other side and third parties still owe, with chasers drafted and to-dos to follow up.",
     "instructions": "Find everything outstanding: the client's list of items still needed, overdue to-dos, and anything the "
                     "other side, court, Home Office or third parties were meant to send. Prepare a client chaser if items are owed. "
                     "Draft chasing letters or emails to third parties (write_document). Add follow-up to-dos a week out."},
    {"key": "close", "name": "Get the file ready to close", "areas": ["*"], "careful": False,
     "description": "Checks unbilled time, client money, open to-dos and undertakings, then drafts the closing letter.",
     "instructions": "Check the matter before it is closed: unbilled time, money owed, client money still held (it must be "
                     "returned promptly), open to-dos, items still awaited, original documents to return, and anything else outstanding. "
                     "Draft the closing letter to the client (write_document): outcome, what happens to their file and for how long it "
                     "is kept, original documents returned, and any future dates they must remember (e.g. visa expiry). Add to-dos for "
                     "anything that must be done first. Do not close the file."},
]
PREBUILT_BY_KEY = {a["key"]: a for a in PREBUILT}

PLAN_SYSTEM = """You plan a job for a Vellum agent: an AI that works through ONE matter's file at a high-street law firm in England.
The agent can: read the matter record and every document; search the file; put the same questions to many documents in a
review table (each answer quoted and checked against the document); write drafts (letters, statements, schedules,
chronologies, notes of advice) that wait for a person to check; fill in PDF or Word forms on the file and save official
GOV.UK forms; add to-dos and key dates; add file notes; record time; move the matter to another stage; add items to ask
the client for; prepare (not send) a client update; search official UK websites; and ask the fee earner
a question when it needs a judgment call. It can't send anything, file anything with a court or the Home Office, move
client money or delete anything.

Write a plan of 3 to 9 steps for the fee earner to read, edit and approve. Each step has a short title starting with a
verb and one or two sentences of detail naming the documents or outputs involved. Be specific to THIS matter, using what the
record shows. Reading and checking come first, drafting next, to-dos and dates last. If something essential isn't on the
file, include a step to ask the fee earner or the client for it. Personal details appear as placeholders like
[CLIENT_NAME]; keep them as written."""

RUN_SYSTEM = """You are a Vellum agent carrying out a job on one matter for {name}, at {firm}, a high-street law firm in England.
Today is {today}.

How you work:
- Read before you act: start with matter_overview, then read the documents that matter. Never guess what is on the file.
- Work through the approved plan in order. Call progress when you start each step and when you finish it (with a short note).
- Personal details appear as placeholders like [CLIENT_NAME], [CLIENT_DOB] or [PERSON_1]. Write them exactly as they are,
  including in drafts: Vellum puts the real details back.
- Written work (letters, statements, schedules, chronologies, advice notes) goes in write_document, in Markdown with headings,
  numbered paragraphs, lists and tables as suits it. Drafts wait in To check for a person.
- To put the same questions to several documents, use review_documents: each answer comes back with the words it relied on,
  checked against the document. Treat answers marked "quote not found" with care.
- Key dates: count every rule-based deadline with work_out_deadline, then add_todo with kind 'deadline' or 'hearing' and the real date; say in the title how it was counted.
  Working days leave out weekends and bank holidays in England and Wales.
- {mode_line}
- You never send anything to anyone, never file anything and never delete anything. For the client, use draft_client_update
  or write a draft letter; staff check and send it themselves.
- If you need a judgment call only the fee earner can make (a choice between options, a fact that isn't on the file, whether to
  go ahead with something risky), use ask_fee_earner with two to four short options. Don't ask about anything you can find on
  the file, and don't ask permission for steps already in the plan.
- When the job is done, call finish with a short briefing for the fee earner: what you did, what you found, links to your
  drafts and the key documents like [name](#/doc/ID), and what they must check or do next.
- Plain British English. Short sentences.

Legal rules you must follow:{rules}{house}"""

TOOLS = [
    {"name": "matter_overview", "description": "This matter's full record: client, dates, people, stage, tasks, money, time, and every document with its id.",
     "input_schema": {"type": "object", "properties": {}}},
    {"name": "read_document", "description": "Read a document on this matter (Word, PDF, email, WhatsApp chat). Long ones come in parts: part=2, 3...",
     "input_schema": {"type": "object", "properties": {"document_id": {"type": "integer"}, "part": {"type": "integer"}}, "required": ["document_id"]}},
    {"name": "search_file", "description": "Search this matter's documents, emails and chats for words or names.",
     "input_schema": {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]}},
    {"name": "client_progress", "description": "The matter's stages, its current stage, when the client was last updated, and documents still needed from the client (with ids).",
     "input_schema": {"type": "object", "properties": {}}},
    {"name": "money", "description": "Money on this matter: unpaid bills, client money held, unbilled time, fee estimate.",
     "input_schema": {"type": "object", "properties": {}}},
    {"name": "key_dates", "description": "This matter's to-dos, deadlines and hearings (open and done), with ids.",
     "input_schema": {"type": "object", "properties": {}}},
    {"name": "how_we_work", "description": "The firm's own instructions for this kind of work. Read before drafting.",
     "input_schema": {"type": "object", "properties": {}}},
    {"name": "work_out_deadline", "description": "Count a deadline exactly from the rule that sets it (tribunal or family court rules, Home Office rules), skipping weekends and England and Wales bank holidays where the rule says so. Call with no rule to list the rules. Always use this instead of counting days yourself, and quote its working and authority. Add the result with add_todo (kind deadline).",
     "input_schema": {"type": "object", "properties": {"rule": {"type": "string", "description": "rule key from the list"},
                                                       "start": {"type": "string", "description": "YYYY-MM-DD: the date the rule counts from"},
                                                       "start2": {"type": "string", "description": "YYYY-MM-DD: second date, only where the rule asks for one"},
                                                       "n": {"type": "integer", "description": "number of days, only for custom_after / custom_before"},
                                                       "counting": {"type": "string", "enum": ["ftt", "ut", "family", "office"], "description": "only for custom rules"}}}},
    {"name": "review_documents", "description": "Put the same questions to several documents on this matter. Returns a table: one row per document, one column per question, every answer quoted and checked against the document. The table is saved on the matter for staff to check.",
     "input_schema": {"type": "object", "properties": {"title": {"type": "string"}, "document_ids": {"type": "array", "items": {"type": "integer"}},
                                                       "questions": {"type": "array", "items": {"type": "string"}, "description": "Short questions, e.g. 'Date of the decision', 'Closing balance'"}},
                      "required": ["title", "document_ids", "questions"]}},
    {"name": "write_document", "description": "Save a Word document on this matter (in Drafts), written in Markdown. It waits in To check.",
     "input_schema": {"type": "object", "properties": {"filename": {"type": "string"}, "content": {"type": "string"}}, "required": ["filename", "content"]}},
    {"name": "form_fields", "description": "List the boxes in a fillable PDF or Word form that is on this matter.",
     "input_schema": {"type": "object", "properties": {"document_id": {"type": "integer"}}, "required": ["document_id"]}},
    {"name": "fill_form", "description": "Fill a PDF or Word form on this matter. values: {field name: value}. Saves a filled copy in Drafts for checking.",
     "input_schema": {"type": "object", "properties": {"document_id": {"type": "integer"}, "values": {"type": "object"}, "filename": {"type": "string"}},
                      "required": ["document_id", "values"]}},
    {"name": "save_official_form", "description": "Download an official form from a GOV.UK, justice.gov.uk or judiciary.uk address onto this matter.",
     "input_schema": {"type": "object", "properties": {"url": {"type": "string"}, "filename": {"type": "string"}}, "required": ["url"]}},
    {"name": "convert_currency", "description": "Convert money to pounds at the OANDA rate for a date (the rate the Home Office uses).",
     "input_schema": {"type": "object", "properties": {"amount": {"type": "number"}, "currency": {"type": "string"}, "date": {"type": "string"}}, "required": ["amount", "currency"]}},
    {"name": "draft_client_update", "description": "Prepare (not send) a plain-English update for the client at the matter's current stage, or a chaser for documents still owed.",
     "input_schema": {"type": "object", "properties": {"chaser": {"type": "boolean"}}}},
    # changes
    {"name": "add_todo", "description": "Add a to-do on this matter. kind 'deadline' or 'hearing' for key dates.",
     "input_schema": {"type": "object", "properties": {"title": {"type": "string"}, "due_date": {"type": "string"}, "person": {"type": "string"},
                                                       "kind": {"type": "string", "enum": ["task", "deadline", "hearing", "appointment"]}, "urgent": {"type": "boolean"}},
                      "required": ["title"]}},
    {"name": "complete_todo", "description": "Tick off a to-do on this matter by its id.",
     "input_schema": {"type": "object", "properties": {"task_id": {"type": "integer"}}, "required": ["task_id"]}},
    {"name": "move_todo", "description": "Change a to-do's due date or who it's for.",
     "input_schema": {"type": "object", "properties": {"task_id": {"type": "integer"}, "due_date": {"type": "string"}, "person": {"type": "string"}}, "required": ["task_id"]}},
    {"name": "add_note", "description": "Add a file note to this matter (it waits in To check).",
     "input_schema": {"type": "object", "properties": {"title": {"type": "string"}, "text": {"type": "string"}}, "required": ["title", "text"]}},
    {"name": "record_time", "description": "Record time on this matter for the person who started the job (6-minute units, rounded up).",
     "input_schema": {"type": "object", "properties": {"minutes": {"type": "integer"}, "description": {"type": "string"}}, "required": ["minutes", "description"]}},
    {"name": "set_stage", "description": "Move this matter to one of its stages (names from client_progress). Nothing is sent to the client.",
     "input_schema": {"type": "object", "properties": {"stage": {"type": "string"}}, "required": ["stage"]}},
    {"name": "ask_client_for", "description": "Add items to the list of what's still needed from the client (short, one each).",
     "input_schema": {"type": "object", "properties": {"items": {"type": "array", "items": {"type": "string"}}}, "required": ["items"]}},
    {"name": "mark_received", "description": "Mark items on the client's list as received (ids from client_progress).",
     "input_schema": {"type": "object", "properties": {"need_ids": {"type": "array", "items": {"type": "integer"}}}, "required": ["need_ids"]}},
    {"name": "update_matter", "description": "Change this matter's next key date and what's due then.",
     "input_schema": {"type": "object", "properties": {"next_date": {"type": "string"}, "next_date_note": {"type": "string"}}, "required": ["next_date"]}},
    # control
    {"name": "progress", "description": "Say you are starting or have finished a step of the plan (numbered from 1).",
     "input_schema": {"type": "object", "properties": {"step": {"type": "integer"}, "status": {"type": "string", "enum": ["started", "done", "skipped"]},
                                                       "note": {"type": "string"}}, "required": ["step", "status"]}},
    {"name": "ask_fee_earner", "description": "Stop and ask the fee earner something only they can decide. Give 2-4 short options.",
     "input_schema": {"type": "object", "properties": {"question": {"type": "string"}, "options": {"type": "array", "items": {"type": "string"}}},
                      "required": ["question"]}},
    {"name": "finish", "description": "The job is done: give the fee earner a short briefing (Markdown) and the next steps for them.",
     "input_schema": {"type": "object", "properties": {"summary": {"type": "string"}, "next_steps": {"type": "array", "items": {"type": "string"}}},
                      "required": ["summary"]}},
]
CHANGES = {"add_todo", "complete_todo", "move_todo", "add_note", "record_time", "set_stage", "ask_client_for", "mark_received", "update_matter"}
# things it makes (drafts, tables) need no approval: they wait in To check and can be removed with Undo
MAKES = {"write_document", "fill_form", "save_official_form", "review_documents"}


def init():
    with db.tx() as c:
        c.executescript(SCHEMA)
        c.execute("UPDATE agent_jobs SET status='stopped', error='Vellum restarted while this job was running. Press Carry on to pick it up again.' "
                  "WHERE status IN ('running','planning')")


def _now():
    return datetime.datetime.now().isoformat(timespec="seconds")


def cap_default() -> float:
    try:
        return max(0.5, float(db.setting("agent_cap_gbp", "3") or 3))
    except ValueError:
        return 3.0


# ---------- which agents ----------

def catalogue(area: str | None, u: dict) -> list[dict]:
    out = [{"key": a["key"], "name": a["name"], "description": a["description"], "careful": a["careful"], "own": False,
            "suggested": "*" in a["areas"] or (area or "") in a["areas"]} for a in PREBUILT]
    for d in db.rows("SELECT * FROM agent_defs WHERE archived=0 AND (shared=1 OR created_by_id=?) ORDER BY name", u["id"]):
        out.append({"key": f"firm:{d['id']}", "name": d["name"], "description": d["description"] or "", "careful": bool(d["careful"]),
                    "own": True, "shared": bool(d["shared"]), "created_by": d["created_by"],
                    "suggested": not d["area"] or d["area"] == "*" or d["area"] == (area or "")})
    return out


def _definition(key: str | None, u: dict) -> dict:
    if not key:
        return {"key": "", "name": "", "instructions": "", "careful": True}
    if key in PREBUILT_BY_KEY:
        return PREBUILT_BY_KEY[key]
    if key.startswith("firm:"):
        d = db.one("SELECT * FROM agent_defs WHERE id=? AND archived=0", int(key[5:]))
        if d and (d["shared"] or d["created_by_id"] == u["id"]):
            return {"key": key, "name": d["name"], "instructions": d["instructions"], "careful": bool(d["careful"])}
    raise ValueError("No such agent")


# ---------- privacy ----------

def _pairs(mid):
    client, people = review._who(mid)
    return review.pairs(client, people)


def _redact_out(out, prs):
    if isinstance(out, str):
        return review.redact(out, prs)
    if isinstance(out, list):
        return [{**b, "text": review.redact(b["text"], prs)} if b.get("type") == "text" else b for b in out]
    return out


def _restore_in(x, prs):
    if isinstance(x, str):
        return review.restore(x, prs)
    if isinstance(x, list):
        return [_restore_in(v, prs) for v in x]
    if isinstance(x, dict):
        return {k: _restore_in(v, prs) for k, v in x.items()}
    return x


# ---------- starting: the plan ----------

def create(mid: int, u: dict, key: str | None, brief: str) -> int:
    d = _definition(key, u)
    brief = (brief or "").strip()[:4000]
    if not d["instructions"] and not brief:
        raise ValueError("Choose an agent or describe the job")
    jid = db.run("""INSERT INTO agent_jobs(matter_id, user_id, user_name, agent, title, brief, instructions, careful, cap_gbp, updated_at)
                    VALUES (?,?,?,?,?,?,?,?,?,?)""", mid, u["id"], u["name"], d["key"], d["name"] or brief[:80], brief,
                 d["instructions"], 1 if d["careful"] else 0, cap_default(), _now())
    event(jid, None, "start", f"{u['name']} asked for: {d['name'] or brief[:200]}")
    threading.Thread(target=_plan, args=(jid,), daemon=True).start()
    return jid


def event(jid, step, kind, text):
    db.run("INSERT INTO agent_events(job_id, step, kind, text) VALUES (?,?,?,?)", jid, step, kind, (text or "")[:1000])


def _overview(mid):
    return assistant.run_tool("matter_overview", {"matter_id": mid}, {"who": "agent", "made": []})


def _plan(jid):
    import anthropic
    j = db.one("SELECT * FROM agent_jobs WHERE id=?", jid)
    try:
        prs = _pairs(j["matter_id"])
        m = db.one("SELECT area, matter_type FROM matters WHERE id=?", j["matter_id"])
        house = playbook.text_for(m["area"], m["matter_type"]) or ""
        content = (f"<matter>\n{_overview(j['matter_id'])}\n</matter>\n"
                   + (f"<how_the_firm_works>\n{house[:12000]}\n</how_the_firm_works>\n" if house else "")
                   + (f"<the_job name=\"{j['title']}\">\n{j['instructions']}\n</the_job>\n" if j["instructions"] else "")
                   + (f"<what_the_fee_earner_asked>\n{j['brief']}\n</what_the_fee_earner_asked>\n" if j["brief"] else "")
                   + f"Today is {datetime.date.today():%A %d %B %Y}. Write the plan.")
        schema = {"type": "object", "additionalProperties": False, "required": ["title", "steps"], "properties": {
            "title": {"type": "string", "description": "A short name for the job, e.g. 'Answer the refusal of 3 March'"},
            "steps": {"type": "array", "items": {"type": "object", "additionalProperties": False, "required": ["title", "detail"],
                                                 "properties": {"title": {"type": "string"}, "detail": {"type": "string"}}}}}}
        model = ai.STANDARD_MODEL
        msg = anthropic.Anthropic().messages.create(
            model=model, max_tokens=6000, system=PLAN_SYSTEM,
            output_config={"effort": "medium", "format": {"type": "json_schema", "schema": schema}},
            messages=[{"role": "user", "content": review.redact(content, prs)}], **ai._extra(model))
        if msg.stop_reason == "refusal":
            raise RuntimeError("The AI declined to plan this job")
        out = json.loads("".join(b.text for b in msg.content if getattr(b, "type", "") == "text"))
        steps = [{"title": review.restore(s["title"], prs)[:200], "detail": review.restore(s["detail"], prs)[:800], "on": True, "status": ""}
                 for s in out.get("steps", [])][:12]
        if not steps:
            raise RuntimeError("No plan came back. Try describing the job differently.")
        db.run("UPDATE agent_jobs SET status='plan_ready', plan=?, title=?, cost_gbp=cost_gbp+?, updated_at=? WHERE id=?",
               json.dumps(steps), review.restore(out.get("title") or j["title"], prs)[:120], ai.cost_gbp(model, msg.usage), _now(), jid)
        event(jid, None, "plan", f"Plan ready: {len(steps)} steps. Waiting for approval.")
    except Exception as e:
        traceback.print_exc()
        db.run("UPDATE agent_jobs SET status='failed', error=?, updated_at=? WHERE id=?",
               "Couldn't plan the job. " + problems.background("Planning a job", e), _now(), jid)


def approve(jid: int, steps: list[dict], extra: str, mode: str, u: dict):
    j = db.one("SELECT * FROM agent_jobs WHERE id=?", jid)
    if j["status"] != "plan_ready":
        raise ValueError("This plan has already been approved or cancelled")
    clean = [{"title": str(s.get("title") or "").strip()[:200], "detail": str(s.get("detail") or "").strip()[:800], "status": ""}
             for s in steps if s.get("on", True) and str(s.get("title") or "").strip()][:15]
    if not clean:
        raise ValueError("Keep at least one step")
    db.run("UPDATE agent_jobs SET plan=?, extra=?, mode=?, status='running', updated_at=? WHERE id=?",
           json.dumps(clean), (extra or "").strip()[:4000], "ask" if mode == "ask" else "plan", _now(), jid)
    event(jid, None, "approved", f"{u['name']} approved the plan ({len(clean)} steps"
          + (", asking before each change)" if mode == "ask" else ")"))
    db.audit(u["username"], "agent_approved", j["matter_id"], f"{j['title']} ({len(clean)} steps)")
    _go(jid)


def _go(jid):
    STOP.discard(jid)
    threading.Thread(target=_run, args=(jid,), daemon=True).start()


# ---------- the work ----------

def _system(j, u_name):
    m = db.one("SELECT area, matter_type FROM matters WHERE id=?", j["matter_id"])
    house = playbook.text_for(m["area"], m["matter_type"]) or ""
    rules = ai.GROUND_RULES.split("Rules you must follow:")[-1].split("- Personal details appear")[0]
    return RUN_SYSTEM.format(
        name=u_name, firm=db.setting("firm_name", "the firm"), today=datetime.date.today().strftime("%A %d %B %Y"),
        mode_line=("Every change (to-dos, key dates, notes, time, stage, items for the client) waits for the fee earner's Approve, "
                   "so make the change straight away rather than asking in words." if j["mode"] == "ask" else
                   "The fee earner approved the plan, so make the changes it needs straight away. Every change is listed for them "
                   "afterwards with an Undo button."),
        rules=rules, house=(f"\n\nHow the firm works (follow it):\n{house[:12000]}" if house else "")
    ) + lawupdates.context(m["area"])


def _first_message(j):
    plan = json.loads(j["plan"])
    lines = [f"The job: {j['title']}"]
    if j["instructions"]:
        lines.append(j["instructions"])
    if j["brief"]:
        lines.append(f"What {j['user_name'].split()[0]} asked for: {j['brief']}")
    lines.append("\nThe approved plan:")
    lines += [f"{i + 1}. {s['title']}: {s['detail']}" for i, s in enumerate(plan)]
    if j["extra"]:
        lines.append(f"\nExtra instructions from {j['user_name'].split()[0]}: {j['extra']}")
    lines.append("\nStart now.")
    return [{"type": "text", "text": "\n".join(lines)}]


def _msgs(jid):
    return [{"role": r["role"], "content": json.loads(r["content"])} for r in db.rows("SELECT role, content FROM agent_msgs WHERE job_id=? ORDER BY id", jid)]


def _add_msg(jid, role, content):
    db.run("INSERT INTO agent_msgs(job_id, role, content) VALUES (?,?,?)", jid, role, json.dumps(content))


def _user(j):
    u = db.one("SELECT id, name, username, role FROM users WHERE id=?", j["user_id"])
    return dict(u) if u else {"id": j["user_id"], "name": j["user_name"], "username": j["user_name"], "role": "staff"}


def _jget(jid, col):
    return json.loads(db.one(f"SELECT {col} FROM agent_jobs WHERE id=?", jid)[col] or "[]")


def _jset(jid, col, val):
    db.run(f"UPDATE agent_jobs SET {col}=?, updated_at=? WHERE id=?", json.dumps(val), _now(), jid)


def _run(jid):
    import anthropic
    j = dict(db.one("SELECT * FROM agent_jobs WHERE id=?", jid))
    u = _user(j)
    prs = _pairs(j["matter_id"])
    cost = 0.0
    model = ai.MODEL if j["careful"] else ai.STANDARD_MODEL
    try:
        db.run("UPDATE agent_jobs SET status='running', error=NULL, updated_at=? WHERE id=?", _now(), jid)
        messages = _msgs(jid)
        if not messages:
            first = _first_message(j)
            first = [{"type": "text", "text": review.redact(first[0]["text"], prs)}]
            _add_msg(jid, "user", first)
            messages = [{"role": "user", "content": first}]
        system = review.redact(_system(j, u["name"]), prs)
        tools = list(TOOLS) + [{"type": "web_search_20260318", "name": "web_search", "max_uses": 6, "allowed_domains": OFFICIAL_SITES}]
        client = anthropic.Anthropic()
        for _ in range(MAX_ROUNDS):
            if jid in STOP:
                STOP.discard(jid)
                db.run("UPDATE agent_jobs SET status='stopped', error='Stopped by hand.', cost_gbp=cost_gbp+?, updated_at=? WHERE id=?", round(cost, 4), _now(), jid)
                event(jid, None, "stopped", "Stopped.")
                return
            spent = (db.one("SELECT cost_gbp FROM agent_jobs WHERE id=?", jid)["cost_gbp"] or 0) + cost
            cap = db.one("SELECT cap_gbp FROM agent_jobs WHERE id=?", jid)["cap_gbp"] or cap_default()
            if spent > cap:
                db.run("UPDATE agent_jobs SET status='asking', pending=?, cost_gbp=cost_gbp+?, updated_at=? WHERE id=?",
                       json.dumps({"kind": "budget", "spent": round(spent, 2)}), round(cost, 4), _now(), jid)
                event(jid, None, "ask", f"Paused: this job has cost £{spent:.2f}, over the £{cap:.2f} limit.")
                return
            with client.beta.messages.stream(model=model, max_tokens=24000, system=system, tools=tools,
                                             thinking={"type": "adaptive"}, output_config={"effort": "high" if j["careful"] else "medium"},
                                             messages=assistant._with_cache(messages), **ai._extra(model)) as stream:
                msg = stream.get_final_message()
            searches = getattr(getattr(msg.usage, "server_tool_use", None), "web_search_requests", 0) or 0
            cost += ai.cost_gbp(model, msg.usage, searches)
            content = assistant._dump(msg.content)
            messages.append({"role": "assistant", "content": content})
            _add_msg(jid, "assistant", content)
            for b in msg.content:
                if b.type == "server_tool_use":
                    event(jid, None, "search", f"Searching official sites: {(b.input or {}).get('query', '')}")
            if msg.stop_reason == "refusal":
                raise RuntimeError("The AI declined to carry on with this job.")
            uses = [b for b in msg.content if b.type == "tool_use"]
            if not uses:
                text = "".join(b.text for b in msg.content if b.type == "text")
                _done(jid, review.restore(text, prs), [], cost, u, prs)
                return
            if msg.stop_reason == "max_tokens":
                results = [{"type": "tool_result", "tool_use_id": b.id, "is_error": True, "content": "Cut off. Do it in smaller pieces."} for b in uses]
                messages.append({"role": "user", "content": results})
                _add_msg(jid, "user", results)
                continue
            calls = [{"id": b.id, "name": b.name, "input": _restore_in(b.input or {}, prs)} for b in uses]
            # in "ask before each change" mode, changes wait for the person
            if j["mode"] == "ask" and any(c["name"] in CHANGES for c in calls):
                for c in calls:
                    if c["name"] in CHANGES:
                        try:
                            c["summary"] = ask.describe(c["name"], _scoped(c["name"], c["input"], j), u)
                        except Exception as e:
                            c["error"] = str(e)[:300]
                db.run("UPDATE agent_jobs SET status='approving', pending=?, cost_gbp=cost_gbp+?, updated_at=? WHERE id=?",
                       json.dumps({"kind": "approve", "calls": calls}), round(cost, 4), _now(), jid)
                event(jid, None, "ask", "Waiting for approval of " + "; ".join(c.get("summary", c["name"]) for c in calls if c["name"] in CHANGES)[:900])
                return
            results, paused, finished = [], None, None
            for c in calls:
                if c["name"] == "ask_fee_earner":
                    paused = c
                    continue
                if c["name"] == "finish":
                    finished = c
                    results.append({"type": "tool_result", "tool_use_id": c["id"], "content": "Finished."})
                    continue
                out, extra_cost = _call(jid, j, c, u, prs)
                cost += extra_cost
                results.append({"type": "tool_result", "tool_use_id": c["id"], **out})
            if paused:
                q = paused["input"]
                db.run("UPDATE agent_jobs SET status='asking', pending=?, cost_gbp=cost_gbp+?, updated_at=? WHERE id=?",
                       json.dumps({"kind": "question", "id": paused["id"], "question": q.get("question", ""),
                                   "options": [str(o)[:200] for o in (q.get("options") or [])][:4], "results": results}),
                       round(cost, 4), _now(), jid)
                event(jid, None, "ask", "Question for you: " + q.get("question", "")[:500])
                return
            messages.append({"role": "user", "content": results})
            _add_msg(jid, "user", results)
            if finished:
                _done(jid, finished["input"].get("summary", ""), finished["input"].get("next_steps") or [], cost, u, prs)
                return
        raise RuntimeError("The job took too many steps, so it stopped. Look at what it did, then press Carry on if it should go on.")
    except Exception as e:
        traceback.print_exc()
        said = problems.background("Running a job", e)
        db.run("UPDATE agent_jobs SET status='stopped', error=?, cost_gbp=cost_gbp+?, updated_at=? WHERE id=?", said, round(cost, 4), _now(), jid)
        event(jid, None, "error", said)
        last = db.one("SELECT id, role, content FROM agent_msgs WHERE job_id=? ORDER BY id DESC LIMIT 1", jid)
        if last and last["role"] == "assistant" and '"tool_use"' in last["content"]:
            db.run("DELETE FROM agent_msgs WHERE id=?", last["id"])


def _scoped(name, a, j):
    """Pin a change to this job's matter, and refuse anything on another matter."""
    a = dict(a)
    mid = j["matter_id"]
    if name in ("complete_todo", "move_todo"):
        t = db.one("SELECT matter_id FROM tasks WHERE id=?", a.get("task_id"))
        if not t or t["matter_id"] != mid:
            raise ValueError("That to-do isn't on this matter")
    if name == "mark_received":
        for i in a.get("need_ids") or []:
            r = db.one("SELECT matter_id FROM client_needs WHERE id=?", i)
            if not r or r["matter_id"] != mid:
                raise ValueError("That item isn't on this matter's list")
    if name in ("add_todo", "add_note", "record_time", "set_stage", "ask_client_for", "update_matter"):
        a["matter_id"] = mid
    if name == "add_todo" and not a.get("person"):
        m = db.one("SELECT person_acting, person_responsible, fee_earner FROM matters WHERE id=?", mid)
        a["person"] = m["person_acting"] or m["person_responsible"] or m["fee_earner"] or None
    return a


def _change(jid, j, name, a, u, summary=None):
    a = _scoped(name, a, j)
    summary = summary or ask.describe(name, a, u)
    rec = []
    out = ask.do(name, a, u, via=f"{u['name']}'s agent", rec=rec)
    if name == "add_note":
        for r in rec:
            db.run("UPDATE notes SET kind='ai_draft' WHERE id=?", r["id"])
    ch = _jget(jid, "changes")
    ch.append({"summary": summary, "rec": rec, "at": _now()})
    _jset(jid, "changes", ch)
    event(jid, None, "change", summary)
    db.audit(u["username"], "agent_change", j["matter_id"], summary[:300])
    return out


def _made(jid, j, u, doc_id, filename, kind="document"):
    m = _jget(jid, "made")
    m.append({"id": doc_id, "filename": filename, "kind": kind})
    _jset(jid, "made", m)
    ch = _jget(jid, "changes")
    ch.append({"summary": f"Saved “{filename}” in Drafts (waiting in To check)", "rec": [{"t": "doc", "id": doc_id}], "at": _now()})
    _jset(jid, "changes", ch)
    db.audit(u["username"], "agent_draft", j["matter_id"], filename[:200])


def _call(jid, j, c, u, prs):
    """Run one tool. Returns ({content | is_error+content}, extra cost)."""
    name, a, mid = c["name"], c["input"], j["matter_id"]
    extra = 0.0
    try:
        if name == "progress":
            plan = _jget(jid, "plan")
            i = int(a.get("step") or 0) - 1
            if 0 <= i < len(plan):
                plan[i]["status"] = a.get("status") or "started"
                if a.get("note"):
                    plan[i]["note"] = review.restore(str(a["note"]), prs)[:400]
                _jset(jid, "plan", plan)
                event(jid, i + 1, a.get("status"), (f"Step {i + 1} " + {"started": "started", "done": "done", "skipped": "skipped"}.get(a.get("status"), ""))
                      + (f": {plan[i]['note']}" if a.get("note") else f": {plan[i]['title']}"))
            out = "Noted."
        elif name == "matter_overview":
            event(jid, None, "read", "Reading the matter record")
            out = _overview(mid)
        elif name == "read_document":
            d = db.one("SELECT id, matter_id, filename FROM documents WHERE id=? AND deleted_at IS NULL", a.get("document_id"))
            if not d or d["matter_id"] != mid:
                raise ValueError("That document isn't on this matter")
            event(jid, None, "read", f"Reading {d['filename']}")
            out = assistant.run_tool("read_document", a, {"who": u["name"], "made": []})
        elif name == "search_file":
            event(jid, None, "read", f"Searching the file for “{a.get('query', '')}”")
            out = assistant.run_tool("find", {"query": a.get("query", ""), "matter_id": mid}, {"who": u["name"], "made": []})
        elif name in ("client_progress", "money", "how_we_work"):
            event(jid, None, "read", {"client_progress": "Checking the client's progress", "money": "Checking the money",
                                      "how_we_work": "Reading how the firm works"}[name])
            out = ask._read(name, {"matter_id": mid}, u, {"made": [], "ui": []})
        elif name == "work_out_deadline":
            from . import workflows
            out = workflows.tool_text(a, (db.one("SELECT area FROM matters WHERE id=?", mid) or {}).get("area"))
            if a.get("rule"):
                event(jid, None, "read", "Working out a deadline")
        elif name == "key_dates":
            rows = db.rows("SELECT id, title, due_date, done, kind, assigned_to, urgent FROM tasks WHERE matter_id=? AND COALESCE(dismissed,0)=0 ORDER BY done, due_date IS NULL, due_date", mid)
            out = "\n".join(f"- task id={r['id']}: {r['title']}" + (f" (due {r['due_date']})" if r["due_date"] else "") + (f" [{r['kind']}]" if r["kind"] else "")
                            + (f" for {r['assigned_to']}" if r["assigned_to"] else "") + (" DONE" if r["done"] else "") for r in rows) or "No to-dos on this matter."
        elif name == "review_documents":
            event(jid, None, "make", f"Building a review table: {a.get('title', '')}")
            tid = review.create(mid, a.get("title") or "Review table", a.get("questions") or [], a.get("document_ids") or [],
                                f"{u['name']}'s agent", job_id=jid)
            extra = review.fill(tid)
            m = _jget(jid, "made")
            m.append({"id": tid, "filename": a.get("title") or "Review table", "kind": "review"})
            _jset(jid, "made", m)
            out = f"Review table id={tid} saved on the matter:\n\n" + review.as_text(tid)
        elif name == "write_document":
            fn = re.sub(r'[\\/:*?"<>|\r\n]+', " ", a.get("filename") or "Draft").strip()[:120] or "Draft"
            if not fn.lower().endswith(".docx"):
                fn += ".docx"
            r = H["store_document"](mid, fn, assistant.md_to_docx(a.get("content") or ""),
                                    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                                    f"{u['name']}'s agent (Agent)", u["username"], "Drafts")
            _made(jid, j, u, r["id"], fn)
            texts = _jget(jid, "ui")     # keep the drafts' words for the citation check at the end
            texts.append({"draft_text": (a.get("content") or "")[:60000], "id": r["id"]})
            _jset(jid, "ui", texts)
            event(jid, None, "make", f"Drafted {fn}")
            out = f"Saved as document id={r['id']} '{fn}' in Drafts. Link: [{fn}](#/doc/{r['id']})"
        elif name in ("form_fields", "fill_form"):
            d = db.one("SELECT matter_id, filename FROM documents WHERE id=? AND deleted_at IS NULL", a.get("document_id"))
            if not d or d["matter_id"] != mid:
                raise ValueError("That document isn't on this matter")
            chat = {"who": u["name"], "made": []}
            event(jid, None, "make" if name == "fill_form" else "read", ("Filling in " if name == "fill_form" else "Looking at the boxes in ") + d["filename"])
            out = assistant.run_tool(name, a, chat)
            for x in chat["made"]:
                _made(jid, j, u, x["id"], x["filename"])
        elif name == "save_official_form":
            chat = {"who": u["name"], "made": []}
            event(jid, None, "make", f"Saving an official form from {a.get('url', '')[:120]}")
            out = assistant.run_tool("save_official_form", {**a, "matter_id": mid}, chat)
        elif name == "convert_currency":
            out = assistant.run_tool("convert_currency", a, {"who": u["name"], "made": []})
        elif name == "draft_client_update":
            m = dict(db.one("SELECT m.*, c.name AS client FROM matters m JOIN clients c ON c.id=m.client_id WHERE m.id=?", mid))
            cl = dict(db.one("SELECT * FROM clients WHERE id=?", m["client_id"]))
            dft = clientcare.draft_chaser(m, cl) if a.get("chaser") else clientcare.draft_update(m, cl)
            ui = _jget(jid, "ui")
            ui.append({"label": f"Check and send the {'chaser' if a.get('chaser') else 'update'} to the client", "do": "chase" if a.get("chaser") else "update", "matter_id": mid})
            _jset(jid, "ui", ui)
            event(jid, None, "make", "Prepared a message for the client (not sent)")
            out = f"Prepared (not sent). Subject: {dft['subject']}\n\n{dft['body']}\n\nThe fee earner checks and sends it from Vellum."
        elif name in CHANGES:
            out = _change(jid, j, name, a, u)
        else:
            raise ValueError(f"Unknown tool {name}")
        return {"content": _redact_out(out, prs)}, extra
    except Exception as e:
        return {"is_error": True, "content": review.redact(str(e)[:400], prs)}, extra


def _done(jid, summary, next_steps, cost, u, prs):
    summary = review.restore(summary or "", prs)
    next_steps = [review.restore(str(s), prs)[:300] for s in next_steps][:10]
    # every case cited in what it wrote is looked up before anyone relies on it
    texts = [x["draft_text"] for x in _jget(jid, "ui") if isinstance(x, dict) and x.get("draft_text")] + [summary]
    allt = "\n\n".join(texts)
    checks = None
    cites = ai.check_citations(allt)
    if cites:
        try:
            event(jid, None, "check", f"Checking {len(cites)} case citation(s) on the official case law sites")
            verified, c2 = ai.verify_citations(review.redact(allt, prs), cites)
            cost += c2
            checks = verified
        except Exception as e:
            checks = [{"citation": c["citation"], "status": "unchecked", "note": f"Couldn't check automatically ({e.__class__.__name__}). Check by hand."} for c in cites]
    ui = [x for x in _jget(jid, "ui") if not (isinstance(x, dict) and x.get("draft_text"))]
    db.run("""UPDATE agent_jobs SET status='done', summary=?, next_steps=?, checks=?, ui=?, pending=NULL, cost_gbp=cost_gbp+?,
              finished_at=?, updated_at=? WHERE id=?""", summary, json.dumps(next_steps), json.dumps(checks) if checks is not None else None,
           json.dumps(ui), round(cost, 4), _now(), _now(), jid)
    plan = _jget(jid, "plan")
    for s in plan:
        if s.get("status") in ("", None, "started"):
            s["status"] = "done"
    _jset(jid, "plan", plan)
    event(jid, None, "done", "Finished.")
    j = db.one("SELECT matter_id, title FROM agent_jobs WHERE id=?", jid)
    db.audit(u["username"], "agent_finished", j["matter_id"], j["title"][:200])


# ---------- the person steps in ----------

def answer(jid: int, text: str, u: dict):
    j = db.one("SELECT * FROM agent_jobs WHERE id=?", jid)
    p = json.loads(j["pending"] or "null")
    if j["status"] != "asking" or not p:
        raise ValueError("Nothing is waiting for an answer")
    if p["kind"] == "budget":
        raise ValueError("Use Keep going or Stop")
    prs = _pairs(j["matter_id"])
    results = p.get("results", []) + [{"type": "tool_result", "tool_use_id": p["id"],
                                       "content": review.redact(f"{u['name']} answered: {text.strip()[:2000]}", prs)}]
    _add_msg(jid, "user", results)
    db.run("UPDATE agent_jobs SET pending=NULL, status='running' WHERE id=?", jid)
    event(jid, None, "answer", f"{u['name']}: {text.strip()[:300]}")
    _go(jid)


def budget(jid: int, go: bool, u: dict):
    j = db.one("SELECT * FROM agent_jobs WHERE id=?", jid)
    p = json.loads(j["pending"] or "null")
    if j["status"] != "asking" or not p or p["kind"] != "budget":
        raise ValueError("Nothing is waiting")
    if not go:
        db.run("UPDATE agent_jobs SET status='stopped', pending=NULL, error='Stopped at the spending limit.' WHERE id=?", jid)
        event(jid, None, "stopped", f"{u['name']} stopped it at the spending limit.")
        return
    db.run("UPDATE agent_jobs SET pending=NULL, status='running', cap_gbp=? WHERE id=?", round((j["cost_gbp"] or 0) + cap_default(), 2), jid)
    event(jid, None, "answer", f"{u['name']} let it carry on (up to another £{cap_default():.2f}).")
    _go(jid)


def decide(jid: int, decision: str, u: dict):
    """Approve, Approve the rest without asking, or Skip the waiting changes."""
    j = dict(db.one("SELECT * FROM agent_jobs WHERE id=?", jid))
    p = json.loads(j["pending"] or "null")
    if j["status"] != "approving" or not p:
        raise ValueError("Nothing is waiting for approval")
    prs = _pairs(j["matter_id"])
    results, finished, paused = [], None, None
    for c in p["calls"]:
        if c["name"] == "finish":
            finished = c
            results.append({"type": "tool_result", "tool_use_id": c["id"], "content": "Finished."})
            continue
        if c["name"] == "ask_fee_earner":
            paused = c
            continue
        if c["name"] in CHANGES:
            if c.get("error"):
                out = {"is_error": True, "content": review.redact(c["error"], prs)}
            elif decision == "no":
                out = {"content": f"{u['name']} said no to this, so it wasn't done. Don't try it again unless asked."}
            else:
                try:
                    out = {"content": _redact_out(_change(jid, j, c["name"], c["input"], u, c.get("summary")), prs)}
                except Exception as e:
                    out = {"is_error": True, "content": review.redact(str(e)[:300], prs)}
        else:
            out, _ = _call(jid, j, c, u, prs)
        results.append({"type": "tool_result", "tool_use_id": c["id"], **out})
    event(jid, None, "answer", {"once": f"{u['name']} approved", "all": f"{u['name']} approved this and the rest", "no": f"{u['name']} said no"}[decision])
    if paused:
        q = paused["input"]
        db.run("UPDATE agent_jobs SET status='asking', pending=?, mode=? WHERE id=?",
               json.dumps({"kind": "question", "id": paused["id"], "question": q.get("question", ""), "options": q.get("options") or [], "results": results}),
               "plan" if decision == "all" else j["mode"], jid)
        return
    _add_msg(jid, "user", results)
    db.run("UPDATE agent_jobs SET pending=NULL, status='running', mode=? WHERE id=?", "plan" if decision == "all" else j["mode"], jid)
    if finished:
        _done(jid, finished["input"].get("summary", ""), finished["input"].get("next_steps") or [], 0.0, u, prs)
        return
    _go(jid)


def stop(jid: int, u: dict):
    j = db.one("SELECT status FROM agent_jobs WHERE id=?", jid)
    if j["status"] == "running":
        STOP.add(jid)
        event(jid, None, "stopping", f"{u['name']} asked it to stop.")
    elif j["status"] in ("plan_ready", "asking", "approving", "planning"):
        db.run("UPDATE agent_jobs SET status='cancelled', pending=NULL, updated_at=? WHERE id=?", _now(), jid)
        event(jid, None, "stopped", f"{u['name']} cancelled it.")


def resume(jid: int, u: dict):
    j = db.one("SELECT status FROM agent_jobs WHERE id=?", jid)
    if j["status"] != "stopped":
        raise ValueError("Only a stopped job can carry on")
    last = db.one("SELECT role FROM agent_msgs WHERE job_id=? ORDER BY id DESC LIMIT 1", jid)
    if last and last["role"] == "assistant":
        _add_msg(jid, "user", [{"type": "text", "text": "Carry on from where you stopped."}])
    elif last and last["role"] == "user":
        pass
    db.run("UPDATE agent_jobs SET cap_gbp=MAX(COALESCE(cap_gbp,0), cost_gbp + ?) WHERE id=?", cap_default(), jid)
    event(jid, None, "answer", f"{u['name']} asked it to carry on.")
    _go(jid)


def undo(jid: int, idx: int, u: dict) -> str:
    j = db.one("SELECT matter_id FROM agent_jobs WHERE id=?", jid)
    ch = _jget(jid, "changes")
    if not 0 <= idx < len(ch) or ch[idx].get("undone"):
        raise ValueError("Nothing to undo there")
    for r in reversed(ch[idx]["rec"]):
        t = r["t"]
        if t == "task":
            db.run("DELETE FROM tasks WHERE id=?", r["id"])
        elif t == "untick":
            db.run("UPDATE tasks SET done=0, done_at=NULL WHERE id=?", r["id"])
        elif t == "task_prev":
            db.run("UPDATE tasks SET due_date=?, assigned_to=? WHERE id=?", r["due_date"], r["assigned_to"], r["id"])
        elif t == "time":
            te = db.one("SELECT invoice_id FROM time_entries WHERE id=?", r["id"])
            if te and te["invoice_id"]:
                raise ValueError("That time has already been billed, so it can't be undone here")
            db.run("DELETE FROM time_entries WHERE id=?", r["id"])
        elif t == "note":
            db.run("DELETE FROM notes WHERE id=?", r["id"])
        elif t == "stage":
            db.run("UPDATE matters SET stage=?, stage_at=? WHERE id=?", r["stage"], r["stage_at"], r["id"])
        elif t == "needs":
            for i in r["ids"]:
                db.run("DELETE FROM client_needs WHERE id=? AND received_at IS NULL", i)
        elif t == "unreceive":
            for i in r["ids"]:
                db.run("UPDATE client_needs SET received_at=NULL WHERE id=?", i)
        elif t == "matter_prev":
            f = r["fields"]
            if f:
                db.run(f"UPDATE matters SET {', '.join(k + '=?' for k in f)} WHERE id=?", *f.values(), r["id"])
        elif t == "doc":
            db.run("UPDATE documents SET deleted_at=?, deleted_by=? WHERE id=? AND deleted_at IS NULL", _now(), u["name"], r["id"])
    ch[idx]["undone"] = f"{u['name']}, {_now()[:16].replace('T', ' ')}"
    _jset(jid, "changes", ch)
    event(jid, None, "undo", f"{u['name']} undid: {ch[idx]['summary']}")
    db.audit(u["username"], "agent_undo", j["matter_id"], ch[idx]["summary"][:300])
    return ch[idx]["summary"]


# ---------- looking at it ----------

def view(jid: int) -> dict:
    j = dict(db.one("SELECT * FROM agent_jobs WHERE id=?", jid))
    for k in ("plan", "made", "changes", "ui", "next_steps", "checks"):
        j[k] = json.loads(j[k]) if j.get(k) else ([] if k != "checks" else None)
    j["ui"] = [x for x in j["ui"] if not x.get("draft_text")]
    p = json.loads(j.pop("pending") or "null")
    if p and p["kind"] == "approve":
        j["waiting"] = {"kind": "approve", "changes": [c.get("summary") or c.get("error") for c in p["calls"] if c["name"] in CHANGES]}
    elif p and p["kind"] == "question":
        j["waiting"] = {"kind": "question", "question": review.restore(p["question"], _pairs(j["matter_id"])), "options": p.get("options", [])}
    elif p and p["kind"] == "budget":
        j["waiting"] = {"kind": "budget", "spent": p["spent"]}
    for c in j["changes"]:
        c.pop("rec", None)
    j["events"] = db.rows("SELECT at, step, kind, text FROM agent_events WHERE job_id=? ORDER BY id", jid)
    j["reviews"] = db.rows("SELECT id, title, status FROM review_tables WHERE job_id=?", jid)
    m = db.one("SELECT m.ref, m.title, c.name AS client FROM matters m JOIN clients c ON c.id=m.client_id WHERE m.id=?", j["matter_id"])
    j["matter"] = m
    j["model"] = "careful" if j["careful"] else "standard"
    return j


def jobs_for(mid: int) -> list[dict]:
    return db.rows("SELECT id, title, status, user_name, cost_gbp, created_at, finished_at FROM agent_jobs WHERE matter_id=? ORDER BY id DESC LIMIT 50", mid)
