---
name: godot-ui-audit
description: Document a Godot 4 UI system into a repo-local UI_DESIGN.md or run a read-only HUD/menu scene audit plan against UI_DESIGN.md. Trigger ONLY when explicitly asked to document a game UI system, audit HUD/menu .tscn/.gd scenes, or fix UI/focus/readability issues in Godot.
---

# Godot UI Audit & Design Extraction

## @L0 Contract
- **Triggers:** `godot-ui|UI_DESIGN|hud-audit`
- **+Invariants:** `Mode1: UI_DESIGN.md only; Mode2: read-only audit plan + halt`
- **!Anti-Patterns:** `Editing .tscn/.gd/.tres/project.godot; one-off overrides`
- **Refs:** `none`

## Boundaries
- **Strictly read-only on game sources:** NEVER modify `.tscn`, `.gd`, `.tres`, or `project.godot` during extraction or audit.
- **Mode 1 output scope:** Writes ONLY `<repo>/UI_DESIGN.md`.
- **Mode 2 output scope:** Outputs a read-only audit and surgical implementation plan (inline or `<repo>/design-plans/<surface>.md`) and **halts for explicit approval** before any scene or script edits.

## Mode 1: Extract `<repo>/UI_DESIGN.md`

### 1. Active Runtime Path Discovery
Trace only the active runtime UI chain (skip unused/archived scenes):
1. `project.godot`: inspect `gui/theme/custom`, `display/window/size/*`, `display/window/stretch/*`, and `input/*` (`InputMap` actions for `ui_accept`, `ui_cancel`, navigation).
2. Existing `<repo>/UI_DESIGN.md` (if updating) and shared UI autoload scripts/palettes.
3. Shared `.tres` resources: `Theme`, `StyleBoxFlat`, `StyleBoxTexture`, `FontVariation` (`opentype_features` including `tnum`), and `LabelSettings`.
4. Shared UI primitives (reusable HUD counters, draft cards, modal panels, custom `Button` scenes) and consumer `.tscn`/`.gd` screens.

### 2. Evidence Pipeline
Record every candidate rule as:
`role -> value -> source -> scope -> recurrence -> confidence`
- **Promote:** Named shared `.tres` or autoload tokens, plus layout/motion patterns recurring across `>= 2` UI surfaces.
- **Omit:** Accidental one-off node property overrides, hardcoded debug offsets, or unreferenced resource variants.

### 3. Output Format (`<repo>/UI_DESIGN.md`)
Emit normalized YAML frontmatter followed by evidenced sections in exact order:
```yaml
---
name: <project-ui>
engine: godot-4
viewport: "<width>x<height> (<stretch_mode>/<aspect>)"
colors: {}
typography: {}
styleboxes: {}
margins: {}
motion: {}
---
```
1. `## Overview` — active stretch contract, governing `Theme` path, and UI autoload owners.
2. `## Colors & Contrast` — semantic palette roles (surface, panel, border, text, accent, danger, focus ring) with source paths.
3. `## Typography & Numerals` — font families, `FontVariation` `tnum` / monospace rules for live counters, scale hierarchy, and `LabelSettings`.
4. `## Layout & Safe Anchors` — `Container` hierarchy, `PRESET_FULL_RECT`, `MarginContainer` safe-zone constants, and responsive scaling rules.
5. `## StyleBoxes & Shapes` — `StyleBoxFlat`/`StyleBoxTexture` corner radii, border widths, content margins, and state variants (`normal`, `hover`, `pressed`, `focus`, `disabled`).
6. `## Motion & Tweens` — `create_tween()` duration ceilings (`<= 0.20s`), `TRANS_CUBIC` / `EASE_OUT` curves, and property whitelist (`modulate`, `scale`, `position`).
7. `## Controller & Keyboard Focus` — `focus_mode`, `focus_neighbor_*` wiring, initial `grab_focus()` on open, and `InputMap` cancel/confirm parity.
8. `## Do's and Don'ts` — concrete project invariants backed by observed resource owners.

## Mode 2: Read-Only HUD / Menu Scene Audit Plan

### 1. Scope & Design Language Header
Select **one** coherent surface (e.g., combat HUD, draft overlay, pause menu) and trace its rendered/instanced `.tscn` and `.gd` tree. Begin the report with:
```markdown
## Design Language
- **Audited surface:** <scene_path>
- **Design sources:** <UI_DESIGN.md / project.godot>
- **Governing Theme/owners:** <.tres / autoload paths>
- **Explicit exceptions:** <intentional combat/world exceptions>
```

### 2. Audit Checks (Against `UI_DESIGN.md` & Godot UI Polish)
- **Focus & Input Parity:** Verify interactive `Control`s (`Button`, draft card, settings/pause item) define `focus_mode`, explicit `focus_neighbor_*` links, initial `grab_focus()` on show/open, and a high-contrast `focus` `StyleBox` (never mouse-only `hover`). Check that decorative overlays set `MOUSE_FILTER_IGNORE` (`mouse_filter = 2`) so they never swallow clicks.
- **Safe Anchors & Layout:** Flag hardcoded viewport pixel `offset_*` or fixed coordinates where `Container` nodes, `PRESET_FULL_RECT`, or `MarginContainer` should drive scaling.
- **Numerals & Text Overflow:** Verify live counters (timers, scrap, speed, ammo, damage) use `tnum` (`FontVariation`) or monospace fonts to prevent horizontal jitter, and check labels for `autowrap_mode` or `text_overrun_behavior` against clipping.
- **Hierarchy & Contrast:** Enforce one dominant primary action/readout per overlay; subordinate secondary stats via contrast/scale rather than equal-weight borders.
- **Motion & Performance:** Verify UI `create_tween()` transitions stay `<= 0.20s` (`TRANS_CUBIC` / `EASE_OUT`), and flag layout-thrashing per-frame `custom_minimum_size` / container resize animations in `_process`.

### 3. Three-Proof Gate & False-Positive Filter
Every reported finding must pass all three proofs:
1. **Contract:** Cite the exact `UI_DESIGN.md` rule or Godot UI invariant violated.
2. **Runtime:** Quote the exact `.tscn` node header (`[node name="..." parent="..."]`) or `.gd:L<start>-L<end>` runtime path proving the issue is reachable.
3. **Correction:** Specify a deterministic fix that reuses existing `.tres` `Theme`/`StyleBox`/`FontVariation` owners rather than inventing local overrides.

Exclude intentional combat/world feedback (`> 200ms` hitstop, camera shake, world VFX) and non-interactive readouts from focus findings.

### 4. Audit Report Structure
1. `## Design Language` (context header above)
2. `## Findings` — Markdown table (`ID | Severity | Node / Script Location | Contract Violation | Deterministic Fix`) quoting exact `.tscn` node paths and `.gd:Lstart-Lend`.
3. `## Improve First` — top 1–3 highest-leverage structural fixes ordered by player impact.
4. `## Surgical Implementation Plan` — step-by-step ordered edit plan (file, node/function target, exact property/code change), ending with headless verification:
   `godot --headless --path <repo> --quit-after 3` (plus `verify_all.gd` if present). Halt after presenting the plan until approved.
