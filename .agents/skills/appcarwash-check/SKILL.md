---
name: appcarwash-check
description: Review an AppCarwash change for security, requirement fidelity and manual UI acceptance after implementation or before a commit. Use only checks relevant to the diff.
---

# Verify one revision

Follow AGENTS.md. Stay read-only during review. Use authorized tests with isolated synthetic data. Never exercise live messaging. Reuse current evidence if the diff has not changed.

## Focus the review
Compare the changed behavior against its source and nearest callers. Flag unjustified files, dead code or unrelated changes. For each relevant risk, verify a concrete case and state observed evidence or the gap.

- Access (§§2,5–8,19,22): enforce server-side role, active assignment, target wash, ownership and allowed fields on each operation. Deny by default. Test the permitted actor and a forbidden actor or second wash. One mobile can hold multiple roles. Super Admin wash access is read-only. Wash Admin reviews customer requests and sees its wash's survey summary only.
- Identity (§§3,15): normalize Persian digits, validate on the server, bind a five-digit OTP to phone and purpose, enforce five-minute expiry and resend interval, single use and attempt limits. Preserve a validated internal destination. Verify number uniqueness and stable identity on change. Reject demo bypasses. Check session invalidation on logout.
- Requests (§§10–13,23,25): server time governs QR submission (one hour from scan), customer review (24 hours from submission) and repeat visits (24 hours from same-wash approval). One pending customer request globally. Test simultaneous submissions and competing decisions using atomic transitions. First approval creates membership and one visit exactly once. Rejection or expiry releases the pending lock. Management requests T02/T03 do not expire.
- Data (§§9,14–18): check status expiry at one hour, survey average vs unique participants, overlapping segments at exact month boundaries and per-wash opt-out across both channels. No group SMS. Verify negative cases leave other records untouched.
- Exposure (§§20–21): escape untrusted output, parameterize queries, check CSRF protection for cookie-authenticated changes, protect secrets and redact logs. Cache only public interface assets. Test offline viewing, blocked offline writes and account switching without private data leakage.

## Owner checkpoint
For frontend impact, including indirect API changes, use appcarwash-ui. Check numeric LTR fields, keyboard, errors, focus, back navigation and role menus as applicable. Report untested behavior clearly.

Give the owner a short Persian test card with revision or diff identifier, launch command and URL, synthetic role and starting state, numbered action → expected result pairs, and one failure path. Request PASS or FAIL with the failing step and actual result. Wait. Automated success cannot substitute for owner acceptance. If unavailable, record BLOCKED. On failure, isolate the cause and propose a new patch.

Report checks as PASS, FAIL, BLOCKED or NOT RUN with evidence. For each issue give location, impact and smallest fix. Record unresolved risk and next gate through the approved STATE.md workflow. Never edit, stage or commit as part of this review.
