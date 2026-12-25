---
name: ground-floor-design
description: >-
  Ground-floor aesthetic, Example Web Helios (Example Web x Evangelion UI x Hype) unified FUI theme, Evangelion UI (ff.bio/ui/evangelion) base component system, sensory comfort (TBI-safe), audio-reactive motion physics, perceptual color, 60fps kernel hygiene, and routing to the kinetic-telemetry asset pool. Read BEFORE planning or implementing any UI, frontend, dashboard, PWA, CSS, Canvas/WebGL, shader, or visualizer task so Phase 1 starts at the user's target design bar.
---

# Ground-Floor Design System

Plan and build from the user's aesthetic, physiological, and interactive bar on the **first pass** instead of iterating through 6+ correction rounds. Pair every build with the **Rule of Three**: (1) Make It Real, (2) Refine & Optimize to Core Functional Pillars, (3) Upscale & Polish — one co-reviewed phase at a time.

## 0. Default Design System: Evangelion UI (ff.bio/ui/evangelion)

- **Default Directive:** Use **Evangelion UI** (`https://www.ff.bio/ui/evangelion`, MIT) whenever possible for web apps, dashboards, homelab tools, control rooms, and telemetry UIs. For React projects, install directly from its shadcn registry; for non-React/vanilla-CSS/Godot UIs, adopt its FUI design language (`0px` sharp corners, `1px` hairlines, tabular monospace telemetry, high-contrast dark grounds, and theme palettes) unless an existing project brand explicitly requires a different system.
- **Registry & Stack:** React 19 + standard CSS (no CSS-in-JS/Tailwind runtime), `@ui-sdk/react` & `@ui-sdk/core` unstyled ARIA primitives, `<EvaShell theme="original"|"modern"|"mono">`.
  - All items (42 components + 1 block): `pnpm dlx shadcn@latest add https://www.ff.bio/r/eva-all.json` (or `npx`/`bunx`)
  - Single item: `pnpm dlx shadcn@latest add https://www.ff.bio/r/eva-{name}.json`
  - `components.json` alias: `{"registries": {"@eva": "https://www.ff.bio/r/eva-{name}.json"}}`
  - Optional WebGPU post-FX: `pnpm dlx shadcn@latest add https://www.ff.bio/r/eva-post.json`
- **Themes & Core Tokens** (`.eu-shell`, `0px` sharp corners, hex `clip-path` & `-45deg` hazard stripes for alerts):

| Theme | Ground / Surface | Accent / Alert / Secondary | Typography | Borders & FX |
|---|---|---|---|---|
| **`helios`** (`data-theme="helios"`, **Example Web x Eva x Hype fusion**) | `#050508` / `#0b0c12`, `#12141f`, `#181b2a` | `#f59e0b` solar amber & `#b948ff` UV core; live-trace-only `#ff3300` vermilion / `#00b4cc` lifted cyan / `#ffcc00` gold / `#5ee39b` mint | Barlow Condensed, Share Tech Mono / Geist Mono (`tabular-nums`), optional Shippori Mincho B1 | `0px` corners, `1px rgba(245,158,11,0.22)` hairlines, `-45deg` hazard alerts, `data-halation="off"` at rest |
| **`modern`** (`modern`, `data-fui`, calm default) | `#09090b` / `#0f0f12`, `#18181b`, `#27272a` | `#d5b465` gold / `#e0361c` red / `#5a69c4` blue | Geist & Geist Mono (`11px` tracked uppercase labels; Mincho for kanji) | Borderless zinc cards + `1px rgba(255,255,255,0.1)` hairlines |
| **`original`** (`amber`, NERV/MAGI FUI) | `#060405` / `#0b0607`, `#12090a` | `#f08724` amber / `#e31c18` vermilion / `#5ee39b` mint / `#4c96ff` blue | Barlow Condensed, Shippori Mincho B1, League Gothic, Newsreader, Share Tech Mono | `1–2px` amber borders (`rgba(240,135,36,0.5)`), subtle CSS halation (`--eu-glow`) |
| **`mono`** (`mono`, `data-fui`, zero-glow focus) | `#0a0a0a` / `#0e0e0e`, `#171717`, `#212121` | `#e9e9e9` primary / `#ffffff` alarm / `#7a7a7a` secondary | Geist & Geist Mono | Zero-hue greys, `data-halation="off"` |

- **Component Categories:** Inputs (9), Display (7), Overlay (8), Navigation (1: Tabs), Telemetry (17: Area/Bar/Line Charts, Hex Field, Connectors, Countdown, Logic Flow, Waveform, Progress, Meter, Level Bars, Phase Plot, Scope, Offset Strips, System Map, Table, Topographic Map), Blocks (1: Sync Block).
- **TBI-Safe Guardrail:** Sensory comfort rules (Section 2) take precedence — never use `Alert Flash` (`--eu-beat` / `3 Hz` strobe) at rest, honor `prefers-reduced-motion`, keep `--eu-ease-out: cubic-bezier(0.23,1,0.32,1)` (`100–200ms`) crisp without vection, and prefer `data-halation="off"` or subtle glow at rest.

## 1. Ground-Floor Phase Allocation

- **Phase 1 (Make It Real):** Bake in sensory safety (macro motion, zero vection), silence-freeze + `primeFrame`, lifted sapphire blues, coupled hardware/sync anchor preservation, interactive layer hygiene (`pointer-events`), inline layout integration, and real end-to-end wiring for every visible control.
- **Phase 2 (Refine & Optimize Core Pillars):** Strip extra UI sprawl, tune viscous `~1.5–2.0s` audio inertia and transient envelopes, and lock 60fps hot-loop budgets (typed-array LUTs, branchless kernels, zero per-frame allocations or `shadowBlur`).
- **Phase 3 (Upscale & Polish):** Add dynamic quiet-state chiaroscuro, `15–25%` selective focal micro-detail, discrete note-to-motif hits, and bespoke domain copy craft.

## 2. Sensory & TBI / Vestibular Comfort

- **Macro Washes Over Blanket Micro-Textures:** Never carpet full canvases or viewports in high-frequency moving spirals (`8x–28x`), dense moire gratings, `atan2` radial seams, or `360°` peripheral spin vection. Default to broad `1x–2x` liquid/aurora washes and gentle `±12°` breathing (`34s–42s`).
- **Selective `15–25%` Focal Detail Rule:** When intricate patterns (mini-spirals, sacred sub-lattices, fine shimmer) belong in the piece, restrict them to `15–25%` sparse focal zones inside a calm macro field — never everywhere at once.

## 3. Motion & Audio Physics

- **Silence-Freeze & Proportional Quiet Law:** Quiet audio = proportionally slow drift; true silence = `0` movement (complete freeze). Consume only unified audio-scaled delta time (`frame.dt` / `motionScale`) — never drive motion from raw wall clocks (`performance.now()`, `Date.now()`), `dt` fallback floors, or unscaled randomness.
- **Immediate `primeFrame` Guarantee:** Always render a deterministic initial `primeFrame` on mount, resize, preset switch, or camera connect so silent visualizers never look broken or blank at rest.
- **Viscous "Lava-Lamp" Inertia:** Never add raw FFT bands directly into spatial wave phases or hue angles (causes ~15 Hz jitter). Separate fast transient punch (kick/snare attacks) from slow smoothed thermal velocity (`~1.5–2.0s` attack/release) so motion glides into stillness instead of snapping.
- **Discrete Event-to-Motif Routing:** Route musical note/onset hits to discrete architectural motifs (specific logos, glyphs, radial facets) rather than flashing the entire viewport uniformly.

## 4. Perceptual Color, Chiaroscuro & Coupled Anchors

- **Electric-Sapphire Blue Luminance Floor:** Pure Rec.709 royal blue (`7.2%` luminance) turns muddy/dead on dark displays and projectors. Lift dark blues toward electric sapphire with a cyan/green luminance floor or pre-baked palette LUTs.
- **Dynamic Chiaroscuro:** Let quiet states sink into mostly dark velvet voids punctuated by sparse glowing highlights; save full-frame luminance and bloom for musical peaks.
- **Coupled Anchor Audit First:** Before applying global shaders, blend modes, or overlays, inventory any element coupled to physical hardware or external cues (e.g., laser-synced RGB text, projection alignment rings) and mask or preserve its exact color/phase contract.

## 5. 60fps Rig Hygiene & Interactive Layer Integrity

- **Zero Hot-Loop Deopts:** Ban per-entity `ctx.shadowBlur`, per-frame typed-array/object allocations, and branching traps inside `requestAnimationFrame` pixel loops. Pre-bake gradients, sin/palette LUTs, and glow sprites at init/resize.
- **No Invisible Click Traps:** Whenever stacking views in CSS grid (`grid-area: 1 / 1`) or using `hidden="until-found"`, explicitly set `pointer-events: none; visibility: hidden` on inactive layers so hidden panes never intercept deck clicks.
- **Zero Dead Controls:** Never render buttons, camera selectors, or audio tabs before wiring their live handlers and state feedback.
- **Laptop-Band HUD Ribbon Integrity (`1280px–1728px`):** Single-row FUI/HUD control strips with `overflow-x: auto; scrollbar-width: none` silently clip newly added items on laptop viewports while appearing intact at `1920px`. Whenever adding items to a fixed-height HUD bar or tab strip, enforce `0px` horizontal clip (`scrollWidth <= clientWidth`) across `1280px–1728px` via intermediate density compaction (`padding`/`gap`/label tightening), expose an explicit edge-fade or scroll cue below `1280px` whenever `scrollWidth > clientWidth`, and verify at `1366×768` / `1440×900` alongside `1920×1080`.

## 6. Editorial UI Geometry, Density & Intentional Copy

- **Calm at Rest:** Dark editorial high-contrast surfaces at rest; reserve neon/glow states strictly for live reactive interactions, hovers, or audio visualizers.
- **Sharp FUI vs. Capsule CTA Discipline:** Default to Evangelion UI's `0px` sharp-corner FUI geometry whenever possible; reserve `border-radius: 999px` strictly for primary interactive buttons only in existing non-FUI editorial surfaces (e.g., Example Web marketing pages). Render metadata/tags as plain text separated by middots (`·`), and style tabs/filters with clean underline indicators — no pill badge clutter.
- **Inline Integration Over Section Sprawl:** Fold new telemetry, acknowledgements, or metadata cleanly into existing cards/bars instead of inflating layouts with redundant dashboard sections.
- **Intentional Domain Voice:** Replace generic SaaS/ticketing boilerplate (`"RSVP required"`, `"Submit"`, `"Dashboard"`) with domain-authentic language matching the community/product voice.

## 7. Lightweight Mathematical Visuals & `kinetic-telemetry` Asset Pool

- Whenever building **loading bars, gauges, meters, live number readers, voting/consensus trackers, or lightweight mathematical animated fields** across web apps, VJ tools, dashboards, or Godot 4.7 HUDs, load `~/.gemini/config/skills/kinetic-telemetry/SKILL.md` and read only the needed `references/*.md` module.
- Rotate fresh combinations (`helios[LB-xx, GM-xx, NR-xx, VC-xx, HF-xx]`) per surface so interfaces never collapse into the same plain bar or counter.
- Graduate newly invented clean math widgets back into the matching `references/*.md` file under the next sequential ID (dual Web zero-dep + Godot 4.7 `_draw()`/shader card).
