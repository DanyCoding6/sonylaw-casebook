"""Enquiries, quotes and the firm's price list.

Every call, walk-in or web enquiry is logged, quoted from the firm's own price
list and followed up until the person instructs us or goes elsewhere. The same
price list produces the price page the SRA Transparency Rules require on the
firm's website (conveyancing, probate, immigration (not asylum), employment
tribunal and motoring offence work, plus some business services)."""
import html
import io
import json
from datetime import date, timedelta

from . import db, crypto

STATUSES = ("New", "Quoted", "Instructed", "Lost", "Not for us")
SOURCES = ("Phone", "Walk-in", "Website", "Email", "WhatsApp", "Recommended by a client", "Referral from another firm",
           "Google", "Social media", "Returning client", "Other")
LOST_REASONS = ("Price", "Went to another firm", "No reply", "Not eligible / no case", "Decided not to go ahead", "Legal aid needed", "Other")

# Services the firm can start its price list from. Fees are left blank: each firm sets its own.
USUAL_SERVICES = [
    ("immigration", "Spouse / partner visa", "Spouse or partner visa application",
     "Advice on the rules, checking your documents, preparing and submitting the online application, a covering letter, and dealing with Home Office queries.",
     "Appeals, and any further application if this one is refused.", "Usually 4 to 8 weeks to prepare. Home Office decisions vary.",
     "Home Office application fee | \nImmigration Health Surcharge | \nEnglish test (paid to the test centre) | "),
    ("immigration", "Indefinite leave to remain", "Indefinite leave to remain (settlement) application",
     "Checking you qualify, preparing and submitting the application, and dealing with Home Office queries.",
     "Appeals and any further application.", "Usually 2 to 6 weeks to prepare.", "Home Office application fee | "),
    ("immigration", "Citizenship / naturalisation", "British citizenship application",
     "Checking you qualify (residence, absences, good character), preparing and submitting the application.",
     "The citizenship ceremony and passport application.", "Usually 2 to 4 weeks to prepare.", "Home Office application fee | \nCitizenship ceremony fee | "),
    ("immigration", "Visit visa", "Visit visa application", "Checking your documents and preparing the application.",
     "Appeals or re-applications.", "Usually 1 to 2 weeks to prepare.", "Home Office application fee | "),
    ("immigration", "Human rights appeal", "Immigration appeal to the First-tier Tribunal",
     "Lodging the appeal, preparing your witness statement and evidence, the bundle and written arguments, and representation at one hearing.",
     "Barrister's fee if a barrister is instructed, expert reports, interpreters, and any onward appeal.",
     "Usually 6 to 12 months to a hearing, depending on the tribunal.", "Tribunal fee | \nBarrister's fee (if instructed) | "),
    ("family", "Divorce", "Divorce (undefended)", "Preparing and issuing the application, the conditional order and the final order.",
     "Financial arrangements, children arrangements, and defended proceedings.", "Usually 6 to 9 months, mostly due to waiting periods set by law.",
     "Court fee | "),
    ("family", "Financial remedy", "Financial settlement on divorce",
     "Financial disclosure, negotiation, and drafting a consent order for the court.",
     "Contested hearings, valuations and pension reports.", "Usually 4 to 12 months.", "Court fee | \nValuation fees (if needed) | "),
    ("other", "Wills", "Single will", "Taking your instructions, drafting the will, a meeting to sign it, and storing the original.",
     "Trusts and complex tax planning.", "Usually 2 to 4 weeks.", ""),
    ("other", "Probate", "Obtaining the grant of probate", "Applying for the grant of probate where the estate is straightforward and no inheritance tax is due.",
     "Collecting and distributing the estate, disputes, and inheritance tax returns.", "Usually 2 to 4 months, depending on the Probate Service.",
     "Probate application fee | \nCopies of the grant | "),
    ("other", "Employment", "Settlement agreement advice", "Advising you on the terms and effect of a settlement agreement and signing the adviser's certificate.",
     "Negotiating better terms (charged separately unless agreed).", "Usually 2 to 5 working days.", ""),
]


def init():
    with db.tx() as c:
        c.executescript("""
CREATE TABLE IF NOT EXISTS enquiries (
  id INTEGER PRIMARY KEY, created_at TEXT DEFAULT CURRENT_TIMESTAMP, name TEXT NOT NULL, phone TEXT, email TEXT,
  language TEXT, area TEXT, matter_type TEXT, source TEXT, summary TEXT, status TEXT DEFAULT 'New',
  assigned_to TEXT, follow_up TEXT, quote_json TEXT, quote_total_pence INTEGER, quote_stored TEXT, quoted_at TEXT,
  lost_reason TEXT, matter_id INTEGER, created_by TEXT, conflict TEXT, closed_at TEXT);
CREATE TABLE IF NOT EXISTS prices (
  id INTEGER PRIMARY KEY, area TEXT, matter_type TEXT, service TEXT NOT NULL, basis TEXT DEFAULT 'Fixed fee',
  fee_pence INTEGER, fee_to_pence INTEGER, vat INTEGER DEFAULT 1, disbursements TEXT, included TEXT, excluded TEXT,
  timescale TEXT, publish INTEGER DEFAULT 1, position INTEGER DEFAULT 0);
""")
        if "experience" not in [r[1] for r in c.execute("PRAGMA table_info(users)")]:
            c.execute("ALTER TABLE users ADD COLUMN experience TEXT")


def money(p):
    return "" if p is None else f"£{p / 100:,.2f}".replace(".00", "")


def parse_disb(text: str) -> list[dict]:
    """'Home Office fee | 1846' lines -> [{label, pence}] (blank amount = to be confirmed)."""
    out = []
    for ln in (text or "").splitlines():
        if not ln.strip():
            continue
        label, _, amt = ln.partition("|")
        amt = amt.strip().replace("£", "").replace(",", "")
        try:
            pence = round(float(amt) * 100) if amt else None
        except ValueError:
            pence = None
        out.append({"label": label.strip(), "pence": pence})
    return out


def prices():
    rows = db.rows("SELECT * FROM prices ORDER BY area, position, service")
    for r in rows:
        r["disb"] = parse_disb(r["disbursements"])
    return rows


def add_usual_services():
    have = {r["service"] for r in db.rows("SELECT service FROM prices")}
    n = 0
    for i, (area, mtype, service, inc, exc, ts, disb) in enumerate(USUAL_SERVICES):
        if service in have:
            continue
        db.run("""INSERT INTO prices(area, matter_type, service, included, excluded, timescale, disbursements, position)
                  VALUES (?,?,?,?,?,?,?,?)""", area, mtype, service, inc, exc, ts, disb, i)
        n += 1
    return n


# ---------- quotes ----------

def quote_totals(lines: list[dict]) -> dict:
    """lines: [{service, fee_pence, vat, disb:[{label, pence}]}]"""
    fees = sum(int(l.get("fee_pence") or 0) for l in lines)
    vat = sum(round(int(l.get("fee_pence") or 0) * 0.2) for l in lines if l.get("vat", 1))
    disb = sum(int(d.get("pence") or 0) for l in lines for d in l.get("disb", []))
    return {"fees": fees, "vat": vat, "disb": disb, "total": fees + vat + disb,
            "tbc": any(d.get("pence") is None for l in lines for d in l.get("disb", []))}


def quote_pdf(e: dict, q: dict) -> bytes:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle
    x = html.escape
    st = getSampleStyleSheet()
    firm = db.setting("firm_name", "Sony Law")
    buf = io.BytesIO()
    story = [Paragraph(x(firm), st["Title"])]
    if db.setting("firm_address"):
        story.append(Paragraph(x(db.setting("firm_address")).replace("\n", "<br/>"), st["Normal"]))
    if db.setting("firm_sra"):
        story.append(Paragraph(f"Authorised and regulated by the Solicitors Regulation Authority, SRA number {x(db.setting('firm_sra'))}", st["Normal"]))
    t = date.today()
    valid = t + timedelta(days=int(q.get("valid_days") or 30))
    story += [Spacer(1, 8 * mm), Paragraph(f"{t.day} {t.strftime('%B %Y')}", st["Normal"]), Spacer(1, 3 * mm),
              Paragraph(x(e["name"]), st["Normal"]), Spacer(1, 6 * mm),
              Paragraph("<b>Your quote</b>", st["Heading2"]),
              Paragraph(f"Dear {x(e['name'].split(' ')[0])},", st["Normal"]), Spacer(1, 2 * mm),
              Paragraph("Thank you for contacting us. Here is what we would charge, and what it includes.", st["Normal"]), Spacer(1, 4 * mm)]
    rows = [["", "Amount"]]
    for l in q["lines"]:
        rows.append([Paragraph(f"<b>{x(l['service'])}</b>" + (f" ({x(l.get('basis') or '')})" if l.get("basis") and l.get("basis") != "Fixed fee" else ""), st["Normal"]),
                     money(l.get("fee_pence") or 0)])
        if l.get("vat", 1):
            rows.append(["VAT at 20%", money(round((l.get("fee_pence") or 0) * 0.2))])
        for d in l.get("disb", []):
            rows.append([Paragraph(x(d["label"]) + " <i>(paid to others, no VAT)</i>", st["Normal"]),
                         money(d["pence"]) if d.get("pence") is not None else "To be confirmed"])
    tot = quote_totals(q["lines"])
    rows.append([Paragraph("<b>Total</b>" + (" <i>(plus items to be confirmed)</i>" if tot["tbc"] else ""), st["Normal"]), money(tot["total"])])
    tb = Table(rows, colWidths=[130 * mm, 40 * mm])
    tb.setStyle(TableStyle([("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"), ("LINEBELOW", (0, 0), (-1, 0), 0.5, colors.grey),
                            ("ALIGN", (1, 0), (1, -1), "RIGHT"), ("VALIGN", (0, 0), (-1, -1), "TOP"),
                            ("LINEABOVE", (0, -1), (-1, -1), 0.6, colors.black), ("FONTNAME", (1, -1), (1, -1), "Helvetica-Bold")]))
    story += [tb, Spacer(1, 5 * mm)]
    for l in q["lines"]:
        bits = []
        if l.get("included"):
            bits.append(f"<b>Included:</b> {x(l['included'])}")
        if l.get("excluded"):
            bits.append(f"<b>Not included:</b> {x(l['excluded'])}")
        if l.get("timescale"):
            bits.append(f"<b>How long it takes:</b> {x(l['timescale'])}")
        if bits:
            story += [Paragraph(f"<b>{x(l['service'])}</b>", st["Normal"]), Paragraph("<br/>".join(bits), st["Normal"]), Spacer(1, 3 * mm)]
    if q.get("note"):
        story += [Paragraph(x(q["note"]).replace("\n", "<br/>"), st["Normal"]), Spacer(1, 3 * mm)]
    story += [Paragraph(f"This quote is valid until {valid.day} {valid.strftime('%B %Y')}. Fees paid to others (such as Home Office or court fees) "
                        "are set by them and may change.", st["Normal"]), Spacer(1, 3 * mm),
              Paragraph("<b>Next steps:</b> to go ahead, reply to this email or call us. We will send you our client care letter, "
                        "check your identity, and ask for a payment on account.", st["Normal"]), Spacer(1, 3 * mm),
              Paragraph("<b>We will never email you to change our bank details.</b> If you receive such an email, call us on a number you "
                        "already know before paying anything.", st["Normal"]),
              Spacer(1, 8 * mm), Paragraph("Kind regards,", st["Normal"]), Spacer(1, 6 * mm),
              Paragraph(x(e.get("assigned_to") or firm), st["Normal"]), Paragraph(x(firm), st["Normal"])]
    SimpleDocTemplate(buf, pagesize=A4, title=f"Quote for {e['name']}").build(story)
    return buf.getvalue()


def save_quote(eid: int, q: dict, who: str) -> dict:
    e = db.one("SELECT * FROM enquiries WHERE id=?", eid)
    if not e:
        raise ValueError("Enquiry not found")
    if not q.get("lines"):
        raise ValueError("Pick at least one service")
    for l in q["lines"]:
        l["fee_pence"] = int(l.get("fee_pence") or 0)
        l["disb"] = [{"label": d.get("label", ""), "pence": (int(d["pence"]) if d.get("pence") not in (None, "") else None)}
                     for d in l.get("disb", []) if d.get("label")]
    pdf = quote_pdf(e, q)
    name = crypto.save(pdf)
    tot = quote_totals(q["lines"])
    follow = (date.today() + timedelta(days=3)).isoformat()
    db.run("""UPDATE enquiries SET quote_json=?, quote_total_pence=?, quote_stored=?, quoted_at=?, status=CASE WHEN status='New' THEN 'Quoted' ELSE status END,
              follow_up=? WHERE id=?""", json.dumps(q), tot["total"], name, date.today().isoformat(), follow, eid)
    db.audit(who, "quote_made", None, f"Enquiry {eid}: {e['name']} {money(tot['total'])}")
    return {"total": tot["total"], "follow_up": follow}


def quote_email(eid: int) -> tuple[bytes, str]:
    from email.message import EmailMessage
    e = db.one("SELECT * FROM enquiries WHERE id=?", eid)
    if not e or not e["quote_stored"]:
        raise ValueError("Make the quote first")
    firm = db.setting("firm_name", "Sony Law")
    msg = EmailMessage()
    msg["X-Unsent"] = "1"
    if e["email"]:
        msg["To"] = e["email"]
    msg["Subject"] = f"Your quote from {firm}"
    q = json.loads(e["quote_json"])
    services = ", ".join(l["service"] for l in q["lines"])
    msg.set_content(f"Dear {e['name'].split(' ')[0]},\n\nThank you for contacting {firm}. Please find attached our quote for {services}. "
                    f"It sets out our fees, VAT, any fees paid to others, and what is included.\n\n"
                    "If you would like to go ahead, or have any questions, just reply to this email or call us.\n\n"
                    f"Kind regards,\n\n{e['assigned_to'] or ''}\n{firm}")
    msg.add_attachment(crypto.load(e["quote_stored"]), maintype="application", subtype="pdf", filename=f"Quote - {e['name']}.pdf")
    return msg.as_bytes(), f"Quote - {e['name']}.eml"


# ---------- numbers ----------

def report() -> dict:
    since = (date.today() - timedelta(days=365)).isoformat()
    rows = db.rows("SELECT * FROM enquiries WHERE created_at >= ?", since)
    decided = [r for r in rows if r["status"] in ("Instructed", "Lost")]
    won = [r for r in rows if r["status"] == "Instructed"]
    by_source, by_area, months, lost = {}, {}, {}, {}
    for r in rows:
        s = by_source.setdefault(r["source"] or "Not recorded", {"enquiries": 0, "instructed": 0})
        s["enquiries"] += 1
        s["instructed"] += r["status"] == "Instructed"
        a = by_area.setdefault(r["matter_type"] or r["area"] or "Not recorded", {"enquiries": 0, "instructed": 0, "quoted_pence": 0})
        a["enquiries"] += 1
        a["instructed"] += r["status"] == "Instructed"
        a["quoted_pence"] += r["quote_total_pence"] or 0
        mo = months.setdefault(r["created_at"][:7], {"enquiries": 0, "instructed": 0})
        mo["enquiries"] += 1
        mo["instructed"] += r["status"] == "Instructed"
        if r["status"] == "Lost":
            lost[r["lost_reason"] or "Not recorded"] = lost.get(r["lost_reason"] or "Not recorded", 0) + 1
    quoted = [r for r in rows if r["quoted_at"]]
    speed = [(date.fromisoformat(r["quoted_at"]) - date.fromisoformat(r["created_at"][:10])).days for r in quoted]
    return {"total": len(rows), "instructed": len(won), "conversion": round(100 * len(won) / len(decided)) if decided else None,
            "open": sum(1 for r in rows if r["status"] in ("New", "Quoted")),
            "won_value_pence": sum(r["quote_total_pence"] or 0 for r in won),
            "days_to_quote": round(sum(speed) / len(speed), 1) if speed else None,
            "by_source": sorted(({"source": k, **v} for k, v in by_source.items()), key=lambda x: -x["enquiries"]),
            "by_area": sorted(({"area": k, **v} for k, v in by_area.items()), key=lambda x: -x["enquiries"]),
            "months": [{"month": k, **v} for k, v in sorted(months.items())], "lost": sorted(lost.items(), key=lambda x: -x[1])}


# ---------- SRA price page for the website ----------

def price_page() -> str:
    x = html.escape
    firm = db.setting("firm_name", "Sony Law")
    items = [p for p in prices() if p["publish"]]
    staff = db.rows("SELECT name, job_title, experience FROM users WHERE COALESCE(job_title,'') != '' ORDER BY name")
    def fee(p):
        if p["fee_pence"] is None:
            return "Please contact us for a quote"
        s = money(p["fee_pence"]) + (f" to {money(p['fee_to_pence'])}" if p["fee_to_pence"] else "")
        basis = p["basis"] or "Fixed fee"
        s = f"{basis}: {s}" + (" plus VAT at 20%" if p["vat"] else " (no VAT)")
        if p["vat"] and p["fee_pence"]:
            s += f" ({money(round(p['fee_pence'] * 1.2))}" + (f" to {money(round(p['fee_to_pence'] * 1.2))}" if p["fee_to_pence"] else "") + " including VAT)"
        return s
    sections = []
    for p in items:
        d = "".join(f"<li>{x(i['label'])}: {money(i['pence']) if i['pence'] is not None else 'set by the provider; we will confirm it'}</li>" for i in p["disb"])
        sections.append(f"""<section class="svc"><h2>{x(p['service'])}</h2>
<p class="fee">{x(fee(p))}</p>
{f'<h3>What is included</h3><p>{x(p["included"])}</p>' if p['included'] else ''}
{f'<h3>What is not included</h3><p>{x(p["excluded"])}</p>' if p['excluded'] else ''}
{f'<h3>Fees paid to others (disbursements)</h3><ul>{d}</ul><p class="small">These are paid to others, such as the Home Office or the court. They do not include VAT unless stated.</p>' if d else ''}
{f'<h3>How long it usually takes</h3><p>{x(p["timescale"])}</p>' if p['timescale'] else ''}
</section>""")
    people = "".join(f"<li><b>{x(s['name'])}</b>, {x(s['job_title'])}{(': ' + x(s['experience'])) if s['experience'] else ''}</li>" for s in staff)
    return f"""<!DOCTYPE html><html lang="en-GB"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Our fees | {x(firm)}</title>
<style>body{{font:16px/1.6 system-ui,-apple-system,"Segoe UI",sans-serif;color:#1f1f1f;max-width:820px;margin:0 auto;padding:32px 20px}}
h1{{font-size:30px;margin:0 0 8px}}h2{{font-size:21px;margin:0 0 6px}}h3{{font-size:15px;margin:14px 0 2px}}
.svc{{border:1px solid #e3e3e3;border-radius:12px;padding:20px 22px;margin:18px 0}}.fee{{font-weight:600;font-size:17px;margin:0}}
.small{{font-size:13px;color:#5f6368}}p{{margin:4px 0}}ul{{margin:4px 0;padding-left:20px}}</style></head><body>
<h1>Our fees</h1>
<p>{x(firm)} publishes its prices so you can see what our services cost before you contact us. Every case is different, so we will always confirm the cost in writing before we start.</p>
{''.join(sections) or '<p>No prices published yet.</p>'}
<section class="svc"><h2>Who will do the work</h2>{f'<ul>{people}</ul>' if people else '<p>Our solicitors and caseworkers, supervised by a solicitor.</p>'}
<p class="small">All work is supervised by a solicitor.</p></section>
<section class="svc"><h2>If you are unhappy</h2><p>Please tell us. Our complaints procedure is free and we aim to resolve complaints within 8 weeks. If you are still unhappy, you can contact the Legal Ombudsman at <a href="https://www.legalombudsman.org.uk">legalombudsman.org.uk</a>, usually within 6 months of our final response.</p></section>
<p class="small">Updated {date.today().strftime('%d %B %Y')}.</p>
</body></html>"""
