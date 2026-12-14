# AppCarwash | Current handoff

Phase 1 v1.3 · S01, S02 and S02-R1 COMPLETED AND ACCEPTED · S03 pending approval
Accepted: Python, PostgreSQL, VS Code, Django 5.2 LTS, server-rendered templates, plain CSS, minimal JavaScript and psycopg 3.
Source: reference/phase1.md and reference/ui/ (design preview only).
Baseline: public mobile and five-digit format validation at /. No schema or migrations.
Environment: Python 3.11.9 in .venv, PostgreSQL 18 libpq, VS Code installed. From the project root in PowerShell, run the check with a temporary key in a fresh PowerShell process:

```powershell
powershell -NoProfile -Command {
    $env:PATH = "C:\Program Files\PostgreSQL\18\bin;$env:PATH"
    $env:DJANGO_SECRET_KEY = (.\.venv\Scripts\python.exe -B -c "import secrets; print(secrets.token_urlsafe(64))")
    .\.venv\Scripts\python.exe -B manage.py check
}
```

## Database-free local preview
Run from the project root in a fresh PowerShell process. Open http://127.0.0.1:8000/ and hard-refresh with Ctrl+F5. Stop with Ctrl+C. This local-only wrapper serves the existing CSS with DEBUG=False and avoids runserver migration checks.

```powershell
powershell -NoProfile -Command {
    $env:PATH = "C:\Program Files\PostgreSQL\18\bin;$env:PATH"
    $env:DJANGO_SECRET_KEY = (.\.venv\Scripts\python.exe -B -c "import secrets; print(secrets.token_urlsafe(64))")
    .\.venv\Scripts\python.exe -B -c "from config.wsgi import application; from django.contrib.staticfiles.handlers import StaticFilesHandler; from wsgiref.simple_server import make_server; make_server('127.0.0.1',8000,StaticFilesHandler(application)).serve_forever()"
}
```

## Resume here
S00 — COMPLETED AND ACCEPTED
Technical foundation verified.
Manual UI acceptance: N/A.

S00: reverified 2026-12-14, uncommitted. Existing Python 3.11.9 environment retained. Exact pins matched, pip check passed and manage.py check found zero issues without a DB connection. Agree on mobile identity and stable internal ID before migrations.
S01 (UI-032) and S02 including S02-R1 (UI-033, §§3.1,20,26, auth(33)) accepted. Format validation only. S03 proposal pending owner approval. No schema, migration or database access authorized.
Deferred: secure OTP generation, dispatch and verification, five-minute expiry from dispatch (T11), minimum five-minute resend interval (T12), original authentication destination preservation (§3.2), attempt limits and abuse protection, and secure OTP binding to the intended mobile and authentication challenge. Signed form data proves no ownership.

## Recovery record
Keep this summary current. Replace pending commands with verified local commands after approval. Keep the latest gate, revision, blockers and next action visible. Record one compact row per slice, using Git for older details where available. Never store personal data, credentials or standing permissions.

| Slice / date | Requirement / UI | Paths and rationale / cost | Commands and results / security | Manual result + revision | Next |
|---|---|---|---|---|---|
| S02-R1 / 2026-12-14 | S02 and S02-R1 COMPLETED AND ACCEPTED, UI-033 format only | accounts/views.py and STATE.md. Bound an empty LoginForm and customized the mobile required message for this instance. | PASS manage.py check (0 issues), manage.py test accounts (12/12 unchanged). Mobile and code normalization, invalid input, escaping, CSRF, public UI, signing, no-store, editing, no code reflection or session. Independent replay: 8/8 HTTP 400 with one alert each, zero HTTP 500. DB setup skipped, zero creation or connection attempts. | Final owner PASS on S02-R1, all criteria: desktop and 390×844, UI-032 to UI-033, correct number, RTL and LTR input, paste, leading zeros, ASCII/Persian/Arabic/mixed digits, overlength, invalid and empty errors, editable number retained, code cleared, hidden navigation, no authentication. | S03 proposal |
| S02 / 2026-12-14 | UI-033 format only | accounts/forms.py, accounts/views.py, accounts/tests.py, templates/accounts/verify.html, static/css/login.css, STATE.md. Signed mobile, no session. | Initial FAIL: 11/12 passed. All eight test_stage_integrity cases raised AttributeError because invalid_stage called add_error on an unbound LoginForm without cleaned_data. | Blocked before manual review | Corrected in S02-R1 |
| S01 / 2026-12-14 | UI-032 COMPLETED and ACCEPTED | config settings and URLs, accounts form/view/tests/package, login template and CSS, STATE.md. System fonts only. | PASS manage.py check (0 issues), manage.py test accounts (5/5, DB skipped). ASCII, Persian and Arabic normalization, invalid input, escaping, CSRF, hidden navigation and no-store. | S01-r1 initial FAIL (CSS 404). Runtime-only StaticFilesHandler fix verified HTTP 200 for / and exact CSS. Final owner PASS on same revision: desktop, 390×844, Persian RTL, styling, valid, invalid and empty submissions. | S02 proposal |
| S00 / 2026-12-13 | Technical setup | .gitignore, requirements.txt, manage.py, config/{__init__,settings,urls,wsgi}.py, STATE.md. System libpq avoids an extra package. | PASS pip check, pip freeze matched pins, psycopg loaded libpq 18, manage.py check reported zero issues. No DB connection. | N/A, no UI, working tree | S01 proposal |
