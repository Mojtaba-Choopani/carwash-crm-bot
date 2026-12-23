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

## Verify against the rendered reference

- At 360, 390, 430, 768 and 1920 px check DOM overflow, visibility, alignment, RTL, sizing and computed styles against reference behavior. Avoid fixed width assumptions.
- At 390 and 1920 px match browser, viewport, role, content state and loaded fonts. Compare rendered reference and Django DOM hierarchy, ordering, icon placement and actual SVG paths, illustrations, typography, spacing, colors and geometry. Flag missing, substituted or reordered elements even when everything fits.
- Inspect one paired comparison at each representative width per new or materially changed page. Add screenshots only for defects or meaningful uncertainty. Reuse valid evidence, redact sensitive data and avoid galleries.
- Report functional, responsive and visual fidelity results separately. Document each deviation by screen, expected and actual appearance, reason and approval status. Identify untested cases. Reserve final visual acceptance for the owner.
