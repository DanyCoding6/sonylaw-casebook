"""Keeping clients informed: matter stages, client updates, document chasers and
reminders after closing.

Poor communication (24%) and delay (22%) are the two biggest causes of complaints
to the Legal Ombudsman (2025/26). Vellum drafts every update and chaser; staff
check and send them themselves. Nothing is ever sent automatically.

The firm can change any stage list, client message or "usual documents" list in
Settings > Client updates. Lines are "Stage | message to the client"."""
from datetime import date, timedelta

from . import db

# ---------- stages, and what the client is told at each one ----------

STAGE_SETS = {
    "imm_app": ("Home Office application", [
        ("Instructed", "Thank you for choosing us. {fee_earner} is looking after your case and we will keep you updated at every step."),
        ("Collecting documents", "We are now collecting the documents for your application. We will tell you exactly what we need from you."),
        ("Preparing the application", "We have what we need and are preparing your application. We will send it to you to check before it is submitted."),
        ("Submitted", "Your application has been submitted to the Home Office. Please keep your passport safe and tell us at once if your address or phone number changes."),
        ("Biometrics and documents", "The next step is your biometrics appointment and uploading your documents. Please take your passport and appointment confirmation with you."),
        ("Waiting for a decision", "Your application is now with the Home Office and there is nothing you need to do. We will tell you as soon as we hear anything."),
        ("Decision received", "The Home Office has made a decision on your application. {fee_earner} will contact you to explain it and what happens next."),
        ("Completed", "Your case is now complete. Thank you for trusting us with it."),
    ]),
    "asylum": ("Asylum claim", [
        ("Instructed", "Thank you for choosing us. {fee_earner} is looking after your claim and we will keep you updated at every step."),
        ("Screening interview", "The next step is your screening interview with the Home Office. We will explain what to expect beforehand."),
        ("Preparing your statement and evidence", "We are preparing your witness statement and gathering evidence to support your claim. We may ask you for more information."),
        ("Substantive interview", "Your main asylum interview is the next step. We will help you prepare for it."),
        ("Further evidence sent", "We have sent further evidence to the Home Office in support of your claim."),
        ("Waiting for a decision", "Your claim is now with the Home Office and there is nothing you need to do. We will tell you as soon as we hear anything."),
        ("Decision received", "The Home Office has made a decision on your claim. {fee_earner} will contact you to explain it and what happens next."),
        ("Completed", "Your case is now complete. Thank you for trusting us with it."),
    ]),
    "appeal": ("Tribunal appeal", [
        ("Instructed", "Thank you for choosing us. {fee_earner} is looking after your appeal and we will keep you updated at every step."),
        ("Appeal lodged", "Your appeal has been lodged with the tribunal. We will tell you about each next step and any hearing date."),
        ("Home Office bundle received", "The Home Office has sent the tribunal its papers. We are reviewing them."),
        ("Our evidence and arguments sent", "We have sent the tribunal your evidence and our written arguments."),
        ("Home Office review", "The Home Office is now reviewing your appeal. Sometimes it changes its decision at this stage. We will tell you what it says."),
        ("Hearing date set", "The tribunal has set a date for your hearing. We will confirm the date, time and place and help you prepare."),
        ("Hearing held", "Your hearing has taken place. The judge's written decision usually follows a few weeks later. We will send it to you as soon as it arrives."),
        ("Decision received", "The tribunal has made its decision. {fee_earner} will contact you to explain it and what happens next."),
        ("Completed", "Your case is now complete. Thank you for trusting us with it."),
    ]),
    "jr": ("Judicial review", [
        ("Instructed", "Thank you for choosing us. {fee_earner} is looking after your case."),
        ("Pre-action letter sent", "We have sent a pre-action letter to the Home Office. It normally has 14 days to reply."),
        ("Claim issued", "We have issued your claim for judicial review with the Upper Tribunal."),
        ("Permission decision", "The tribunal has decided whether your claim can go ahead. We will explain the decision."),
        ("Hearing", "A hearing has been arranged. We will confirm the details and help you prepare."),
        ("Decision received", "The tribunal has made its decision. {fee_earner} will contact you to explain it."),
        ("Completed", "Your case is now complete. Thank you for trusting us with it."),
    ]),
    "bail": ("Detention and bail", [
        ("Instructed", "Thank you for choosing us. {fee_earner} is looking after your case."),
        ("Bail application made", "We have made a bail application to the tribunal."),
        ("Bail hearing", "A bail hearing has been listed. We will tell you the date and time."),
        ("Decision received", "There has been a decision on bail. {fee_earner} will contact you to explain it."),
        ("Completed", "Your case is now complete."),
    ]),
    "divorce": ("Divorce", [
        ("Instructed", "Thank you for choosing us. {fee_earner} is looking after your divorce and we will keep you updated at every step."),
        ("Application issued", "The court has issued your divorce application. Your spouse will now be sent a copy."),
        ("Acknowledged by your spouse", "Your spouse has acknowledged the application. By law we must wait 20 weeks from when the application was issued before applying for the conditional order."),
        ("Conditional order applied for", "We have applied for the conditional order. The court will tell us when it will be pronounced."),
        ("Conditional order granted", "The conditional order has been granted. We can apply for the final order 6 weeks and 1 day after this date. Please do not remarry until the final order is made."),
        ("Final order applied for", "We have applied for the final order."),
        ("Final order made", "The final order has been made and your marriage has legally ended. Please keep it safe. You may want to update your will."),
        ("Completed", "Your case is now complete. Thank you for trusting us with it."),
    ]),
    "finance": ("Financial remedy", [
        ("Instructed", "Thank you for choosing us. {fee_earner} is looking after your case and we will keep you updated at every step."),
        ("Financial disclosure (Form E)", "Both of you now need to give full details of your finances. We will send you a list of the documents we need."),
        ("First appointment", "The first court appointment is the next step. We will help you prepare for it."),
        ("Negotiation and FDR", "We are working towards a settlement, including at the Financial Dispute Resolution (FDR) appointment where a judge gives an early view."),
        ("Final hearing or agreement", "Your case is at its final stage: either an agreed order or a final hearing."),
        ("Order made", "The court has made a financial order. We will explain what each of you now needs to do."),
        ("Completed", "Your case is now complete. Thank you for trusting us with it."),
    ]),
    "children": ("Children", [
        ("Instructed", "Thank you for choosing us. {fee_earner} is looking after your case and we will keep you updated at every step."),
        ("Mediation (MIAM)", "Before going to court, you need to attend a mediation information meeting (MIAM), unless an exemption applies. We will explain the options."),
        ("Application issued", "The court has issued the application. A first hearing will be arranged."),
        ("First hearing", "The first hearing (FHDRA) is the next step. Cafcass may contact you before it. We will help you prepare."),
        ("Reports and evidence", "The court has asked for reports or statements. We will help you with anything you need to provide."),
        ("Dispute resolution appointment", "The next hearing is a dispute resolution appointment, where the court tries to help the parties agree."),
        ("Final hearing", "A final hearing has been listed. We will help you prepare."),
        ("Order made", "The court has made an order. We will explain what it means for you and your children."),
        ("Completed", "Your case is now complete. Thank you for trusting us with it."),
    ]),
    "family": ("Other family", [
        ("Instructed", "Thank you for choosing us. {fee_earner} is looking after your case and we will keep you updated at every step."),
        ("Application or response prepared", "We are preparing the court papers."),
        ("Court hearing", "A court hearing has been listed. We will confirm the details and help you prepare."),
        ("Evidence", "We are preparing statements and evidence for the court."),
        ("Final hearing", "A final hearing has been listed. We will help you prepare."),
        ("Order made", "The court has made an order. We will explain what it means for you."),
        ("Completed", "Your case is now complete. Thank you for trusting us with it."),
    ]),
    "wills": ("Wills", [
        ("Instructed", "Thank you for choosing us to prepare your will."),
        ("Draft will sent", "We have sent you a draft of your will. Please read it carefully and tell us of any changes."),
        ("Will signed", "Your will has been signed and witnessed."),
        ("Will stored", "Your original will is stored safely. Please review it every five years, or sooner if your circumstances change."),
        ("Completed", "Your matter is now complete. Thank you for trusting us with it."),
    ]),
    "probate": ("Probate and estates", [
        ("Instructed", "Thank you for asking us to help with the estate. We are sorry for your loss."),
        ("Assets and debts identified", "We are writing to banks and other organisations to find out the value of the estate."),
        ("Inheritance tax dealt with", "The inheritance tax position has been dealt with."),
        ("Probate applied for", "We have applied for the grant of probate."),
        ("Grant received", "The grant of probate has been issued. We can now collect in the estate's assets."),
        ("Assets collected", "We have collected the estate's assets."),
        ("Debts and tax paid", "The estate's debts and tax have been paid."),
        ("Estate accounts approved", "We have prepared the estate accounts for approval."),
        ("Estate distributed", "The estate has been distributed to the beneficiaries."),
        ("Completed", "The estate administration is now complete. Thank you for trusting us with it."),
    ]),
    "employment": ("Employment", [
        ("Instructed", "Thank you for choosing us. {fee_earner} is looking after your case."),
        ("ACAS early conciliation", "The next step is ACAS early conciliation, which must happen before a tribunal claim."),
        ("Claim or response lodged", "The tribunal claim (or response) has been lodged."),
        ("Preliminary hearing", "A preliminary hearing has been arranged to set the timetable."),
        ("Evidence and witness statements", "We are preparing documents and witness statements."),
        ("Final hearing", "The final hearing has been listed. We will help you prepare."),
        ("Decision or settlement", "Your case has been decided or settled. We will explain what happens next."),
        ("Completed", "Your case is now complete. Thank you for trusting us with it."),
    ]),
    "general": ("Everything else", [
        ("Instructed", "Thank you for choosing us. {fee_earner} is looking after your matter."),
        ("Gathering information", "We are gathering the information we need."),
        ("Work in progress", "We are working on your matter."),
        ("Waiting on others", "We are waiting to hear from others. There is nothing you need to do right now."),
        ("Finishing off", "We are finishing off the final steps."),
        ("Completed", "Your matter is now complete. Thank you for trusting us with it."),
    ]),
}

TYPE_SET = {
    "Asylum claim": "asylum", "Asylum appeal": "appeal", "Human rights appeal": "appeal", "Upper Tribunal appeal": "appeal",
    "Deportation": "appeal", "Judicial review": "jr", "Detention and bail": "bail",
    "Divorce": "divorce", "Financial remedy": "finance", "Child arrangements": "children",
    "Prohibited steps / specific issue": "children", "Wills": "wills", "Probate": "probate", "Employment": "employment",
}
AREA_SET = {"immigration": "imm_app", "family": "family"}

# ---------- what clients usually need to send (the firm can change these) ----------

USUAL_NEEDS = {
    "Spouse / partner visa": ["Passports for you both (every page)", "Marriage or civil partnership certificate",
                              "Evidence of your relationship (photos, messages, letters to you both)",
                              "Sponsor's payslips for the last 6 months", "Sponsor's bank statements for the last 6 months (showing salary paid in)",
                              "Letter from the sponsor's employer", "Sponsor's latest P60", "English language test certificate",
                              "Accommodation evidence (tenancy or mortgage, and landlord's letter if renting)"],
    "Family visa (child or parent)": ["Passports", "Birth certificates", "Evidence of the family relationship",
                                      "Sponsor's payslips and bank statements for the last 6 months", "Accommodation evidence"],
    "Visa extension": ["Passport and eVisa share code", "Evidence you still meet the rules (relationship, work or study)",
                       "Payslips and bank statements for the last 6 months", "English language evidence (if needed)"],
    "Indefinite leave to remain": ["Passport and eVisa share code", "Life in the UK test pass letter", "English language evidence",
                                   "Evidence of living in the UK for the qualifying period", "Dates of every trip abroad"],
    "Citizenship / naturalisation": ["Passport and proof of settled status (ILR or eVisa)", "Life in the UK test pass letter",
                                     "English language evidence", "Dates of every trip abroad in the last 5 years",
                                     "Names and contact details of two referees", "Proof of address"],
    "EU Settlement Scheme": ["Passport or national identity card", "Evidence of living in the UK", "Evidence of family relationships (if applying as family)"],
    "Visit visa": ["Passport", "Bank statements for the last 6 months", "Letter from your employer or place of study",
                   "Invitation letter from the person you are visiting", "Travel plans"],
    "Student visa": ["Passport", "CAS number from your university or college", "Financial evidence held for 28 days",
                     "Parental consent (if under 18)"],
    "Skilled worker visa": ["Passport", "Certificate of sponsorship reference", "Qualification certificates", "English language evidence"],
    "Asylum claim": ["Passport or any identity document", "Documents about what happened to you (police, court or medical papers)",
                     "Photos or other evidence of your activities", "Names and contact details of anyone who can support your account",
                     "GP or hospital letters"],
    "Asylum appeal": ["The refusal letter (and its envelope)", "Any new documents since your claim", "Names and contact details of your witnesses",
                      "GP or hospital letters"],
    "Human rights claim": ["Passport", "Evidence of your family life in the UK", "Evidence of how long you have lived here",
                           "Evidence of work, study or community ties", "Medical evidence (if relevant)"],
    "Human rights appeal": ["The refusal letter (and its envelope)", "Any new documents since your application",
                            "Names and contact details of your witnesses", "Evidence of family and private life in the UK"],
    "Divorce": ["Original marriage certificate (or a certified copy)", "Translation of the marriage certificate (if not in English)",
                "Your spouse's current address", "Proof of your identity"],
    "Financial remedy": ["Bank statements for the last 12 months (every account)", "Payslips for the last 3 months", "Latest P60",
                         "Pension valuations (CETV)", "Latest mortgage statement", "Property valuation or estate agents' estimates",
                         "Business accounts for the last 2 years (if self-employed)", "Details of debts and credit cards"],
    "Child arrangements": ["Children's birth certificates", "The other parent's name, address and date of birth",
                           "Any earlier court orders", "MIAM certificate or exemption", "Evidence of any concerns (messages, police references)"],
    "Non-molestation / occupation order": ["Proof of identity", "The respondent's name and address",
                                           "Evidence of the abuse (messages, photos, police reference numbers)", "Tenancy or mortgage details"],
    "Wills": ["Proof of identity", "Proof of address", "Names and addresses of executors and beneficiaries", "List of what you own and owe",
              "Any existing will"],
    "Probate": ["Death certificate", "The original will", "Bank and building society details", "Property details",
                "Pension and investment details", "Funeral bill", "Details of any debts"],
    "Employment": ["Contract of employment", "Payslips for the last 3 months", "Dismissal or disciplinary letters",
                   "Grievance letters and emails", "ACAS early conciliation certificate (if you have one)", "Timeline of what happened"],
}
DEFAULT_NEEDS = ["Proof of identity (passport or driving licence)", "Proof of address (dated in the last 3 months)"]

# Reminders offered when a file is closed: (title, months after closing)
CLOSE_REMINDERS = {
    "Spouse / partner visa": [("Visa extension: contact the client about applying before their leave runs out (check the expiry date)", 30)],
    "Family visa (child or parent)": [("Visa extension: contact the client about applying before their leave runs out (check the expiry date)", 30)],
    "Visa extension": [("Next extension or settlement: contact the client before their leave runs out (check the expiry date)", 30)],
    "Skilled worker visa": [("Contact the client about extension or settlement before their leave runs out (check the expiry date)", 30)],
    "Indefinite leave to remain": [("Citizenship: the client may be able to apply 12 months after ILR (check the date and any absences)", 12)],
    "EU Settlement Scheme": [("Settled status: check whether the client can move from pre-settled to settled status", 12)],
    "Asylum claim": [("Protection leave: check when the client's leave ends and contact them in good time about extending it or settling", 24)],
    "Divorce": [("Offer the client a new will after the divorce", 1)],
    "Financial remedy": [("Offer the client a new will after the financial order", 1)],
    "Wills": [("Will review: offer the client a five-yearly review of their will", 60)],
    "Probate": [("Offer the beneficiaries wills of their own", 1)],
}


def init():
    with db.tx() as c:
        c.executescript("""
CREATE TABLE IF NOT EXISTS client_needs (
  id INTEGER PRIMARY KEY, matter_id INTEGER NOT NULL REFERENCES matters(id), item TEXT NOT NULL,
  requested_at TEXT DEFAULT (date('now')), received_at TEXT, document_id INTEGER,
  last_chased_at TEXT, chase_count INTEGER DEFAULT 0, created_by TEXT);
CREATE TABLE IF NOT EXISTS client_contacts (
  id INTEGER PRIMARY KEY, matter_id INTEGER NOT NULL REFERENCES matters(id), kind TEXT NOT NULL,
  channel TEXT, stage TEXT, summary TEXT, at TEXT DEFAULT CURRENT_TIMESTAMP, by TEXT);
""")
        cols = [r[1] for r in c.execute("PRAGMA table_info(matters)")]
        for col in ("stage", "stage_at", "last_update_at"):
            if col not in cols:
                c.execute(f"ALTER TABLE matters ADD COLUMN {col} TEXT")


# ---------- helpers ----------

def _lines(key):
    raw = db.setting(key)
    return [ln.strip() for ln in raw.splitlines() if ln.strip()] if raw else None


def set_key(m: dict) -> str:
    return TYPE_SET.get(m.get("matter_type") or "") or AREA_SET.get(m.get("area") or "", "general")


def stages(key: str) -> list[tuple[str, str]]:
    custom = _lines("stages_" + key)
    if custom:
        out = []
        for ln in custom:
            name, _, msg = ln.partition("|")
            out.append((name.strip(), msg.strip()))
        return out
    return STAGE_SETS.get(key, STAGE_SETS["general"])[1]


def stage_names(m: dict) -> list[str]:
    return [s for s, _ in stages(set_key(m))]


def usual_needs(m: dict) -> list[str]:
    t = m.get("matter_type") or ""
    return _lines("needs_" + t) or USUAL_NEEDS.get(t) or DEFAULT_NEEDS


def settings_view() -> dict:
    """Everything the Settings page needs to show and edit."""
    sets = [{"key": k, "label": lbl, "text": "\n".join(f"{s} | {msg}" for s, msg in stages(k)),
             "custom": bool(db.setting("stages_" + k))} for k, (lbl, _) in STAGE_SETS.items()]
    types = sorted(set(USUAL_NEEDS) | {t for t in TYPE_SET})
    needs = [{"type": t, "text": "\n".join(_lines("needs_" + t) or USUAL_NEEDS.get(t) or DEFAULT_NEEDS),
              "custom": bool(db.setting("needs_" + t))} for t in types]
    return {"sets": sets, "needs": needs, "update_every_days": update_every(), "chase_every_days": chase_every(),
            "review_link": db.setting("review_link")}


def save_setting(key: str, text: str):
    allowed = key.startswith("stages_") and key[7:] in STAGE_SETS or key.startswith("needs_") or \
        key in ("update_every_days", "chase_every_days", "review_link")
    if not allowed:
        raise ValueError("Unknown setting")
    db.run("INSERT INTO settings(key, value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", key, text.strip())


def update_every() -> int:
    try:
        return max(3, int(db.setting("update_every_days", "21") or 21))
    except ValueError:
        return 21


def chase_every() -> int:
    try:
        return max(2, int(db.setting("chase_every_days", "7") or 7))
    except ValueError:
        return 7


def _first(name: str) -> str:
    return (name or "").split(" ")[0] or "there"


def _ukd(s: str) -> str:
    try:
        d = date.fromisoformat(s[:10])
        return f"{d.day} {d.strftime('%B %Y')}"
    except (TypeError, ValueError):
        return s or ""


def _sign(m: dict) -> str:
    who = m.get("person_acting") or m.get("person_responsible") or m.get("fee_earner") or ""
    return "Kind regards,\n\n" + (who + "\n" if who else "") + db.setting("firm_name", "Sony Law")


def needs(mid: int, open_only=False) -> list[dict]:
    rows = db.rows("SELECT * FROM client_needs WHERE matter_id=? ORDER BY received_at IS NOT NULL, id", mid)
    return [r for r in rows if not r["received_at"]] if open_only else rows


# ---------- client updates ----------

def progress(m: dict) -> dict:
    names = stage_names(m)
    cur = m.get("stage") or ""
    last = m.get("last_update_at") or ""
    since = (date.today() - date.fromisoformat((last or m.get("created_at") or date.today().isoformat())[:10])).days
    return {"stages": names, "stage": cur, "index": names.index(cur) if cur in names else -1, "stage_at": m.get("stage_at"),
            "last_update_at": last, "days_since_update": since, "update_due": m.get("status") == "Open" and since >= update_every(),
            "needs": needs(m["id"]), "chase_every_days": chase_every(), "update_every_days": update_every(),
            "contacts": db.rows("SELECT * FROM client_contacts WHERE matter_id=? ORDER BY id DESC LIMIT 20", m["id"])}


def draft_update(m: dict, client: dict, stage: str | None = None) -> dict:
    """A plain-English update for the client at this stage (or a 'still waiting' note)."""
    key = set_key(m)
    msgs = dict(stages(key))
    who = m.get("person_acting") or m.get("person_responsible") or m.get("fee_earner") or "We"
    stage = stage or m.get("stage") or ""
    if stage and msgs.get(stage):
        main = msgs[stage]
    else:
        main = "We wanted to let you know where things stand. We are still waiting to hear back, and there is nothing you need to do right now. We will contact you as soon as there is news."
    main = main.replace("{fee_earner}", who).replace("{firm}", db.setting("firm_name", "Sony Law"))
    parts = [f"Dear {_first(client.get('name'))},", main]
    nd, note = m.get("next_date"), (m.get("next_date_note") or "")
    if nd and nd >= date.today().isoformat() and any(w in note.lower() for w in ("hearing", "interview", "appointment", "biometric")):
        parts.append(f"The next important date is {_ukd(nd)}: {note}.")
    owed = needs(m["id"], open_only=True)
    if owed and stage != "Completed":
        parts.append("We are still waiting for these from you:\n" + "\n".join(f"- {n['item']}" for n in owed) +
                     "\n\nYou can reply to this email with photos or scans, or bring them to the office.")
    parts.append("If you have any questions, just reply to this email or call us.")
    parts.append(_sign(m))
    subject = f"Update on your case: {stage}" if stage and msgs.get(stage) else "An update on your case"
    return {"subject": subject, "body": "\n\n".join(parts), "stage": stage}


def set_stage(mid: int, stage: str, who: str) -> int:
    """Move the matter to a stage and add that stage's usual to-dos. Returns how many to-dos were added."""
    from . import workflows
    db.run("UPDATE matters SET stage=?, stage_at=? WHERE id=?", stage, date.today().isoformat(), mid)
    db.run("INSERT INTO client_contacts(matter_id, kind, stage, summary, by) VALUES (?,?,?,?,?)", mid, "stage", stage,
           f"Moved to {stage}", who)
    return workflows.on_stage(mid, stage)


def record_sent(mid: int, kind: str, channel: str, who: str, stage: str = "", summary: str = "", need_ids=()):
    """Staff opened an update or chaser to send it."""
    db.run("INSERT INTO client_contacts(matter_id, kind, channel, stage, summary, by) VALUES (?,?,?,?,?,?)",
           mid, kind, channel, stage, summary[:300], who)
    today = date.today().isoformat()
    db.run("UPDATE matters SET last_update_at=? WHERE id=?", today, mid)
    if kind == "chaser":
        for nid in need_ids:
            db.run("UPDATE client_needs SET last_chased_at=?, chase_count=COALESCE(chase_count,0)+1 WHERE id=? AND matter_id=?",
                   today, nid, mid)


# ---------- document chasers ----------

def draft_chaser(m: dict, client: dict) -> dict:
    owed = needs(m["id"], open_only=True)
    if not owed:
        raise ValueError("The client doesn't owe us anything on this matter")
    times = max(n["chase_count"] or 0 for n in owed)
    if times == 0:
        intro = "To keep your case moving, we need the following from you:"
    elif times < 3:
        intro = "This is a friendly reminder that we are still waiting for the following from you:"
    else:
        intro = ("We are still waiting for the following from you. Without them we cannot move your case forward, "
                 "which may cause delay. Please send them as soon as you can, or call us if anything is a problem:")
    lines = "\n".join(f"- {n['item']}" + (f" (first asked for on {_ukd(n['requested_at'])})" if times else "") for n in owed)
    body = "\n\n".join([f"Dear {_first(client.get('name'))},", intro, lines,
                        "You can reply to this email with photos or scans, or bring them to the office. "
                        "If you are having trouble getting any of these, tell us and we will help.", _sign(m)])
    return {"subject": "Documents we still need from you", "body": body, "need_ids": [n["id"] for n in owed]}


# ---------- who is waiting (Today page) ----------

def _mine_sql(all_matters: bool):
    return "" if all_matters else " AND (m.person_responsible=:n OR m.person_acting=:n OR m.person_assisting=:n OR m.fee_earner=:n)"


def due(name: str, all_matters=False) -> dict:
    cutoff_u = (date.today() - timedelta(days=update_every())).isoformat()
    cutoff_c = (date.today() - timedelta(days=chase_every())).isoformat()
    with db.tx() as c:
        ups = [dict(r) for r in c.execute(f"""SELECT m.id, m.ref, m.title, m.matter_type, m.stage, c.name AS client,
                   COALESCE(m.last_update_at, substr(m.created_at,1,10)) AS since FROM matters m JOIN clients c ON c.id=m.client_id
                   WHERE m.status='Open' AND COALESCE(m.last_update_at, substr(m.created_at,1,10)) <= :cu {_mine_sql(all_matters)}
                   ORDER BY since LIMIT 50""", {"cu": cutoff_u, "n": name})]
        chs = [dict(r) for r in c.execute(f"""SELECT m.id, m.ref, m.title, m.matter_type, c.name AS client, COUNT(n.id) AS items,
                   MAX(COALESCE(n.last_chased_at, n.requested_at)) AS last_asked, MAX(COALESCE(n.chase_count,0)) AS chased
                   FROM client_needs n JOIN matters m ON m.id=n.matter_id JOIN clients c ON c.id=m.client_id
                   WHERE n.received_at IS NULL AND m.status='Open' {_mine_sql(all_matters)}
                   GROUP BY m.id HAVING last_asked <= :cc ORDER BY last_asked LIMIT 50""", {"cc": cutoff_c, "n": name})]
    t = date.today()
    for r in ups:
        r["days"] = (t - date.fromisoformat(r["since"][:10])).days
    for r in chs:
        r["days"] = (t - date.fromisoformat(r["last_asked"][:10])).days
    return {"updates": ups, "chasers": chs, "update_every_days": update_every(), "chase_every_days": chase_every()}


# ---------- closing: reminders and a review request ----------

def close_suggestions(m: dict) -> dict:
    base = date.today()

    def add_months(d, n):
        y, mo = divmod(d.month - 1 + n, 12)
        import calendar
        day = min(d.day, calendar.monthrange(d.year + y, mo + 1)[1])
        return date(d.year + y, mo + 1, day)
    rems = [{"title": t, "due": add_months(base, months).isoformat()} for t, months in CLOSE_REMINDERS.get(m.get("matter_type") or "", [])]
    return {"reminders": rems, "review_link": db.setting("review_link")}


def draft_review_request(m: dict, client: dict) -> dict:
    link = db.setting("review_link")
    if not link:
        raise ValueError("Add the firm's Google review link in Settings > Client updates first")
    firm = db.setting("firm_name", "Sony Law")
    body = "\n\n".join([f"Dear {_first(client.get('name'))},",
                        f"Thank you for choosing {firm}. We hope you were happy with how we handled your matter.",
                        "Most of our clients find us through recommendations. If you have a minute, a short review would help other people "
                        f"find the help they need:\n{link}",
                        "If anything could have gone better, please reply and tell us. We read every message.", _sign(m)])
    return {"subject": f"Thank you from {firm}", "body": body}
