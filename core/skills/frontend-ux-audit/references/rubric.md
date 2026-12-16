# Customer-Eyes Bar — Frontend Visual & UX Rubric

Use this checklist when auditing any rendered frontend surface. Evaluate the product as a first-time customer who has never read the source code, never seen internal IDs, and expects every pixel and interaction to work cleanly.

---

## 1. Mandatory Rendered Visual Evidence (`visual-evidence`)

**Iron Rule:** Never vote `GO` from code inspection alone.

- [ ] **Real image artifacts inspected:** `checked_artifacts` lists at least one real raster image (`.png`, `.jpg`, `.jpeg`, `.webp`, `.gif`, `.bmp`, `.avif`) that was visually inspected by a multimodal reviewer.
- [ ] **Theme coverage:** Both **dark** and **light** themes captured whenever the app supports multiple themes.
- [ ] **Viewport coverage:** Both **desktop** (wide) and **narrow / mobile** layouts captured for responsive or resizable panes.
- [ ] **Open overlay coverage:** Every touched **menu, popover, dropdown, tooltip, drawer, and modal** is captured in its **open** state, not only closed.
- [ ] **State coverage:** Empty, loading, populated, and error states captured when modified or introduced.

**Auto-`BLOCK` triggers (`P0`):**

- `checked_artifacts` is empty or contains non-image paths (`.tsx`, `.css`, `.md`, `.json`, `.html`).
- Screenshots omit modified interactive overlays (open menus/popovers/modals) or skip dark/light mode on a themed surface.
- Artifact path does not exist, is empty (`0` bytes), or fails raster image verification.

---

## 2. Zero Visual Collisions & Overflow (`collision-overflow`)

Every rendered element must breathe cleanly inside its container and viewport.

- [ ] **Viewport containment:** Open popovers, dropdowns, context menus, and tooltips stay fully inside the viewport (edge-flipping or shifting when near bottom/right edges).
- [ ] **Layering / z-index hygiene:** Overlays are never clipped by `overflow: hidden` ancestors and never obscured by toasts, sticky headers, sidebars, or scrollbars.
- [ ] **Zero overlapping text or icons:** Labels, badges, timestamps, and action buttons never collide, wrap awkwardly across two lines inside fixed-height rows, or bleed outside cards.
- [ ] **Scrollbar clearance:** Scrollable panels leave clean right/bottom padding so vertical or horizontal scrollbars never cover text, badges, or trailing icons.
- [ ] **Overflow discipline:** Zero unintended horizontal page/pane scrollbars; long strings (filenames, titles, URLs) truncate with ellipsis or wrap intentionally without breaking layout geometry.

**Typical blockers:**

- `P0`: Primary CTA, modal footer, or dropdown option clipped off-screen or unreachable behind a header/toast.
- `P1`: Overlapping labels, text covered by scrollbar, clipped popover shadow/border, or horizontal overflow on narrow/mobile viewports.

---

## 3. Anti-Wall-of-Text & Human Legibility (`legibility-hierarchy`)

Customers scan; they do not parse debug dumps.

- [ ] **Zero raw machine identifiers:** No raw 32-hex hashes, UUIDs, internal object keys, raw JSON payloads, or stack traces surfaced in primary customer UI. Show human names, short labels, or progressive-disclosure details instead.
- [ ] **No cold-start walls of text:** Avoid multi-paragraph prose blocks dumped onto empty dashboards, modals, or banners. Lead with one crisp headline, one concise explanation, and one clear action.
- [ ] **Visual hierarchy:** Clear primary vs. secondary vs. muted typographic contrast; scannable headings, compact metadata rows, and progressive disclosure for advanced/technical details.
- [ ] **Clean lifecycle states:**
  - **Empty state:** Explains what belongs here and offers a clear next action (never a blank void or raw `[]`).
  - **Loading state:** Stable skeleton/spinner without layout jump (CLS) or jarring flicker.
  - **Error state:** Human-readable cause plus recovery action (never raw HTTP codes or unhandled exception dumps).

**Typical blockers:**

- `P0`: Raw UUIDs/32-hex IDs, unformatted JSON, or stack traces dumped into primary user-facing UI.
- `P1`: Dense unformatted wall of text blocking cold-start comprehension, missing empty/error state, or unreadable low-contrast muted text.

---

## 4. Design System & Token Discipline (`design-system-tokens`)

Every control must belong to the same cohesive design system.

- [ ] **Zero legacy unstyled native controls:** No raw browser `<select>`, unstyled `<input type="checkbox">`, raw `<input type="radio">`, or mismatched native buttons where design-system components exist.
- [ ] **Semantic tokens only:** Zero hardcoded raw hex (`#1a1a1a`), `rgb(...)`, `rgba(...)`, `hsl(...)`, or magic spacing/radius/z-index numbers outside approved design-system tokens.
- [ ] **Theme parity:** Text contrast, borders, hover/active states, elevation surfaces, and icons remain crisp and accessible in both dark and light themes.
- [ ] **Consistent geometry & focus rings:** Icons align vertically with text baselines, spacing follows the design scale, and interactive elements display clear, consistent keyboard focus rings.

**Typical blockers:**

- `P1`: Unstyled native `<select>` or checkbox inside a styled UI; hardcoded hex/rgb colors breaking dark or light theme; invisible borders or low-contrast text; missing focus ring on interactive controls.
- `P2`: Minor spacing mismatch or subtle icon-size inconsistency that does not harm legibility.

---

## 5. Interactive Ergonomics & Scope Discipline (`interactive-ergonomics`)

A screen that looks good in a still photo still fails if it fights the user's hands or leaks context.

- [ ] **Keyboard navigation:**
  - `Esc` closes the topmost open menu, popover, or modal cleanly.
  - `Tab` / `Shift+Tab` follows visual reading order and traps focus inside active modals without losing focus behind backdrops.
  - `Enter` / `Space` activates focused buttons, menu items, and toggles.
- [ ] **Predictable context scoping:** Scoped workflows (for example, workspace-scoped chats, tab-scoped filters, or selected-item drawers) stay strictly bound to their active scope and clearly indicate that scope — never silently leaking across sibling tabs, workspaces, or sessions.
- [ ] **Responsive feedback:** Async buttons disable or show pending indicators immediately on click to prevent double-submit; state transitions feel instant and reversible where expected.
- [ ] **Zero dead controls:** Every visible button, link, menu item, and toggle performs its advertised action or is explicitly disabled with an explanation.

**Typical blockers:**

- `P0`: Dead primary control, broken submission, or cross-scope leakage (action mutates or reads the wrong workspace/tab/session).
- `P1`: `Esc` fails to dismiss open popover/modal, broken `Tab` order, missing loading feedback causing duplicate actions, or misleading toggle state.

---

## 6. Scope-Prune Check (`scope-discipline`)

Clean UI diffs are minimal, maintainable, and free of defensive hack accumulation.

- [ ] **Zero speculative CSS hacks:** Remove `!important` overrides, arbitrary `z-[9999]` arms races, negative-margin band-aids, and dead media queries.
- [ ] **Zero dead wrappers or styles:** Remove unused components, empty wrapper `<div>`/container layers, unreachable branches, and orphaned CSS classes.
- [ ] **Strict diff discipline:** No unrelated styling tweaks, formatting churn, or speculative feature flags outside the requested UI slice.

Record every item to strip in the top-level `scope_prune` array (`location`, `issue`, `fix`). Any unresolved `scope_prune` item forbids `GO`.

---

## Category Reference (Aligned with `verdict-schema.json`)

| `category` slug | Pillar |
| --- | --- |
| `visual-evidence` | 1. Mandatory Rendered Visual Evidence |
| `collision-overflow` | 2. Zero Visual Collisions & Overflow |
| `legibility-hierarchy` | 3. Anti-Wall-of-Text & Human Legibility |
| `design-system-tokens` | 4. Design System & Token Discipline |
| `interactive-ergonomics` | 5. Interactive Ergonomics & Scope Discipline |
| `scope-discipline` | 6. Scope-Prune Check |
