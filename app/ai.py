"""AI helpers (Claude API).

Confidentiality measures:
  1. Nothing is sent unless ANTHROPIC_API_KEY is set by the firm.
  2. Before sending, the client's name, date of birth, Home Office ref,
     passport number, email and phone are swapped for placeholders, and
     swapped back in the answer. (Names inside documents of *other* people
     are not caught - this reduces, not removes, personal data sent.)
  3. Every request is written to the audit log (what, who, which matter).
  4. Every answer is scanned for case citations. Each is listed for the
     solicitor to verify on the National Archives Find Case Law site, and
     anything that does not look like a UK citation is flagged in red.
"""
import base64
import io
import os
import re
import urllib.parse

MODEL = os.environ.get("CASEBOOK_MODEL", "claude-opus-5-5")                       # careful legal work
STANDARD_MODEL = os.environ.get("CASEBOOK_STANDARD_MODEL", "claude-sonnet-5-5")   # everyday summaries, emails, translations
FAST_MODEL = os.environ.get("CASEBOOK_FAST_MODEL", "claude-haiku-5-5")            # spotting dates, sorting, estimating
# list prices, US$ per million tokens (input, output, cache read)
PRICES = {"claude-opus-5-5": (4, 20, 0.2), "claude-sonnet-5-5": (2, 10, 0.1), "claude-haiku-5-5": (0.1, 0.5, 0.01)}
# fast speed: the same model writing up to 2.5 times quicker, at this multiple of the price (used only while a person waits)
FAST_PRICE = {"claude-opus-5-5": 2.0}
# jobs that don't need the strongest model
STANDARD_TASKS = {"summarise", "email", "translate", "bank_statements", "ask", "chronology", "evidence_table"}



AI_IMAGE_TYPES = ("image/jpeg", "image/png", "image/gif", "image/webp")


def prepare_image(data: bytes, mime: str | None) -> tuple[bytes, str] | None:
    """A photo or scan ready for the AI to read: turned the right way up (phones store photos sideways
    with a note to rotate them), shrunk to a size the AI reads well, and as JPEG if it was TIFF or BMP.
    None if it isn't a picture that can be read."""
    try:
        from PIL import Image, ImageOps
        try:
            import pillow_heif                      # iPhone photos, where the support is installed
            pillow_heif.register_heif_opener()
        except ImportError:
            pass
        img = Image.open(io.BytesIO(data))
        if getattr(img, "is_animated", False) and mime in AI_IMAGE_TYPES and len(data) < 4_500_000:
            return data, mime
        img = ImageOps.exif_transpose(img)
        if max(img.size) > 2000 or len(data) > 3_500_000 or mime not in AI_IMAGE_TYPES or img.mode not in ("RGB", "L"):
            img.thumbnail((2000, 2000))
            img = img.convert("RGB")
            out = io.BytesIO()
            img.save(out, "JPEG", quality=85, optimize=True)
            return out.getvalue(), "image/jpeg"
        out = io.BytesIO()
        fmt = {"image/png": "PNG", "image/webp": "WEBP", "image/gif": "GIF"}.get(mime, "JPEG")
        img.save(out, fmt, **({"quality": 90} if fmt == "JPEG" else {}))
        return out.getvalue(), ("image/jpeg" if fmt == "JPEG" else mime)
    except Exception:
        return (data, mime) if mime in AI_IMAGE_TYPES and len(data) < 4_500_000 else None

def cost_gbp(model: str, usage, searches: int = 0, batch: bool = False) -> float:
    """Rough cost in pounds (US$ list price x 0.8). Cache writes are 1.25x the input price (5-minute cache; 2x for an hour),
    web searches $10 per 1,000, and work sent as a batch (results within a day) half price."""
    pin, pout, pcache = next((v for k, v in PRICES.items() if model and model.startswith(k)), PRICES["claude-opus-5-5"])
    cr = getattr(usage, "cache_read_input_tokens", 0) or 0
    cw = getattr(usage, "cache_creation_input_tokens", 0) or 0
    if model and model.startswith("claude-haiku") and (usage.input_tokens or 0) + cr + cw > 100_000:
        pin, pout, pcache = 0.5, 2.5, 0.05          # Haiku's price for prompts over 100,000 tokens
    cw_1h = getattr(getattr(usage, "cache_creation", None), "ephemeral_1h_input_tokens", 0) or 0
    cw_1h = cw_1h if isinstance(cw_1h, (int, float)) else 0
    usd = ((usage.input_tokens or 0) * pin + (cw - cw_1h) * pin * 1.25 + cw_1h * pin * 2 + cr * pcache
           + (usage.output_tokens or 0) * pout) / 1e6
    if getattr(usage, "speed", None) == "fast":
        usd *= next((v for k, v in FAST_PRICE.items() if model and model.startswith(k)), 2.0)
    usd = usd * (0.5 if batch else 1) + searches * 0.01
    gbp = round(usd * 0.8, 4)
    _note_spend(gbp)
    return gbp


SPEND_SCHEMA = "CREATE TABLE IF NOT EXISTS ai_spend (month TEXT PRIMARY KEY, gbp REAL NOT NULL DEFAULT 0, calls INTEGER NOT NULL DEFAULT 0)"


def init():
    from . import db
    db.run(SPEND_SCHEMA)


def _note_spend(gbp: float):
    """A running total for each month, so Settings can show what the AI has cost the firm.
    Called once for every AI call (cost_gbp is worked out once per call)."""
    if gbp <= 0:
        return
    try:
        import datetime
        from . import db
        db.run("INSERT INTO ai_spend(month, gbp, calls) VALUES (?,?,1) ON CONFLICT(month) DO UPDATE SET "
               "gbp=gbp+excluded.gbp, calls=calls+1", datetime.date.today().strftime("%Y-%m"), gbp)
    except Exception:
        pass


def spend() -> dict:
    import datetime
    from . import db
    this = datetime.date.today().replace(day=1)
    last = (this - datetime.timedelta(days=1)).replace(day=1)
    got = {r["month"]: r for r in db.rows("SELECT * FROM ai_spend WHERE month IN (?,?)", this.strftime("%Y-%m"), last.strftime("%Y-%m"))}
    t, l = got.get(this.strftime("%Y-%m")), got.get(last.strftime("%Y-%m"))
    return {"this_month": round(t["gbp"], 2) if t else 0.0, "this_month_calls": t["calls"] if t else 0,
            "last_month": round(l["gbp"], 2) if l else 0.0}


# --- the firm's monthly AI budget (Settings › AI) ---

DEFAULT_BUDGET_GBP = 150


def budget_gbp() -> float:
    """The monthly budget in pounds an admin set (0 means no budget)."""
    from . import db
    try:
        return max(0.0, float(db.setting("ai_budget_gbp", str(DEFAULT_BUDGET_GBP)) or 0))
    except ValueError:
        return float(DEFAULT_BUDGET_GBP)


def budget_used_up() -> bool:
    b = budget_gbp()
    if not b:
        return False
    try:
        return spend()["this_month"] >= b
    except Exception:
        return False


def _paused_key() -> str:
    import datetime
    return "ai_paused_" + datetime.date.today().strftime("%Y-%m")


def budget() -> dict:
    """Spend this month against the budget, for Settings › AI."""
    from . import db
    s = spend()
    b = budget_gbp()
    try:
        paused = int(db.setting(_paused_key(), "0") or 0)
    except ValueError:
        paused = 0
    return {**s, "budget": b, "used_up": bool(b) and s["this_month"] >= b, "paused": paused, "fast": fast_on()}


# ---------- answers a person is waiting for ----------

_fast_off_until = 0.0     # fast speed refused for this account (not just busy): don't ask again for a while


def fast_on() -> bool:
    """Settings › AI: write faster while someone waits (on unless an admin turns it off)."""
    from . import db
    return db.setting("ai_fast", "1") == "1"


def stream(client, on_event=None, live: bool = True, **kwargs):
    """One streamed request, returning the final message. on_event sees every event as it arrives (for showing
    progress). live: a person is waiting, so where the firm allows it the model writes at fast speed (same model,
    same answer, quicker, about twice the price). If fast speed is busy or not open to this account, the same
    request goes again at normal speed straight away."""
    global _fast_off_until
    import time
    import anthropic
    model = kwargs.get("model") or ""
    if live and model in FAST_PRICE and time.time() >= _fast_off_until and fast_on():
        try:
            return _stream(client.with_options(max_retries=0), on_event, speed="fast", **kwargs)
        except anthropic.APIStatusError as e:
            if e.status_code < 429 and re.search(r"speed|fast", str(e), re.I):
                _fast_off_until = time.time() + 3600     # not offered to this account: normal speed for an hour
        except anthropic.APIConnectionError:
            pass
    return _stream(client, on_event, **kwargs)


def _stream(client, on_event, **kwargs):
    with client.beta.messages.stream(**kwargs) as st:
        if on_event:
            for ev in st:
                on_event(ev)
        return st.get_final_message()


def partial_json(text: str) -> dict:
    """The finished parts of a JSON object the AI is still writing: every complete value, with the brackets
    still open closed off. Lists can be part-written; an object inside shows only once it is whole.
    {} until there is something whole to show."""
    text = (text or "").lstrip()
    if not text.startswith("{"):
        return {}
    import json
    stack, in_str, esc, cut = [], False, False, None
    whole = lambda st: all(c == "]" for c in st[1:])     # nothing open but the answer itself and lists
    for i, ch in enumerate(text):
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
        elif ch == '"':
            in_str = True
        elif ch in "{[":
            stack.append("}" if ch == "{" else "]")
            if whole(stack):
                cut = (i + 1, "".join(reversed(stack)))
        elif ch in "}]":
            if stack:
                stack.pop()
            if whole(stack):
                cut = (i + 1, "".join(reversed(stack)))
        elif ch == "," and whole(stack):
            cut = (i, "".join(reversed(stack)))
    if not cut:
        return {}
    try:
        out = json.loads(text[:cut[0]] + cut[1])
    except ValueError:
        return {}
    return out if isinstance(out, dict) else {}


def automatic_ok(job: str) -> bool:
    """May an automatic AI job (one nobody asked for just now) run? Not once the monthly budget is used up:
    it waits, and the first time this happens in a month the admin is told on the problems list.
    Work a person starts themselves is never stopped by the budget."""
    if not budget_used_up():
        return True
    from . import db, problems
    key = _paused_key()
    try:
        n = int(db.setting(key, "0") or 0)
    except ValueError:
        n = 0
    db.run("INSERT INTO settings(key, value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", key, str(n + 1))
    if n == 0:
        problems.record("budget", "Monthly AI budget",
                        f"The monthly AI budget of £{budget_gbp():.0f} is used up, so automatic AI jobs are paused until next month "
                        f"(first one paused: {job}). People's own AI requests still run. An admin can raise the budget in Settings › AI.")
    return False


def _extra(model: str) -> dict:
    """Server-side fallback if a request is declined (not offered for Haiku)."""
    if model.startswith("claude-haiku"):
        return {}
    return {"betas": ["server-side-fallback-2026-07-01"], "fallbacks": "default"}

GROUND_RULES = """You are a careful assistant to a solicitor at a small law firm in England
practising family, immigration, asylum and human rights law.

Rules you must follow:
- The law is the law of England and Wales and UK immigration law. Never rely on
  US, Canadian, Australian or other foreign authorities.
- Cite ONLY authorities you are certain exist, with full neutral citations
  (e.g. [2023] UKSC 42, [2019] EWCA Civ 1234, [2024] UKUT 123 (IAC)). If you are not
  certain a case exists or says what you claim, do not cite it; write
  "[authority needed - solicitor to find]" instead. A missing citation is
  acceptable; an invented one is a professional disaster.
- Refer to Immigration Rules paragraphs, Appendix names, statutes and Home Office
  guidance by their real names. If unsure of a paragraph number, say so.
- Mark anything you are unsure about with [CHECK].
- The Immigration Rules, Home Office guidance, fees, forms, financial thresholds, court rules and practice
  directions change often. Apply the rules in force today (or on the date that matters, e.g. the date of
  application), not what you remember. If you can't confirm something is current, say so with
  [CHECK: current version]. Never present out-of-date rules as current.
- Money in other currencies: always give the amount in pounds as well, converted at the OANDA rate (the rate
  the Home Office uses) for the date that matters: normally the date of application, or today if not yet
  made. Show the original amount, the rate, its date and the pounds figure. If you don't have the OANDA rate,
  write [CHECK: OANDA rate for <currency> on <date>] instead of guessing. Never use another source's rate.
- Personal details appear as placeholders like [CLIENT_NAME]. Keep the placeholders
  exactly as written.
- Write in plain British English. This is a draft for a solicitor to review,
  not advice to a client."""

TASKS = {
    "summarise": "Summarise this document for the matter file. Start with one line saying what the document is, who sent it and its date. Then list: key facts, any deadlines or directions (with dates), and what the firm needs to do next.",
    "email": "Draft a short, clear email to the client explaining this document in plain English and what happens next. Do not give dates you cannot see in the document. Add a subject line.",
    "translate": "Translate this document into English. Keep the layout (headings, lists, tables) as far as possible. Put anything illegible in [illegible]. At the end add a short translator's note listing any words that were uncertain. State the source language at the top.",
    "refusal_review": """Review this Home Office refusal decision as a thorough immigration solicitor would when preparing an appeal or fresh claim.
Produce:
1. Summary of the decision: application type, date, which Immigration Rules / Appendix / Article 8 / Refugee Convention / humanitarian protection limbs were refused, and the appeal or review route and deadline stated in the letter.
2. A numbered table of EVERY reason for refusal, in the order the letter gives them, with: the letter's paragraph number, what the Home Office says, the legal test that applies, what evidence would answer it, and how strong the point looks for the client (weak / arguable / strong) with one line why.
3. Credibility findings, if any, and each specific inconsistency alleged. Where the letter cites interview questions, read the record at those questions and the ones before and after, and say what the client actually said and the likely reason for the apparent inconsistency (e.g. a mistranslation or a word with two meanings such as 'separated' and 'divorced', a misunderstood question, a different calendar), with a suggested answer marked [SUGGESTED: check with the client].
4. Points the Home Office did NOT consider, or misapplied (e.g. section 55 best interests of children, Article 8 outside the Rules, policy guidance ignored, evidence overlooked).
5. Country information questions: a list of specific factual questions about the country of origin that the appeal will need answered (these feed the country research tool).
6. Evidence checklist for the client: what documents to gather.
Be exhaustive: missing a point is worse than including a weak one.""",
    "skeleton": """Draft a skeleton argument for the appellant for the solicitor/counsel to review, using the documents given.
Follow the structure expected by the First-tier Tribunal (IAC) / Upper Tribunal practice directions: heading, introduction, issues, brief relevant facts with bundle page references where visible, the law (only authorities you are certain of, otherwise [authority needed]), submissions on each issue, and conclusion. Answer every point in the refusal; where it relies on interview answers, read the record around the questions cited and explain what the client meant (e.g. a mistranslation), referring to the client's witness statement where it deals with it. Keep it concise (the Tribunal expects focus, not length). Number every paragraph.""",
    "matter_summary": "Write a summary of the whole matter for the solicitor, from the first contact to today, using the matter record and every document provided. Use these headings: 1. The client and what they want (one paragraph). 2. Timeline: a dated list of every event, application, decision, letter and hearing, oldest first, naming the document each comes from. 3. Applications and appeals made, with their current status. 4. Money: what has been billed, paid, owed and held in client account. 5. Outstanding: deadlines, tasks and anything missing or inconsistent. 6. Next steps. Only state facts found in the material; where something is unclear write [CHECK].",
    "cover_letter": "Draft a cover letter to the Home Office (or the tribunal, if the matter is an appeal) to go with the application or bundle, using the matter record and the documents provided. Set out: what is being applied for and under which part of the Immigration Rules or appendix (only if you are certain; otherwise [CHECK: rule]), the applicant's circumstances, how each requirement is met with a list of the supporting documents by name, and the financial position with exact figures from the documents. Use UK formal letter style. Keep CLIENT_NAME and other placeholders as they are. Mark anything you could not confirm from the documents with [CHECK].",
    "bank_statements": "Go through these bank statements line by line. Produce: (1) a table of every deposit with date, description, amount and a column 'Explanation' left as [explain] unless the description makes it obvious (e.g. salary from a named employer); (2) the same for every withdrawal over £500 and anything unusual (cash deposits, transfers between accounts, large one-off payments); (3) totals per month, the opening and closing balance and the lowest balance; (4) if it is relevant to an immigration financial requirement, the figures that matter (e.g. average balance, salary received per month) with the exact amounts. Never guess amounts: copy them exactly. Note any pages that look missing.",
    "complaint_response": "A client has made a complaint (the complaint is in the documents or the instructions). Read it and list each separate allegation, numbered. For each allegation, find what the file shows: quote the relevant email, attendance note or letter with its date and document name, and say whether the file supports, contradicts or does not cover the allegation. Then draft a calm, professional response letter answering each point in turn, following the firm's complaints procedure and reminding the client of their right to go to the Legal Ombudsman (within six months of the firm's final response). Mark anything you could not verify with [CHECK]. This is a draft for the solicitor.",
    "chronology": "Make a chronology of this matter for the solicitor, from the matter record and every document provided. Output one Markdown table with the columns: Date | What happened | Source. One row per event, oldest first. Write dates as 3 March 2024; if only the month or year is known, give that and add (approx.). Include applications, decisions, letters sent and received, hearings and directions, and the life events that matter to the case (entry to the UK, marriage, births, separation, incidents, arrests, medical events). Source is the document's name (and page if known). Where documents disagree about a date or fact, add a row starting [CONFLICT] saying which documents disagree. After the table, under the heading Gaps, list any event or period the documents mention but don't evidence. Only state facts found in the material.",
    "evidence_table": "Make a review table of the documents provided, so the solicitor can check the evidence at a glance. One row per document, or per pay period or statement period where one document covers several. First column: Document (its name). Then one column for each item listed below. Copy dates and amounts exactly as they appear; write - where the document doesn't show it, and never guess or calculate a figure that isn't there. Output one Markdown table, sorted by date. After the table, under the heading Doesn't match or missing, list: anything inconsistent between rows (e.g. a payslip with no matching deposit in the bank statements, different employer or account names, net pay that differs from the amount paid in), missing months or pages, and documents outside the period that matters. Columns:",
    "ask": "Answer the question below using only the documents provided. Quote the document and page where you found each fact. If the documents do not say, say so.",
}

# --- what the AI wrote itself ---

AI_TAGS = ("(AI draft)", "(Assistant)", "(Agent)")
AI_MADE_SQL = "(d.uploaded_by LIKE '%(AI draft)%' OR d.uploaded_by LIKE '%(Assistant)%' OR d.uploaded_by LIKE '%(Agent)%')"


def ai_made(uploaded_by: str | None) -> bool:
    """A draft written by Vellum's AI (summary, assistant, agent): never treated as evidence, always checked by a person."""
    return any(t in (uploaded_by or "") for t in AI_TAGS)


# --- pseudonymisation ---

def _pairs(client: dict):
    keys = [("name", "CLIENT_NAME"), ("dob", "CLIENT_DOB"), ("ho_ref", "HOME_OFFICE_REF"),
            ("passport_no", "PASSPORT_NO"), ("email", "CLIENT_EMAIL"), ("phone", "CLIENT_PHONE")]
    out = []
    for k, tag in keys:
        v = (client or {}).get(k)
        if v and len(v.strip()) >= 3:
            out.append((v.strip(), f"[{tag}]"))
            if k == "name":
                for i, part in enumerate(v.split()):
                    if len(part) >= 3:
                        out.append((part, f"[CLIENT_NAME_{i + 1}]"))
    return out


def redact(text: str, client: dict) -> str:
    for real, tag in _pairs(client):
        text = re.sub(r"(?<!\w)" + re.escape(real) + r"(?!\w)", tag, text, flags=re.I)
    return text


def restore(text: str, client: dict) -> str:
    for real, tag in _pairs(client):
        text = text.replace(tag, real)
    return text


# --- citation checker ---

UK_CITATION = re.compile(
    r"\[(19|20)\d{2}\]\s+(UKSC|UKHL|UKPC|EWCA\s+(Civ|Crim)|EWHC\s+\d+\s*\([A-Za-z ]+\)|EWHC|EWFC|EWCOP|UKUT|UKAIT|UKIAT|CSIH|CSOH|NICA)\s*\d+(\s*\((IAC|AAC|LC|TCC)\))?",
    re.I)
ANY_CITATION = re.compile(
    r"(\[(19|20)\d{2}\][^\n\]]{2,40}?\d+(\s*\([A-Z]+\))?)|(\(\d{4}\)\s*\d+\s+[A-Z][A-Za-z.\s]{1,12}\d+)|(\b\d+\s+(U\.S\.|S\.\s?Ct\.|F\.\s?\dd|S\.C\.R\.|D\.L\.R\.|CLR)\s*\d+)")
FOREIGN_MARKERS = re.compile(r"(U\.S\.|S\.\s?Ct\.|F\.\s?\dd|S\.C\.R\.|D\.L\.R\.|CLR|SCC|FCA|HCA|NZSC|Supreme Court of Canada)")


def check_citations(text: str) -> list[dict]:
    seen, found = set(), []
    for m in ANY_CITATION.finditer(text):
        cit = " ".join(m.group(0).split())
        if cit in seen:
            continue
        seen.add(cit)
        uk = bool(UK_CITATION.search(cit))
        foreign = bool(FOREIGN_MARKERS.search(cit))
        found.append({
            "citation": cit,
            "status": "uk_format" if uk and not foreign else ("foreign" if foreign else "unrecognised"),
            "verify_url": "https://caselaw.nationalarchives.gov.uk/search?query=" + urllib.parse.quote(cit),
        })
    return found


# --- calling Claude ---

def available() -> bool:
    return bool(os.environ.get("ANTHROPIC_API_KEY"))


def plain_error(e: BaseException) -> str:
    """What to tell staff when the AI service fails, in plain words, or "" if it isn't an AI service error.
    Nothing is lost when this happens: the request simply didn't run."""
    try:
        import anthropic
    except ImportError:
        return ""
    if not isinstance(e, anthropic.APIError):
        return ""

    def kinds(*names):
        return tuple(c for c in (getattr(anthropic, n, None) for n in names) if isinstance(c, type))

    msg = str(e).lower()
    status = getattr(e, "status_code", 0) or 0
    if isinstance(e, kinds("AuthenticationError", "PermissionDeniedError")) or status in (401, 403):
        return ("The AI key isn't working (it may have been cancelled or pasted wrongly). An admin can paste a new one "
                "in Settings › Technical set-up. Nothing has been lost.")
    if (isinstance(e, kinds("EnforcedSpendLimitReachedError", "ContractSpendLimitReachedError", "PaymentRequiredError",
                            "OrganizationOnHoldError"))
            or status == 402 or any(w in msg for w in ("credit balance", "usage limit", "spend limit"))):
        return ("The firm's AI credit or monthly spending limit has run out. An admin can top it up or raise the limit "
                "at console.anthropic.com. Nothing has been lost.")
    if isinstance(e, kinds("RateLimitError")) or status == 429:
        return "The AI is handling too many requests just now. Wait a minute and try again."
    if isinstance(e, kinds("APIConnectionError", "InternalServerError")) or status >= 500 or status == 408:
        return ("The AI service didn't answer (it may be busy, or the internet connection may be down). "
                "Nothing has been lost. Try again in a few minutes.")
    if isinstance(e, kinds("RequestTooLargeError", "ContentTooLargeError")) or status == 413 or "too long" in msg:
        return "That was too much for the AI to read in one go. Try again with fewer or shorter documents."
    return "The AI couldn't do this request. Nothing has been lost. Try again with fewer documents, or do this part by hand."


def doc_blocks(docs: list[dict], client: dict) -> list[dict]:
    """The documents as message content: text with the client's details hidden, scans as PDFs or images."""
    content = []
    for d in docs:
        if d.get("pdf") is not None and not d.get("text"):
            content.append({"type": "document", "title": d["filename"],
                            "source": {"type": "base64", "media_type": "application/pdf",
                                       "data": base64.b64encode(d["pdf"]).decode()}})
        elif d.get("image") and prepare_image(*d["image"]):
            data, mime = prepare_image(*d["image"])
            content.append({"type": "text", "text": f"Document: {d['filename']} (image follows)"})
            content.append({"type": "image", "source": {"type": "base64", "media_type": mime,
                                                         "data": base64.b64encode(data).decode()}})
        else:
            content.append({"type": "text", "text": f"<document name=\"{d['filename']}\">\n{redact(d.get('text') or '', client)}\n</document>"})
    return content


def fit_texts(docs: list[dict], budget: int) -> tuple[list[dict], list[str]]:
    """Keep a whole-file read to a budget of characters: the short documents go in whole, and the budget left is
    shared between the long ones, each cut with a note saying so. Returns the documents and the names of those cut."""
    lens = sorted(len(d.get("text") or "") for d in docs)
    if sum(lens) <= budget:
        return docs, []
    left, cap = budget, 0
    for i, n in enumerate(lens):
        share = left // (len(lens) - i)
        if n > share:
            cap = max(6000, share)
            break
        left -= n
    out, cut = [], []
    for d in docs:
        t = d.get("text") or ""
        if len(t) > cap:
            d = {**d, "text": t[:cap] + "\n[... the rest of this long document was not read]"}
            cut.append(d["filename"])
        out.append(d)
    return out, cut


def _cache_last(content: list[dict]):
    """Mark the end of the request (documents and instruction) for the prompt cache. Only where it is read again
    within minutes (each web search re-reads it), so the re-reads cost a twentieth of the normal price; a request
    read once is left unmarked, as marking adds a quarter to the price of its first read."""
    content[-1] = {**content[-1], "cache_control": {"type": "ephemeral"}}


def run(task: str, docs: list[dict], client: dict, extra: str = "", research: bool = False, house: str = "",
        model: str | None = None, area: str = "", budget: int = 0, live: bool = True) -> dict:
    """docs: [{filename, text, image: (bytes, mime) | None, pdf: bytes | None}]
    budget: for a read of the whole file, the most characters of document text to send (0: everything chosen).
    live: a person is waiting for the answer (see stream); False for work done in the background."""
    if not available():
        raise RuntimeError("AI is switched off: no ANTHROPIC_API_KEY set on the server.")
    import anthropic

    cut = []
    if budget:
        docs, cut = fit_texts(docs, budget)
    content = doc_blocks(docs, client)
    instruction = TASKS[task] if task in TASKS else task
    if extra:
        instruction += "\n\n" + redact(extra, client)
    content.append({"type": "text", "text": instruction})

    tools = []
    if research:
        tools.append({"type": "web_search_20260318", "name": "web_search", "max_uses": 8,
                      "allowed_domains": ["gov.uk", "refworld.org", "ecoi.net", "euaa.europa.eu",
                                          "hrw.org", "amnesty.org", "state.gov", "unhcr.org",
                                          "tribunalsdecisions.service.gov.uk",
                                          "caselaw.nationalarchives.gov.uk", "bailii.org"]})

    client_api = anthropic.Anthropic()
    model = model or (STANDARD_MODEL if task in STANDARD_TASKS and not research else MODEL)
    import datetime
    from . import lawupdates
    system = (GROUND_RULES + f"\n- Today is {datetime.date.today():%A %d %B %Y}." + redact(house, client)
              + lawupdates.context(area))
    kwargs = dict(model=model, max_tokens=32000, system=system,
                  thinking={"type": "adaptive"}, output_config={"effort": "high"},
                  messages=[{"role": "user", "content": content}], **_extra(model))
    if tools:
        kwargs["tools"] = tools
        _cache_last(content)
    msg = stream(client_api, None, live, **kwargs)
    if msg.stop_reason == "refusal":
        raise RuntimeError("The AI declined this request. Please do it manually.")
    text = "".join(b.text for b in msg.content if getattr(b, "type", "") == "text")
    text = restore(text, client)
    if cut:
        text = f"[Only the first part of these long documents was read: {', '.join(cut)}. Check them yourself.]\n\n" + text
    sources = []
    for b in msg.content:
        if getattr(b, "type", "") == "web_search_tool_result" and isinstance(b.content, list):
            sources += [{"title": r.title, "url": r.url} for r in b.content]
    u = msg.usage
    searches = getattr(getattr(u, "server_tool_use", None), "web_search_requests", 0) or 0
    cost = cost_gbp(model, u, searches)
    cites = check_citations(text)
    verified = []
    if cites:
        try:
            verified, extra_cost = verify_citations(redact(text, client), cites)
            cost = round(cost + extra_cost, 4)
        except Exception as e:  # the draft is still shown, with the warning that nothing was verified
            verified = [{"citation": c["citation"], "status": "unchecked", "note": f"Couldn't check automatically ({e.__class__.__name__}). Check by hand."} for c in cites]
    return {"text": text, "citations": cites, "verified": verified, "sources": sources, "model": msg.model,
            "cost_gbp": cost, "not_fully_read": cut}


VERIFY_PROMPT = """You are checking a draft written by another AI for a UK law firm, before a solicitor sees it.
Solicitors have been disciplined for citing cases that don't exist or don't say what was claimed, so be strict.
For EACH citation listed below:
1. Search the official sources to confirm the case exists with that exact name and neutral citation.
2. Check that it is a court or tribunal of England and Wales or the UK (or binding/persuasive in the Immigration and Asylum Chamber).
3. Check that it supports the point the draft uses it for, as far as the judgment or headnote shows.
Answer ONLY with a JSON array, one object per citation: {"citation": "...", "status": "verified" | "not_found" | "wrong_details" | "doesnt_support" | "unsure", "case_name": "...", "url": "link to the judgment if found", "note": "one sentence"}.
"""


VERIFY_MAX_SEARCHES = 20


def verify_citations(text: str, cites: list[dict]) -> tuple[list[dict], float]:
    """Second, independent check of every citation against official case law sites."""
    import anthropic, json
    msg_text = VERIFY_PROMPT + "\n<citations>\n" + "\n".join(c["citation"] for c in cites) + "\n</citations>\n\n<draft>\n" + text[:60000] + "\n</draft>"
    # each search re-reads the draft, so it is marked for the cache; and the searches are capped (two for each
    # citation, at most VERIFY_MAX_SEARCHES): anything not confirmed comes back as "unsure" for the solicitor to check
    msg = stream(
            anthropic.Anthropic(), None,
            model=MODEL, max_tokens=16000, thinking={"type": "adaptive"}, output_config={"effort": "medium"},
            tools=[{"type": "web_search_20260318", "name": "web_search", "max_uses": min(VERIFY_MAX_SEARCHES, max(4, 2 * len(cites))),
                    "allowed_domains": ["caselaw.nationalarchives.gov.uk", "tribunalsdecisions.service.gov.uk",
                                        "bailii.org", "gov.uk", "legislation.gov.uk"]}],
            messages=[{"role": "user", "content": [{"type": "text", "text": msg_text, "cache_control": {"type": "ephemeral"}}]}],
            **_extra(MODEL))
    out = "".join(b.text for b in msg.content if getattr(b, "type", "") == "text")
    a, b = out.find("["), out.rfind("]")
    rows = json.loads(out[a:b + 1]) if a >= 0 and b > a else []
    u = msg.usage
    searches = getattr(getattr(u, "server_tool_use", None), "web_search_requests", 0) or 0
    cost = cost_gbp(MODEL, u, searches)
    return [r for r in rows if isinstance(r, dict) and r.get("citation")], cost


def extract_fields(transcript: str, fields: list[dict]) -> dict:
    """Turn spoken words into form values. fields: [{name, label, options?}]. Uses the fast model."""
    if not available():
        raise RuntimeError("AI is switched off")
    import anthropic, json
    props = {}
    for f in fields:
        p = {"type": "string", "description": f["label"]}
        if f.get("options"):
            p["enum"] = list(f["options"]) + [""]
        props[f["name"]] = p
    schema = {"type": "object", "properties": props, "required": list(props), "additionalProperties": False}
    prompt = ("Someone at a UK law firm dictated details for a form. Fill in each field from what they said. "
              "Use an empty string for anything not mentioned. Dates as YYYY-MM-DD. Money as plain numbers. "
              "Spell names as said; keep UK formats. Do not invent anything.\n\n<dictation>\n" + transcript + "\n</dictation>")
    msg = anthropic.Anthropic().messages.create(
        model=FAST_MODEL, max_tokens=4000,
        output_config={"effort": "low", "format": {"type": "json_schema", "schema": schema}},
        messages=[{"role": "user", "content": prompt}])
    if msg.stop_reason == "refusal":
        raise RuntimeError("The AI declined this request")
    text = "".join(b.text for b in msg.content if getattr(b, "type", "") == "text")
    return {k: v for k, v in json.loads(text).items() if v}


def intake(docs: list[dict], fields: list[dict], areas: dict) -> dict:
    """New matter from the client's documents: read them all and fill in the new-matter form.
    docs as for run(). areas: {area_key: [matter types]}. Returns {values, area, matter_type, notes}."""
    if not available():
        raise RuntimeError("AI is switched off")
    import anthropic, json
    content = []
    for d in docs:
        if d.get("pdf") is not None and not d.get("text"):
            content.append({"type": "document", "title": d["filename"],
                            "source": {"type": "base64", "media_type": "application/pdf", "data": base64.b64encode(d["pdf"]).decode()}})
        elif d.get("image") and prepare_image(*d["image"]):
            data, mime = prepare_image(*d["image"])
            content.append({"type": "text", "text": f"Document: {d['filename']} (image follows)"})
            content.append({"type": "image", "source": {"type": "base64", "media_type": mime, "data": base64.b64encode(data).decode()}})
        else:
            content.append({"type": "text", "text": f"<document name=\"{d['filename']}\">\n{(d.get('text') or '')[:20000]}\n</document>"})
    props = {}
    for f in fields:
        p = {"type": "string", "description": f["label"]}
        if f.get("options"):
            p["enum"] = list(f["options"]) + [""]
        props[f["name"]] = p
    all_types = sorted({t for ts in areas.values() for t in ts})
    props["area"] = {"type": "string", "enum": list(areas) + [""], "description": "Area of law"}
    props["matter_type"] = {"type": "string", "enum": all_types + [""], "description": "Type of matter (must belong to the area)"}
    props["notes_for_staff"] = {"type": "string", "description": "2-4 short lines: which documents the details came from, anything that conflicts between documents or should be checked"}
    schema = {"type": "object", "properties": props, "required": list(props), "additionalProperties": False}
    content.append({"type": "text", "text": (
        "These are the documents a UK law firm (family, immigration, asylum and human rights) has for a NEW client. "
        "Fill in the new-matter form from them: the client (the person the firm acts for, not the other side, sponsor or "
        "Home Office caseworker), their details, and the matter. Copy names, numbers and references exactly as written. "
        "Dates as YYYY-MM-DD. Use an empty string for anything not in the documents. Never guess or invent. "
        "For the next key date, use a future deadline or hearing date stated in the documents, if any.")})
    msg = anthropic.Anthropic().messages.create(
        model=STANDARD_MODEL, max_tokens=6000,
        output_config={"effort": "low", "format": {"type": "json_schema", "schema": schema}},
        messages=[{"role": "user", "content": content}], **_extra(STANDARD_MODEL))
    if msg.stop_reason == "refusal":
        raise RuntimeError("The AI declined this request")
    out = json.loads("".join(b.text for b in msg.content if getattr(b, "type", "") == "text"))
    notes = out.pop("notes_for_staff", "")
    area, mtype = out.pop("area", ""), out.pop("matter_type", "")
    if area and mtype and mtype not in areas.get(area, []):
        mtype = ""
    return {"values": {k: v for k, v in out.items() if v}, "area": area, "matter_type": mtype, "notes": notes,
            "cost_gbp": cost_gbp(STANDARD_MODEL, msg.usage)}
