---
name: appcarwash-slice
description: Prepare one integrated, read-only Phase 1 section plan for AppCarwash under Step 1 of AGENTS.md.
---

# Plan one complete section

Follow the repository root AGENTS.md for workflow, authorization, safety and reporting. Apply Step 1 to the whole section. Keep analysis read-only, including the plan itself.

1. Map each actor, entry point and observable outcome to the relevant specification, rule and UI ID. For defects, give the smallest reproduction and expected versus observed behavior.
2. Trace UI, authorization, trusted operations, persistence and nearby tests. Locate reference components via `content(n)`, `appScreen(n)`, `auth(n)` or `adminPage(n)`. Preserve navigation, hierarchy, spacing, labels and interaction states. Exclude preview-only behavior.
3. Reuse existing patterns and dependencies. Keep business decisions testable outside views. Treat §24 as concepts, not a table quota. Justify new files and any dependency by current need, alternatives, maintenance and cost. Exclude speculative hooks, samples, duplicate documentation and unrelated changes.
4. For each material risk, identify a success case, a failure case, a boundary and how to verify them. Cover migration safety, rollback concerns, least privilege, concurrency, automated checks and manual acceptance as applicable.

Return one concise Persian plan covering all Step 1 items in AGENTS.md. Flag material conflicts with a recommendation. For analysis-only requests, answer directly. In-scope fixes and retests follow Steps 2–3 without a new planning cycle.
