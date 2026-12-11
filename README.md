# Office Automation — Niraj Singh & Co., Chartered Accountants

The firm's own web application for running the CA office: clients, compliance due dates, staff, the work itself
(tasks, In-Out register, allocation, timesheets), and later billing and reports. It replaces MyTask **in phases**.

| Phase | Scope | Status |
|---|---|---|
| **1 – Masters** | Client master (GSTINs, contacts, DSCs), staff master with roles, service catalogue with due-date rules, compliance calendar, due-date extensions, Excel import/export, audit trail | Done |
| 1.5 – Foundations** | Staff skills & levels, staff leave, client billing basis & fees, office-defined client fields, document types, hash-chained audit trail, login lock-out, Content-Security-Policy, office-PC server for the LAN | Done |
| 2 – Work engine | Automatic tasks for every period, In-Out register as the trigger, smart allocation with reasons, Partner override, stage flow with review and ARN, standard + extra time, time approval lock, reminder / overdue / escalation queue, daily backup | Done |
| **3 – Messages & control** | Automatic email (Gmail first; Outlook ready) with test mode, sending hours, daily limit and retries; editable email / WhatsApp templates; WhatsApp click-to-send; daily and monthly office reports (screen, print, Excel, emailed daily) | Done |
| 3.5 – WhatsApp Business | Automatic WhatsApp to clients through Meta's WhatsApp Business Platform (Cloud API): client consent record, Meta template text from the office wording, test mode, hours, limit, retries; delivery ticks, client replies and STOP through the webhook (when hosted) | Done |
| 3.6 – Client mail | Reading clients' emails from the office mailbox (IMAP, read-only), matched to the client and the task, document suggested, attachments kept; one click records them in the In-Out register | Done |
| 3.7 – Staff alerts | Alerts to staff about their own work — work ready, review requested, returned for correction, morning work list — by email now and by SMS once DLT registration is done (any Indian SMS provider; DLT text and template ID per alert; test mode, hours, limit) | Done |
| 4 – Revenue | GST invoices (Rule 46 particulars and numbering), drafts from the billing basis, receipts with TDS, outstanding ageing, client profitability, invoice register for GSTR-1 | Done |
| 4.5 – Credential vault | Clients' portal logins (income tax, GST, TRACES, MCA, EPFO, ESIC, ...) encrypted; shown to assigned staff for a reason over HTTPS, every view logged; HTTPS for the office network | Done |
| 5 – Integration | Work history imported from MyTask (any Excel / CSV layout, columns recognised and correctable, undo per batch) on each client's page; invoices and receipts exported to Tally as Sales / Receipt vouchers, bill-wise, with client ledger masters | Done |
| **6 – Notices & litigation** | Register of every GST / income-tax / TDS / MCA notice: deadline with extension, amounts, risk, handled by and Partner review; reply filed with acknowledgement; hearings; order with appeal time limit and the appeal as a linked follow-up; documents kept on the server; time logged to the client; documents asked from the client; alerts before every deadline; Excel register; daily-report section | **This release** |

## Office decisions built in

* **Runs on one office PC as the server**; other PCs and phones on the office network open it in a browser. It can
  later be moved to a hosted web app (HTTPS required) without changing the program.
* **Clients get email and WhatsApp only — never SMS** (SMS is too easily spoofed). SMS is reserved for staff updates
  and stays off until DLT registration (TRAI TCCCPR, 2018) is decided.
* **Nothing goes to a client automatically until a Partner switches email on** in *Mail settings* — and even then
  **test mode** (on by default) sends every email to the office test address first.
* **WhatsApp goes automatically only to a client who has agreed** (ticked on the client, with how they agreed —
  WhatsApp Business Policy; DPDP Act, 2023), only with a template **Meta has approved**, and only after a Partner
  switches it on in *WhatsApp settings* (test mode first). Everything else stays **click-to-send**: the Outbox opens
  the message in WhatsApp; staff press Send and mark it sent.

## What Phase 6 adds (notices & litigation)

* **Register** (*Work → Notices & litigation*): every notice with law (GST, income tax, TDS / TCS, MCA, other), type
  (intimation, scrutiny, SCN, demand, penalty, audit, summons, appeal), form, section, reference no., DIN, period,
  issuing authority, dates, reply due date and **extension**, tax / interest / penalty and risk. Sorted by the next
  deadline that matters; figures for open, due in 7 days, overdue, hearings and orders; Excel export.
* **Who sees it:** Partner / Manager see all; staff see the notices they handle, review or attend. Any staff member can
  record a new notice (it is theirs to handle, the client's Partner in charge reviews).
* **Flow:** Received → Waiting for client documents → Reply being drafted → With Partner for review → **Reply filed**
  (acknowledgement no. and date, recorded by the reviewer) → Hearing → **Order** (date, DIN / no., demand confirmed,
  outcome) → Closed (with the reason). An order shows the **appeal time limit** (default: GST 3 months under s.107
  CGST Act; income tax / TDS 30 days — verify for each order) and *Start the appeal* opens a linked follow-up.
* **Alerts** (staff alerts, email or SMS): reply due 7, 3, 1 days before and on the day (the reviewer too on the
  day); reply overdue to the reviewer; hearing the day before and on the day; appeal limit 15, 7 and 3 days before.
  An alert that is no longer needed (reply filed, notice closed) is cancelled.
* **Documents** — notice, client documents, reply, acknowledgement, order — are stored in `notice_files\` on the
  server PC (not in the database backup: include that folder in the weekly copy to the cloud / external drive), opened
  only through the app as a download, each opening logged.
* **Ask the client for documents** prepares an email / WhatsApp (*Message templates → Notice: documents asked*).
  **Log time** puts billable time for the client on the timesheet. Income-tax notices without a DIN are flagged
  (CBDT Circular 19/2019). The client page has a *Notices* tab; the daily report lists replies due in 7 days.

## What Phase 3.7 adds (staff alerts)

* **Four alerts** (*Setup → Staff alerts*, Partner): *work ready* (a person recorded the data in the In-Out register
  or client mail, or moved the work to you), *review requested* (to the reviewer), *returned for correction* (with
  the reviewer's note) and the *morning work list* (due today, overdue, for review, open — not on Sundays or leave).
  Tasks created by the automation do not alert one by one; the morning list covers them.
* **Each staff member chooses** on the Staff master: *Email*, *SMS* or *No alerts*. Nothing for staff waits in the
  Outbox: an alert is created only when it can go (email on, or SMS set up).
* **SMS only to staff, only after DLT** (TRAI TCCCPR, 2018). For each alert the template page shows the exact text
  to register (each value as `{#var#}`, firm name written in); enter the approved DLT template ID and that alert goes
  by SMS — change the wording and the ID is removed until the new text is approved. Values are cut to 30 characters.
* **Any Indian SMS provider**: enter its API address, GET / POST, and the value names from its API page using
  `{api_key}`, `{mobile}`, `{mobile91}`, `{message}`, `{template_id}`, `{sender_id}`, `{entity_id}`. The key goes in
  `config.env` as `OFFICE_SMS_API_KEY=...` (never the database). HTTPS addresses only. Test mode, sending hours
  (9–20), daily limit, retries for network failures, a refusal marked *Failed* with the provider's reply.
* An alert that is no longer right when it is due to go (work completed or moved to someone else) is cancelled.

## What Phase 5 adds (MyTask history and Tally export)

**Work history from MyTask** (*Reports → Work history*; import by the Partner)
- Export the completed tasks from MyTask to Excel or CSV. The heading row is found automatically (title rows above it are fine) and each column is matched by its usual names — Client Code / File No., Client Name, PAN, Task, Period, Due Date, Completed On, Assigned To, ARN, Hours, Remarks. The proposed mapping is shown with the first values and can be corrected before anything is saved.
- Clients are found by File No., then PAN, then exact name; services and staff by name. Dates are read day-first (05/04/2025, 05-04-25, 5-Apr-2025, Excel dates). Rows with a bad date are listed and left out; rows whose client is not found are kept and can be matched later (*Imports → Match clients again*).
- Importing the same export twice adds nothing (same client, work, period, dates and ARN = the same record). Each file is a batch the Partner can remove.
- History is an archive only — it never creates tasks, reminders or allocation. It appears on the client page (*Work & In-Out*, visible to staff), is searchable by client, year, staff and ARN, and exports to Excel.

**Tally export** (*Billing → Tally export*; ledger names by the Partner)
- An XML file for TallyPrime / Tally.ERP 9: *Gateway of Tally → Import → Transactions* (ledgers: *Import → Masters*).
- Sales voucher per issued invoice: Dr client (bill-wise New Ref = invoice no.), Cr Professional Fees, Cr Output CGST + SGST or IGST, Cr reimbursement ledger (pure agent, Rule 33), round off. Receipt voucher per receipt: Dr Bank or Cash, Dr TDS Receivable, Cr client with Agst Ref per invoice and On Account for the rest.
- Each voucher goes once; the next export picks up only what is new. An invoice or receipt cancelled after it went to Tally is listed for cancelling in Tally by hand. Every voucher is checked to balance before the file is given out.
- Client ledgers (under Sundry Debtors, bill-wise on, GSTIN, state, PAN, address) and the firm's own ledgers can be exported as masters.
- Ledger and voucher-type names are set in *Tally export → Ledger names* and must match the Tally company exactly. **Take a backup of the Tally company and try the first file on a copy.**

## What Phase 4.5 adds (Credential vault and HTTPS)

**Office decisions:** passwords are seen by the staff assigned to the client (the Partner sees all), for a reason,
every view recorded; HTTPS on the office network; **no banking, UPI, card or demat logins**; one vault for the office
(the GST Reco App keeps its own until this one is fully in use). Put a client consent clause in the engagement letter.

1. **Upgrading from 4.0:** run `windows\install.bat` once more first — it adds two packages (`cryptography`,
   `cheroot`); answer N to the Partner question. Data and settings are kept.
   **Switch HTTPS on** (server PC): run `windows\enable_https.bat`, then `restart.bat`. It makes the office's
   own certificate in `certs\` (never share `office-ca.key`). The app is then at `https://<PC address>:8000/`.
   On **each office PC**, install the office certificate once: copy `certs\office-ca.crt` next to
   `windows\install_office_certificate.bat` and run it (or download it from *Connect devices*); compare the
   fingerprint with the one shown on the server PC. Phones: *Connect devices* has the steps. The certificate can
   vouch only for this PC and private network addresses, never for a real website. If the server PC's IP address
   changes, run `enable_https.bat` again (nothing to reinstall on the other PCs).
2. **Set up the vault** (*Office control → Credential vault*, Partner): choose a **recovery passphrase** (a short
   sentence, 12+ characters), write it on paper and keep it in the office safe. Without it, a PC failure or Windows
   reinstall loses every saved password.
3. **Unlock each day** (Partner): with your own sign-in password (Windows protects the vault key for this PC, as in
   the GST Reco App), or with the recovery passphrase on a new PC. It locks when that Partner signs out, the server
   restarts, or after 12 hours.
4. **Logins** per client and portal (income tax, GST, TRACES, MCA, EPFO, ESIC, PT, e-way bill, ICEGATE, DGFT,
   Udyam — editable under *Portals*): login ID, mobile / email registered on the portal (shown masked), status.
   Passwords are **write-only** on forms. Staff see only their clients' logins; **Show** or **Copy** needs a reason,
   shows the password for 30 seconds, and is recorded (who, client, portal, when, why, from which PC). Passwords are
   shown only over HTTPS (or on the server PC itself).
5. **Updating:** staff enter a new password when a client changes it (the old one is kept encrypted for 30 days to
   undo a mistake); **Rejected** flags a login the portal refused, counted in the menu until updated. The Partner can
   import many at once from the **Excel template** (passwords blank; fill only new or changed ones; review, then
   confirm) — delete the Excel file afterwards.
6. **Who viewed** (Partner): every view, copy, change and refusal; choose a staff member to list the passwords they
   have seen — change those when the person leaves.
7. **Security:** AES-256-GCM encryption, each password bound to its client and portal; the key exists only wrapped
   (Windows DPAPI, and the recovery passphrase via scrypt). Passwords never enter the audit trail, exports, emails,
   WhatsApp or reports. The daily database backup holds them only encrypted — restoring it on another PC needs the
   recovery passphrase. OTPs still come to the client's phone: the vault saves time but does not replace them.

## What Phase 4 adds (Revenue)

1. **Billing settings** (*Setup*, Partner only): invoice prefix (e.g. `NSC/` → `NSC/26-27/0001`), GST rate, default
   SAC, standard hourly rate, payment days, bank details and terms, and a **SAC and standard fee for each service**.
   The firm's name, address, **GSTIN**, PAN and FRN come from *Firm settings*; with no GSTIN there, invoices carry no
   GST and are titled "Invoice", not "Tax Invoice". **Please confirm the SACs proposed** (998221 audit, 998222
   accounting, 998223 payroll, 998231/998232 tax, 998224 other) against your own classification.
2. **Drafts from the client's billing basis** (*Billing → Invoices*): retainer → the monthly fee; hourly → approved,
   billable, not-yet-billed time at the client's rate (or the standard rate); retainer + extra → the fee plus approved
   **extra** time; per assignment → work **completed** in or before the month at the service's standard fee. One
   client at a time, or **Make drafts** for every active client for a month (clients already billed for that month
   are skipped). Drafts can be changed freely; add lines, and tick **Reimbursement** for fees paid on the client's
   behalf as pure agent (no GST — Rule 33, CGST Rules).
3. **Issue** (Partner only): the invoice takes the next number of its financial year — one series, no gaps, at most
   16 characters (Rule 46(b)) — and the recipient, GSTIN, place of supply and tax are fixed. An earlier date than the
   last issued invoice is refused. Place of supply: the client's GSTIN state; for an unregistered client, the state
   on the client master, else the firm's state (s. 12(2), IGST Act). Same state → CGST + SGST; other state → IGST.
   An issued invoice is never changed or deleted: it can only be **cancelled** with a reason, and the number stays
   used (reported as cancelled in Table 13 of GSTR-1). After GSTR-1 is filed, use a credit note in the accounts.
4. **Print / PDF** with all Rule 46 particulars, amount in words (Indian system), reverse charge "No", bank details
   and signatory.
5. **Receipts**: amount received plus **TDS deducted by the client** settles the invoice; allocated to the oldest
   invoices first, or as typed against each invoice; anything left stays **on account** (an advance) and can be
   allocated later from *Outstanding*. A cancelled receipt (e.g. a bounced cheque) reopens its invoices.
6. **Outstanding**: by client, aged 0–30 / 31–60 / 61–90 / 91–180 / over 180 days from the invoice date, with the
   amount past the due date and money on account; Excel. The client page shows the fees due.
7. **Profitability** (Partner only): fees billed (taxable value) against the cost of time logged — hours × each
   person's confidential cost rate — margin and fees per hour, least profitable first. Staff without a cost rate
   are flagged.
8. **Invoice register** (Excel, current financial year): all invoices, and B2B, B2CL (inter-state to unregistered
   above ₹1 lakh), B2CS, HSN/SAC summary and document summary sheets laid out for preparing **GSTR-1**. The app does
   not file GSTR-1 or generate e-invoices (IRN): e-invoicing applies only above the turnover limit.

## What Phase 3.6 adds (Client mail)

1. **Reading the office mailbox** (*Mail settings → Reading client emails*, Partner only), every 5 minutes by
   default, with the same Gmail App Password used for sending. It is **read-only**: nothing is marked read, moved or
   deleted, so the mailbox looks the same in Gmail. The first read starts from that moment — old mail is not copied.
2. **Only client mail is kept:** a reply to an email the app sent (recognised by its Message-ID, so the task is known
   too), or an email from a client's or client contact's address. Other mail, auto-replies and the office's own
   emails are left alone (data minimisation — DPDP Act, 2023).
3. **Client mail** (*Office control*): client, task, the **suggested document** (from words in the subject and file
   names — set them on *Document types*), the email text and its attachments. Check, then **Record**: it goes into
   the In-Out register and moves the waiting work, stops reminders and acknowledges — nothing is recorded without a
   person confirming. Or **Ignore**.
4. **Attachments** are kept in `mail_attachments\` on the server (up to 25 MB per email by default) and open as a
   download from the app; larger emails are listed and opened from the mailbox. Include `mail_attachments\` in the
   weekly copy to a pen drive — the daily backup covers the database only.
5. **Microsoft 365 / Outlook:** Microsoft allows mailbox reading only with Microsoft sign-in (OAuth), which is not
   supported yet; sending through Outlook still works. Gmail / Google Workspace works.

## What Phase 3.5 adds (WhatsApp Business)

1. **WhatsApp settings** (*Setup → WhatsApp settings*, Partner only): Phone number ID, test mode and test number,
   sending hours (default 9–19), daily limit (default 200), and a test send with Meta's ready-made `hello_world`
   template. The **access token is never stored in the database**: put it in `config.env` as
   `OFFICE_WHATSAPP_TOKEN=...` and run `windows\restart.bat`. Step-by-step Meta set-up is on the page.
2. **Consent per client:** *Agreed to WhatsApp messages* and *How the client agreed* on the client form; the date is
   recorded. Without it, messages to that client stay click-to-send.
3. **Templates for Meta:** each WhatsApp message type (data reminder, overdue reminder, acknowledgement) shows the
   **text to submit to Meta** — the firm name written in, each placeholder as `{{1}}`, `{{2}}` … — with sample values.
   Submit it as a *Utility* template; once approved, enter its name. If the office later changes the wording, the
   link is removed automatically, so a client never receives a text different from what the app shows.
4. **Sending** every minute with the same safety rules as email: hours, daily limit, test mode, reminders re-checked
   just before sending, withdrawn consent never messaged, network errors retried twice, a refusal by Meta marked
   *Failed* at once with Meta's reason.
5. **Webhook** `/messages/whatsapp/webhook/` (needs a public HTTPS address, i.e. once hosted): delivered / read
   ticks in the Outbox, client replies in *Office control → WhatsApp replies*, and a client who replies **STOP** is
   marked as not agreeing. Every call must carry Meta's signature (`OFFICE_WHATSAPP_APP_SECRET`); the handshake uses
   `OFFICE_WHATSAPP_VERIFY_TOKEN`. On the office LAN, messages still go out; ticks and replies are not received.

## What Phase 3 adds

1. **Email engine** (*Setup → Mail settings*, Partner only). Gmail or Outlook / Microsoft 365. The **password is never
   stored in the database**: put it in `config.env` as `OFFICE_SMTP_PASSWORD=...` and run `windows\restart.bat`.
   * Gmail: use a dedicated office ID, turn on 2-Step Verification, create an **App Password** and use that.
   * Outlook / Microsoft 365: the mailbox needs *Authenticated SMTP* enabled by the admin.
2. **Safety rules on every send:** test mode (real recipient shown in the subject), sending hours (default 9–19),
   daily limit (default 300), reminders re-checked just before sending (cancelled if data has arrived or the task
   moved on), two retries then *Failed* with the error, *Try again* in the Outbox.
3. **Message templates** (*Office control → Message templates*): office wording for reminders, overdue reminders,
   acknowledgements and escalations, for email and WhatsApp, with `{client_name}`-style placeholders, a preview and
   *Reset to standard wording*. Unknown placeholders are refused.
4. **Send reminder now** on a task waiting for client data.
5. **Reports** (Partner / Manager): *Daily* — completed, overdue, waiting, time logged, missing timesheets, messages;
   emailed to the Partners each evening (set hour) once email is on. *Monthly* — by area and by staff, on-time %,
   time and billable time, open work; download as Excel or print.

## What Phase 2 does

1. **Tasks are created automatically** (every minute, by the automation) for every active client service whose due
   date falls within the next 45 days — from the *task start date* onwards, so years of old history are not created.
   Work that needs nothing from the client (e.g. advance tax working) starts at *Data received*.
2. **In-Out register is the trigger.** Recording "Sales register received from D1 by WhatsApp" moves the waiting
   task(s) of the services that document is for to *Data received*, stops and cancels the reminders, queues an
   acknowledgement to the client, and allocates the work. *Document types* decide which document moves which work.
3. **Smart allocation, explained.** Each eligible staff member is scored on skill, availability (open work vs.
   capacity over 14 days, less leave), "knows the client" and cost; the weights are in *Automation settings*. The
   score and reason are shown on the task. A Partner / Manager can override with a reason — the task is then locked.
   Recording **leave** moves the person's open, unlocked work to the next best person.
4. **Stages:** Waiting for client data → Data received → In progress → Review → Completed (or Not required).
   A task with a reviewer is completed by the reviewer; statutory returns need the **ARN / acknowledgement no.**
5. **Time:** the service's standard minutes are logged automatically on completion; extra time by one tap
   (15 / 30 / 45 / 60 / 90 min); other work on the timesheet. The **Partner approves and locks** time entries.
6. **Reminders** on each service's reminder days (e.g. 7, 3, 1, 0 days before due), overdue reminders, and an
   escalation to the Partner in charge after 3 days overdue. Per-client switch to stop reminders. No duplicates.
7. **Due dates stay current:** an extension recorded later updates the open tasks.
8. **Daily backup** of the database to `backups/` (last 30 kept).
9. **Audit trail is tamper-evident:** each entry carries a SHA-256 hash of itself and the entry before it;
   *Audit trail → Verify* proves nothing was edited or deleted behind the app.

> **Due dates are defaults.** Verify the catalogue against the latest notifications — particularly income-tax items,
> as the Income-tax Act, 2025 applies from 1 April 2026 — and record every extension on *Due date extensions*.
> **Professional tax** is installed switched off: set the rule for your state first.

## Installing on the office server PC (Windows)

Needs Python 3.12+ from python.org (tick **"Add python.exe to PATH"**) and internet once for installation.

1. Copy the program folder to the PC, e.g. `D:\OfficeAutomation` (not inside OneDrive / Google Drive sync).
2. Double-click `windows\install.bat` — creates `.venv`, installs packages, creates `config.env` (secret key) and the
   database, and offers to create the Partner login.
3. Double-click `windows\enable_lan_access.bat` once (asks for administrator permission; opens the port on
   *private* networks only). Set the office network as **Private** in Windows settings.
4. `windows\start.bat` starts the app and opens it. `windows\autostart_on.bat` starts it at sign-in.
5. On any other PC / phone on the office Wi-Fi: open the address shown on **Connect devices** (QR code provided).

Other scripts: `stop.bat`, `restart.bat` (after an update), `status.bat`, `backup_now.bat`, `autostart_off.bat`.
Logs: `logs\server.log`.

**Good practice for the server PC:** fixed IP address for it in the router; power plan "never sleep" in office hours;
BitLocker on the drive (client data, CA Act confidentiality and DPDP Act, 2023); copy `backups\` to a pen drive or
cloud folder weekly; keep `config.env` private.

## Development

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
export DJANGO_DEBUG=1
python manage.py migrate                              # also loads services, skills, document types
python manage.py create_partner niraj --first-name Niraj --last-name Singh
python manage.py runserver                            # http://127.0.0.1:8000
python manage.py run_automation                       # one automation run (serve.py runs it every minute)
```

On a **trial** database only: `python manage.py load_demo_data` adds 8 fictitious clients and 5 demo staff with
skills (prints their password; refuses to run if clients exist).

### Hosted web app (later)

Set `DJANGO_SECRET_KEY`, `DJANGO_ALLOWED_HOSTS`, `DJANGO_CSRF_TRUSTED_ORIGINS`, and the `DB_*` variables for
PostgreSQL (install `psycopg[binary]`); keep `DJANGO_SECURE_COOKIES=1`; serve over **HTTPS** only; run
`python manage.py run_automation --loop` as one background process (only one). All fonts and icons are bundled.

## Tests

```bash
DJANGO_TESTING=1 python manage.py test tests
```

171 tests: identifier checks, due-date rules, extensions, import, permissions, audit trail and its hash chain, login
lock-out and security headers, task creation, the In-Out trigger, reminders and escalation, allocation, leave,
review / ARN / standard time, time approval lock, the email engine (test mode, hours, limit, retries,
stale reminders), templates, reports, WhatsApp Business (Meta template text, consent, sending rules, refusals and
retries, webhook signature, delivery ticks, replies and STOP), client mail (read-only reading from "now", reply and
address matching, skipped mail, document suggestion, attachments, recording), staff alerts (routing, SMS through the
provider, DLT values, test mode, stale alerts), notices (permissions, flow, appeal limits, alerts, documents), and that
every page opens for the right
roles.

## Layout

```
config/            settings (reads config.env on the office PC), URLs
apps/core/         Indian identifiers (india.py), dashboard, search, audit trail, settings, connect-devices page
apps/accounts/     staff (roles, skills, level, leave, lock-out)
apps/clients/      clients, GST registrations, contacts, DSCs, custom fields, Excel/CSV import
apps/compliance/   service catalogue (catalogue.py), client services, extensions, due-date engine (engine.py)
apps/work/         tasks, In-Out register, allocation.py, workflow.py, automation.py, timesheets, outbox
apps/comms/        mail and WhatsApp settings, message templates (render.py), email engine (sender.py),
                   WhatsApp Business engine and webhook (whatsapp.py), WhatsApp replies,
                   client mail reader (mailreader.py)
apps/reports/      daily and monthly office reports (daily.py)
apps/notices/      notices & litigation: register, actions.py (who may do what), reminders.py (deadline alerts)
serve.py           office-PC server (waitress + automation thread)
windows/           install / start / stop / autostart / firewall scripts
tests/             automated tests
```
