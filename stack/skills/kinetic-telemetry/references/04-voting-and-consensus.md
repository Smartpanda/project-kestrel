# 04 — Voting & Consensus Trackers (`VC-01` .. `VC-07`)

Zero-dependency opinion, quorum, and ranking widgets styled for Example Web Helios ops decks and live crowd/node voting.

---

### `VC-01` Bipolar Tug-of-War Fulcrum Bar
Opposing tallies (`for` vs `against`) fighting over a sliding 50% fulcrum marker with exact margin delta.
- **Math:** `ratio = a / max(a + b, 1)`, smoothed via exp-lerp `k=10`. Dead-heat sits on the center notch.
- **Web (Canvas2D):**
```js
function drawVC01(ctx, x, y, w, h, a, b) {
  const r = a / Math.max(1, a + b), split = x + r * w;
  ctx.fillStyle = '#5ee39b'; ctx.fillRect(x, y, Math.max(0, split - x - 1), h);
  ctx.fillStyle = '#ff3300'; ctx.fillRect(split + 1, y, Math.max(0, x + w - split - 1), h);
  ctx.fillStyle = '#f4f5f8'; ctx.fillRect(x + w * 0.5 - 0.5, y - 4, 1, h + 8);
  ctx.fillStyle = '#fbbf24'; ctx.fillRect(split - 1, y - 2, 2, h + 4);
}
```
- **Godot 4.7 (`_draw()`):**
```gdscript
var r: float = _a / maxf(_a + _b, 1.0)
var sx: float = r * w
draw_rect(Rect2(0, 0, maxf(sx - 1.0, 0.0), h), HeliosTelemetry.MINT)
draw_rect(Rect2(sx + 1.0, 0, maxf(w - sx - 1.0, 0.0), h), HeliosTelemetry.HYPE_VERMILION)
draw_line(Vector2(w * 0.5, -4), Vector2(w * 0.5, h + 4), HeliosTelemetry.TEXT_MAIN, 1.0)
draw_rect(Rect2(sx - 1.0, -2, 2.0, h + 4.0), HeliosTelemetry.SOLAR_HI)
```

---

### `VC-02` MAGI 3-Node Consensus Triad
Evangelion-inspired 3-node vote block (`APPROVE` mint, `REJECT` vermilion, `ABSTAIN` dim); majority border flips automatically.
- **Math:** `yes >= 2 -> APPROVED`, `no >= 2 -> DENIED`, else `SPLIT`.
- **Web (Canvas2D):**
```js
function drawVC02(ctx, cx, cy, r, states) {
  // states: [1=approve, -1=reject, 0=abstain] x 3
  const yes = states.filter(s => s === 1).length, no = states.filter(s => s === -1).length;
  const col = s => s === 1 ? '#5ee39b' : s === -1 ? '#ff3300' : '#181b2a';
  const offs = [[0, -r * 0.72], [-r * 0.72, r * 0.45], [r * 0.72, r * 0.45]];
  ctx.strokeStyle = yes >= 2 ? '#5ee39b' : no >= 2 ? '#ff3300' : 'rgba(245,158,11,0.35)';
  ctx.lineWidth = 1.5; ctx.strokeRect(cx - r * 1.15, cy - r * 1.15, r * 2.3, r * 2.3);
  offs.forEach(([ox, oy], i) => {
    ctx.fillStyle = col(states[i]); ctx.fillRect(cx + ox - r * 0.34, cy + oy - r * 0.24, r * 0.68, r * 0.48);
  });
}
```
- **Godot 4.7 (`_draw()`):**
```gdscript
var yes: int = states.count(1); var no: int = states.count(-1)
var rim := HeliosTelemetry.MINT if yes >= 2 else (HeliosTelemetry.HYPE_VERMILION if no >= 2 else HeliosTelemetry.LINE_SOFT)
draw_rect(Rect2(c - Vector2(r, r) * 1.15, Vector2(r, r) * 2.3), rim, false, 1.5)
var offs: Array[Vector2] = [Vector2(0, -r * 0.72), Vector2(-r * 0.72, r * 0.45), Vector2(r * 0.72, r * 0.45)]
for i in range(3):
	var col := HeliosTelemetry.MINT if states[i] == 1 else (HeliosTelemetry.HYPE_VERMILION if states[i] == -1 else HeliosTelemetry.CELL)
	draw_rect(Rect2(c + offs[i] - Vector2(r * 0.34, r * 0.24), Vector2(r * 0.68, r * 0.48)), col)
```

---

### `VC-03` Spring-FLIP Ranked Horse-Race Bars
Re-orders competing options smoothly via damped Y-position interpolation without DOM thrashing or layout reflow.
- **Math:** sort indices by score desc; each item's `y` tracks `rank * rowStride` with `expSmooth(k=12)`.
- **Web (JS):**
```js
function stepVC03(items, dt, stride = 28) {
  const ranked = [...items].sort((a, b) => b.score - a.score);
  const maxS = Math.max(1, ranked[0]?.score || 1);
  ranked.forEach((it, rank) => {
    it.y += (rank * stride - it.y) * (1 - Math.exp(-12 * dt));
    it.w += (it.score / maxS - it.w) * (1 - Math.exp(-12 * dt));
    it.el.style.transform = `translate3d(0, ${it.y}px, 0)`;
    it.bar.style.transform = `scaleX(${it.w})`;
  });
}
```
- **Godot 4.7 (`_draw()`):**
```gdscript
_ranked_idx.sort_custom(func(a, b): return _scores[a] > _scores[b])
var max_s: float = maxf(_scores[_ranked_idx[0]], 1.0)
for rank in range(_ranked_idx.size()):
	var id: int = _ranked_idx[rank]
	_ys[id] = HeliosTelemetry.exp_smooth(_ys[id], float(rank) * stride, 12.0, delta, motion_scale)
	_ws[id] = HeliosTelemetry.exp_smooth(_ws[id], _scores[id] / max_s, 12.0, delta, motion_scale)
	draw_rect(Rect2(0, _ys[id], w * _ws[id], stride - 6.0), HeliosTelemetry.SOLAR if rank == 0 else HeliosTelemetry.HYPE_CYAN)
```

---

### `VC-04` Quorum Threshold Gate Ring
Progress ring with an explicit radial notch at the quorum fraction `q` (e.g., `0.67`); locks mint once met.
- **Math:** `met = (votes / eligible) >= q`, angle `a_q = -π/2 + 2π * q`.
- **Web (Canvas2D):**
```js
function drawVC04(ctx, cx, cy, r, votes, eligible, q = 0.67) {
  const p = Math.max(0, Math.min(1, votes / Math.max(1, eligible))), met = p >= q, s0 = -Math.PI * 0.5;
  ctx.lineWidth = 4; ctx.strokeStyle = 'rgba(255,255,255,0.10)';
  ctx.beginPath(); ctx.arc(cx, cy, r, 0, Math.PI * 2); ctx.stroke();
  ctx.strokeStyle = met ? '#5ee39b' : '#f59e0b';
  ctx.beginPath(); ctx.arc(cx, cy, r, s0, s0 + Math.PI * 2 * p); ctx.stroke();
  const aq = s0 + Math.PI * 2 * q;
  ctx.strokeStyle = '#f4f5f8'; ctx.lineWidth = 2;
  ctx.beginPath(); ctx.moveTo(cx + Math.cos(aq) * (r - 6), cy + Math.sin(aq) * (r - 6));
  ctx.lineTo(cx + Math.cos(aq) * (r + 6), cy + Math.sin(aq) * (r + 6)); ctx.stroke();
}
```
- **Godot 4.7 (`_draw()`):**
```gdscript
var p: float = clampf(float(votes) / maxf(float(eligible), 1.0), 0.0, 1.0)
var aq: float = -PI * 0.5 + TAU * q
draw_arc(c, r, 0.0, TAU, 64, HeliosTelemetry.LINE_QUIET, 4.0, true)
draw_arc(c, r, -PI * 0.5, -PI * 0.5 + TAU * p, 64, HeliosTelemetry.MINT if p >= q else HeliosTelemetry.SOLAR, 4.0, true)
var d := Vector2(cos(aq), sin(aq))
draw_line(c + d * (r - 6.0), c + d * (r + 6.0), HeliosTelemetry.TEXT_MAIN, 2.0)
```

---

### `VC-05` Live Vote Impulse Ticker
Scrolling vertical-bar sparkline emitting one mint (`+1`) or vermilion (`-1`) impulse per incoming vote event.
- **Math:** ring buffer of length `N`; newest pulse enters at `head`, older amplitudes decay by `0.985^age`.
- **Web (Canvas2D):**
```js
function drawVC05(ctx, x, y, w, h, pulses) {
  const cy = y + h * 0.5, bw = Math.max(2, w / pulses.length - 1);
  ctx.fillStyle = 'rgba(255,255,255,0.12)'; ctx.fillRect(x, cy, w, 1);
  pulses.forEach((v, i) => {
    const bh = Math.min(1, Math.abs(v)) * (h * 0.45);
    ctx.fillStyle = v >= 0 ? '#5ee39b' : '#ff3300';
    ctx.fillRect(x + i * (w / pulses.length), v >= 0 ? cy - bh : cy + 1, bw, bh);
  });
}
```
- **Godot 4.7 (`_draw()`):**
```gdscript
var cy: float = h * 0.5
var step_x: float = w / float(maxi(pulses.size(), 1))
draw_line(Vector2(0, cy), Vector2(w, cy), HeliosTelemetry.LINE_QUIET, 1.0)
for i in range(pulses.size()):
	var v: float = pulses[i]
	var bh: float = minf(absf(v), 1.0) * (h * 0.45)
	draw_rect(Rect2(i * step_x, cy - bh if v >= 0.0 else cy + 1.0, maxf(step_x - 1.0, 1.0), bh),
		HeliosTelemetry.MINT if v >= 0.0 else HeliosTelemetry.HYPE_VERMILION)
```

---

### `VC-06` Stacked Proportional Distribution Strip
Single crisp horizontal ribbon dividing 100% across `K` categories with `1px` void seams and zero pill clutter.
- **Math:** `w_k = (val_k / sum(val)) * totalW`.
- **Web (Canvas2D):**
```js
function drawVC06(ctx, x, y, w, h, parts, colors = ['#f59e0b', '#00b4cc', '#b948ff', '#5ee39b']) {
  const sum = Math.max(1e-6, parts.reduce((a, b) => a + b, 0)); let cur = x;
  parts.forEach((v, i) => {
    const pw = (v / sum) * w;
    ctx.fillStyle = colors[i % colors.length];
    ctx.fillRect(cur, y, Math.max(0, pw - 1), h);
    cur += pw;
  });
}
```
- **Godot 4.7 (`_draw()`):**
```gdscript
var total: float = 0.0
for v in parts: total += v
total = maxf(total, 0.0001)
var cur: float = 0.0
for i in range(parts.size()):
	var pw: float = (parts[i] / total) * w
	draw_rect(Rect2(cur, 0, maxf(pw - 1.0, 0.0), h), colors[i % colors.size()])
	cur += pw
```

---

### `VC-07` Conviction Headcount-vs-Weight Meter
Dual paired horizontal rails comparing raw voter count share (top, cyan) vs stake/weight share (bottom, UV/solar) to expose whale skew.
- **Math:** `skew = abs(weightShare - headShare)`. Highlight gap when `skew > 0.2`.
- **Web (Canvas2D):**
```js
function drawVC07(ctx, x, y, w, h, headShare, weightShare) {
  const hh = (h - 3) * 0.5, skew = Math.abs(weightShare - headShare);
  ctx.fillStyle = '#181b2a'; ctx.fillRect(x, y, w, hh); ctx.fillRect(x, y + hh + 3, w, hh);
  ctx.fillStyle = '#00b4cc'; ctx.fillRect(x, y, w * Math.max(0, Math.min(1, headShare)), hh);
  ctx.fillStyle = skew > 0.2 ? '#ff3300' : '#b948ff';
  ctx.fillRect(x, y + hh + 3, w * Math.max(0, Math.min(1, weightShare)), hh);
}
```
- **Godot 4.7 (`_draw()`):**
```gdscript
var hh: float = (h - 3.0) * 0.5
var skew: float = absf(weight_share - head_share)
draw_rect(Rect2(0, 0, w, hh), HeliosTelemetry.CELL)
draw_rect(Rect2(0, hh + 3.0, w, hh), HeliosTelemetry.CELL)
draw_rect(Rect2(0, 0, w * clampf(head_share, 0.0, 1.0), hh), HeliosTelemetry.HYPE_CYAN)
draw_rect(Rect2(0, hh + 3.0, w * clampf(weight_share, 0.0, 1.0), hh),
	HeliosTelemetry.HYPE_VERMILION if skew > 0.2 else HeliosTelemetry.UV)
```
