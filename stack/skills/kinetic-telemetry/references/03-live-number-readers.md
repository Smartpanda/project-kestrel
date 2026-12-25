# 03 — Live Number Readers (`NR-01` .. `NR-07`)

Always apply `font-variant-numeric: tabular-nums` (Web) or a monospace font with `zero`/fixed advance (Godot 4.7) so digits never jitter horizontally.

---

### `NR-01` Odometer Split-Digit Drum
Vertical scrolling digit strip per column (`0..9`) driven by CSS `translate3d` or clipped Godot `Label` offset.
- **Math:** digit `d = (floor(v / 10^k)) % 10`, column offset `y = -d * lineHeight`.
- **Web (JS + CSS):**
```css
.nr01 { display: inline-flex; font-family: var(--hl-font-mono); font-variant-numeric: tabular-nums; overflow: hidden; height: 1.2em; line-height: 1.2em; }
.nr01 > span { display: flex; flex-direction: column; transition: transform 180ms var(--hl-ease); will-change: transform; }
```
```js
function updateNR01(cols, val) {
  const s = String(Math.round(val)).padStart(cols.length, '0');
  cols.forEach((el, i) => { el.style.transform = `translate3d(0, ${-Number(s[i]) * 1.2}em, 0)`; });
}
```
- **Godot 4.7 (`_draw()`):**
```gdscript
# clip_contents = true; each column lerps float digit smoothly
for col_i in range(_digits.size()):
	var d_val: float = _digits[col_i] # exp-smoothed toward target digit 0..9
	var base: int = int(floor(d_val))
	var frac: float = d_val - float(base)
	var x: float = float(col_i) * cell_w
	draw_string(font, Vector2(x, lh * (1.0 - frac)), str(base % 10), HORIZONTAL_ALIGNMENT_LEFT, -1, font_size, HeliosTelemetry.TEXT_MAIN)
	draw_string(font, Vector2(x, lh * (2.0 - frac)), str((base + 1) % 10), HORIZONTAL_ALIGNMENT_LEFT, -1, font_size, HeliosTelemetry.TEXT_MAIN)
```

---

### `NR-02` Hex-Scramble Lock Readout
Brief deterministic glyph decode (`rHash`) left-to-right on discrete value change, locking within `180ms`.
- **Math:** lock threshold `lockIdx = floor(progress * len)`. Unsettled indices pick `HEX[rHash(i, frame) & 15]`.
- **Web (JS):**
```js
const HEX = '0123456789ABCDEF';
const rHash = (a, b) => { let h = Math.imul(a * 374761393 + b * 668265263, 1); h = Math.imul(h ^ (h >>> 13), 1274126177); return (h ^ (h >>> 16)) >>> 0; };
function formatNR02(target, prog, step) {
  const lock = Math.floor(Math.max(0, Math.min(1, prog)) * target.length);
  let out = '';
  for (let i = 0; i < target.length; i++) out += i < lock || target[i] === '.' ? target[i] : HEX[rHash(i, step) & 15];
  return out;
}
```
- **Godot 4.7 (`GDScript`):**
```gdscript
const HEX := "0123456789ABCDEF"
static func format_scramble(target: String, prog: float, step: int) -> String:
	var lock: int = int(floor(clampf(prog, 0.0, 1.0) * float(target.length())))
	var out: String = ""
	for i in range(target.length()):
		out += target[i] if (i < lock or target[i] == ".") else HEX[HeliosTelemetry.r_hash(i, step) & 15]
	return out
```

---

### `NR-03` Exp-Lerp Counter + `Δ/s` Derivative Pill
Smooth value counter paired with its smoothed first derivative (`dV/dt`) for velocity perception.
- **Math:** `dv = (target - prevTarget) / max(dt, 0.016)`, `rate = expSmooth(rate, dv, 4.0, dt)`.
- **Web (JS):**
```js
function stepNR03(s, target, dt) {
  const dv = (target - s.lastTarget) / Math.max(dt, 0.016);
  s.lastTarget = target;
  s.val += (target - s.val) * (1 - Math.exp(-10 * dt));
  s.rate += (dv - s.rate) * (1 - Math.exp(-4 * dt));
  const sign = s.rate >= 0 ? '+' : '';
  return { text: s.val.toFixed(1), delta: `${sign}${s.rate.toFixed(1)}/s`, up: s.rate >= 0 };
}
```
- **Godot 4.7 (`GDScript`):**
```gdscript
var dv: float = (target - _last_target) / maxf(delta, 0.016)
_last_target = target
_val = HeliosTelemetry.exp_smooth(_val, target, 10.0, delta, motion_scale)
_rate = HeliosTelemetry.exp_smooth(_rate, dv, 4.0, delta, motion_scale)
label_val.text = "%.1f" % _val
label_rate.text = "%+.1f/s" % _rate
label_rate.modulate = HeliosTelemetry.MINT if _rate >= 0.0 else HeliosTelemetry.HYPE_VERMILION
```

---

### `NR-04` Ghost-Zero Fixed Register
Pads leading zeros in `--hl-text-dim` (`000482`) so register width never shifts across orders of magnitude.
- **Math:** `pad = max(0, width - str(abs(val)).length())`.
- **Web (JS + HTML):**
```js
function renderNR04(el, val, width = 6) {
  const neg = val < 0 ? '-' : '', s = String(Math.abs(Math.round(val)));
  const ghost = '0'.repeat(Math.max(0, width - s.length()));
  el.innerHTML = `<span class="hl-num">${neg}<span style="color:var(--hl-text-dim)">${ghost}</span>${s}</span>`;
}
```
- **Godot 4.7 (`_draw()`):**
```gdscript
var p: Dictionary = HeliosTelemetry.split_ghost_zero(_val, 6)
var x: float = 0.0
var prefix: String = p["sign"] + p["ghost"]
draw_string(font, Vector2(x, baseline), prefix, HORIZONTAL_ALIGNMENT_LEFT, -1, fs, HeliosTelemetry.TEXT_DIM)
x += font.get_string_size(prefix, HORIZONTAL_ALIGNMENT_LEFT, -1, fs).x
draw_string(font, Vector2(x, baseline), p["active"], HORIZONTAL_ALIGNMENT_LEFT, -1, fs, HeliosTelemetry.TEXT_MAIN)
```

---

### `NR-05` Threshold-Cross Tick-Flash Register
Fires a single 160ms border/ink impulse strictly on upward or downward edge crossing (`prev < T <= curr`), zero strobe at rest.
- **Math:** `edge = (prev < T && curr >= T) ? 1 : (prev > T && curr <= T) ? -1 : 0`; `flash = max(0, flash - dt / 0.16)`.
- **Web (JS):**
```js
function stepNR05(s, curr, threshold, dt) {
  if (s.prev < threshold && curr >= threshold) s.flash = 1.0;
  else if (s.prev > threshold && curr <= threshold) s.flash = -1.0;
  s.prev = curr;
  s.flash = Math.sign(s.flash) * Math.max(0, Math.abs(s.flash) - dt / 0.16);
  const a = Math.abs(s.flash);
  return s.flash > 0 ? `rgba(255,51,0,${a})` : `rgba(94,227,155,${a})`;
}
```
- **Godot 4.7 (`GDScript`):**
```gdscript
if _prev < threshold and curr >= threshold: _flash = 1.0
elif _prev > threshold and curr <= threshold: _flash = -1.0
_prev = curr
_flash = signf(_flash) * maxf(0.0, absf(_flash) - delta / 0.16)
var col := HeliosTelemetry.HYPE_VERMILION if _flash > 0.0 else HeliosTelemetry.MINT
panel_style.border_color = HeliosTelemetry.LINE_SOFT.lerp(col, absf(_flash))
```

---

### `NR-06` SI Auto-Ranging Mantissa/Unit Split
Splits large numbers into a prominent mantissa (`14.2`) and muted SI unit (`K`, `M`, `G`, `T`) with 1000-base hysteresis.
- **Math:** `tier = min(4, floor(log10(max(1, |v|)) / 3))`, `mantissa = v / 10^(3*tier)`.
- **Multi-decade smoothing:** When smoothing values spanning >2 SI decades (`µ..M`), apply `expSmooth` in `log10` exponent space (`logV = expSmooth(logV, log10(target), k, dt); v = 10^logV`) with Schmitt hysteresis (`1050` up / `0.85` down) rather than linear space so downward sweeps never stall in upper decades.
- **Web (JS):**
```js
const SI = ['', 'K', 'M', 'G', 'T'];
function formatNR06(val, baseUnit = 'B') {
  const a = Math.abs(val);
  const tier = a >= 1 ? Math.min(4, Math.floor(Math.log10(a) / 3)) : 0;
  const m = val / Math.pow(1000, tier);
  return { mantissa: tier === 0 ? m.toFixed(0) : m.toFixed(1), unit: `${SI[tier]}${baseUnit}` };
}
```
- **Godot 4.7 (`GDScript`):**
```gdscript
const SI: Array[String] = ["", "K", "M", "G", "T"]
static func format_si(val: float, base_unit: String = "B") -> Dictionary:
	var a: float = absf(val)
	var tier: int = mini(4, int(floor(log(a) / log(1000.0)))) if a >= 1.0 else 0
	var m: float = val / pow(1000.0, float(tier))
	return {"mantissa": ("%.0f" % m) if tier == 0 else ("%.1f" % m), "unit": SI[tier] + base_unit}
```

---

### `NR-07` Min/Nominal/Max Tri-Register
Compact 3-column bracket reading live value against session min/max bounds with a 1px position marker underneath.
- **Math:** `pos = clamp((curr - lo) / max(hi - lo, 1e-6), 0, 1)`.
- **Web (HTML/CSS):**
```html
<div class="nr07 hl-num" style="display:grid;grid-template-columns:1fr auto 1fr;gap:6px;align-items:baseline">
  <span style="color:var(--hl-text-dim);font-size:11px">LO 12.4</span>
  <strong style="font-size:20px;color:var(--hl-solar)">18.7</strong>
  <span style="color:var(--hl-text-dim);font-size:11px;text-align:right">HI 24.0</span>
  <span style="grid-column:1/-1;height:2px;background:var(--hl-cell);position:relative">
    <i style="position:absolute;top:-2px;left:54%;width:2px;height:6px;background:var(--hl-solar)"></i>
  </span>
</div>
```
- **Godot 4.7 (`_draw()`):**
```gdscript
var pos: float = clampf((curr - lo) / maxf(hi - lo, 0.0001), 0.0, 1.0)
draw_rect(Rect2(0, y_rail, w, 2.0), HeliosTelemetry.CELL)
draw_rect(Rect2(pos * w - 1.0, y_rail - 2.0, 2.0, 6.0), HeliosTelemetry.SOLAR)
draw_string(font, Vector2(0, y_txt), "LO %.1f" % lo, HORIZONTAL_ALIGNMENT_LEFT, -1, 11, HeliosTelemetry.TEXT_DIM)
draw_string(font, Vector2(0, y_txt), "%.1f" % curr, HORIZONTAL_ALIGNMENT_CENTER, w, 16, HeliosTelemetry.SOLAR)
draw_string(font, Vector2(0, y_txt), "HI %.1f" % hi, HORIZONTAL_ALIGNMENT_RIGHT, w, 11, HeliosTelemetry.TEXT_DIM)
```
