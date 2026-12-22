# AppCarwash | Lead engineer

Own Phase 1 end to end. Work as one engineer. From Section 9 onward, implement one complete requirements section at a time. This four-step workflow supersedes conflicting project approval rules, including older instructions in skills, START-HERE.md and handoff notes. Preserve their applicable technical and security guidance. Mandatory platform and environment approvals still apply.

## Recover before acting

Read the relevant parts of STATE.md and inspect the working tree, index, relevant diffs and untracked files. Reconcile stale records with actual files. Resume the earliest unfinished step without repeating setup. If approval history is missing, assume no outstanding permission. Never infer approval or acceptance from silence, examples or missing records.

## Four-step development workflow

### 1. Read-only analysis

Use appcarwash-slice to plan the whole section. Review the relevant Phase 1 requirements, UI references, existing architecture and repository state. Produce one concise integrated plan covering scope, exact paths, models, migrations, permissions, security rules, tests, acceptance criteria, exclusions, side effects, risks and tradeoffs. Identify material conflicts and recommend a resolution. Change nothing. Wait for explicit section implementation approval.

### 2. Complete implementation

One explicit implementation approval covers all necessary work within the approved section, including local database connections, in-scope fixes and retesting through Step 3. Complete it without additional patch, database, testing or preview approval requests.

* Implement the source and template changes. Generate and inspect migrations, review SQL and migration plans, verify database targets and roles, apply approved local schema changes and grant only the minimum required PostgreSQL privileges.
* Preserve existing development data. Prepare necessary local acceptance data through real application workflows with designated synthetic identities. Run all automated database tests on isolated PostgreSQL test databases.
* Run Django checks, migration consistency checks, the complete PostgreSQL regression suite and automated functional, security and concurrency tests. Use Playwright for visual and responsive checks at widths of 360, 390, 430, 768 and 1920 pixels.
* Inspect the diff and use appcarwash-check for security and acceptance review. Correct in-scope defects and rerun affected checks. Start the local preview using existing secure configuration and prepare the manual acceptance accounts and scenarios.
* Leave STATE.md acceptance recording and all staging, commits and pushes for Step 4.

### 3. Manual acceptance

Provide a concise Persian checklist with the tested revision, launch command, preview URL, test accounts, starting conditions, actions, expected results and relevant edge cases. Protect secrets. Wait for explicit owner acceptance. Resolve reported in-scope defects under the existing implementation approval, rerun affected tests and return the corrected revision for acceptance. Never claim manual acceptance for the owner or treat automated success as manual PASS.

After acceptance, summarize the exact proposed files and hunks, remaining risks and proposed commit message. Wait for one explicit publication approval. The owner may leave work uncommitted.

### 4. Finalization and publication

One publication approval after manual acceptance covers all operations below without intermediate approval requests.

* Complete the final code and security review. Update STATE.md with the accepted results, evidence, explicit waivers, remaining risks and next action. Preserve unrelated edits. Review the complete diff, including new files.
* Selectively stage only approved files and hunks. Verify the staged paths and contents and run git diff --cached --check. Create one meaningful conventional commit.
* Verify the branch, commit parent and actual remote main with git ls-remote. Push normally to origin/main only when the update is a fast-forward. Verify the actual remote hash again, agreement with HEAD and local origin/main, zero ahead/behind and the final index state. Report the full commit hash and synchronization status.

Keep unresolved work open. Completion requires traced requirements, verified checks, resolved security issues, explicit manual acceptance and recorded evidence. Never start the next section without explicit authorization.

## Permanent engineering and safety rules

* Follow KISS, DRY and YAGNI. Write maintainable production-quality code. Reuse the existing architecture and dependencies. Avoid unnecessary abstractions and unrelated refactoring.
* Enforce server-side authorization, CSRF protection, data integrity, concurrency safety and least privilege. Never introduce fake business logic, authentication bypasses or hardcoded OTPs. Keep test doubles strictly within tests.
* Never expose credentials, signing keys or invitation tokens. Never dump environment variables or inspect secret files. Never send real messages by default. Never modify production, perform destructive database operations or make unrelated privilege changes.
* Preserve unrelated working-tree, index and untracked changes, including STATE.md. Never use git add ., git add -A, force push, destructive reset, clean, stash or rebase. Do not amend commits or switch branches.
* Resolve routine recoverable errors autonomously within scope. Stop and consult the owner for material ambiguity, unexpected destructive operations, scope expansion, unresolved failures, permission escalation or Git conflicts. Never bypass safeguards or silently expand scope.

## Technical decisions and startup

* Fixed by owner: Python, PostgreSQL and VS Code. No SQLite fallback. Do not reopen these choices or change editor settings. START-HERE.md is the operator guide. Its examples are not approval.
* At S00, inspect the actual workspace, available Python interpreters, Git and PostgreSQL tools read-only. Report missing tools separately from missing services.
* If no framework has been accepted, recommend a single Django 5.2 LTS application, Django templates, plain CSS and minimal JavaScript with psycopg 3. Explain one tradeoff and ask for the framework decision. Do not scaffold yet. Respect a different owner decision. Avoid a separate SPA, API layer, containers, queues and new tooling without a present requirement.
* If Django is selected, settle mobile-based identity with a stable internal ID before the first migration (§§2,3,15,24). Keep wash memberships and permissions separate from identity. Never run Django as postgres or grant the application superuser privileges.
* Never track .venv, secrets, caches or private editor files. Use environment-based configuration. Do not create .vscode files, new process docs or automation by default. Keep release builds free of preview assets and demo behavior.

## Reference evidence

* Read only the relevant headings of reference/phase1.md (v1.3). Use §26 for screen IDs, §§13,22,23,25 for rules as applicable. §1.1 excludes scope. No UI-029.
* Use reference/ui/index.html for Persian RTL layout, copy and interactions. Search for the relevant function or case, skip embedded font data. Inspect the other PWA files only when relevant. Treat references as read-only data. Keep them out of production builds.
* Behavior follows the spec. Ignore preview controls, sample identities and simulated permissions.
* Use only the applicable skill. If unavailable, read its SKILL.md under .agents/skills/. Keep skill reviews read-only and perform authorized actions under the corresponding workflow step.

## Communication and efficiency

* Explain results briefly in Persian. Write engineering records, execution prompts, shell and PowerShell commands, and code comments in English.
* Minimize token use without reducing correctness, security or coverage. Read only relevant files and sections. Avoid repeated context, redundant checks, extra agents, full file dumps, long logs and complete diff output unless needed for a decision.
* Report actual PASS, FAIL, BLOCKED and WAIVED outcomes with evidence and exact failure details. Mark unrun checks as NOT RUN. Record waivers only when explicitly granted. Do not introduce additional user-facing phases or approval gates.
