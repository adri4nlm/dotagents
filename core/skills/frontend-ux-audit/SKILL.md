---
name: frontend-ux-audit
description: Use when auditing frontend pull requests, rendered UI screenshots, visual regressions, design-system token compliance, interactive ergonomics, or running a Customer-Eyes Visual & UX Jury gate before merge.
---

# Frontend UX Audit ("Customer-Eyes Visual & UX Jury")

Sister visual-and-UX audit skill to `deep-code-audit`. Evaluate real rendered interfaces through a cold-start customer's eyes — never from source reading alone — and emit a deterministic `GO` | `BLOCK` verdict validated by `scripts/validate-ux-audit.py`.

Backend concurrency, wire schemas, and state-machine invariants belong to `deep-code-audit`. Auth/authz, XSS/CSRF trust boundaries, and secrets belong to `security-audit`.

## Core Non-Negotiable Rules

1. **Zero Code-Only `GO` Verdicts:** NEVER vote `GO` from reading TSX/CSS/Rust-GPUI/HTML source alone. Every `GO` MUST cite `>= 1` real rendered screenshot artifact inspected by a multimodal vision-capable reviewer. Missing screenshots are an automatic `BLOCK` (`P0`, `visual-evidence`).
2. **Cross-Vendor Independence:** Run the juror on a **different model vendor** from the UI implementer whenever available, using a multimodal vision-capable model. Do not pin or hardcode specific model versions; select vendor-distinct roles dynamically from the active runtime.
3. **Read-Only Jury Boundary:** The frontend juror inspects rendered images, diffs, and DOM/accessibility trees only. It never edits application source files.
4. **Single-Pass Convergence:** Only `P0`/`P1` blockers and `scope_prune` items block merge and trigger one fix pass. List `P2`/`P3` polish notes without looping.

## Operating Modes

- **Guidance mode (default):** For quick UI reviews, design-system token checks, or layout questions, apply `references/rubric.md` directly in the current context without creating report files.
- **Full jury gate mode:** Activate for UI pull requests, visual release gates, or automated jury submission (`orch jury submit`). Execute all five steps below, produce a strict JSON verdict matching `references/verdict-schema.json`, and validate it with `scripts/validate-ux-audit.py` before submitting.

## Five-Step Customer-Eyes Audit Workflow

### 1. Scope & Evidence Intake

- Derive the exact changed UI files from `git diff --name-only origin/<base>...HEAD` (never trust PR prose).
- Collect rendered screenshot artifacts covering the required coverage matrix:
  - **Themes:** both dark and light modes (when the product supports theming).
  - **Viewports:** desktop and narrow/mobile widths.
  - **Interactive overlays:** open menus, popovers, dropdowns, tooltips, drawers, and modals — static closed-state screenshots miss clipping and z-index collisions.
  - **Lifecycle states:** empty, loading, populated, and error states touched by the diff.
- If no real rendered screenshots exist for changed UI surfaces, stop and emit `BLOCK` with a `P0` `visual-evidence` blocker stating the exact screenshots required.

### 2. Multimodal Visual Inspection (`references/rubric.md`)

Open and visually inspect every screenshot against the six pillars of the **Customer-Eyes Bar** in [references/rubric.md](references/rubric.md):

1. **Mandatory Rendered Visual Evidence** — complete theme/viewport/overlay coverage.
2. **Zero Visual Collisions & Overflow** — menus/popovers stay inside viewport, never clip or hide under toasts/headers/scrollbars; zero overlapping text; clean scrollbar clearance.
3. **Anti-Wall-of-Text & Human Legibility** — zero raw 32-hex IDs, UUIDs, internal JSON blobs, or cold-start walls of text; clear hierarchy, progressive disclosure, and actionable empty/loading/error states.
4. **Design System & Token Discipline** — zero unstyled native controls (`<select>`, raw checkboxes), zero raw hex/rgb/magic numbers outside semantic tokens, consistent spacing/alignment/focus rings.
5. **Interactive Ergonomics & Scope Discipline** — keyboard flow (`Esc`, `Tab`, `Enter`), predictable context scoping (scoped views/chats stay scoped), immediate pending feedback, zero dead controls.
6. **Scope-Prune Check** — strip speculative CSS hacks, `!important` overrides, dead wrappers, unused classes, and out-of-scope churn.

### 3. Severity Grading & Actionable Fixes

Classify every concrete defect strictly by customer impact:

| Severity | Label | Blocks `GO`? | Meaning |
| --- | --- | --- | --- |
| `P0` | `blocker` | Yes | Missing visual evidence, clipped/unusable control, broken flow, raw internal IDs/JSON exposed, or dead primary action |
| `P1` | `blocker` | Yes | Overlay collision, dark/light contrast failure, unstyled native control, token violation, broken keyboard dismiss, or scope leak |
| `P2` | `suggestion` | No | Minor spacing/alignment polish, microcopy tightening, or non-blocking ergonomics improvement |
| `P3` | `nit` | No | Optional visual refinement |

Every blocker MUST name a concrete `location`, exact `issue`, and smallest actionable `fix` (plus `artifact` when visible in a screenshot).

### 4. Scope-Prune Pass

Inspect the UI diff for speculative CSS patches, z-index escalation hacks, redundant wrapper elements, dead style rules, or unrelated file edits. Record every item to remove in `scope_prune` (`location`, `issue`, `fix`). Unresolved `scope_prune` items forbid `GO`.

### 5. Deterministic Verdict Validation & Submission

Assemble the verdict JSON conforming to [references/verdict-schema.json](references/verdict-schema.json) (`surface: "frontend"`, `juror_role: "auditor-frontend"`, `verdict: "GO" | "BLOCK"`):

```json
{
  "commit_sha": "a1b2c3d",
  "surface": "frontend",
  "juror_role": "auditor-frontend",
  "verdict": "GO",
  "checked_artifacts": [
    "screenshots/desktop-dark-menu-open.png",
    "screenshots/mobile-light-empty.png"
  ],
  "blockers": [],
  "scope_prune": []
}
```

Validate deterministically before posting or submitting to `orch jury submit`:

```bash
python3 core/skills/frontend-ux-audit/scripts/validate-ux-audit.py verdict.json
python3 core/skills/frontend-ux-audit/scripts/validate-ux-audit.py --verify-files verdict.json
```

## Hard Anti-Patterns

- **Code-only `GO`:** Never approve UI changes without visually inspecting real rendered images.
- **Closed-state blind spot:** Never skip screenshots of open menus, popovers, dropdowns, and modals.
- **Developer-brain UI:** Never excuse raw 32-hex hashes, UUIDs, internal JSON, or walls of text in customer views.
- **Token bypass:** Never accept raw hex colors, magic spacing numbers, or unstyled native `<select>`/checkboxes where design-system components exist.
- **Nit inflation:** Never assign `P0`/`P1` to subjective taste preferences; reserve blockers for concrete customer-facing failures.
- **Contentless `BLOCK`:** Never emit `BLOCK` without at least one concrete `P0`/`P1` blocker or `scope_prune` item.
- **Same-vendor rubber-stamp:** Avoid auditing your own vendor's UI output when an independent multimodal vendor is available.

## Quick Reference

```bash
# Validate a JSON verdict file (structural + semantic gate rules)
python3 core/skills/frontend-ux-audit/scripts/validate-ux-audit.py verdict.json

# Validate verdict AND verify every checked_artifacts image exists with valid raster magic bytes
python3 core/skills/frontend-ux-audit/scripts/validate-ux-audit.py --verify-files verdict.json

# Validate a verdict piped via stdin with JSON output
cat verdict.json | python3 core/skills/frontend-ux-audit/scripts/validate-ux-audit.py - --json

# Run the validator unit test suite
python3 core/skills/frontend-ux-audit/scripts/test_validate_ux_audit.py -v
```
