# Office Automation — Niraj Singh & Co., Chartered Accountants

The firm's own web application for running the CA office: clients, compliance due dates, staff, and later
tasks, timesheets, billing and reports. It replaces MyTask **in phases**.

| Phase | Scope | Status |
|---|---|---|
| **1 – Masters** | Client master (GSTINs, contacts, DSCs), staff master with roles, service catalogue with due-date rules, compliance calendar, due-date extensions, Excel import/export, audit trail | **This release** |
| 2 – Workflow | A task for every period of every client service, with status (pending → prepared → reviewed → filed), ARN / acknowledgement, documents, daily timesheets against tasks | Next |
| 3 – Control | CEO daily / monthly report (replaces the MyTask PDF summary), staff productivity, missing timesheets, overdue alerts | |
| 4 – Revenue | Fee master, GST invoices, receipts, outstanding ageing, client profitability (hours × cost rate vs fees) | |
| 5 – Integration | MyTask history import, Tally export, client reminders by e-mail / WhatsApp | |

## What Phase 1 does

* **Clients** — file no. (same as MyTask, e.g. `M3`, `B13`), constitution, PAN/TAN/CIN/LLPIN, address, group, partner
  and manager, tax-audit flag. Checks at entry:
  * PAN format and **4th character against the constitution** (e.g. a `P` PAN cannot be a Pvt Ltd company);
  * GSTIN format, **state code and check digit**, and that the PAN inside the GSTIN is the client's PAN;
  * CIN only for companies, LLPIN only for LLPs; duplicate PAN blocked (except individual / proprietor files).
* **GST registrations** — several per client, each with its scheme (Monthly / QRMP / Composition) and state.
* **Contacts** and **DSC register** — expiry alerts at 30 days, custody and token location.
* **Staff** — roles: Partner, Manager, Senior, Accountant, Article, Office Administration.
  Partner: everything. Manager: add/edit clients, services, DSCs. Others: read only.
  Cost per hour is visible to the Partner only.
* **Service catalogue** — 32 default services (GST, income tax, TDS/TCS, ROC/MCA, audit, accounting, PF/ESI) with
  their due-date rules, all editable. Includes GSTR-3B QRMP 22nd/24th by state, TDS March → 30 April, Q4 TDS return
  → 31 May, MSME-1 half-yearly.
* **Suggest services** — one click proposes the usual services for the client's constitution, TAN and GSTIN schemes.
* **Compliance calendar** — month or next-7-days view of every due date, by staff / category / client, with Excel export.
* **Due-date extensions** — record a CBIC / CBDT / MCA extension once (with notification reference, optionally for one
  state) and every client's calendar uses it.
* **Import** the client list from Excel / CSV (template provided; "check only" mode; rows with errors are listed).
* **Audit trail** — every add / change / delete / import / sign-in with the person, time and old → new values.

> **Due dates are defaults.** They follow the normal statutory dates. Verify the catalogue against the latest
> notifications before relying on it — particularly income-tax items, as the Income-tax Act, 2025 applies from
> 1 April 2026 — and record every extension on the *Due date extensions* page.

## Running it

Requirements: Python 3.11+.

```bash
python -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.txt

# Development
export DJANGO_DEBUG=1                                 # Windows: set DJANGO_DEBUG=1
python manage.py migrate                              # also loads the service catalogue
python manage.py create_partner niraj --first-name Niraj --last-name Singh
python manage.py runserver                            # http://127.0.0.1:8000
```

Optional, on a **trial** database only: `python manage.py load_demo_data` adds 8 fictitious clients and 5 demo staff
(it prints their password and refuses to run if clients already exist).

### Production (hosted web app)

Set these environment variables, never commit them:

| Variable | Example |
|---|---|
| `DJANGO_SECRET_KEY` | a long random string |
| `DJANGO_ALLOWED_HOSTS` | `office.example.in` |
| `DJANGO_CSRF_TRUSTED_ORIGINS` | `https://office.example.in` |
| `DB_ENGINE`, `DB_NAME`, `DB_USER`, `DB_PASSWORD`, `DB_HOST`, `DB_PORT` | `postgres`, … (install `psycopg[binary]`) |

```bash
python manage.py migrate
python manage.py collectstatic --noinput
gunicorn config.wsgi --bind 0.0.0.0:8000
```

Serve it over **HTTPS** only (client data). Take a daily database backup. All fonts, Bootstrap and icons are bundled in
`static/vendor`, so the app does not depend on outside CDNs.

## Tests

```bash
DJANGO_TESTING=1 python manage.py test tests
```

38 tests cover the identifier checks, the due-date rules for every kind of service, extensions, client import,
role permissions, the audit trail, and that every page opens.

## Layout

```
config/            settings, URLs
apps/core/         Indian identifiers & states (india.py), dashboard, search, audit trail, firm settings
apps/accounts/     staff (User model with roles)
apps/clients/      clients, GST registrations, contacts, DSCs, Excel/CSV import
apps/compliance/   service catalogue (catalogue.py), client services, extensions, due-date engine (engine.py), calendar
templates/         pages (design: firm's standard Pro Dashboard UI)
static/            theme.css, app.js, office.css, vendor/
tests/             automated tests
```
