# AppCarwash | Current handoff

Phase 1 v1.3 · S00 through S07 including S02-R1 and local preview COMPLETED AND ACCEPTED
Accepted: Python, PostgreSQL, VS Code, Django 5.2 LTS, server-rendered templates, plain CSS, minimal JavaScript and psycopg 3.
Source: reference/phase1.md and reference/ui/ (design preview only).
Baseline: public mobile entry and server-side five-digit OTP verification at /. PostgreSQL enforces normalized mobile uniqueness, mobile format and disabled passwords. Local OTP display does not prove mobile ownership.
Environment: Python 3.11.9 in .venv, PostgreSQL 18 libpq, VS Code installed. From the project root in PowerShell, run the check with a temporary key in a fresh PowerShell process:

```powershell
powershell -NoProfile -Command {
    $env:PATH = "C:\Program Files\PostgreSQL\18\bin;$env:PATH"
    $env:DJANGO_SECRET_KEY = (.\.venv\Scripts\python.exe -B -c "import secrets; print(secrets.token_urlsafe(64))")
    .\.venv\Scripts\python.exe -B manage.py check
}
```

## Local preview
S06 preview requires PostgreSQL on 127.0.0.1:5454, appcarwash_app on appcarwash_dev, accounts.0002_mobileotp and sessions.0001_initial with SELECT, INSERT, UPDATE and DELETE on django_session. Set APPCARWASH_PREVIEW_MOBILES to comma-separated synthetic ASCII mobile numbers in the preview process only. Empty by default. Never designate real accounts. Other numbers retain S05 verification without login.
Run `python manage.py preview` from the project root with the project virtual environment active, or use the explicit interpreter below. Open http://127.0.0.1:8000/ and hard-refresh with Ctrl+F5. Stop with Ctrl+C. Restart after code changes. StaticFilesHandler serves local CSS with DEBUG=False and no migration checks. Preview generates a process-only key if none is configured. Reload the entry page after a restart to refresh signed forms.

```powershell
.\.venv\Scripts\python.exe manage.py preview
```

## Resume here
S06 checkpoint ea294f4 accepted with 36/36 tests and final manual PASS including the centered 480px maximum width for UI-001. S07 accepted on 2026-12-15. Owner confirmed 45/45 tests and final manual PASS for the marketer application. Stop before S08.
S00 through S02-R1 accepted (ec6ebd2). S03 mobile identity and database-free preview accepted (fb594b6).

Deferred: real SMS, production authentication, role dashboards, invitation and QR destinations (§3.2), active marketer checks until role models exist, Super Admin review and broader abuse protection. Return targets are UI-001, its start section and UI-002. Preview proves no mobile ownership.

## Recovery record
Keep this summary current. Replace pending commands with verified local commands after approval. Keep the latest gate, revision, blockers and next action visible. Record one compact row per slice, using Git for older details where available. Never store personal data, credentials or standing permissions.

| Slice / date | Requirement / UI | Paths and rationale / cost | Commands and results / security | Manual result + revision | Next |
|---|---|---|---|---|---|
| S07 / 2026-12-15 | §§4.1,22,23 T01,27, UI-001/002 | accounts/{models,forms,views,tests}.py, accounts/migrations/0003_marketerrequest.py, config/urls.py, templates/accounts/{welcome,marketer_application}.html, STATE.md | Authenticated mobile snapshot, one pending row per user, no expiry or role grant. Requires SELECT and INSERT on accounts_marketerrequest and USAGE on accounts_marketerrequest_id_seq. Django check PASS. Owner reported 45/45 tests PASS on isolated appcarwash_test. | Final owner manual PASS on /marketer/apply/ | Stop |
| S06 / 2026-12-15 | §§3,21.3,22, UI-001/032/033 and logout | config/settings.py, config/urls.py, accounts/views.py, accounts/tests.py, templates/accounts/{login,verify,welcome}.html, STATE.md | Django DB sessions, allowlisted local login, unique mobile, inactive session invalidation and confirmed POST logout. Django check PASS. Owner reported 36/36 tests PASS on isolated appcarwash_test. | Final owner manual PASS including UI-001 at 480px maximum width | Stop |
| S05 / 2026-12-15 | UI-032/033, §3.1, T11/T12 | accounts/models.py, accounts/views.py, accounts/tests.py, accounts/migrations/0002_mobileotp.py, config/settings.py, templates/accounts/verify.html, STATE.md | HMAC per mobile and challenge, row locking, single use, five failed attempts, five-minute expiry and cooldown. Django check PASS. Owner reported 26/26 tests PASS on isolated appcarwash_test. No SMS provider or login. | Final owner manual PASS on S05 | Stop |
| S04 / 2026-12-15 | PostgreSQL integration, §§2.1,3,15.1,24 | accounts/migrations/{__init__,0001_initial}.py, accounts/tests.py, config/settings.py, STATE.md | Owner confirmed PostgreSQL 18 on 127.0.0.1:5454, two databases and three restricted roles. PASS test target verification, migrations on appcarwash_dev as appcarwash_migrator and runtime permissions for appcarwash_app. PASS 21/21 on isolated appcarwash_test with keepdb, including persistence, stable ID, normalized uniqueness, mobile and password checks and rollback. | Owner accepted S04. No UI change. | Stop |
| S03 preview / 2026-12-14 | UI-032 and UI-033 | manage.py, accounts/management/ and commands/ package initializers, commands/preview.py, STATE.md. Local command only. | Original runserver CSS 404 resolved. PASS browser login, verification and edit with CSS and restored mobile. Temporary and configured key checks passed. Zero DB connections or migration checks. | Owner PASS | Use manage.py preview |
| S03 / 2026-12-14 | §§2.1,3,15.1,24 | accounts/models.py, validators.py, forms.py, tests.py, config/settings.py, STATE.md. AbstractBaseUser, stable BigAutoField, normalized unique mobile, disabled password, separate roles and memberships. | PASS Django check and 17/17 accounts tests, zero DB connections or test DB creation. PostgreSQL enforcement deferred. | Owner PASS after preview correction | Await S04 approval |
| S02-R1 / 2026-12-14 | S02 and S02-R1 COMPLETED AND ACCEPTED, UI-033 format only | accounts/views.py and STATE.md. Bound an empty LoginForm and customized the mobile required message for this instance. | PASS manage.py check (0 issues), manage.py test accounts (12/12 unchanged). Mobile and code normalization, invalid input, escaping, CSRF, public UI, signing, no-store, editing, no code reflection or session. Independent replay: 8/8 HTTP 400 with one alert each, zero HTTP 500. DB setup skipped, zero creation or connection attempts. | Final owner PASS on S02-R1, all criteria: desktop and 390×844, UI-032 to UI-033, correct number, RTL and LTR input, paste, leading zeros, ASCII/Persian/Arabic/mixed digits, overlength, invalid and empty errors, editable number retained, code cleared, hidden navigation, no authentication. | S03 proposal |
| S02 / 2026-12-14 | UI-033 format only | accounts/forms.py, accounts/views.py, accounts/tests.py, templates/accounts/verify.html, static/css/login.css, STATE.md. Signed mobile, no session. | Initial FAIL: 11/12 passed. All eight test_stage_integrity cases raised AttributeError because invalid_stage called add_error on an unbound LoginForm without cleaned_data. | Blocked before manual review | Corrected in S02-R1 |
| S01 / 2026-12-14 | UI-032 COMPLETED and ACCEPTED | config settings and URLs, accounts form/view/tests/package, login template and CSS, STATE.md. System fonts only. | PASS manage.py check (0 issues), manage.py test accounts (5/5, DB skipped). ASCII, Persian and Arabic normalization, invalid input, escaping, CSRF, hidden navigation and no-store. | S01-r1 initial FAIL (CSS 404). Runtime-only StaticFilesHandler fix verified HTTP 200 for / and exact CSS. Final owner PASS on same revision: desktop, 390×844, Persian RTL, styling, valid, invalid and empty submissions. | S02 proposal |
| S00 / 2026-12-13 | Technical setup | .gitignore, requirements.txt, manage.py, config/{__init__,settings,urls,wsgi}.py, STATE.md. System libpq avoids an extra package. | PASS pip check, pip freeze matched pins, psycopg loaded libpq 18, manage.py check reported zero issues. No DB connection. | N/A, no UI, working tree | S01 proposal |
