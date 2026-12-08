"""Creates demo users, made-up clients and sample documents. No real data.
Run:  python seed_demo.py"""
import io
from datetime import date, timedelta

from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas

from app import db, crypto


def fake_pdf(title, pages=2, body="Sample content for demonstration only."):
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    for p in range(pages):
        c.setFont("Helvetica-Bold", 16)
        c.drawString(72, 760, title)
        c.setFont("Helvetica", 11)
        c.drawString(72, 735, f"Page {p + 1} of {pages} (original numbering)")
        y = 700
        for line in body.split("\n"):
            c.drawString(72, y, line)
            y -= 16
        c.showPage()
    c.save()
    return buf.getvalue()


def add_doc(mid, name, pdf, sensitive=0):
    stored = crypto.save(pdf)
    from app.bundles import page_count
    db.run("INSERT INTO documents(matter_id, filename, mime, size, stored_name, sensitive, pages, uploaded_by) VALUES (?,?,?,?,?,?,?,?)",
           mid, name, "application/pdf", len(pdf), stored, sensitive, page_count(pdf), "Demo")


def main():
    db.init()
    if db.one("SELECT 1 FROM users"):
        print("Already seeded")
        return
    for u, n, r in [("admin", "Office Admin", "admin"), ("solicitor", "Demo Solicitor", "staff")]:
        db.run("INSERT INTO users(username, name, pw_hash, role) VALUES (?,?,?,?)", u, n, crypto.hash_pw("changeme"), r)
    d = lambda k: (date.today() + timedelta(days=k)).isoformat()

    c1 = db.run("INSERT INTO clients(name, dob, nationality, email, phone, ho_ref, passport_no, language) VALUES (?,?,?,?,?,?,?,?)",
                "Amina Testperson", "1990-04-12", "Eritrean", "amina@example.com", "07700 900001", "T1234567", "X0000001", "Tigrinya")
    m1 = db.run("INSERT INTO matters(ref, client_id, title, area, forum, court_ref, fee_earner, next_date, next_date_note) VALUES (?,?,?,?,?,?,?,?,?)",
                "IMM-260001", c1, "Asylum appeal", "immigration", "FtT IAC", "PA/00001/2026", "Demo Solicitor", d(9), "Appellant's bundle due")
    add_doc(m1, "Refusal letter 2026-10-03.pdf", fake_pdf("REFUSAL OF PROTECTION CLAIM (DEMO)", 4,
            "Reasons for refusal\n1. Nationality accepted.\n2. Credibility: inconsistent dates of arrest.\n3. Sufficiency of protection.\n4. Internal relocation.\n5. Article 8 not engaged."))
    add_doc(m1, "Appellant witness statement.pdf", fake_pdf("WITNESS STATEMENT (DEMO)", 3))
    add_doc(m1, "Passport scan.pdf", fake_pdf("PASSPORT (DEMO IMAGE)", 1), sensitive=1)
    add_doc(m1, "CPIN Eritrea national service.pdf", fake_pdf("COUNTRY POLICY NOTE (DEMO)", 5))
    add_doc(m1, "Directions from tribunal.pdf", fake_pdf("DIRECTIONS (DEMO)", 1))
    from app import accounts
    accounts.init()
    db.run("INSERT INTO bank_accounts(name, kind, opening_pence) VALUES ('Client account (demo bank)', 'client', 0)")
    db.run("INSERT INTO bank_accounts(name, kind, opening_pence) VALUES ('Office account (demo bank)', 'office', 500000)")
    inv = db.run("INSERT INTO invoices(matter_id, number, issue_date, net_pence, vat_pence, disb_pence, created_by) VALUES (?,?,?,?,?,?,?)",
                 m1, "1001", d(-40), 150000, 30000, 0, "Demo")
    accounts.record("office_receipt", m1, 90000, d(-30), "Bank transfer from client", "Demo", invoice_id=inv)
    accounts.record("client_receipt", m1, 50000, d(-20), "Money on account for counsel's fees", "Demo")
    c2 = db.run("INSERT INTO clients(name, dob, nationality, email) VALUES (?,?,?,?)",
                "Sam Example", "1985-07-01", "British", "sam@example.com")
    m2 = db.run("INSERT INTO matters(ref, client_id, title, area, forum, court_ref, fee_earner, next_date, next_date_note) VALUES (?,?,?,?,?,?,?,?,?)",
                "FAM-260001", c2, "Child arrangements", "family", "Family Court at Watford", "WD26P00001", "Demo Solicitor", d(3), "FHDRA")
    add_doc(m2, "C100 application.pdf", fake_pdf("C100 APPLICATION (DEMO)", 6))
    add_doc(m2, "Order 2026-11-01.pdf", fake_pdf("ORDER (DEMO)", 2))
    add_doc(m2, "Cafcass safeguarding letter.pdf", fake_pdf("SAFEGUARDING LETTER (DEMO)", 3))
    add_doc(m2, "Position statement.pdf", fake_pdf("POSITION STATEMENT (DEMO)", 2))
    inv2 = db.run("INSERT INTO invoices(matter_id, number, issue_date, net_pence, vat_pence, disb_pence, created_by) VALUES (?,?,?,?,?,?,?)",
                  m2, "1002", d(-10), 100000, 20000, 0, "Demo")
    accounts.record("office_receipt", m2, 120000, d(-5), "Card payment", "Demo", invoice_id=inv2)

    c3 = db.run("INSERT INTO clients(name, nationality) VALUES (?,?)", "Rahul Sample", "Indian")
    db.run("INSERT INTO matters(ref, client_id, title, area, forum, fee_earner, next_date, next_date_note) VALUES (?,?,?,?,?,?,?,?)",
           "IMM-260002", c3, "Spouse visa extension", "immigration", "Home Office", "Demo Solicitor", d(-2), "Submit FLR(M)")
    print("Seeded. Sign in as 'solicitor' / 'changeme'")


if __name__ == "__main__":
    main()
