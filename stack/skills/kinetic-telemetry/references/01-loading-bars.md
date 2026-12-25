# 01 — Loading Bars & Charge Rails (`LB-01` .. `LB-08`)

Shared kernel invariants: `dt = Math.min(rawDt, 0.05) * motionScale` (Godot: `clampf(delta, 0.0, 0.05) * motion_scale`), `0px` sharp corners, zero `shadowBlur`, zero per-frame allocations.

---

### `LB-01` Vernier Segmented Charge
Discrete bar cells with taller major ticks every 6 segments and a vertical sub-pixel fill on the active frontier cell.
- **Math:** `lit = Math.floor(p * N)`, `frac = p * N - lit`, major height `H` when `i % 6 === 0` else `0.72 * H`.
- **Web (Canvas2D):**
```js
function drawLB01(ctx, x, y, w, h, p, N = 24, gap = 2) {
  const sw = (w - gap * (N - 1)) / N;
  const f = Math.max(0, Math.min(1, p)) * N, lit = Math.floor(f), frac = f - lit;
  for (let i = 0; i < N; i++) {
    const sx = x + i * (sw + gap), sh = i % 6 === 0 ? h : h * 0.72, sy = y + h - sh;
    ctx.fillStyle = i < lit ? '#f59e0b' : '#181b2a';
    ctx.fillRect(sx, sy, sw, sh);
    if (i === lit && frac > 0.02) {
      ctx.fillStyle = '#fbbf24';
      ctx.fillRect(sx, sy + sh * (1 - frac), sw, sh * frac);
    }
    if (i % 6 === 0) { ctx.fillStyle = 'rgba(245,158,11,0.48)'; ctx.fillRect(sx, y - 3, 1, 2); }
  }
}
```
- **Godot 4.7 (`_draw()`):**
```gdscript
HeliosTelemetry.draw_vernier_bar(self, Rect2(8, 8, 260, 14), _progress, 24, HeliosTelemetry.SOLAR)
```

---

### `LB-02` Eva Chevron Hazard Shutter
Clipped `-45deg` Evangelion stripe bar driven by cumulative audio-scaled phase (freezes cleanly at silence).
- **Math:** `phase = (phase + v * dt * motionScale) % pitch`, width `w * clamp(p, 0, 1)`.
- **Web (CSS):**
```css
.lb02 { height: 12px; background: var(--hl-cell); border: 1px solid var(--hl-line-soft); overflow: hidden; }
.lb02 > i {
  display: block; height: 100%; width: calc(var(--p, 0) * 100%);
  background: repeating-linear-gradient(-45deg, var(--hl-solar) 0 6px, var(--hl-void) 6px 12px);
  background-position: var(--shift, 0px) 0;
  transition: width 160ms var(--hl-ease);
}
```
- **Godot 4.7 (`_draw()`):**
```gdscript
_phase = fposmod(_phase + 38.0 * clampf(delta, 0.0, 0.05) * motion_scale, 12.0)
HeliosTelemetry.draw_hazard_rect(self, Rect2(8, 8, 260.0 * clampf(_p, 0.0, 1.0), 12), _phase)
```

---

### `LB-03` Dual-Velocity Ghost Trail
Fast foreground bar (`k=14`) plus slow decaying amber/UV ghost trail (`k=2.6`) showing surge or drain delta.
- **Math:** `fast += (t - fast) * (1 - e^{-14 dt})`, `slow += (t - slow) * (1 - e^{-2.6 dt})`.
- **Web (JS + Canvas2D):**
```js
function stepLB03(s, target, dt) {
  s.fast += (target - s.fast) * (1 - Math.exp(-14 * dt));
  s.slow += (target - s.slow) * (1 - Math.exp(-2.6 * dt));
}
function drawLB03(ctx, x, y, w, h, s) {
  ctx.fillStyle = '#181b2a'; ctx.fillRect(x, y, w, h);
  const lo = Math.min(s.fast, s.slow), hi = Math.max(s.fast, s.slow);
  ctx.fillStyle = s.fast < s.slow ? 'rgba(255,51,0,0.45)' : 'rgba(185,72,255,0.45)';
  ctx.fillRect(x + lo * w, y, (hi - lo) * w, h);
  ctx.fillStyle = '#f59e0b'; ctx.fillRect(x, y, s.fast * w, h);
}
```
- **Godot 4.7 (`_draw()`):**
```gdscript
_fast = HeliosTelemetry.exp_smooth(_fast, target, 14.0, delta, motion_scale)
_slow = HeliosTelemetry.exp_smooth(_slow, target, 2.6, delta, motion_scale)
draw_rect(Rect2(0, 0, w, h), HeliosTelemetry.CELL)
var trail_col := HeliosTelemetry.HYPE_VERMILION if _fast < _slow else HeliosTelemetry.UV
draw_rect(Rect2(minf(_fast, _slow) * w, 0, absf(_fast - _slow) * w, h), trail_col * Color(1, 1, 1, 0.45))
draw_rect(Rect2(0, 0, _fast * w, h), HeliosTelemetry.SOLAR)
```

---

### `LB-04` Harmonic Standing-Wave Carrier
Horizontal carrier modulated by two standing modes `sin(k1*u)*sin(phase) + 0.45*sin(k2*u)*cos(0.7*phase)` inside progress width.
- **Math:** `y(u) = cy + amp * (sin(π*u*4)*sin(φ) + 0.45*sin(π*u*9)*cos(0.7*φ)) * (0.25 + 0.75*p)`.
- **Web (Canvas2D):**
```js
function drawLB04(ctx, x, y, w, h, p, phase) {
  const cy = y + h * 0.5, activeW = w * Math.max(0, Math.min(1, p)), amp = h * 0.42;
  ctx.fillStyle = 'rgba(245,158,11,0.18)'; ctx.fillRect(x, cy, w, 1);
  ctx.beginPath();
  for (let i = 0; i <= 64; i++) {
    const u = i / 64, px = x + u * activeW;
    const py = cy + amp * (Math.sin(u * Math.PI * 4) * Math.sin(phase) + 0.45 * Math.sin(u * Math.PI * 9) * Math.cos(phase * 0.7));
    i ? ctx.lineTo(px, py) : ctx.moveTo(px, py);
  }
  ctx.strokeStyle = '#00b4cc'; ctx.lineWidth = 1.5; ctx.stroke();
}
```
- **Godot 4.7 (`_draw()`):**
```gdscript
var pts := _wave_pts # pre-allocated PackedVector2Array(65)
var aw: float = w * clampf(_p, 0.0, 1.0)
for i in range(65):
	var u: float = float(i) / 64.0
	var dy: float = h * 0.42 * (sin(u * PI * 4.0) * sin(_phase) + 0.45 * sin(u * PI * 9.0) * cos(_phase * 0.7))
	pts[i] = Vector2(u * aw, h * 0.5 + dy)
draw_polyline(pts, HeliosTelemetry.HYPE_CYAN, 1.5, true)
```

---

### `LB-05` Stage-Gate Telemetry Rail
Multi-phase pipeline rail (`S` discrete nodes) with chamfered active fill and deterministic completion ticks.
- **Math:** active stage `k = floor(p * S)`, local intra-stage fraction `r = p * S - k`.
- **Web (HTML/CSS):**
```html
<div class="lb05" style="display:grid;grid-template-columns:repeat(5,1fr);gap:3px">
  <span data-state="done"></span><span data-state="done"></span>
  <span data-state="active" style="--r:0.64"></span><span></span><span></span>
</div>
```
```css
.lb05 > span { height: 8px; background: var(--hl-cell); border: 1px solid var(--hl-line-quiet); position: relative; }
.lb05 > [data-state="done"] { background: var(--hl-mint); border-color: var(--hl-mint); }
.lb05 > [data-state="active"]::after { content:""; position:absolute; inset:0; width:calc(var(--r)*100%); background:var(--hl-solar); }
```
- **Godot 4.7 (`_draw()`):**
```gdscript
var gw: float = (w - gap * float(stages - 1)) / float(stages)
var f: float = clampf(_p, 0.0, 1.0) * float(stages)
for i in range(stages):
	var r := Rect2(float(i) * (gw + gap), 0.0, gw, h)
	draw_rect(r, HeliosTelemetry.MINT if i < int(f) else HeliosTelemetry.CELL)
	if i == int(f):
		draw_rect(Rect2(r.position, Vector2(gw * (f - float(i)), h)), HeliosTelemetry.SOLAR)
```

---

### `LB-06` Bit-Matrix Block Allocator
Deterministic `mulberry32` scatter fill across a `C × R` memory-style grid so loading feels like hardware allocation.
- **Math:** cell `i` illuminates when `rank[i] < floor(p * C * R)` using precomputed Fisher-Yates permutation.
- **Web (Canvas2D):**
```js
function makeLB06Order(n, seed = 42) {
  let s = seed >>> 0; const a = Array.from({ length: n }, (_, i) => i);
  for (let i = n - 1; i > 0; i--) {
    s = (s + 0x6D2B79F5) >>> 0;
    let t = Math.imul(s ^ (s >>> 15), s | 1); t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    const j = (((t ^ (t >>> 14)) >>> 0) / 4294967296 * (i + 1)) | 0;
    [a[i], a[j]] = [a[j], a[i]];
  }
  return a;
}
function drawLB06(ctx, x, y, cw, ch, gap, cols, rows, p, order) {
  const cut = Math.floor(Math.max(0, Math.min(1, p)) * cols * rows);
  for (let k = 0; k < order.length; k++) {
    const idx = order[k], cx = x + (idx % cols) * (cw + gap), cy = y + ((idx / cols) | 0) * (ch + gap);
    ctx.fillStyle = k < cut ? (k > cut - 4 ? '#fbbf24' : '#f59e0b') : '#181b2a';
    ctx.fillRect(cx, cy, cw, ch);
  }
}
```
- **Godot 4.7 (`_draw()`):**
```gdscript
var cut: int = int(floor(clampf(_p, 0.0, 1.0) * float(_order.size())))
for k in range(_order.size()):
	var idx: int = _order[k]
	var pos := Vector2(float(idx % cols) * (cw + gap), float(idx / cols) * (ch + gap))
	draw_rect(Rect2(pos, Vector2(cw, ch)), HeliosTelemetry.SOLAR if k < cut else HeliosTelemetry.CELL)
```

---

### `LB-07` Bipolar Center-Zero Load
Bidirectional load/error rail expanding left (`v < 0`, lifted cyan) or right (`v > 0`, vermilion/solar) from dead center.
- **Math:** `clamped = clamp(v, -1, 1)`, `cx = x + w * 0.5`, `span = clamped * w * 0.5`.
- **Web (Canvas2D):**
```js
function drawLB07(ctx, x, y, w, h, v) {
  const c = Math.max(-1, Math.min(1, v)), cx = x + w * 0.5, span = c * w * 0.5;
  ctx.fillStyle = '#181b2a'; ctx.fillRect(x, y, w, h);
  ctx.fillStyle = c >= 0 ? (c > 0.75 ? '#ff3300' : '#f59e0b') : '#00b4cc';
  ctx.fillRect(span >= 0 ? cx : cx + span, y, Math.abs(span), h);
  ctx.fillStyle = '#f4f5f8'; ctx.fillRect(cx - 0.5, y - 3, 1, h + 6);
}
```
- **Godot 4.7 (`_draw()`):**
```gdscript
var c: float = clampf(_val, -1.0, 1.0)
var cx: float = w * 0.5
var span: float = c * cx
draw_rect(Rect2(0, 0, w, h), HeliosTelemetry.CELL)
var col := (HeliosTelemetry.HYPE_VERMILION if c > 0.75 else HeliosTelemetry.SOLAR) if c >= 0.0 else HeliosTelemetry.HYPE_CYAN
draw_rect(Rect2(cx if span >= 0.0 else cx + span, 0, absf(span), h), col)
draw_line(Vector2(cx, -3), Vector2(cx, h + 3), HeliosTelemetry.TEXT_MAIN, 1.0)
```

---

### `LB-08` Perimeter Hairline Frame Loader
Traces a panel's exact rectangular border clockwise with zero extra chrome — ideal for silent card boot/sync states.
- **Math:** perimeter `L = 2 * (W + H)`, `stroke-dashoffset = L * (1 - p)` (SVG) or 4-segment walk in Godot.
- **Web (SVG):**
```html
<svg viewBox="0 0 240 64" width="100%" height="64" aria-hidden="true">
  <rect x="0.5" y="0.5" width="239" height="63" fill="none" stroke="rgba(255,255,255,0.10)"/>
  <rect x="0.5" y="0.5" width="239" height="63" fill="none" stroke="#f59e0b" stroke-width="1.5"
        pathLength="1000" stroke-dasharray="1000" stroke-dashoffset="320"/>
</svg>
```
- **Godot 4.7 (`_draw()`):**
```gdscript
var rem: float = clampf(_p, 0.0, 1.0) * 2.0 * (w + h)
var corners: Array[Vector2] = [Vector2.ZERO, Vector2(w, 0), Vector2(w, h), Vector2(0, h), Vector2.ZERO]
draw_rect(Rect2(0, 0, w, h), HeliosTelemetry.LINE_QUIET, false, 1.0)
for i in range(4):
	if rem <= 0.0: break
	var seg: Vector2 = corners[i + 1] - corners[i]
	var len_s: float = seg.length()
	var t: float = minf(rem / len_s, 1.0)
	draw_line(corners[i], corners[i] + seg * t, HeliosTelemetry.SOLAR, 1.5)
	rem -= len_s
```
