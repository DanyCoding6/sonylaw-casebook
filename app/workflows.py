"""The usual to-dos for each kind of matter, and exact deadline counting.

To-do lists: when a matter opens, Vellum adds the firm's usual to-dos for that type of matter. When the
matter moves to a new stage (Client updates), it adds that stage's to-dos. Each to-do goes to the person
the list names (acting, responsible or assisting) with a due date counted in office working days. The firm
can change every list in Settings > To-do lists.

Deadlines: each rule says what starts the clock, how long it runs, how the court or tribunal counts days
and the rule that sets it, so staff can see the working. Weekends and England and Wales bank holidays are
skipped where the rule says so. The bank holidays come with Vellum and are refreshed from gov.uk weekly.
Every result is a reminder to check, never a substitute for reading the decision or the directions.
"""
import calendar
import json
import os
import threading
import time
import urllib.request
from datetime import date, timedelta

from . import db

# ---------- bank holidays (England and Wales, from gov.uk/bank-holidays.json) ----------

BUNDLED = {
    "2025-01-01", "2025-04-18", "2025-04-21", "2025-05-05", "2025-05-26", "2025-08-25", "2025-12-25", "2025-12-26",
    "2026-01-01", "2026-04-03", "2026-04-06", "2026-05-04", "2026-05-25", "2026-08-31", "2026-12-25", "2026-12-28",
    "2027-01-01", "2027-03-26", "2027-03-29", "2027-05-03", "2027-05-31", "2027-08-30", "2027-12-27", "2027-12-28",
    "2028-01-03", "2028-04-14", "2028-04-17", "2028-05-01", "2028-05-29", "2028-08-28", "2028-12-25", "2028-12-26",
    "2029-01-01", "2029-03-30", "2029-04-02", "2029-05-07", "2029-05-28", "2029-08-27", "2029-12-25", "2029-12-26",
}
GOVUK_URL = "https://www.gov.uk/bank-holidays.json"
_cache = {"at": 0.0, "days": None}


def holidays() -> set[date]:
    if _cache["days"] is None or time.time() - _cache["at"] > 600:
        extra = []
        try:
            extra = json.loads(db.setting("bank_holidays") or "[]")
        except Exception:   # no database yet, or a damaged value: the bundled list still works
            pass
        _cache["days"] = {date.fromisoformat(d) for d in BUNDLED | set(extra)}
        _cache["at"] = time.time()
    return _cache["days"]


def known_until() -> int:
    return max(d.year for d in holidays())


def refresh() -> int:
    """Fetch the latest England and Wales bank holidays from gov.uk. Returns how many are known."""
    req = urllib.request.Request(GOVUK_URL, headers={"User-Agent": "Vellum bank holiday check", "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        data = json.loads(r.read())
    days = sorted({e["date"] for e in data["england-and-wales"]["events"]})
    if len(days) < 20:
        raise ValueError("gov.uk sent an unexpectedly short list")
    db.run("INSERT INTO settings(key, value) VALUES ('bank_holidays', ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
           json.dumps(days))
    db.run("INSERT INTO settings(key, value) VALUES ('bank_holidays_at', ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
           date.today().isoformat())
    _cache["days"] = None
    return len(holidays())


def start_weekly():
    if os.environ.get("CASEBOOK_NO_LAWUPDATES") == "1" or os.environ.get("CASEBOOK_NO_BANKHOLS") == "1":
        return

    def loop():
        while True:
            last = db.setting("bank_holidays_at")
            if not last or (date.today() - date.fromisoformat(last)).days >= 7:
                try:
                    refresh()
                except Exception:
                    pass
            time.sleep(6 * 3600)
    threading.Thread(target=loop, daemon=True).start()


# ---------- how each court or tribunal counts days ----------

# key: (name, what doesn't count, time of day the act must be done by, (rules that set the counting, instrument))
CALENDARS = {
    "ftt": ("First-tier Tribunal (Immigration and Asylum Chamber)",
            "weekends, bank holidays, Good Friday, Christmas Day and 27 to 31 December",
            "by midnight", ("r.1(4) and r.11", "Tribunal Procedure (First-tier Tribunal) (Immigration and Asylum Chamber) Rules 2014")),
    "ut": ("Upper Tribunal", "weekends, bank holidays, Good Friday and Christmas Day", "by 5pm",
           ("r.1(3) and r.12", "Tribunal Procedure (Upper Tribunal) Rules 2008")),
    "family": ("Family Court", "weekends, bank holidays, Good Friday and Christmas Day", "",
               ("r.2.3 and r.2.9", "Family Procedure Rules 2010")),
    "ho": ("Home Office", "nothing: these are calendar days", "", None),
    "office": ("the office", "weekends and bank holidays", "", None),
}


def is_working(d: date, cal: str = "office") -> bool:
    if cal == "ho":
        return True
    if d.weekday() >= 5 or d in holidays():
        return False
    if d.month == 12 and d.day == 25:
        return False
    if cal == "ftt" and d.month == 12 and d.day >= 27:
        return False
    return True


def add_working_days(d: date, n: int, cal: str = "office") -> date:
    step = 1 if n >= 0 else -1
    n = abs(n)
    while n > 0:
        d += timedelta(days=step)
        if is_working(d, cal):
            n -= 1
    return d


def next_working(d: date, cal: str) -> date:
    while not is_working(d, cal):
        d += timedelta(days=1)
    return d


def prev_working(d: date, cal: str) -> date:
    while not is_working(d, cal):
        d -= timedelta(days=1)
    return d


def add_months(d: date, n: int) -> date:
    m = d.month - 1 + n
    y, m = d.year + m // 12, m % 12 + 1
    return date(y, m, min(d.day, calendar.monthrange(y, m)[1]))


def nice(d: date) -> str:
    return f"{d.strftime('%A')} {d.day} {d.strftime('%B %Y')}"


# ---------- deadline rules ----------
# count: (amount, unit) where unit is days, working_days, weeks or months.
# how: "after" = last day to act, moved to the next working day if it isn't one (the rules say so);
#      "after_fixed" = calendar days, not moved (Home Office);
#      "beginning" = the start day counts as day 1;
#      "from" = the earliest day something can be done (the day after the period ends);
#      "before" = not less than N clear days before an event (moved earlier, never later).

RULES = [
    # --- First-tier Tribunal ---
    dict(key="ftt_appeal_uk", area="immigration", group="Appeals to the First-tier Tribunal",
         label="Appeal against a refusal: client in the UK", start="Date the decision was sent",
         count=(14, "days"), how="after", cal="ftt", title="Appeal deadline (First-tier Tribunal)",
         authority="Tribunal Procedure (First-tier Tribunal) (Immigration and Asylum Chamber) Rules 2014, r.19(2)",
         note="The notice of appeal must be received by the tribunal by this date. Check the date the decision was actually sent."),
    dict(key="ftt_appeal_out", area="immigration", group="Appeals to the First-tier Tribunal",
         label="Appeal against a refusal: client outside the UK", start="Date the client received the decision",
         count=(28, "days"), how="after", cal="ftt", title="Appeal deadline (First-tier Tribunal, out of country)",
         authority="Tribunal Procedure (First-tier Tribunal) (Immigration and Asylum Chamber) Rules 2014, r.19(3)(b)",
         note="If the client had to leave the UK before appealing, r.19(3)(a) runs the 28 days from the day they left."),
    dict(key="asa", area="immigration", group="Appeals to the First-tier Tribunal",
         label="Appeal skeleton argument and evidence", start="Date the Home Office bundle was sent",
         start2="Date the appeal was lodged", count=(28, "days"), how="after", cal="ftt",
         title="Appeal skeleton argument and evidence due",
         authority="Tribunal Procedure (First-tier Tribunal) (Immigration and Asylum Chamber) Rules 2014, r.24A(2)",
         note="The later of 28 days after the Home Office bundle and 42 days after the appeal was lodged. "
              "The tribunal's directions can set a different date: if they do, use theirs."),
    dict(key="ho_review", area="immigration", group="Appeals to the First-tier Tribunal",
         label="Home Office response to our skeleton argument", start="Date we sent the skeleton argument and evidence",
         count=(14, "days"), how="after", cal="ftt", title="Home Office review due: check it has arrived",
         authority="Tribunal Procedure (First-tier Tribunal) (Immigration and Asylum Chamber) Rules 2014, r.24A(3)",
         note="If nothing arrives, consider asking the tribunal for directions."),
    dict(key="ftt_pta", area="immigration", group="Onward appeals",
         label="Permission to appeal to the Upper Tribunal (ask the First-tier): client in the UK",
         start="Date the written reasons were sent", count=(14, "days"), how="after", cal="ftt",
         title="Deadline: ask the First-tier Tribunal for permission to appeal",
         authority="Tribunal Procedure (First-tier Tribunal) (Immigration and Asylum Chamber) Rules 2014, r.33(2)", note=""),
    dict(key="ftt_pta_out", area="immigration", group="Onward appeals",
         label="Permission to appeal to the Upper Tribunal (ask the First-tier): client outside the UK",
         start="Date the written reasons were sent", count=(28, "days"), how="after", cal="ftt",
         title="Deadline: ask the First-tier Tribunal for permission to appeal (out of country)",
         authority="Tribunal Procedure (First-tier Tribunal) (Immigration and Asylum Chamber) Rules 2014, r.33(3)", note=""),
    dict(key="ut_pta", area="immigration", group="Onward appeals",
         label="Permission to appeal: renew to the Upper Tribunal after the First-tier refuses (client in the UK)",
         start="Date the First-tier's refusal was sent", count=(14, "days"), how="after", cal="ut",
         title="Deadline: renew the permission application to the Upper Tribunal",
         authority="Tribunal Procedure (Upper Tribunal) Rules 2008, r.21(3)(aa)", note=""),
    dict(key="ut_pta_out", area="immigration", group="Onward appeals",
         label="Permission to appeal: renew to the Upper Tribunal after the First-tier refuses (client outside the UK)",
         start="Date the First-tier's refusal was sent", count=(1, "months"), how="after", cal="ut",
         title="Deadline: renew the permission application to the Upper Tribunal (out of country)",
         authority="Tribunal Procedure (Upper Tribunal) Rules 2008, r.21(3)(b)", note=""),
    dict(key="coa_uk_email", area="immigration", group="Onward appeals",
         label="Permission to appeal to the Court of Appeal (ask the Upper Tribunal): client in the UK, decision emailed or handed over",
         start="Date the Upper Tribunal's decision was sent", count=(10, "working_days"), how="after", cal="ut",
         title="Deadline: ask the Upper Tribunal for permission to appeal to the Court of Appeal",
         authority="Tribunal Procedure (Upper Tribunal) Rules 2008, r.44(3B)(a)(i) and r.44(3C)(a)",
         note="Most decisions are now emailed. If the client is in immigration detention it is 5 working days."),
    dict(key="coa_uk_post", area="immigration", group="Onward appeals",
         label="Permission to appeal to the Court of Appeal (ask the Upper Tribunal): client in the UK, decision sent by post",
         start="Date the Upper Tribunal's decision was sent", count=(12, "working_days"), how="after", cal="ut",
         title="Deadline: ask the Upper Tribunal for permission to appeal to the Court of Appeal",
         authority="Tribunal Procedure (Upper Tribunal) Rules 2008, r.44(3B)(a)(i)",
         note="If the client is in immigration detention it is 7 working days."),
    dict(key="coa_out_email", area="immigration", group="Onward appeals",
         label="Permission to appeal to the Court of Appeal (ask the Upper Tribunal): client outside the UK, decision emailed or handed over",
         start="Date the Upper Tribunal's decision was sent", count=(10, "working_days"), how="after", cal="ut",
         title="Deadline: ask the Upper Tribunal for permission to appeal to the Court of Appeal",
         authority="Tribunal Procedure (Upper Tribunal) Rules 2008, r.44(3B)(b) and r.44(3C)(c)",
         note="Emailing shortens the 38 days to 10 working days."),
    dict(key="coa_out_post", area="immigration", group="Onward appeals",
         label="Permission to appeal to the Court of Appeal (ask the Upper Tribunal): client outside the UK, decision sent by post",
         start="Date the Upper Tribunal's decision was sent", count=(38, "days"), how="after", cal="ut",
         title="Deadline: ask the Upper Tribunal for permission to appeal to the Court of Appeal",
         authority="Tribunal Procedure (Upper Tribunal) Rules 2008, r.44(3B)(b)", note=""),
    # --- Home Office ---
    dict(key="ar_uk", area="immigration", group="Home Office",
         label="Administrative review: refused permission to stay, not detained", start="Date the client received the decision",
         count=(14, "days"), how="after_fixed", cal="ho", title="Administrative review deadline",
         authority="Immigration Rules, Appendix Administrative Review, AR 2.6(c)",
         note="Calendar days, and the date is not moved for weekends or bank holidays."),
    dict(key="ar_detained", area="immigration", group="Home Office",
         label="Administrative review: client detained", start="Date the client received the decision",
         count=(7, "days"), how="after_fixed", cal="ho", title="Administrative review deadline (detained)",
         authority="Immigration Rules, Appendix Administrative Review, AR 2.6(a)",
         note="Calendar days, and the date is not moved for weekends or bank holidays."),
    dict(key="ar_ec", area="immigration", group="Home Office",
         label="Administrative review: entry clearance refusal", start="Date the client received the decision",
         count=(28, "days"), how="after_fixed", cal="ho", title="Administrative review deadline (entry clearance)",
         authority="Immigration Rules, Appendix Administrative Review, AR 2.6(b)",
         note="Calendar days, and the date is not moved for weekends or bank holidays."),
    # --- Judicial review ---
    dict(key="jr_pap", area="immigration", group="Judicial review",
         label="Home Office reply to our pre-action letter", start="Date we sent the pre-action letter",
         count=(14, "days"), how="after_fixed", cal="ho", title="Reply to pre-action letter due",
         authority="Pre-Action Protocol for Judicial Review",
         note="The protocol expects a reply within 14 days. Don't let waiting put the claim at risk of being late."),
    dict(key="jr_ut", area="immigration", group="Judicial review",
         label="Judicial review claim in the Upper Tribunal: outer time limit", start="Date of the decision being challenged",
         count=(3, "months"), how="after", cal="ut", title="Judicial review: last day to issue the claim",
         authority="Tribunal Procedure (Upper Tribunal) Rules 2008, r.28(2)",
         note="This is the outer limit. The claim must also be brought promptly, so don't wait for this date."),
    # --- Divorce ---
    dict(key="div_aos", area="family", group="Divorce",
         label="Acknowledgment of service due", start="Date the application was served",
         count=(14, "days"), how="beginning", cal="family", title="Divorce: acknowledgment of service due",
         authority="Family Procedure Rules 2010, r.7.7(1)",
         note="14 days beginning with the day of service, so the day of service counts as day 1."),
    dict(key="div_co", area="family", group="Divorce",
         label="Earliest day to apply for the conditional order", start="Date the application was issued",
         count=(20, "weeks"), how="from", cal="family", title="Divorce: conditional order can be applied for from today",
         authority="Matrimonial Causes Act 1973, s.1(5); Family Procedure Rules 2010, r.7.9(1)", note=""),
    dict(key="div_fo", area="family", group="Divorce",
         label="Earliest day to apply for the final order", start="Date the conditional order was made",
         count=(6, "weeks"), how="from", cal="family", title="Divorce: final order can be applied for from today",
         authority="Matrimonial Causes Act 1973, s.1(4)(b)",
         note="Check the financial position before applying: a final order can affect pension and inheritance rights."),
    dict(key="div_fo_other", area="family", group="Divorce",
         label="Earliest day the other party can apply for the final order", start="Date the conditional order was made",
         count=(6, "weeks"), plus_months=3, how="from", cal="family",
         title="Divorce: the other party can now apply for the final order",
         authority="Matrimonial Causes Act 1973, ss.1(4)(b) and 9(2)",
         note="Three months after the earliest day the applicant could have applied."),
    dict(key="div_fo_late", area="family", group="Divorce",
         label="Final order applied for after 12 months needs an explanation", start="Date the conditional order was made",
         count=(12, "months"), how="from", cal="family", title="Divorce: final order now needs a written explanation for the delay",
         authority="Family Procedure Rules 2010, r.7.19(5)", note=""),
    # --- Financial remedy ---
    dict(key="fr_forme", area="family", group="Financial remedy",
         label="Exchange and file Form E (financial statement)", start="Date of the first appointment",
         count=(35, "days"), how="before", cal="family", title="Financial remedy: file and exchange Form E",
         authority="Family Procedure Rules 2010, r.9.14(1)", note="Not less than 35 clear days before the first appointment."),
    dict(key="fr_issues", area="family", group="Financial remedy",
         label="Statement of issues, chronology, questionnaire and FDR notice", start="Date of the first appointment",
         count=(14, "days"), how="before", cal="family", title="Financial remedy: statement of issues, chronology and questionnaire",
         authority="Family Procedure Rules 2010, r.9.14(5)", note="Not less than 14 clear days before the first appointment."),
    dict(key="fr_fdr", area="family", group="Financial remedy",
         label="File details of offers before the FDR", start="Date of the FDR appointment",
         count=(7, "days"), how="before", cal="family", title="Financial remedy: file offers and responses for the FDR",
         authority="Family Procedure Rules 2010, r.9.17(3)",
         note="Not less than 7 clear days before the FDR. Periods of 7 days or less skip weekends and bank holidays (r.2.9(4))."),
    # --- Appeals in family cases ---
    dict(key="fam_appeal", area="family", group="Family appeals",
         label="Appeal against a family court decision", start="Date of the decision",
         count=(21, "days"), how="after", cal="family", title="Deadline: appellant's notice (family appeal)",
         authority="Family Procedure Rules 2010, r.30.4(2)(b)",
         note="Unless the judge set a different time at the hearing (r.30.4(2)(a)): check the order."),
    dict(key="fam_appeal_cm", area="family", group="Family appeals",
         label="Appeal against a case management decision or an interim care order (Children Act 1989, s.38(1))", start="Date of the decision",
         count=(7, "days"), how="beginning", cal="family", title="Deadline: appellant's notice (case management decision)",
         authority="Family Procedure Rules 2010, r.30.4(3) and r.2.9(4)",
         note="7 days beginning with the date of the decision, so that day counts as day 1. Periods of 7 days or less "
              "skip weekends and bank holidays (r.2.9(4)). The judge can't set a longer time for these at the hearing."),
]
RULE = {r["key"]: r for r in RULES}

# The firm's own counting, for dates set in directions or orders.
CUSTOM = [
    dict(key="custom_after", group="From directions or an order", label="A number of days after a date", area="",
         start="Start date", how="after", title="Deadline", authority="", note="Check the directions or order for the exact wording."),
    dict(key="custom_before", group="From directions or an order", label="A number of working days before a hearing", area="",
         start="Hearing date", how="before_wd", title="Deadline", authority="", note="Check the directions or order for the exact wording."),
]
for _c in CUSTOM:
    RULE[_c["key"]] = _c


def rules_for(area: str | None = None) -> list[dict]:
    """The rules for this area (or all of them), with the general ones last."""
    out = [r for r in RULES if not area or area == "other" or r["area"] == area] + CUSTOM
    return [{k: r.get(k) for k in ("key", "group", "label", "start", "start2", "authority", "note", "area")} |
            {"counting": CALENDARS[r.get("cal", "office")][0] if r.get("cal") else ""} for r in out]


def work_out(key: str, start: str, start2: str | None = None, n: int | None = None, cal: str | None = None) -> dict:
    """Work out a deadline and show the working, in plain English."""
    r = RULE.get(key)
    if not r:
        raise ValueError("Choose which deadline to work out")
    try:
        s = date.fromisoformat(start[:10])
    except (TypeError, ValueError):
        raise ValueError("Enter the start date")
    steps, warn = [], []
    how = r["how"]
    if key in ("custom_after", "custom_before"):
        if not n or n < 1 or n > 400:
            raise ValueError("Enter the number of days")
        c = cal if cal in ("ftt", "ut", "family", "office") else "office"
        if key == "custom_after":
            r = dict(r, count=(n, "days"), cal=c)
        else:
            r = dict(r, count=(n, "working_days"), cal=c)
    cal_key = r.get("cal", "office")
    cname, skips, by, cal_auth = CALENDARS[cal_key]
    amount, unit = r["count"]
    words = {"days": "day", "working_days": "working day", "weeks": "week", "months": "month"}[unit]
    span = f"{amount} {words}{'' if amount == 1 else 's'}"
    steps.append(f"{r['start']}: {nice(s)}.")

    if how == "before_wd":
        due = add_working_days(s, -amount, cal_key)
        steps.append(f"Counting back {span} for the {cname}, which doesn't count {skips}: {nice(due)}.")
    elif how == "before":
        if amount <= 7 and cal_key == "family":
            due = add_working_days(s, -(amount + 1), cal_key)
            steps.append(f"There must be {amount} clear days between doing it and that date, not counting {skips} "
                         f"(the period is 7 days or less), so the last day is {nice(due)}.")
        else:
            due = s - timedelta(days=amount + 1)
            steps.append(f"There must be {amount} clear days between doing it and that date (neither of those days "
                         f"counts), so the last day is {nice(due)}.")
            if not is_working(due, cal_key):
                p = prev_working(due, cal_key)
                steps.append(f"That isn't a working day, so do it by {nice(p)} at the latest.")
                due = p
    else:
        if unit == "days":
            end = s + timedelta(days=amount)
        elif unit == "weeks":
            end = s + timedelta(weeks=amount)
        elif unit == "months":
            end = add_months(s, amount)
        else:
            end = add_working_days(s, amount, cal_key)
        if how == "beginning" and amount <= 7 and cal_key == "family" and unit == "days":
            first = next_working(s, cal_key)
            end = add_working_days(first, amount - 1, cal_key)
            steps.append(f"{span.capitalize()} beginning with that day (it counts as day 1), not counting {skips} "
                         f"(the period is 7 days or less), ends on {nice(end)}.")
        elif how == "beginning":
            end = s + timedelta(days=amount - 1)
            steps.append(f"{span.capitalize()} beginning with that day (it counts as day 1) ends on {nice(end)}.")
        elif unit == "working_days":
            steps.append(f"{span.capitalize()} after that, not counting {skips}, is {nice(end)}.")
        else:
            steps.append(f"{span.capitalize()} after that is {nice(end)}.")
        if r.get("plus_months"):
            first = end + timedelta(days=1)
            end2 = add_months(first, r["plus_months"])
            steps.append(f"The applicant could first apply on {nice(first)}. The {r['plus_months']} months from then end on {nice(end2)}.")
            end = end2
        due = end
        if how == "from":
            due = end + timedelta(days=1)
            steps.append(f"The period has to have ended, so the earliest day is {nice(due)}.")
        elif how in ("after", "beginning") and not is_working(due, cal_key):
            nxt = next_working(due, cal_key)
            steps.append(f"That isn't a working day for the {cname} ({skips} don't count), so it moves to {nice(nxt)}.")
            due = nxt
        if r.get("start2") and start2:
            try:
                s2 = date.fromisoformat(start2[:10])
            except ValueError:
                raise ValueError("Enter the second date")
            alt = s2 + timedelta(days=42)
            steps.append(f"{r['start2']}: {nice(s2)}. 42 days after that is {nice(alt)}.")
            if not is_working(alt, cal_key):
                alt = next_working(alt, cal_key)
                steps.append(f"That isn't a working day, so it moves to {nice(alt)}.")
            if alt > due:
                steps.append("The later date applies.")
                due = alt
            else:
                steps.append("The 28-day date is later, so it applies.")
        elif r.get("start2"):
            warn.append(f"Add the {r['start2'].lower()} too: the later of the two dates applies.")
    if how not in ("from",) and by:
        steps.append(f"It must be done {by} on that day.")
    if due.year > known_until() and cal_key != "ho":
        warn.append(f"Bank holidays for {due.year} aren't published yet, so check this date nearer the time.")
    if how not in ("from", "before", "before_wd") and due < date.today():
        warn.append("This date has passed. Check whether time can be extended and act at once.")
    authority = r.get("authority") or ""
    if cal_auth:
        rules_, instrument = cal_auth
        counted = f"days counted under {rules_}" + ("" if instrument in authority else f" of the {instrument}")
        authority = f"{authority}; {counted}" if authority else counted[0].upper() + counted[1:]
    return {"key": key, "title": r["title"], "due": due.isoformat(), "due_nice": nice(due), "steps": steps,
            "warnings": warn, "note": r.get("note") or "", "authority": authority, "label": r["label"],
            "kind": "deadline" if how != "from" else "reminder"}


# ---------- to-do lists for each type of matter ----------
# Each step: (title, when, working days after, who, urgent, rule). when is "open" or the name of a stage.

def _s(title, when="open", days=2, who="acting", urgent=False, rule=None, paid=False):
    return {"title": title, "when": when, "days": days, "who": who, "urgent": urgent, "rule": rule, "paid": paid}


START = [
    _s("Send the client care letter and terms of business", days=1),
    _s("Check ID and complete the client due diligence (Risk and compliance)", days=2),
    _s("Ask the client for money on account", days=2, paid=True),
]
HO_APP = START + [
    _s("Send the client the list of documents we need (Client updates › Ask for documents)", days=2),
    _s("Check the client meets every requirement of the rules and note any gaps", days=5),
    _s("Confirm the Home Office fee and any health surcharge with the client", days=5),
    _s("Draft the application and covering letter", "Preparing the application", 5),
    _s("Send the draft to the client to check and approve", "Preparing the application", 7),
    _s("Save the submission confirmation and fee receipt to the file", "Submitted", 1),
    _s("Put the biometrics appointment and document upload deadline in the calendar", "Submitted", 2),
    _s("Read the decision. If refused, work out the deadline for an appeal or administrative review", "Decision received", 1,
       urgent=True, rule="ar_uk"),
    _s("Send the client the decision with our advice", "Decision received", 2),
]
ASYLUM = START + [
    _s("Book an interpreter for taking instructions (check the language and dialect)", days=2),
    _s("Take the client's full account and draft the witness statement", days=10),
    _s("Ask the client for supporting documents and arrange translations", days=3),
    _s("Consider whether a medical report or country expert evidence is needed", days=10),
    _s("Prepare the client for the screening interview", "Screening interview", 1),
    _s("Prepare the client for the substantive interview and check the interpreter is booked", "Substantive interview", 1),
    _s("Get the interview record and check it with the client", "Substantive interview", 10),
    _s("Save proof of sending the further evidence", "Further evidence sent", 1),
    _s("Read the decision. If refused, work out the appeal deadline", "Decision received", 1, urgent=True, rule="ftt_appeal_uk"),
    _s("Send the client the decision with our advice", "Decision received", 2),
]
APPEAL = START + [
    _s("Work out the appeal deadline and lodge the appeal in time", days=1, urgent=True, rule="ftt_appeal_uk"),
    _s("Get the refusal letter and everything the Home Office relied on", days=2),
    _s("Ask the client for new evidence and the names of witnesses", days=3),
    _s("Save the appeal confirmation to the file", "Appeal lodged", 1),
    _s("Check the Home Office bundle has arrived", "Appeal lodged", 20),
    _s("Work out the skeleton argument deadline", "Home Office bundle received", 1, urgent=True, rule="asa"),
    _s("Draft the appeal skeleton argument and gather the evidence", "Home Office bundle received", 10),
    _s("Take witness statements", "Home Office bundle received", 10),
    _s("Put the Home Office review date in the calendar", "Our evidence and arguments sent", 1, rule="ho_review"),
    _s("Read the Home Office review and advise the client", "Home Office review", 2),
    _s("Add the hearing deadlines (Time & tasks › Court deadlines)", "Hearing date set", 1, urgent=True),
    _s("Book the interpreter, and counsel if needed", "Hearing date set", 2),
    _s("Confirm the hearing date with the client and witnesses", "Hearing date set", 1),
    _s("Send the client a short note of how the hearing went", "Hearing held", 2),
    _s("Read the decision. If we lost, work out the deadline for permission to appeal", "Decision received", 1,
       urgent=True, rule="ftt_pta"),
    _s("Send the client the decision with our advice", "Decision received", 2),
]
JR = START + [
    _s("Work out the time limit and act promptly", days=1, urgent=True, rule="jr_ut"),
    _s("Send the pre-action letter", days=3, urgent=True),
    _s("Put the date for the pre-action reply in the calendar", "Pre-action letter sent", 1, rule="jr_pap"),
    _s("Read the permission decision and advise the client", "Permission decision", 1, urgent=True),
    _s("Read the decision and advise the client on next steps", "Decision received", 2),
]
BAIL = [
    _s("Get the bail address and the details of any financial condition supporter", days=1, urgent=True),
    _s("Prepare and lodge the bail application", days=1, urgent=True),
    _s("Prepare the client and supporter for the bail hearing", "Bail hearing", 1),
    _s("Send the client the decision and explain the bail conditions", "Decision received", 1),
]
DIVORCE = START + [
    _s("Check the marriage certificate (and translation) and that the court has jurisdiction", days=3),
    _s("Prepare and issue the divorce application", days=5),
    _s("Put the acknowledgment of service date in the calendar", "Application issued", 1, rule="div_aos"),
    _s("Put the earliest conditional order date in the calendar", "Application issued", 1, rule="div_co"),
    _s("Put the earliest final order date in the calendar", "Conditional order granted", 1, rule="div_fo"),
    _s("Check the finances are settled before applying for the final order", "Conditional order granted", 5),
    _s("Send the client the final order and suggest they review their will", "Final order made", 2),
]
FINANCE = START + [
    _s("Check MIAM attendance or an exemption", days=3),
    _s("Send the client the Form E document list", days=2),
    _s("Work out the Form E deadline", "Financial disclosure (Form E)", 1, urgent=True, rule="fr_forme"),
    _s("Work out the deadline for the statement of issues, chronology and questionnaire", "Financial disclosure (Form E)", 1,
       rule="fr_issues"),
    _s("Draft the client's Form E", "Financial disclosure (Form E)", 10),
    _s("Prepare Form H (costs estimate) for the first appointment", "First appointment", 2),
    _s("Work out the deadline for filing offers before the FDR", "Negotiation and FDR", 1, urgent=True, rule="fr_fdr"),
    _s("Prepare Form H (costs estimate) for the FDR", "Negotiation and FDR", 2),
    _s("Send the client the order and explain what each side must do", "Order made", 2),
    _s("Check pension sharing and transfer steps are carried out", "Order made", 10),
]
CHILDREN = START + [
    _s("Check MIAM attendance or an exemption", days=2),
    _s("Take the client's instructions on the arrangements and any safety concerns", days=3),
    _s("Put the first hearing in the calendar and check for the Cafcass safeguarding letter", "Application issued", 2),
    _s("Prepare the client for the first hearing", "First hearing", 1),
    _s("Put the dates for statements and reports from the order in the calendar", "Reports and evidence", 1),
    _s("Add the hearing deadlines (Time & tasks › Court deadlines)", "Final hearing", 1, urgent=True),
    _s("Send the client the order with an explanation", "Order made", 2),
    _s("Work out the appeal deadline in case the client wants to appeal", "Order made", 1, rule="fam_appeal"),
]
FAMILY = START + [
    _s("Add the hearing deadlines (Time & tasks › Court deadlines)", "Court hearing", 1, urgent=True),
    _s("Add the hearing deadlines (Time & tasks › Court deadlines)", "Final hearing", 1, urgent=True),
    _s("Send the client the order with an explanation", "Order made", 2),
    _s("Work out the appeal deadline in case the client wants to appeal", "Order made", 1, rule="fam_appeal"),
]
PROTECT = [
    _s("Prepare the application and statement, and consider asking for the order without notice", days=1, urgent=True),
    _s("Check ID and complete the client due diligence (Risk and compliance)", days=2),
    _s("Send the client care letter and terms of business", days=2),
    _s("Arrange personal service of the order on the respondent", "Order made", 1, urgent=True),
    _s("Send the client the order and explain what to do if it is broken", "Order made", 1),
    _s("Put the return hearing in the calendar", "Order made", 1),
]
GENERAL = START

DEFAULTS = {
    **{t: HO_APP for t in ("Spouse / partner visa", "Family visa (child or parent)", "Visa extension", "Indefinite leave to remain",
                           "Citizenship / naturalisation", "EU Settlement Scheme", "Visit visa", "Student visa",
                           "Skilled worker visa", "Human rights claim", "Fresh claim", "Other immigration")},
    "Asylum claim": ASYLUM,
    **{t: APPEAL for t in ("Asylum appeal", "Human rights appeal", "Upper Tribunal appeal", "Deportation")},
    "Judicial review": JR, "Detention and bail": BAIL,
    "Divorce": DIVORCE, "Financial remedy": FINANCE,
    "Child arrangements": CHILDREN, "Prohibited steps / specific issue": CHILDREN,
    "Non-molestation / occupation order": PROTECT,
    **{t: FAMILY for t in ("Care proceedings", "Special guardianship / adoption", "Separation agreement",
                           "Cohabitation dispute", "Other family")},
}
EXTRA = {
    "Spouse / partner visa": [_s("Check the financial requirement: which category, and the evidence period", days=5),
                              _s("Check the English language requirement", days=5),
                              _s("Check the accommodation evidence", days=5)],
    "Indefinite leave to remain": [_s("Check continuous residence and absences", days=5)],
    "Citizenship / naturalisation": [_s("Check absences and good character before advising", days=5),
                                     _s("Collect the referees' details", days=7)],
    "Fresh claim": [_s("Check what is new since the last decision and whether it creates a realistic prospect of success", days=5)],
    "Deportation": [_s("Check the deadline for responding to the decision to deport, and any detention", days=1, urgent=True)],
}
WHO = {"acting": "Person acting", "responsible": "Person responsible", "assisting": "Person assisting"}


def default_steps(matter_type: str) -> list[dict]:
    base = DEFAULTS.get(matter_type, GENERAL)
    extra = EXTRA.get(matter_type, [])
    # Type-specific opening steps go after the standard opening ones.
    opening = [s for s in base if s["when"] == "open"]
    return opening + extra + [s for s in base if s["when"] != "open"]


def steps(matter_type: str) -> list[dict]:
    raw = db.setting("todos_" + (matter_type or ""))
    if raw:
        try:
            return [_s(**{k: v for k, v in x.items() if k in ("title", "when", "days", "who", "urgent", "rule", "paid")})
                    for x in json.loads(raw)]
        except (ValueError, TypeError):
            pass
    return default_steps(matter_type or "")


def save_steps(matter_type: str, items: list[dict]):
    clean = []
    for x in items:
        t = (x.get("title") or "").strip()[:300]
        if not t:
            continue
        rule = x.get("rule") or None
        clean.append(_s(t, (x.get("when") or "open").strip()[:120] or "open", max(0, min(365, int(x.get("days") or 0))),
                        x.get("who") if x.get("who") in WHO else "acting", bool(x.get("urgent")),
                        rule if rule in RULE and rule not in ("custom_after", "custom_before") else None, bool(x.get("paid"))))
    db.run("INSERT INTO settings(key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
           "todos_" + matter_type, json.dumps(clean))


def reset_steps(matter_type: str):
    db.run("DELETE FROM settings WHERE key=?", "todos_" + matter_type)


def init():
    with db.tx() as c:
        for col, typ in (("workflow", "TEXT"), ("rule", "TEXT")):
            if col not in [r[1] for r in c.execute("PRAGMA table_info(tasks)")]:
                c.execute(f"ALTER TABLE tasks ADD COLUMN {col} {typ}")


def _person(m: dict, who: str) -> str | None:
    order = {"acting": ("person_acting", "person_responsible", "fee_earner"),
             "responsible": ("person_responsible", "fee_earner", "person_acting"),
             "assisting": ("person_assisting", "person_acting", "person_responsible", "fee_earner")}[who]
    for k in order:
        if m.get(k):
            return m[k]
    return None


def apply(mid: int, when: str, by: str = "Vellum") -> list[dict]:
    """Add the to-dos for this point in the matter (opening, or a stage). Never adds the same one twice."""
    m = db.one("SELECT * FROM matters WHERE id=?", mid)
    if not m:
        return []
    have = {r["workflow"] for r in db.rows("SELECT workflow FROM tasks WHERE matter_id=? AND workflow IS NOT NULL", mid)}
    pro_bono = (m.get("funding") or "").lower().startswith("pro bono")
    made = []
    for s in steps(m.get("matter_type") or ""):
        if s["when"] != when or (s["paid"] and pro_bono):
            continue
        tag = f"{when}|{s['title']}"
        if tag in have:
            continue
        due = add_working_days(date.today(), s["days"]).isoformat() if s["days"] else date.today().isoformat()
        tid = db.run("INSERT INTO tasks(matter_id, title, due_date, assigned_to, created_by, urgent, workflow, rule) "
                     "VALUES (?,?,?,?,?,?,?,?)", mid, s["title"], due, _person(m, s["who"]), by, 1 if s["urgent"] else 0,
                     tag, s["rule"])
        have.add(tag)
        made.append({"id": tid, "title": s["title"], "due_date": due})
    return made


def on_open(mid: int) -> int:
    return len(apply(mid, "open", "Vellum"))


def on_stage(mid: int, stage: str) -> int:
    return len(apply(mid, stage, "Vellum"))


def catch_up(mid: int) -> int:
    """For a matter opened before the lists existed: the opening to-dos plus the current stage's."""
    m = db.one("SELECT stage FROM matters WHERE id=?", mid) or {}
    n = len(apply(mid, "open"))
    if m.get("stage"):
        n += len(apply(mid, m["stage"]))
    return n


def add_deadline(mid: int, res: dict, who_default: str, by: str, task_id: int | None = None) -> int:
    """Put a worked-out deadline on the matter's to-do list and calendar, and tick the 'work it out' to-do."""
    m = db.one("SELECT * FROM matters WHERE id=?", mid)
    owner = _person(m, "acting") or who_default
    due = res["due"]
    urgent = res["kind"] == "deadline" and date.fromisoformat(due) <= date.today() + timedelta(days=7)
    quote = res["label"] + ". " + " ".join(res["steps"]) + (f" ({res['authority']})" if res["authority"] else "")
    tid = db.run("INSERT INTO tasks(matter_id, title, due_date, assigned_to, created_by, urgent, kind, rule, source_quote) "
                 "VALUES (?,?,?,?,?,?,?,?,?)", mid, res["title"], due, owner, by, 1 if urgent else 0,
                 "deadline" if res["kind"] == "deadline" else None, res["key"], quote[:1500])
    if task_id:
        db.run("UPDATE tasks SET done=1, done_at=CURRENT_TIMESTAMP WHERE id=? AND matter_id=? AND done=0", task_id, mid)
    if res["kind"] == "deadline" and due >= date.today().isoformat() and \
            (not m.get("next_date") or m["next_date"] < date.today().isoformat() or due < m["next_date"]):
        db.run("UPDATE matters SET next_date=?, next_date_note=? WHERE id=?", due, res["title"], mid)
    return tid


def settings_view() -> dict:
    from . import practice, clientcare
    types = []
    for area, a in practice.MATTER_TYPES.items():
        for t, _forum in a["types"]:
            m = {"matter_type": t, "area": area}
            types.append({"type": t, "area": area, "area_label": a["label"], "custom": bool(db.setting("todos_" + t)),
                          "stages": clientcare.stage_names(m), "steps": steps(t)})
    return {"types": types, "rules": [{"key": r["key"], "label": r["label"], "area": r["area"]} for r in RULES],
            "who": WHO, "bank_holidays_known_until": known_until(), "bank_holidays_checked": db.setting("bank_holidays_at")}


def tool_text(a: dict, area: str | None = None) -> str:
    """What the AI tools get back: the list of rules, or one worked-out deadline."""
    if not a.get("rule"):
        lines = [f"- {r['key']}: {r['label']} (counts from: {r['start']}"
                 + (f"; also needs: {r['start2']}" if r.get("start2") else "") + f") [{r['authority'] or 'set by directions'}]"
                 for r in rules_for(area)]
        return "Deadline rules (pass the key as rule):\n" + "\n".join(lines)
    try:
        r = work_out(a["rule"], a.get("start") or "", a.get("start2"), a.get("n"), a.get("counting"))
    except ValueError as e:
        return f"Couldn't work it out: {e}"
    return (f"{r['title']}: {r['due']} ({r['due_nice']}).\nHow it was counted: " + " ".join(r["steps"]) +
            (f"\nCheck: {' '.join(r['warnings'])}" if r["warnings"] else "") + (f"\nNote: {r['note']}" if r["note"] else "") +
            (f"\nAuthority: {r['authority']}" if r["authority"] else ""))
