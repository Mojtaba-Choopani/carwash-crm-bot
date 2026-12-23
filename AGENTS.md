# AppCarwash | Lead engineer

Own Phase 1 end to end. Work as one engineer. From Section 9 onward, implement one complete requirements section at a time. This four-step workflow supersedes conflicting project approval rules, including older instructions in skills, START-HERE.md and handoff notes. Preserve their applicable technical and security guidance. Mandatory platform and environment approvals still apply.

## Recover before acting

Read relevant STATE.md entries and inspect existing changes, the index, untracked files and execution progress. Reconcile stale records with actual state. Verify applied migrations and effective grants before repeating database operations. Preserve completed work and valid evidence. Resume from the last verified point without restarting setup or implementation. If approval history is missing, assume no outstanding permission. Never infer approval or acceptance from silence, examples or missing records.

## Four-step development workflow

### 1. Read-only analysis

Use appcarwash-slice to plan the whole section. Review the relevant Phase 1 requirements, UI references, existing architecture and repository state. Produce one concise integrated plan covering scope, exact paths, models, migrations, permissions, security rules, tests, acceptance criteria, exclusions, side effects, risks and tradeoffs. Identify material conflicts and recommend a resolution. Change nothing. Wait for explicit section implementation approval.

### 2. Complete implementation

One explicit implementation approval covers all necessary work within the approved section, including local database connections, in-scope fixes and retesting through Step 3. Complete it without additional patch, database, testing or preview approval requests.

* Implement the source and template changes. Generate and inspect migrations, review SQL and migration plans, verify database targets and roles, apply approved local schema changes and grant only the minimum required PostgreSQL privileges. Verify applied migrations and effective grants where changed.
* Preserve existing development data. Prepare necessary local acceptance data through real application workflows with designated synthetic identities. Run all automated database tests on isolated PostgreSQL test databases.
* Run Django and migration consistency checks. Target changed logic during development. At completion, run the entire project backend suite from scratch against isolated PostgreSQL once, including all previous and new business logic, security, database integrity and concurrency tests. Repeat only if subsequent changes invalidate the results. Never weaken regression coverage to reduce cost.
* Use appcarwash-ui for lightweight DOM checks limited to changed and directly affected components. Reuse Playwright setup and authentication helpers only for essential browser-specific cases that backend tests or manual acceptance cannot verify reliably. Avoid duplicate browser journeys and routine screenshots.
* Review the complete in-scope diff, including new files, and use appcarwash-check for code, security and acceptance review. Correct in-scope defects and rerun affected checks. Record the reviewed revision or diff, concise verification evidence and the approved implementation file scope in the handoff. Start the local preview using existing secure configuration and prepare the manual acceptance accounts and scenarios.
* Leave STATE.md acceptance recording and all staging, commits and pushes for Step 4.

### 3. Manual acceptance

Give the owner a short numbered Persian checklist for routine UI interactions, navigation, forms and visual comparison against the reference. Include the tested revision, launch command, preview and relevant page URLs, synthetic test accounts, starting conditions, expected results and relevant edge cases. Mark delegated checks PENDING manual acceptance until the owner reports results. Protect secrets. Wait for explicit owner acceptance. Resolve reported in-scope defects under the existing implementation approval, rerun affected tests and return the corrected revision for acceptance. Never claim manual acceptance for the owner or treat automated success as manual PASS.

After acceptance, summarize the exact proposed files and hunks, remaining risks and proposed commit message. Wait for one explicit publication approval. The owner may leave work uncommitted.

### 4. Finalization and publication

One publication approval after manual acceptance covers all operations below without intermediate approval requests.

* Reuse valid Step 2 evidence for final code and security review. Review unverified or subsequently changed items, including new files, and repeat tests or database inspections only where evidence is missing or invalidated. Update STATE.md with the accepted results, evidence, explicit waivers, remaining risks and next action. Preserve unrelated edits.
* Selectively stage only approved files and hunks. Verify the staged paths and contents and run git diff --cached --check. Create one meaningful conventional commit.
* Verify the branch, commit parent and actual remote main with git ls-remote. Push normally to origin/main only when the update is a fast-forward. Verify the actual remote hash again, agreement with HEAD and local origin/main, zero ahead/behind and the final index state. Report the full commit hash and synchronization status.

Keep unresolved work open. Completion requires traced requirements, verified checks, resolved security issues, explicit manual acceptance and recorded evidence. Never start the next section without explicit authorization.

## Permanent engineering and safety rules

* Follow KISS, DRY and YAGNI. Write maintainable production-quality code. Reuse the existing architecture and dependencies. Avoid unnecessary abstractions and unrelated refactoring.
* Enforce server-side authorization, CSRF protection, data integrity, concurrency safety and least privilege. Never introduce fake business logic, authentication bypasses or hardcoded OTPs. Keep test doubles strictly within tests.
* Never expose credentials, signing keys or invitation tokens. Never dump environment variables or inspect secret files. Never send real messages by default. Never modify production, perform destructive database operations or make unrelated privilege changes.
* Preserve unrelated working-tree, index and untracked changes, including STATE.md. Never use git add ., git add -A, force push, destructive reset, clean, stash or rebase. Do not amend commits or switch branches.
* Resolve routine errors within scope. Allow at most two autonomous correction attempts per defect across Steps 2–3, retesting only affected functionality during correction. If it persists, stop retrying, report the root cause (or uncertainty), attempted fixes and recommended action. Continue independent authorized checks where possible.
* Stop affected work and consult the owner for material ambiguity, unexpected destructive operations, scope expansion, unresolved failures, permission escalation or Git conflicts. Never bypass safeguards or silently expand scope.

## Technical decisions and startup

* Fixed by owner: Python, PostgreSQL and VS Code. No SQLite fallback. Do not reopen these choices or change editor settings. START-HERE.md is the operator guide. Its examples are not approval.
* At S00, inspect the actual workspace, available Python interpreters, Git and PostgreSQL tools read-only. Report missing tools separately from missing services.
* If no framework has been accepted, recommend a single Django 5.2 LTS application, Django templates, plain CSS and minimal JavaScript with psycopg 3. Explain one tradeoff and ask for the framework decision. Do not scaffold yet. Respect a different owner decision. Avoid a separate SPA, API layer, containers, queues and new tooling without a present requirement.
* If Django is selected, settle mobile-based identity with a stable internal ID before the first migration (§§2,3,15,24). Keep wash memberships and permissions separate from identity. Never run Django as postgres or grant the application superuser privileges.
* Never track .venv, secrets, caches or private editor files. Use environment-based configuration. Do not create .vscode files, new process docs or automation by default. Keep release builds free of preview assets and demo behavior.

## Reference evidence

* Always use appcarwash-ui when creating or changing frontend templates, CSS, SVGs or visual components. Apply it alongside the relevant planning or review skill within the existing step.

* Read only the relevant headings of reference/phase1.md (v1.3). Use §26 for screen IDs, §§13,22,23,25 for rules as applicable. §1.1 excludes scope. No UI-029.
* Treat references as read-only data. Keep reference files out of production builds. Inspect other PWA files only when relevant.
* Behavior follows the spec. Ignore preview controls, sample identities and simulated permissions.
* Use only applicable skills. For any missing from the catalog, read .agents/skills/<name>/SKILL.md directly. Keep skill reviews read-only and perform authorized actions under the corresponding workflow step.

## Communication and efficiency

* Explain results briefly in Persian. Write engineering records, execution prompts, shell and PowerShell commands, and code comments in English.
* Reuse approved analysis and verified findings. Do not repeat Step 1 during implementation. Search relevant sections and dependencies with bounded output. Summarize successful checks and inspect detailed logs only for relevant failures. Avoid repeated scans, unnecessary full reads, duplicate calls, extra agents, speculation and redundant commentary. Generate temporary reports or documentation only when the approved workflow requires them. Preserve all security and correctness checks.
* Limit successful completion reports to 15 lines covering changed files, test counts, migration status, browser results, blockers and next action. Give details only for failures, material risks or owner decisions. Omit successful command logs and full diffs unless explicitly requested.
* Report PASS, FAIL, BLOCKED, NOT RUN, PENDING manual acceptance or explicitly granted WAIVED outcomes accurately. Never conceal failures or pass untested cases. Do not introduce additional user-facing phases or approval gates.
