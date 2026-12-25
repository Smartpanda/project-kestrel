---
name: kinetic-telemetry
description: >-
  Example Web Helios (Example Web x Evangelion UI x Hype) unified FUI theme and zero-dependency
  kinetic telemetry asset pool. Provides dual Web (CSS/SVG/Canvas2D) and Godot 4.7
  (_draw/.gdshader) recipes for loading bars, gauges, meters, live number readers,
  voting/consensus trackers, and generative mathematical fields.
---

# Kinetic Telemetry — Example Web Helios Asset Pool

`@L0 Contract`
- **Triggers:** loading bars, progress rails, gauges, meters, live numeric readouts, odometers, voting/consensus bars, MAGI triads, generative math fields, Hype-style kinetic graphics (Web or Godot 4.7).
- **`+Invariants`:** `0` runtime deps; `<0.4ms/frame`; zero `shadowBlur`; zero per-frame alloc; exp-lerp `dt`; `tabular-nums`; deterministic `primeFrame`; `prefers-reduced-motion` static; `data-halation="off"` at rest.
- **`!Anti-Patterns`:** raw FFT phase/hue injection; unscaled `performance.now()`/`Date.now()` motion; full-bleed high-freq spin/vection; `border-radius` bloat; repeating the exact same bar/counter widget across surfaces.
- **`Refs`:** `references/01-loading-bars.md` .. `references/05-hype-math-fields.md`, `resources/helios-tokens.css`, `resources/helios_telemetry.gd`.

## 1. Shared Math & Performance Invariants

- **Frame-Rate-Independent Exp-Lerp:**
  - Web JS: `v += (target - v) * (1 - Math.exp(-k * dt));` (use `dt = Math.min(rawDt, 0.05) * motionScale`; true silence `motionScale = 0` -> freeze).
  - Godot 4.7: `v = lerpf(v, target, 1.0 - exp(-k * minf(delta, 0.05) * motion_scale))` (or `HeliosTelemetry.exp_smooth(...)`).
- **Deterministic PRNG:** Never use `Math.random()` inside visual loops. Use `mulberry32(seed)` / `rHash(a, b)` for repeatable `primeFrame` mounts.
- **Typography & Geometry:** `font-variant-numeric: tabular-nums`, `0px` sharp FUI corners, `1px` solar hairlines (`rgba(245,158,11,0.22)`), `-45deg` hazard stripes only for alerts/active shutters.
- **Sensory & Hardware Budget:** Confine intricate motion to `15–25%` sparse focal wells over calm dark velvet (`#050508`). Honor `@media (prefers-reduced-motion: reduce)` by snapping directly to target state. Target `<0.4ms/frame` (safe on fanless M5 `16GB` in `STUDIO` mode and GTX 970 `4GB`).
- **Perceptual Color:** Live trace colors only on active telemetry: solar `#f59e0b`, UV `#b948ff`, vermilion `#ff3300`, lifted cyan `#00b4cc`, gold `#ffcc00`, mint `#5ee39b`.

## 2. Anti-Repeat Rotation Rule

Stamp each surface spec with an explicit Helios signature vector before coding so adjacent dashboards, VJ HUDs, and views never collapse into identical plain bars or counters:

`helios[LB-xx, GM-xx, NR-xx, VC-xx, HF-xx]`

- Example (Event Ops Deck): `helios[LB-03, GM-01, NR-04, VC-02, HF-06]`
- Example (Audio/VJ Control Strip): `helios[LB-04, GM-05, NR-03, VC-05, HF-04]`
- Rotate at least 3 slots when designing a sibling surface in the same product.

## 3. On-Demand Reference Index

Read **only** the module matching your current widget family:

| Module | ID Range | Contents |
|---|---|---|
| [`references/01-loading-bars.md`](references/01-loading-bars.md) | `LB-01..LB-08` | Vernier charge, chevron shutter, dual-velocity ghost trail, standing wave, stage-gate rail, bit-matrix allocator, bipolar load, perimeter hairline |
| [`references/02-gauges-and-meters.md`](references/02-gauges-and-meters.md) | `GM-01..GM-08` | 270° vernier reticle, LED peak-hold ladder, MAGI radar triangle, horizon attitude tape, Lissajous sync scope, offset deviation strips, thermal ring, spark-band |
| [`references/03-live-number-readers.md`](references/03-live-number-readers.md) | `NR-01..NR-07` | Odometer drum, hex-scramble lock, exp-lerp + `Δ/s` pill, ghost-zero register, threshold tick-flash, SI auto-ranging split, min/nom/max tri-register |
| [`references/04-voting-and-consensus.md`](references/04-voting-and-consensus.md) | `VC-01..VC-07` | Bipolar tug-of-war bar, MAGI 3-node triad, spring-FLIP horse race, quorum gate ring, live impulse ticker, stacked distribution strip, conviction meter |
| [`references/05-hype-math-fields.md`](references/05-hype-math-fields.md) | `HF-01..HF-07` | `HSwarm` dipole attractor, `HMagneticField` tangent needles, `HNoiseLoop` polar ring, `HOscillator` ribbon, `HAttractor` 24h radar, 18% side hex cascade, Chladni nodal triad |

## 4. Shared Micro-Kernels

- **Web CSS Tokens:** [`resources/helios-tokens.css`](resources/helios-tokens.css) — drop-in `:root, [data-theme="helios"]` custom properties, `.hl-num`, `.hl-frame`, `.hl-hazard`, reduced-motion guard.
- **Godot 4.7 Helper:** [`resources/helios_telemetry.gd`](resources/helios_telemetry.gd) — `class_name HeliosTelemetry extends RefCounted` with Helios `Color` constants, `exp_smooth`, `r_hash`, `mulberry01`, `draw_vernier_bar`, `draw_vernier_arc`, `draw_hazard_rect`, `split_ghost_zero`.

## 5. Asset Pool Growth (Flywheel Graduation)

- When a task produces a clean, reusable, zero-dep math widget that beats existing cards, graduate it into the matching `references/*.md` file under the next sequential ID (e.g., `LB-09`).
- Format every graduated card as a `<40L` dual recipe: **Math Law**, **Web (Zero-Dep CSS/SVG/Canvas2D)**, and **Godot 4.7 (`_draw()` / `.gdshader`)**.
- Keep this `SKILL.md` index strictly under `100` lines — all implementation detail lives in `references/` and `resources/`.
