---
name: appcarwash-ui
description: Use when planning, creating, changing or reviewing AppCarwash frontend templates, CSS, SVGs or visual components for fidelity to the Phase 1 UI.
---

# Preserve AppCarwash UI fidelity

Follow AGENTS.md for step permissions, test scope and reporting. Keep planning and review read-only. Limit routine work to new and directly affected components, including affected consumers of shared styles.

## Map and reuse

- Match each UI ID and state to the visual authority, reference/ui/index.html. Search content(n), appScreen(n), auth(n) or adminPage(n) and relevant CSS. Skip embedded font data in searches.
- Reuse templates/accounts/base.html, templates/accounts/components/ and static/css/ first. Preserve the original Persian RTL copy, navigation, HTML hierarchy, element order, CSS, breakpoints, icon pairings, SVG paths, illustrations and fonts directly. Verify licenses before importing assets and retain required notices.
- Bind real Django data, URLs, forms and actions. Preserve accessibility, validation, escaping, CSRF, server authorization and business information. Phase 1 governs behavior. Exclude demo controls, simulated permissions and hardcoded business data.
- Never redesign or simplify arbitrarily. Flag conflicts or missing reference states. Obtain explicit owner approval before an intentional design deviation.

## Verify fidelity

- In Step 2, use targeted DOM assertions on changed and directly affected components. Check rendered hierarchy, order, RTL, visibility or overflow as relevant to the change, at widths affected by it. Reuse valid evidence. Capture screenshots only to document a defect or resolve meaningful uncertainty, and redact sensitive data.
- In Step 3, have the owner compare the app with the reference at relevant mobile and desktop widths using matching roles, states and loaded fonts. Check element order, icons and SVGs, illustrations, typography, spacing, colors and layout as applicable. Report functional, responsive and visual results separately. Record deviations by screen, expected and actual appearance, reason and approval status.
