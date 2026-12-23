---
name: appcarwash-check
description: Review an AppCarwash change for security, requirement fidelity and manual UI acceptance after implementation or before a commit. Use only checks relevant to the diff.
---

# Verify one revision

Follow the four-step workflow and approval boundaries in AGENTS.md. Keep the review itself read-only. Run tests and prepare fixtures only in the authorized implementation and acceptance steps. Never exercise live messaging.

## Run and reuse acceptance checks

- Before fixture setup or any test write, verify each live connection used by the app, fixture helper or runner: actual PostgreSQL server, database and effective role. Acceptance fixtures belong in a dedicated isolated database separate from every database an automated runner can flush, recreate or drop. Never seed appcarwash_dev. Stop affected work if isolation cannot be verified.
- Use the shared scripts/acceptance/preview.ps1 commands in START-HERE.md for migration, seeding and local preview, and reuse scripts/acceptance/browser.cjs for login and browser checks. Inspect the existing scenarios and verify target compatibility before adding helpers. Extend only the fixture or browser scenario needed by the section.
- Reuse compatible fixture state and create only missing scenario data. Use deterministic synthetic identities and real application workflows and business rules. Prefer existing fixture helpers over repeating browser workflows for setup.
- Apply the Step 2 test scope in AGENTS.md. Record the revision or diff, approved implementation file scope and evidence for database, backend, security and UI checks. For Step 4, reuse evidence that still applies to the behavior, revision and environment.
- Bound tool output at source. Use targeted searches and reads, concise assertions and failure summaries. Inspect detailed logs, narrow DOM excerpts or screenshots only when needed to diagnose a specific gap. Avoid repeated reads and checks.

## Focus the review
Compare the changed behavior against its source and nearest callers. Flag unjustified files, dead code or unrelated changes. For each relevant risk, verify a concrete case and state observed evidence or the gap.

- Access (§§2,5–8,19,22): enforce server-side role, active assignment, target wash, ownership and allowed fields on each operation. Deny by default. Test the permitted actor and a forbidden actor or second wash. One mobile can hold multiple roles. Super Admin wash access is read-only. Wash Admin reviews customer requests and sees its wash's survey summary only.
- Identity (§§3,15): normalize Persian digits, validate on the server, bind a five-digit OTP to phone and purpose, enforce five-minute expiry and resend interval, single use and attempt limits. Preserve a validated internal destination. Verify number uniqueness and stable identity on change. Reject demo bypasses. Check session invalidation on logout.
- Requests (§§10–13,23,25): server time governs QR submission (one hour from scan), customer review (24 hours from submission) and repeat visits (24 hours from same-wash approval). One pending customer request globally. Test simultaneous submissions and competing decisions using atomic transitions. First approval creates membership and one visit exactly once. Rejection or expiry releases the pending lock. Management requests T02/T03 do not expire.
- Data (§§9,14–18): check status expiry at one hour, survey average vs unique participants, overlapping segments at exact month boundaries and per-wash opt-out across both channels. No group SMS. Verify negative cases leave other records untouched.
- Exposure (§§20–21): escape untrusted output, parameterize queries, check CSRF protection for cookie-authenticated changes, protect secrets and redact logs. Cache only public interface assets. Test offline viewing, blocked offline writes and account switching without private data leakage.

## Owner checkpoint
For frontend impact, including indirect API changes, use appcarwash-ui. Include applicable numeric LTR fields, keyboard interactions, errors, focus, back navigation and role menus in the Step 3 checklist. Ask the owner for PASS or FAIL, with the failing step and actual result on failure. Follow AGENTS.md for in-scope correction and retesting.

Use the outcome labels in AGENTS.md and cite the evidence. For each issue give location, impact and smallest fix. Record unresolved risk and next gate through the approved STATE.md workflow. Never edit, stage or commit as part of this review.
