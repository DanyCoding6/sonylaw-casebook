# Vellum: case management for small law firms

Simple, private case management for family, immigration, asylum and human rights work. The firm's own name and details come from Settings.
**Prototype.** Demo data only. Do not put real client data in it until the "Before real use" list below is done.

## What it does

| Area | What you get |
|---|---|
| **Today** | Your tasks, overdue and upcoming dates, who owes money, reconciliation reminders. |
| **Find anything** | Ctrl+K (or /) from anywhere: names, refs, and the words inside documents ("Amina refusal letter"). The voice app opens `#search=<words>`. |
| **Matters and clients** | One page per matter: client details, refs, key dates, notes, activity log. |
| **Documents** | Drag and drop, encrypted on disk, scans read by OCR on the office PC, confidential ID documents flagged and every view logged. Drag Outlook emails in: saved with date and subject, attachments saved separately. In-app viewer. |
| **Letters** | Word templates with `{{client_name}}`-style fields, filled in from the matter and saved to it. The letter the file says is due comes first, with the reason: a decision that just came in, documents still missing, a bill unpaid for 30 days, a new matter with no client care letter, a closed file. |
| **Court and Home Office forms** | The usual forms (C100, C1A, C2, C8, FM1, FL401, Form A, Form E, D81, D11, FP1, EX160, IAFT-5, IAUT-1) are listed on every matter: the first time one is filled, the office server fetches the official blank from its gov.uk page, and "Get the newest version" swaps in gov.uk's latest while keeping what staff taught Vellum about the boxes. Any other blank PDF form can be added once by hand. Vellum reads the boxes and works out which detail from the file goes in each: the client, the other side, the children, our firm, the court number. The AI only reads the blank form's box labels, never a client's details, and each form is worked out once. Staff check every box (and say whether our client is the applicant or the respondent), anything they change is remembered for that form, and the filled form goes in Drafts, still editable. For applications made online (partner visas, settlement, citizenship, tribunal appeals, C100, divorce) there's an answer sheet with everything on file ready to copy, and a list of what the form will ask that can go straight on "ask the client for". |
| **Tasks and time** | Tasks with due dates and owners, court deadlines from a hearing date (PD27A), a one-click timer, time records. Vellum measures the time a matter is open in front of someone who is using the computer (and, in the Windows app, the time a matter's document is open in Word) and adds what they opened, wrote and sent. It suggests one entry per matter, in whole 6-minute units rounded up, on Today and My time. Nothing is recorded until the person saves it. |
| **Usual to-dos** | Each type of immigration, asylum, human rights and family matter has its own list of to-dos. They are added when the matter opens and when it moves to each stage, go to the person acting, and are due in working days. The firm changes the lists in Settings › To-do lists. |
| **Deadlines** | Work out a deadline from the rule that sets it: First-tier and Upper Tribunal rules, Home Office administrative review, Family Procedure Rules and the Matrimonial Causes Act. Vellum skips weekends and England and Wales bank holidays where the rule says so (and 27 to 31 December for the First-tier Tribunal), shows every step of the working and the rule, and adds the date to the matter's to-dos and calendar. Bank holidays are refreshed from gov.uk each week. The AI tools count deadlines the same way. |
| **Bills** | Bills start as drafts: check every line, change wording or amounts, take time off or add it back, then issue (the next number, today's date, a PDF in Documents). Settings can require a manager to issue every bill. Each disbursement says whether VAT is charged on it. Once issued nothing changes: credit notes and write-offs reduce what's owed and stay on the record. A new draft already has the fees the firm paid out for the client that aren't on a bill yet, and "Before it goes out" flags a bill that takes fees past the client's estimate, lines that say little about the work, and client money held that could pay it. |
| **Money** | Client and office bank accounts following the SRA Accounts Rules: no client ledger can go overdrawn on any date, client money pays a bill only after the bill has been sent, office account money must be against a bill, two people can't spend the same money at once, corrections instead of deletions, three-way reconciliation for each client bank account signed off by another manager, a 5-week reminder, central record of bills, CSV for the accountant. Paying out money from a cheque paid in during the last 6 days is stopped until someone confirms the bank has cleared it (and that's on record). Accounts lists bills that client money held could pay, including bills nobody marked as sent, and moves each to office account in one click. |
| **Bank statements** | Import the CSV from online banking. Lines already in the cash book are ticked off; money in gets a suggestion (the matter number or client's name in the bank's wording, a request for funds of that amount, or the bill it pays) to check and record. Reconcile straight from the statement's closing balance. |
| **Reports** | Any period (this month, last quarter, last year or chosen dates): bills and credit notes, VAT, payments received, who owes us by age, unbilled time, time by person, write-offs and client money held, each downloadable for Excel. Partners and admins can have last week's figures on Today every Monday (or last month's on the 1st), and can also have them emailed to their own mailbox, never to anyone else and without client names. |
| **Bundles** | Family (PD27A) and tribunal bundles: hyperlinked index, bookmarks, page numbers, typed/spoken commands. |
| **Agents** | Hand a whole job on a matter to Vellum ("Answer a Home Office refusal", "Get ready for a hearing", "Build the human rights case", or the firm's own). It reads the file and writes a step plan; a person edits and approves it; then it works through the plan, stops to ask when it needs a judgment call, and lists every change with an Undo button. Drafts wait in To check, client details are swapped for placeholders before anything goes to the AI, every case it cites is looked up on the official case law sites, and it never sends anything. |
| **Review tables** | The same questions asked of many documents at once: one row per document, one column per question. Each answer shows the words it came from, and Vellum checks those words are in the document. Tick, flag red/amber/green, comment, ask questions of the table, save it as a spreadsheet. |
| **Ask AI** | Quick one-off jobs: summaries, client emails, translation, refusal letter review, country research, skeleton drafts, with anonymising and citation checks. Shows the cost of each request. |
| **Moving from another system** | Matter list, client details and matter balances (CSV/Excel) with column matching, plus document folders matched to matters. |
| **Phone** | Works as an app on phones (Add to Home Screen). Today on a phone starts with four buttons: file note (spoken or typed), record time, call a client (when you come back, Vellum offers to note the call with the time it took) and scan a document to the file. The files you worked on lately come first. Nothing is stored on the phone. |
| **Client portal** | A private link plus a 6-digit PIN for each matter. Staff email the link (Vellum drafts it) and give the PIN by phone or text. The client sees how the case is going, sends what was asked for (ticked off automatically and filed in Client documents), opens documents staff chose to share, and sends messages. Locks after 5 wrong PINs; signed out after 20 minutes. Works for clients once Vellum is online. |
| **E-signature** | Send any document on a matter for the client to sign on the portal: they read every page, type their name, can draw a signature, and tick to agree. The signed PDF gets a line on every page and a signing record page (who, when, device, how they were identified, who read it to them, the document's fingerprint and history); the internet address stays in the firm's own record. Staff are told if the typed name doesn't match the client. Vellum keeps the fingerprint of the signed copy, so staff can check any copy later. Deeds, statutory declarations, affidavits and anything that must be witnessed are refused. Closing a file turns its portal link off. |
| **Restricted matters** | Limit a matter to named people (for example a member of staff's own matter). Everyone else can't find it in lists, search, the calendar, to-do lists, Ask Vellum or the Claude connector. Admins can still open it, and each opening is logged. |
| **Second approval for client payments** | Payments out of client account at or above an amount set in Settings (default £1,000) wait until a second person approves them. Staff payments need an admin. The balance is checked again at approval. |
| **Security** | HTTPS inside the office, phone-code sign-in, lockout after 5 wrong tries, sign-ins kept through a restart (stored hashed, ended after 12 hours or the idle limit), staff management, nightly encrypted backups. When Ask Vellum reads the file, the client's passport, Home Office and phone numbers, date of birth, email and address are swapped for placeholders before the AI sees them, and put back in what staff see. |

## Installing in the office (Windows)

Two installers are built automatically on GitHub (Actions tab > latest "Build Windows installers" run > Vellum-installers):

1. **Vellum-Main-PC-Setup.exe** (also published as Casebook-Main-PC-Setup.exe, the name the updater looks for): run on ONE office PC, signed in as the person who will normally use that PC. It:
   - keeps all files in `C:\ProgramData\Casebook`, locked so only that Windows user and administrators can open the folder;
   - starts Vellum automatically when someone signs in (so the PC must be on and signed in during office hours);
   - makes the office's own secure (HTTPS) certificate and opens the network port for the office network only;
   - includes Tesseract so scanned documents become searchable;
   - shows this PC's name at the end. Write it down.
   - **Then copy `C:\ProgramData\Casebook\casebook.key` to a USB stick and lock it away.** Without it, files and backups can't be opened.
2. **Vellum-App-Setup.exe**: run on every other office PC. It asks for the main PC's name, sets up the secure connection and puts a **Vellum** icon on the desktop. The icon opens Vellum in its own window (it uses Microsoft Edge, which every Windows PC has).

First time: open Vellum on the main PC and create the admin account. Then go to **Settings** to add staff, paste the AI key, and check backups. Each person sets up the 6-digit phone code (Microsoft Authenticator) the first time they sign in.

Also recommended on the main PC: turn on BitLocker (Windows Pro), point backups at an external drive (`backup_dir` in `C:\ProgramData\Casebook\config.json`), and keep Windows updated.

## Running it in the cloud (recommended)

Vellum runs on one small server in a UK data centre, so every PC and phone can use it at `https://vellum.sonylaw.com` even when the office is closed. Sign-in is password plus 6-digit code.

**What it costs (Dec 2026):** a 2 CPU / 4 GB server in London, about £20 a month (DigitalOcean, AWS Lightsail or Azure UK South all have UK data centres and a data processing agreement), plus optional UK object storage for off-site backups, about £5 a month.

**Setting it up (once, about 20 minutes):**
1. Create the server: Ubuntu 24.04, London region, 2 CPU / 4 GB RAM, with SSH key sign-in only. Switch on the provider's weekly backups.
2. In the firm's DNS (where sonylaw.com is managed), add an `A` record `vellum` pointing at the server's IP address.
3. Sign in to the server and run:
   `curl -fsSL https://raw.githubusercontent.com/DanyCoding6/sonylaw-casebook/main/deploy/setup.sh | sudo bash`
   It asks for the web address, switches on the firewall and automatic security updates, builds Vellum and gets an HTTPS certificate.
4. It prints the **encryption key**. Put it in the firm's password manager straight away. It also prints a **set-up code**; you need it once, to create the admin account at the web address.
5. Optional: off-site backups. Create a bucket in UK object storage, put its details in `/opt/casebook/.env` (`CASEBOOK_S3_*`), then run `cd /opt/casebook && docker compose up -d`. Nightly encrypted backups are copied there. The key is never uploaded.

**Updates:** at 3am the server fetches the latest version from GitHub and rebuilds itself if anything changed. Push to `main` and it's live the next morning. To update straight away: `sudo bash /opt/casebook/src/deploy/update.sh --force`.

**Security in the cloud:** HTTPS only (HSTS), password + 6-digit code for everyone, lockout after 5 wrong tries per person and 20 per connection, every document encrypted with a key kept apart from the data, firewall allowing only web and SSH, automatic security updates, fail2ban on SSH, the activity log for every sign-in and document view.

## Phone access from outside the office (Tailscale, office-PC set-up only)

Vellum stays on the office PC. Tailscale makes a private link that only phones signed in to the firm's Tailscale account can use. No ports are opened on the office router and nothing is stored on the phones.

**Cost:** Tailscale's free Personal plan is for non-commercial use only, so a law firm needs the **Standard** plan, $8 per user per month (Dec 2026). Only people who use Vellum away from the office need a Tailscale user.

One-off setup (admin, about 15 minutes):

1. Create the firm's Tailscale account at tailscale.com using a firm Microsoft or Google sign-in, and choose the Standard plan.
2. In the Tailscale admin console, open **DNS**: switch on **MagicDNS** and **HTTPS Certificates**.
3. On the main office PC, install Tailscale for Windows and sign in. In the admin console, click the PC and choose **Disable key expiry** so it never drops off.
4. On the main PC, open Start › **Vellum phone access (Tailscale)**. It switches the link on and copies the phone address (like `https://office-pc.tail1234.ts.net`).
5. In Vellum, go to **Settings › Phone access**, paste the address and click Save.
6. Each person installs the Tailscale app on their phone, signs in, then opens **On your phone** in Vellum on their PC and scans the QR code. Then Add to Home Screen.

Keep it locked down: in the admin console **Access controls**, only allow phones to reach the main PC on port 443 (the default policy lets every device reach every other device). Turn on two-step sign-in on the account used for Tailscale. If a phone is lost, remove it under **Machines** straight away. To switch phone access off: run `tailscale serve reset` on the main PC.

Note: the address shows the PC's name to Tailscale's public certificate log (that's how HTTPS certificates work), so give the PC a plain name like `office-pc`, not a client's name.

## Running it for development

```
pip install -r requirements.txt
python seed_demo.py            # demo users and made-up clients
uvicorn app.main:app --port 8765
```
Open http://localhost:8765 and sign in as `solicitor` / `changeme` (you'll be asked to set up the phone code).
To run like the office server (HTTPS, data in ./home): `python casebook_server.py`.

## Done since the first prototype
- Two-step sign-in with an authenticator app, lockout after 5 wrong tries, admin Staff page.
- Nightly encrypted backups (keeps 30). An admin can put one back from Settings › Technical set-up (a backup of the data as it is is made first, so it can be undone). If Vellum won't start: stop it, then `python -m app.backup list` and `python -m app.backup restore <file>` with the same settings it runs with.
- Problems list (Settings › Technical set-up): errors on any screen, AI service failures and failed background jobs (backups, email filing, law updates), so nothing fails quietly. Staff see plain words when the AI is down, its key stops working or its spending limit is reached; the rest of Vellum carries on.
- Scanned PDFs and photos are read (OCR) on the office PC, so bundles are searchable and AI requests can be anonymised.
- Word documents are turned into PDF using the office's own copy of Word.

## Still to do before real use
- [ ] Try the installers on the office PCs (built and smoke-tested on GitHub's Windows machines, not yet on real office PCs).
- [ ] Update the firm's privacy notice and data protection records; data protection impact assessment (special category data).
- [ ] Bring the firm's files across from the old system.
- [ ] Test the AI with the firm's API key and check costs.
- [ ] Try the meeting notetaker in a real Google Meet call (tested against a stand-in call page; Meet's page can change).
- [ ] If clients' Google Workspace calls refuse guests, give the notetaker its own Google account.

## Ideas for next versions
- Key-date calculator from directions (e.g. bundle due 5 working days before hearing).
- Gov.uk form prefill from matter data (FLR(M) etc.), with the solicitor checking and submitting.
- Precedents library for letters and statements in Word.
