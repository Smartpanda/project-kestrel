# 02 — Gauges & Meters (`GM-01` .. `GM-08`)

All arcs and reticles respect TBI-safe static anchors (no peripheral 360° spin), zero `shadowBlur`, and pre-allocated point buffers.

---

### `GM-01` 270° Vernier Arc Reticle
Classic flight/reactor dial (`135° -> 405°`) with 36 inner graduation ticks and color shift above warning threshold.
- **Math:** `θ(t) = 3π/4 + (3π/2) * clamp(t, 0, 1)`. Major ticks every `i % 6 === 0`.
- **Web (Canvas2D):**
```js
function drawGM01(ctx, cx, cy, r, p) {
  const c = Math.max(0, Math.min(1, p)), s0 = Math.PI * 0.75, sw = Math.PI * 1.5;
  ctx.lineWidth = 4; ctx.strokeStyle = 'rgba(255,255,255,0.10)';
  ctx.beginPath(); ctx.arc(cx, cy, r, s0, s0 + sw); ctx.stroke();
  ctx.strokeStyle = c > 0.85 ? '#ff3300' : '#f59e0b';
  ctx.beginPath(); ctx.arc(cx, cy, r, s0, s0 + sw * c); ctx.stroke();
  for (let i = 0; i <= 36; i++) {
    const t = i / 36, a = s0 + sw * t, m = i % 6 === 0, r1 = r - 7, r2 = r1 - (m ? 7 : 3.5);
    ctx.strokeStyle = t <= c ? '#f59e0b' : 'rgba(255,255,255,0.14)';
    ctx.lineWidth = m ? 1.5 : 1;
    ctx.beginPath(); ctx.moveTo(cx + Math.cos(a) * r1, cy + Math.sin(a) * r1);
    ctx.lineTo(cx + Math.cos(a) * r2, cy + Math.sin(a) * r2); ctx.stroke();
  }
}
```
- **Godot 4.7 (`_draw()`):**
```gdscript
var col := HeliosTelemetry.HYPE_VERMILION if _p > 0.85 else HeliosTelemetry.SOLAR
HeliosTelemetry.draw_vernier_arc(self, size * 0.5, 42.0, _p, deg_to_rad(135.0), deg_to_rad(270.0), 36, col)
```

---

### `GM-02` Segmented LED Peak-Hold Ladder
Vertical/horizontal audio or load meter with gravity-released peak marker (`hold` decays after `0.6s`).
- **Math:** if `v >= peak`: `peak = v; hold = 0.6`; else `hold -= dt; if (hold <= 0) peak = max(v, peak - g * dt)`.
- **Web (JS + Canvas2D):**
```js
function stepGM02(s, v, dt) {
  if (v >= s.peak) { s.peak = v; s.hold = 0.6; }
  else if ((s.hold -= dt) <= 0) s.peak = Math.max(v, s.peak - 0.55 * dt);
  s.v += (v - s.v) * (1 - Math.exp(-18 * dt));
}
function drawGM02(ctx, x, y, w, h, s, N = 16) {
  const sh = (h - 2 * (N - 1)) / N, lit = Math.round(s.v * N), pk = Math.min(N - 1, Math.floor(s.peak * N));
  for (let i = 0; i < N; i++) {
    const sy = y + h - (i + 1) * sh - i * 2;
    const hot = i / N > 0.82 ? '#ff3300' : i / N > 0.62 ? '#ffcc00' : '#5ee39b';
    ctx.fillStyle = (i < lit || i === pk) ? hot : '#181b2a';
    ctx.fillRect(x, sy, w, sh);
  }
}
```
- **Godot 4.7 (`_draw()`):**
```gdscript
var sh: float = (h - 2.0 * float(N - 1)) / float(N)
var lit: int = roundi(_v * float(N))
var pk: int = mini(N - 1, int(floor(_peak * float(N))))
for i in range(N):
	var sy: float = h - float(i + 1) * sh - float(i) * 2.0
	var hot := HeliosTelemetry.HYPE_VERMILION if float(i) / N > 0.82 else (HeliosTelemetry.HYPE_GOLD if float(i) / N > 0.62 else HeliosTelemetry.MINT)
	draw_rect(Rect2(0, sy, w, sh), hot if (i < lit or i == pk) else HeliosTelemetry.CELL)
```

---

### `GM-03` MAGI Tri-Axis Radar Triangle
Three-vertex equilateral polygon (CPU/GPU/IO or Melchior/Balthasar/Casper) mapping `v0, v1, v2` radially.
- **Math:** vertex `k` at angle `a_k = -π/2 + k * 2π/3`, point `C + r * v_k * (cos a_k, sin a_k)`.
- **Web (Canvas2D):**
```js
function drawGM03(ctx, cx, cy, r, vals) {
  const ang = [-Math.PI / 2, Math.PI / 6, Math.PI * 5 / 6];
  ctx.strokeStyle = 'rgba(245,158,11,0.22)'; ctx.beginPath();
  ang.forEach((a, i) => i ? ctx.lineTo(cx + Math.cos(a) * r, cy + Math.sin(a) * r) : ctx.moveTo(cx + Math.cos(a) * r, cy + Math.sin(a) * r));
  ctx.closePath(); ctx.stroke();
  ctx.fillStyle = 'rgba(185,72,255,0.26)'; ctx.strokeStyle = '#b948ff'; ctx.lineWidth = 1.5; ctx.beginPath();
  ang.forEach((a, i) => {
    const rr = r * Math.max(0.05, Math.min(1, vals[i]));
    i ? ctx.lineTo(cx + Math.cos(a) * rr, cy + Math.sin(a) * rr) : ctx.moveTo(cx + Math.cos(a) * rr, cy + Math.sin(a) * rr);
  });
  ctx.closePath(); ctx.fill(); ctx.stroke();
}
```
- **Godot 4.7 (`_draw()`):**
```gdscript
var angs: Array[float] = [-PI * 0.5, PI / 6.0, PI * 5.0 / 6.0]
var outer := PackedVector2Array(); var inner := PackedVector2Array()
for i in range(3):
	var d := Vector2(cos(angs[i]), sin(angs[i]))
	outer.append(c + d * r); inner.append(c + d * (r * clampf(vals[i], 0.05, 1.0)))
outer.append(outer[0])
draw_polyline(outer, HeliosTelemetry.LINE_SOFT, 1.0)
draw_colored_polygon(inner, HeliosTelemetry.UV * Color(1, 1, 1, 0.26))
inner.append(inner[0]); draw_polyline(inner, HeliosTelemetry.UV, 1.5)
```

---

### `GM-04` Horizon Attitude Vernier Tape
Sliding pitch/drift ruler anchored behind a crisp solar crosshair (`±15°` visible window, zero outer spin).
- **Math:** offset `dy = (tickDeg - valueDeg) * pxPerDeg` clipped inside `[-h/2, +h/2]`.
- **Web (Canvas2D):**
```js
function drawGM04(ctx, x, y, w, h, valDeg, pxPerDeg = 4) {
  const cy = y + h * 0.5, lo = Math.floor(valDeg - h / (2 * pxPerDeg)) - 1, hi = Math.ceil(valDeg + h / (2 * pxPerDeg)) + 1;
  ctx.save(); ctx.beginPath(); ctx.rect(x, y, w, h); ctx.clip();
  for (let d = lo; d <= hi; d += 2) {
    const ty = cy - (d - valDeg) * pxPerDeg, maj = d % 10 === 0;
    ctx.fillStyle = maj ? '#f59e0b' : 'rgba(255,255,255,0.22)';
    ctx.fillRect(x + (maj ? 4 : w * 0.35), ty, maj ? w - 8 : w * 0.3, 1);
  }
  ctx.restore();
  ctx.fillStyle = '#00b4cc'; ctx.fillRect(x - 4, cy - 1, w + 8, 2);
}
```
- **Godot 4.7 (`_draw()`):**
```gdscript
# Enable Control.clip_contents = true on node
var cy: float = h * 0.5
var d_start: int = int(floor(_val_deg - cy / px_per_deg)) & ~1
var d_end: int = int(ceil(_val_deg + cy / px_per_deg)) + 2
for d in range(d_start, d_end, 2):
	var ty: float = cy - (float(d) - _val_deg) * px_per_deg
	var maj: bool = (d % 10 == 0)
	draw_line(Vector2(4.0 if maj else w * 0.35, ty), Vector2(w - 4.0 if maj else w * 0.65, ty),
		HeliosTelemetry.SOLAR if maj else HeliosTelemetry.LINE_QUIET, 1.0)
draw_line(Vector2(0, cy), Vector2(w, cy), HeliosTelemetry.HYPE_CYAN, 2.0)
```

---

### `GM-05` Phase-Space Lissajous Sync Scope
2D correlation scope plotting `(sin(a*t + δ), sin(b*t))` for stereo/sync/lock verification inside a sharp reticle box.
- **Math:** `x = cx + R * sin(a * θ + δ)`, `y = cy + R * sin(b * θ)` (when `a=b=1, δ=0` -> tight 45° lock line).
- **Web (Canvas2D):**
```js
function drawGM05(ctx, cx, cy, r, a, b, delta) {
  ctx.strokeStyle = 'rgba(245,158,11,0.18)'; ctx.strokeRect(cx - r, cy - r, r * 2, r * 2);
  ctx.beginPath();
  for (let i = 0; i <= 96; i++) {
    const t = (i / 96) * Math.PI * 2;
    const px = cx + r * 0.85 * Math.sin(a * t + delta), py = cy + r * 0.85 * Math.sin(b * t);
    i ? ctx.lineTo(px, py) : ctx.moveTo(px, py);
  }
  ctx.strokeStyle = '#5ee39b'; ctx.lineWidth = 1.5; ctx.stroke();
}
```
- **Godot 4.7 (`_draw()`):**
```gdscript
var pts := _scope_pts # pre-allocated PackedVector2Array(97)
for i in range(97):
	var t: float = float(i) / 96.0 * TAU
	pts[i] = c + Vector2(sin(_a * t + _delta), sin(_b * t)) * (r * 0.85)
draw_rect(Rect2(c - Vector2(r, r), Vector2(r * 2.0, r * 2.0)), HeliosTelemetry.LINE_SOFT, false, 1.0)
draw_polyline(pts, HeliosTelemetry.MINT, 1.5, true)
```

---

### `GM-06` Offset Deviation Strips
Stacked micro-lanes showing signed error from a vertical zero-datum spine (Eva Telemetry style).
- **Math:** for lane `i`, `dx = clamp(err[i], -1, 1) * (w * 0.48)`, color mint `<0.35`, solar `<0.7`, vermilion `>=0.7`.
- **Web (Canvas2D):**
```js
function drawGM06(ctx, x, y, w, h, errs) {
  const cx = x + w * 0.5, lh = (h - 2 * (errs.length - 1)) / errs.length;
  errs.forEach((e, i) => {
    const c = Math.max(-1, Math.min(1, e)), ly = y + i * (lh + 2), span = c * w * 0.48;
    ctx.fillStyle = '#12141f'; ctx.fillRect(x, ly, w, lh);
    ctx.fillStyle = Math.abs(c) > 0.7 ? '#ff3300' : Math.abs(c) > 0.35 ? '#f59e0b' : '#5ee39b';
    ctx.fillRect(span >= 0 ? cx : cx + span, ly, Math.abs(span), lh);
  });
  ctx.fillStyle = 'rgba(244,245,248,0.6)'; ctx.fillRect(cx - 0.5, y, 1, h);
}
```
- **Godot 4.7 (`_draw()`):**
```gdscript
var cx: float = w * 0.5
var lh: float = (h - 2.0 * float(errs.size() - 1)) / float(maxi(errs.size(), 1))
for i in range(errs.size()):
	var c: float = clampf(errs[i], -1.0, 1.0)
	var ly: float = float(i) * (lh + 2.0)
	var span: float = c * w * 0.48
	var col := HeliosTelemetry.HYPE_VERMILION if absf(c) > 0.7 else (HeliosTelemetry.SOLAR if absf(c) > 0.35 else HeliosTelemetry.MINT)
	draw_rect(Rect2(0, ly, w, lh), HeliosTelemetry.PANEL_ALT)
	draw_rect(Rect2(cx if span >= 0.0 else cx + span, ly, absf(span), lh), col)
draw_line(Vector2(cx, 0), Vector2(cx, h), HeliosTelemetry.TEXT_MAIN * Color(1, 1, 1, 0.6), 1.0)
```

---

### `GM-07` Thermal Hysteresis Ring
Dual-threshold ring with outer live temperature arc and inner latched Schmitt-trigger state arc (`hi = 0.80`, `lo = 0.55`).
- **Math:** `state = v >= hi ? 1 : v <= lo ? 0 : state` — eliminates rapid relay chatter near threshold.
- **Web (Canvas2D):**
```js
function drawGM07(ctx, cx, cy, r, v, tripped) {
  const s0 = -Math.PI * 0.5, sw = Math.PI * 1.999;
  ctx.lineWidth = 4; ctx.strokeStyle = 'rgba(255,255,255,0.08)';
  ctx.beginPath(); ctx.arc(cx, cy, r, s0, s0 + sw); ctx.stroke();
  ctx.strokeStyle = tripped ? '#ff3300' : '#f59e0b';
  ctx.beginPath(); ctx.arc(cx, cy, r, s0, s0 + sw * Math.max(0, Math.min(1, v))); ctx.stroke();
  ctx.lineWidth = 1.5; ctx.strokeStyle = tripped ? 'rgba(255,51,0,0.85)' : 'rgba(94,227,155,0.5)';
  ctx.beginPath(); ctx.arc(cx, cy, r - 8, s0 + sw * 0.55, s0 + sw * 0.80); ctx.stroke();
}
```
- **Godot 4.7 (`_draw()`):**
```gdscript
var col := HeliosTelemetry.HYPE_VERMILION if _tripped else HeliosTelemetry.SOLAR
draw_arc(c, r, -PI * 0.5, -PI * 0.5 + TAU, 64, HeliosTelemetry.LINE_QUIET, 4.0, true)
draw_arc(c, r, -PI * 0.5, -PI * 0.5 + TAU * clampf(_v, 0.0, 1.0), 64, col, 4.0, true)
draw_arc(c, r - 8.0, -PI * 0.5 + TAU * 0.55, -PI * 0.5 + TAU * 0.80, 24,
	HeliosTelemetry.HYPE_VERMILION if _tripped else HeliosTelemetry.MINT, 1.5, true)
```

---

### `GM-08` Spark-Band Envelope Gauge
Ring-buffer rolling min/max envelope behind the live mean trace — exposes jitter without hiding spikes.
- **Math:** per bucket `i`, band spans `[min[i], max[i]]`, crisp polyline traces `avg[i]`.
- **Web (Canvas2D):**
```js
function drawGM08(ctx, x, y, w, h, mins, maxs, avgs) {
  const n = avgs.length, dx = w / Math.max(1, n - 1);
  ctx.fillStyle = 'rgba(0,180,204,0.18)'; ctx.beginPath();
  for (let i = 0; i < n; i++) i ? ctx.lineTo(x + i * dx, y + h * (1 - maxs[i])) : ctx.moveTo(x, y + h * (1 - maxs[i]));
  for (let i = n - 1; i >= 0; i--) ctx.lineTo(x + i * dx, y + h * (1 - mins[i]));
  ctx.closePath(); ctx.fill();
  ctx.strokeStyle = '#00b4cc'; ctx.lineWidth = 1.5; ctx.beginPath();
  for (let i = 0; i < n; i++) i ? ctx.lineTo(x + i * dx, y + h * (1 - avgs[i])) : ctx.moveTo(x, y + h * (1 - avgs[i]));
  ctx.stroke();
}
```
- **Godot 4.7 (`_draw()`):**
```gdscript
var n: int = avgs.size()
var dx: float = w / float(maxi(n - 1, 1))
var poly := PackedVector2Array(); var line := PackedVector2Array()
for i in range(n): poly.append(Vector2(i * dx, h * (1.0 - maxs[i]))); line.append(Vector2(i * dx, h * (1.0 - avgs[i])))
for i in range(n - 1, -1, -1): poly.append(Vector2(i * dx, h * (1.0 - mins[i])))
draw_colored_polygon(poly, HeliosTelemetry.HYPE_CYAN * Color(1, 1, 1, 0.18))
draw_polyline(line, HeliosTelemetry.HYPE_CYAN, 1.5, true)
```
