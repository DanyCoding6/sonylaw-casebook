"""Starter letters for the firm's own work: family, immigration, asylum and human rights.

They are made once as ordinary Word templates and kept with the firm's own, so the firm can open,
change or delete them in Settings > Letters like any other. Anything in {{double curly brackets}} is
filled in from the matter; words in [square brackets] are for the fee earner to finish in Word.
They give no legal citations: the fee earner adds any law they rely on."""
import io

from . import db, crypto

STARTER_FLAG = "starter_letters_v1"

# (name, area or "" for every area, who it is to, the body: one paragraph per line)
STARTER = [
    ("Confirming your instructions", "", "client", [
        "Re: {{matter_title}}",
        "Thank you for instructing us. This letter confirms what you have asked us to do and who will deal with it.",
        "What we will do: [Set out the work agreed, for example: prepare and submit your application for leave to remain as a partner.]",
        "{{person_acting}} will deal with your matter day to day.",
        "Our fees: [Set out the fee or estimate, what it covers, and what it does not, such as Home Office or court fees.]",
        "Fee estimate given: {{fee_estimate}}",
        "To get started, please send us:",
        "{{documents_needed}}",
        "If you have any questions, please contact {{person_acting}} on {{firm_phone}} or at {{firm_email}}, quoting our reference.",
    ]),
    ("Documents we need from you", "", "client", [
        "Re: {{matter_title}}",
        "To keep your matter moving, we need the following from you:",
        "{{documents_needed}}",
        "Please send them by [date]. Copies are fine unless we have asked for an original. If anything is not in English, please send it as it is and we will arrange a translation.",
        "If you cannot get any of these, please tell us as soon as possible so we can find another way.",
    ]),
    ("Letter to the Home Office: further evidence", "immigration", "other", [
        "Re: {{client_name}}, date of birth {{client_dob}}",
        "Home Office reference: {{home_office_ref}}",
        "We act for the above named. Please find enclosed further evidence in support of the [application / claim] made on [date]:",
        "[List each document enclosed.]",
        "Please take this evidence into account when deciding the [application / claim]. Please confirm that you have received it.",
    ]),
    ("Letter to the Home Office: asking for an update", "immigration", "other", [
        "Re: {{client_name}}, date of birth {{client_dob}}",
        "Home Office reference: {{home_office_ref}}",
        "We act for the above named. The [application / claim] was made on [date] and is still waiting for a decision.",
        "[Say how long it has been outstanding and how this compares with the published processing time.]",
        "[Say how the delay is affecting our client, with any evidence.]",
        "Please let us know when a decision will be made. If anything else is needed from our client, please tell us and we will send it promptly.",
    ]),
    ("Letter to the tribunal: enclosing documents", "immigration", "other", [
        "Appeal number: {{court_ref}}",
        "Appellant: {{client_name}}",
        "We act for the appellant. Please find enclosed [the appellant's bundle / skeleton argument / witness statements], sent in line with the Tribunal's directions dated [date].",
        "We have sent a copy to the respondent today.",
    ]),
    ("Letter to the client: decision received", "", "client", [
        "Re: {{matter_title}}",
        "We have received [the decision / order] dated [date]. A copy is enclosed.",
        "What it says: [Summarise the decision in plain words.]",
        "What this means for you: [Explain the effect.]",
        "What happens next: [Set out the options and any deadline. Give the date by which you must hear from the client.]",
        "Please call {{person_acting}} on {{firm_phone}} so we can talk this through.",
    ]),
    ("Letter to the other side: we act", "family", "other", [
        "Re: {{client_name}}",
        "We act for {{client_name}} in connection with [the arrangements for the children / the financial arrangements following the end of the marriage].",
        "[If writing to someone without a solicitor: We recommend that you take independent legal advice. Please pass this letter to your solicitor if you have one.]",
        "[Set out our client's proposals, or invite proposals.]",
        "Please send all future letters about this matter to us, quoting our reference.",
    ]),
    ("Letter to the court: enclosing documents", "family", "other", [
        "Case number: {{court_ref}}",
        "Re: {{client_name}} and {{other_side}}",
        "We act for [the applicant / the respondent], {{client_name}}. Please find enclosed [document] for filing, in line with the order dated [date].",
        "A copy has been sent to [the other party / their solicitor] today.",
    ]),
    ("Our bill is still unpaid", "", "client", [
        "Re: {{matter_title}}",
        "Our records show that {{amount_owed}} is still owed on your account.",
        "[Say which bill or bills this is for, and the date.]",
        "Please pay by [date], quoting our reference. If you are having difficulty paying, please call {{person_acting}} on {{firm_phone}} and we will try to agree a plan with you.",
    ]),
    ("Closing your file", "", "client", [
        "Re: {{matter_title}}",
        "Your matter is now finished, so we are closing our file. [Say briefly what was achieved.]",
        "Money we hold for you: {{client_money_held}}. [Say how it will be returned, or delete this line.]",
        "We will keep your file for {{retention_years}} years, after which it will be destroyed. Please keep any original documents we have returned to you somewhere safe.",
        "[Immigration: remind the client when their leave ends and when they can apply to extend or settle.]",
        "Thank you for choosing us. If you need help again, please get in touch.",
    ]),
]


# Who each starter letter usually goes to (a role from People and organisations on the matter), best first.
GOES_TO = {
    "Letter to the Home Office: further evidence": ["Home Office"],
    "Letter to the Home Office: asking for an update": ["Home Office"],
    "Letter to the tribunal: enclosing documents": ["Court or tribunal"],
    "Letter to the court: enclosing documents": ["Court or tribunal"],
    "Letter to the other side: we act": ["Other side's solicitor", "Other side"],
}


def make_docx(name: str, to: str, body: list[str]) -> bytes:
    """A plain letter on the firm's letterhead. Every field line is a single run so filling it in keeps the look."""
    import docx
    from docx.shared import Pt, Mm
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    d = docx.Document()
    st = d.styles["Normal"]
    st.font.name = "Arial"
    st.font.size = Pt(11)
    st.paragraph_format.space_after = Pt(6)
    sec = d.sections[0]
    sec.page_height, sec.page_width = Mm(297), Mm(210)
    sec.left_margin = sec.right_margin = Mm(25)

    def para(text, bold=False, size=None, align=None, after=None):
        p = d.add_paragraph()
        r = p.add_run(text)
        r.bold = bold
        if size:
            r.font.size = Pt(size)
        if align is not None:
            p.alignment = align
        if after is not None:
            p.paragraph_format.space_after = Pt(after)
        return p

    right = WD_ALIGN_PARAGRAPH.RIGHT
    para("{{firm_name}}", bold=True, size=16, align=right, after=0)
    para("{{firm_address}}", size=9, align=right, after=0)
    para("{{firm_phone}} · {{firm_email}}", size=9, align=right, after=18)
    if to == "client":
        for line in ("{{client_name}}", "{{client_address}}"):
            para(line, after=0)
    else:
        for line in ("{{recipient_name}}", "{{recipient_organisation}}", "{{recipient_address}}"):
            para(line, after=0)
    para("", after=6)
    para("Our ref: {{matter_ref}}", after=0)
    if to != "client":
        para("Your ref: {{recipient_reference}}", after=0)
    para("{{today}}", after=12)
    para("{{dear}}," if to != "client" else "Dear {{client_first_name}},")
    for line in body:
        para(line, bold=line.startswith(("Re:", "Appeal number:", "Appellant:", "Case number:", "Home Office reference:")))
    para("{{yours}}," if to != "client" else "Yours sincerely,", after=30)
    para("{{person_acting}}", after=0)
    para("{{person_acting_title}}", after=0)
    para("{{firm_name}}", after=0)
    foot = sec.footer.paragraphs[0]
    foot.text = "{{firm_regulated}}"
    foot.runs[0].font.size = Pt(8)
    d.core_properties.title = name
    out = io.BytesIO()
    d.save(out)
    return out.getvalue()


def ensure_starter_letters():
    """Adds the starter letters once. If the firm deletes them they stay deleted."""
    if db.setting(STARTER_FLAG) == "1":
        return 0
    have = {r["name"] for r in db.rows("SELECT name FROM templates")}
    n = 0
    for name, area, to, body in STARTER:
        if name in have:
            continue
        db.run("INSERT INTO templates(name, stored_name, area, uploaded_by) VALUES (?,?,?,?)",
               name, crypto.save(make_docx(name, to, body)), area or None, "Vellum (starter letter)")
        n += 1
    db.run("INSERT INTO settings(key, value) VALUES (?, '1') ON CONFLICT(key) DO UPDATE SET value='1'", STARTER_FLAG)
    return n


# ---------- which letter is probably needed now ----------

DECISION_WORDS = ("refus", "decision", "grant", "determination", "outcome", "approved", "evisa", "brp")


def _made(mid: int, name: str, since: str = "") -> bool:
    return bool(db.one("SELECT 1 FROM documents WHERE matter_id=? AND filename LIKE ? AND uploaded_at>=? AND deleted_at IS NULL",
                       mid, name.replace("%", "") + "%", since or "0"))


def _named_date(filename: str):
    """A date in a file's name ("Refusal 2026-10-03.pdf", "Grant letter 2021.pdf"): old papers filed today aren't news."""
    import datetime
    import re
    m = re.search(r"(20\d\d)-(\d\d)-(\d\d)", filename) or re.search(r"\b(\d{1,2})[./-](\d{1,2})[./-](20\d\d)\b", filename)
    try:
        if m and len(m.group(1)) == 4:
            return datetime.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        if m:
            return datetime.date(int(m.group(3)), int(m.group(2)), int(m.group(1)))
    except ValueError:
        return None
    y = re.search(r"\b(20\d\d)\b", filename)
    return datetime.date(int(y.group(1)), 12, 31) if y else None


def _uk(iso: str) -> str:
    import datetime
    d = datetime.date.fromisoformat(iso[:10])
    return f"{d.day} {d:%b %Y}"


def suggest(mid: int, today=None) -> list[dict]:
    """The letters the file says are due, most pressing first, each with the reason in plain words.
    Only the firm's templates that exist are suggested."""
    import datetime
    today = today or datetime.date.today()
    ago = lambda n: (today - datetime.timedelta(days=n)).isoformat()
    have = {t["name"]: t["id"] for t in db.rows("SELECT id, name FROM templates")}
    m = db.one("SELECT * FROM matters WHERE id=?", mid)
    if not m:
        return []
    out = []

    def add(name, why):
        if name in have and not any(x["id"] == have[name] for x in out):
            out.append({"id": have[name], "name": name, "why": why})
    dec = "Letter to the client: decision received"
    for d in db.rows("""SELECT filename, uploaded_at FROM documents WHERE matter_id=? AND uploaded_at>=? AND deleted_at IS NULL
                        ORDER BY uploaded_at DESC""", mid, ago(21)):
        low = d["filename"].lower()
        named = _named_date(d["filename"])
        if named and named < today - datetime.timedelta(days=30):
            continue
        if any(w in low for w in DECISION_WORDS) and not low.startswith(dec.lower()) and not _made(mid, dec, d["uploaded_at"]):
            add(dec, f"A decision came in on {_uk(d['uploaded_at'])} ({d['filename']})")
            break
    if m.get("status") == "Closed" and not _made(mid, "Closing your file"):
        add("Closing your file", "The file is closed and the client hasn't had a closing letter")
    from . import accounts
    for b in db.rows("""SELECT id, number, issue_date FROM invoices WHERE matter_id=? AND status='issued' AND COALESCE(kind,'bill')='bill'
                        AND issue_date<=? ORDER BY issue_date""", mid, ago(30)):
        if accounts.invoice_unpaid(b["id"]) > 0 and not _made(mid, "Our bill is still unpaid", ago(21)):
            add("Our bill is still unpaid", f"Bill {b['number']} has been unpaid since {_uk(b['issue_date'])}")
            break
    n = db.one("""SELECT COUNT(*) AS n FROM client_needs WHERE matter_id=? AND received_at IS NULL AND requested_at<=?
                  AND (last_chased_at IS NULL OR last_chased_at<=?)""", mid, ago(7), ago(7))["n"]
    if n and not _made(mid, "Documents we need from you", ago(7)):
        add("Documents we need from you", f"{n} document{'s' if n > 1 else ''} asked for {'are' if n > 1 else 'is'} still missing")
    if (m.get("created_at") or "") >= ago(21) and not _made(mid, "Confirming your instructions"):
        add("Confirming your instructions", "A new matter with no letter confirming instructions yet")
    # otherwise: what the firm most often sends on this kind of matter
    if m.get("matter_type"):
        for r in db.rows("""SELECT t.id, t.name, COUNT(*) AS n FROM documents d JOIN matters x ON x.id=d.matter_id
                            JOIN templates t ON d.filename LIKE t.name || '%' WHERE x.matter_type=? AND d.uploaded_at>=?
                            GROUP BY t.id ORDER BY n DESC LIMIT 2""", m["matter_type"], ago(180)):
            if not _made(mid, r["name"], ago(30)):
                add(r["name"], f"Often sent on {m['matter_type'].lower()} matters")
    return out
