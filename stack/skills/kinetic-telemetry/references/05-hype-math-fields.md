# 05 — Hype Mathematical Fields (`HF-01` .. `HF-07`)

All generative fields honor the **15–25% Selective Focal Well rule**, silence-freeze (`motionScale = 0`), deterministic `primeFrame`, and `<0.4ms/frame` budget. Never flood an entire viewport with spinning high-frequency patterns.

---

### `HF-01` `HSwarm` Dipole Attractor
Compact typed-array particle swarm orbiting two solar/UV dipole attractors with inverse-softened pull and viscous drag.
- **Math:** `a = Σ G * (p_k - x) / (|p_k - x|^2 + ε)`, `v = (v + a * dt) * exp(-damping * dt)`.
- **Web (Canvas2D, zero alloc):**
```js
function stepDrawHF01(ctx, w, h, px, py, vx, vy, dt, t) {
  const ax0 = w * (0.35 + 0.1 * Math.cos(t * 0.3)), ay0 = h * 0.5;
  const ax1 = w * (0.65 - 0.1 * Math.cos(t * 0.3)), ay1 = h * (0.5 + 0.12 * Math.sin(t * 0.4));
  const damp = Math.exp(-1.4 * dt);
  ctx.fillStyle = '#f59e0b';
  for (let i = 0; i < px.length; i++) {
    const dx0 = ax0 - px[i], dy0 = ay0 - py[i], d0 = dx0 * dx0 + dy0 * dy0 + 180;
    const dx1 = ax1 - px[i], dy1 = ay1 - py[i], d1 = dx1 * dx1 + dy1 * dy1 + 180;
    vx[i] = (vx[i] + (dx0 / d0 + dx1 / d1) * 4200 * dt) * damp;
    vy[i] = (vy[i] + (dy0 / d0 + dy1 / d1) * 4200 * dt) * damp;
    px[i] += vx[i] * dt; py[i] += vy[i] * dt;
    ctx.fillRect(px[i] - 1, py[i] - 1, 2, 2);
  }
}
```
- **Godot 4.7 (`_draw()`):**
```gdscript
var damp: float = exp(-1.4 * dt)
for i in range(_px.size()):
	var p := Vector2(_px[i], _py[i])
	var f0 := a0 - p; var f1 := a1 - p
	var acc := (f0 / (f0.length_squared() + 180.0) + f1 / (f1.length_squared() + 180.0)) * 4200.0
	_v[i] = (_v[i] + acc * dt) * damp
	p += _v[i] * dt; _px[i] = p.x; _py[i] = p.y
	draw_rect(Rect2(p - Vector2.ONE, Vector2(2, 2)), HeliosTelemetry.SOLAR if (i & 1) == 0 else HeliosTelemetry.UV)
```

---

### `HF-02` `HMagneticField` Analytic Tangent Needle Grid
Grid of `1px` micro-needles aligned analytically to a 2-pole magnetic dipole field (zero noise sampling).
- **Math:** dipole field `E(p) = Σ q_k * (p - p_k) / (|p - p_k|^2 + r0^2)^{1.5}`, angle `θ = atan2(Ey, Ex)`.
- **Web (Canvas2D):**
```js
function drawHF02(ctx, w, h, cols, rows, p0, p1) {
  ctx.strokeStyle = 'rgba(0,180,204,0.65)'; ctx.lineWidth = 1; ctx.beginPath();
  for (let iy = 0; iy < rows; iy++) {
    const y = (iy + 0.5) * (h / rows);
    for (let ix = 0; ix < cols; ix++) {
      const x = (ix + 0.5) * (w / cols);
      const dx0 = x - p0[0], dy0 = y - p0[1], d0 = Math.pow(dx0 * dx0 + dy0 * dy0 + 900, 1.5);
      const dx1 = x - p1[0], dy1 = y - p1[1], d1 = Math.pow(dx1 * dx1 + dy1 * dy1 + 900, 1.5);
      const ex = dx0 / d0 - dx1 / d1, ey = dy0 / d0 - dy1 / d1, mag = Math.hypot(ex, ey) || 1;
      const hx = (ex / mag) * 6, hy = (ey / mag) * 6;
      ctx.moveTo(x - hx, y - hy); ctx.lineTo(x + hx, y + hy);
    }
  }
  ctx.stroke();
}
```
- **Godot 4.7 (`_draw()`):**
```gdscript
for iy in range(rows):
	var y: float = (float(iy) + 0.5) * (h / float(rows))
	for ix in range(cols):
		var x: float = (float(ix) + 0.5) * (w / float(cols))
		var p := Vector2(x, y)
		var f0 := p - p0; var f1 := p - p1
		var e := f0 / pow(f0.length_squared() + 900.0, 1.5) - f1 / pow(f1.length_squared() + 900.0, 1.5)
		var dir := e.normalized() * 6.0
		draw_line(p - dir, p + dir, HeliosTelemetry.HYPE_CYAN * Color(1, 1, 1, 0.65), 1.0)
```

---

### `HF-03` `HNoiseLoop` Seamless Polar Ring
Closed loop modulated by harmonic polar cosines — guaranteed `C^∞` seamless at `θ = 0 / 2π` with zero `atan2` seam.
- **Math:** `r(θ) = R + A * (0.55*cos(2θ + φ) + 0.30*cos(5θ - 0.7φ) + 0.15*cos(9θ + 1.3φ))`.
- **Web (Canvas2D):**
```js
function drawHF03(ctx, cx, cy, R, A, phi, color = '#b948ff') {
  ctx.beginPath();
  for (let i = 0; i <= 128; i++) {
    const a = (i / 128) * Math.PI * 2;
    const r = R + A * (0.55 * Math.cos(2 * a + phi) + 0.30 * Math.cos(5 * a - 0.7 * phi) + 0.15 * Math.cos(9 * a + 1.3 * phi));
    const px = cx + Math.cos(a) * r, py = cy + Math.sin(a) * r;
    i ? ctx.lineTo(px, py) : ctx.moveTo(px, py);
  }
  ctx.closePath(); ctx.strokeStyle = color; ctx.lineWidth = 1.5; ctx.stroke();
}
```
- **Godot 4.7 (`_draw()`):**
```gdscript
var pts := _ring_pts # pre-allocated PackedVector2Array(129)
for i in range(129):
	var a: float = float(i) / 128.0 * TAU
	var r: float = R + A * (0.55 * cos(2.0 * a + _phi) + 0.30 * cos(5.0 * a - 0.7 * _phi) + 0.15 * cos(9.0 * a + 1.3 * _phi))
	pts[i] = c + Vector2(cos(a), sin(a)) * r
draw_polyline(pts, HeliosTelemetry.UV, 1.5, true)
```

---

### `HF-04` `HOscillator` Multi-Harmonic Ribbon
Three phase-shifted harmonic traces (`solar`, `cyan`, `UV`) framed over calm void for audio/idle focal wells.
- **Math:** `y_k(u) = cy + A * sin(u * f_k * 2π + φ * s_k) * env(u)` with Hanning window `env(u) = 0.5 - 0.5 * cos(2πu)`.
- **Web (Canvas2D):**
```js
function drawHF04(ctx, x, y, w, h, phi) {
  const cy = y + h * 0.5, cols = ['#f59e0b', '#00b4cc', '#b948ff'];
  for (let k = 0; k < 3; k++) {
    ctx.beginPath();
    for (let i = 0; i <= 72; i++) {
      const u = i / 72, env = 0.5 - 0.5 * Math.cos(u * Math.PI * 2);
      const py = cy + Math.sin(u * Math.PI * 2 * (2 + k) + phi * (1 + k * 0.35)) * h * 0.38 * env;
      i ? ctx.lineTo(x + u * w, py) : ctx.moveTo(x, py);
    }
    ctx.strokeStyle = cols[k]; ctx.lineWidth = k === 0 ? 1.5 : 1; ctx.stroke();
  }
}
```
- **Godot 4.7 (`_draw()`):**
```gdscript
var cols: Array[Color] = [HeliosTelemetry.SOLAR, HeliosTelemetry.HYPE_CYAN, HeliosTelemetry.UV]
for k in range(3):
	for i in range(73):
		var u: float = float(i) / 72.0
		var env: float = 0.5 - 0.5 * cos(u * TAU)
		_ribbon_pts[i] = Vector2(u * w, h * 0.5 + sin(u * TAU * float(2 + k) + _phi * (1.0 + float(k) * 0.35)) * h * 0.38 * env)
	draw_polyline(_ribbon_pts, cols[k], 1.5 if k == 0 else 1.0, true)
```

---

### `HF-05` `HAttractor` 24h Cycle Radar
Radial clock-face mapping 24 hourly telemetry samples into a calm closed solar envelope with current-hour needle.
- **Math:** `a_h = -π/2 + (h / 24) * 2π`, `r_h = R_min + (R_max - R_min) * norm[h]`.
- **Web (Canvas2D):**
```js
function drawHF05(ctx, cx, cy, r0, r1, bins24, nowHour) {
  ctx.strokeStyle = 'rgba(255,255,255,0.10)';
  ctx.beginPath(); ctx.arc(cx, cy, r1, 0, Math.PI * 2); ctx.stroke();
  ctx.fillStyle = 'rgba(245,158,11,0.16)'; ctx.strokeStyle = '#f59e0b'; ctx.beginPath();
  for (let h = 0; h < 24; h++) {
    const a = -Math.PI * 0.5 + (h / 24) * Math.PI * 2, r = r0 + (r1 - r0) * bins24[h];
    h ? ctx.lineTo(cx + Math.cos(a) * r, cy + Math.sin(a) * r) : ctx.moveTo(cx + Math.cos(a) * r, cy + Math.sin(a) * r);
  }
  ctx.closePath(); ctx.fill(); ctx.stroke();
  const ah = -Math.PI * 0.5 + (nowHour / 24) * Math.PI * 2;
  ctx.strokeStyle = '#ffcc00'; ctx.beginPath(); ctx.moveTo(cx, cy);
  ctx.lineTo(cx + Math.cos(ah) * r1, cy + Math.sin(ah) * r1); ctx.stroke();
}
```
- **Godot 4.7 (`_draw()`):**
```gdscript
var poly := PackedVector2Array()
for h in range(24):
	var a: float = -PI * 0.5 + (float(h) / 24.0) * TAU
	poly.append(c + Vector2(cos(a), sin(a)) * lerpf(r0, r1, bins24[h]))
draw_arc(c, r1, 0.0, TAU, 64, HeliosTelemetry.LINE_QUIET, 1.0, true)
draw_colored_polygon(poly, HeliosTelemetry.SOLAR * Color(1, 1, 1, 0.16))
poly.append(poly[0]); draw_polyline(poly, HeliosTelemetry.SOLAR, 1.5, true)
var ah: float = -PI * 0.5 + (now_hour / 24.0) * TAU
draw_line(c, c + Vector2(cos(ah), sin(ah)) * r1, HeliosTelemetry.HYPE_GOLD, 1.5)
```

---

### `HF-06` Focal-Well 18% Side Hex Cascade
Sparse honeycomb accent confined to an `18%` edge margin (honors TBI-safe `15–25%` focal detail budget) pulsing strictly on deterministic hash waves.
- **Math:** flat-top hex spacing `dx = 1.5*s`, `dy = sqrt(3)*s`; intensity `I = max(0, sin(phase - ix * 0.5 - iy * 0.35 + h))` where `h = rHash(ix, iy) * 0.0001`.
- **Web (Canvas2D):**
```js
function drawHF06(ctx, x, y, w, h, s, phase) {
  const dx = s * 1.5, dy = s * Math.sqrt(3), cols = Math.ceil(w / dx), rows = Math.ceil(h / dy);
  for (let ix = 0; ix < cols; ix++) {
    for (let iy = 0; iy < rows; iy++) {
      const cx = x + ix * dx, cy = y + iy * dy + (ix & 1 ? dy * 0.5 : 0);
      const pulse = Math.max(0, Math.sin(phase - ix * 0.5 - iy * 0.35 + ((ix * 73 + iy * 151) & 15) * 0.4));
      if (pulse < 0.15) continue;
      ctx.beginPath();
      for (let k = 0; k < 6; k++) { const a = k * Math.PI / 3; k ? ctx.lineTo(cx + Math.cos(a) * s * 0.86, cy + Math.sin(a) * s * 0.86) : ctx.moveTo(cx + Math.cos(a) * s * 0.86, cy + Math.sin(a) * s * 0.86); }
      ctx.closePath(); ctx.strokeStyle = `rgba(245,158,11,${(pulse * 0.45).toFixed(3)})`; ctx.stroke();
    }
  }
}
```
- **Godot 4.7 (`_draw()`):**
```gdscript
var dx: float = s * 1.5; var dy: float = s * 1.73205
var cols: int = int(ceil(w / dx)); var rows: int = int(ceil(h / dy))
for ix in range(cols):
	for iy in range(rows):
		var pulse: float = maxf(0.0, sin(_phase - float(ix) * 0.5 - float(iy) * 0.35 + float((ix * 73 + iy * 151) & 15) * 0.4))
		if pulse < 0.15: continue
		var c := Vector2(float(ix) * dx, float(iy) * dy + (dy * 0.5 if (ix & 1) == 1 else 0.0))
		for k in range(7):
			var a: float = float(k % 6) * (PI / 3.0)
			_hex_pts[k] = c + Vector2(cos(a), sin(a)) * (s * 0.86)
		draw_polyline(_hex_pts, HeliosTelemetry.SOLAR * Color(1, 1, 1, pulse * 0.45), 1.0)
```

---

### `HF-07` `HChladniTriad` Coaxial Nodal Standing-Wave Field
Coaxial counter-rotating 3-fold standing-wave well (`15–25%` focal area); silence-freeze (`dt = 0`), zero `shadowBlur`, zero per-frame alloc.
- **Math:** `u_k(±θ) = (cos(2πk/3 ± θ), sin(2πk/3 ± θ))`, `Ψ(x,y,θ) = ½ Σ_{k=0..2} [cos(κ u_k(+θ)·p) + cos(κ u_k(-θ)·p)]`, `a = -α Ψ ∇Ψ`, `v = (v + a * dt) * exp(-γ * dt)` (freezes when `dt = 0`).
- **Web (Canvas2D, zero alloc):**
```js
function stepDrawHF07(ctx, cx, cy, r, px, py, vx, vy, dt, theta, k = 10, alpha = 0.85, gamma = 3.2) {
  const damp = Math.exp(-gamma * dt), s = 2.0943951;
  const u0x = Math.cos(theta), u0y = Math.sin(theta), u1x = Math.cos(s + theta), u1y = Math.sin(s + theta), u2x = Math.cos(2 * s + theta), u2y = Math.sin(2 * s + theta);
  const v0x = Math.cos(-theta), v0y = Math.sin(-theta), v1x = Math.cos(s - theta), v1y = Math.sin(s - theta), v2x = Math.cos(2 * s - theta), v2y = Math.sin(2 * s - theta);
  for (let i = 0; i < px.length; i++) {
    let x = px[i], y = py[i];
    const p0 = k * (u0x * x + u0y * y), p1 = k * (u1x * x + u1y * y), p2 = k * (u2x * x + u2y * y), q0 = k * (v0x * x + v0y * y), q1 = k * (v1x * x + v1y * y), q2 = k * (v2x * x + v2y * y);
    const psi = 0.5 * (Math.cos(p0) + Math.cos(p1) + Math.cos(p2) + Math.cos(q0) + Math.cos(q1) + Math.cos(q2));
    const gx = -0.5 * k * (Math.sin(p0) * u0x + Math.sin(p1) * u1x + Math.sin(p2) * u2x + Math.sin(q0) * v0x + Math.sin(q1) * v1x + Math.sin(q2) * v2x);
    const gy = -0.5 * k * (Math.sin(p0) * u0y + Math.sin(p1) * u1y + Math.sin(p2) * u2y + Math.sin(q0) * v0y + Math.sin(q1) * v1y + Math.sin(q2) * v2y);
    vx[i] = (vx[i] - alpha * psi * gx * dt) * damp; vy[i] = (vy[i] - alpha * psi * gy * dt) * damp; x += vx[i] * dt; y += vy[i] * dt;
    const d2 = x * x + y * y; if (d2 > 1) { const iv = 1 / Math.sqrt(d2); x *= iv; y *= iv; vx[i] *= -0.4; vy[i] *= -0.4; }
    px[i] = x; py[i] = y; ctx.fillStyle = Math.abs(psi) < 0.12 ? "#ffcc00" : "#f59e0b";
    ctx.fillRect(cx + x * r - 1, cy + y * r - 1, 2, 2);
  }
}
```
- **Godot 4.7 (`_draw()`):**
```gdscript
var damp: float = exp(-gamma * dt)
for k in range(3):
	var a0: float = TAU * float(k) / 3.0; _u[k] = Vector2.from_angle(a0 + theta); _u[k + 3] = Vector2.from_angle(a0 - theta)
for i in range(_px.size()):
	var p := Vector2(_px[i], _py[i]); var v := Vector2(_vx[i], _vy[i]); var psi: float = 0.0; var grad := Vector2.ZERO
	for j in range(6):
		var ph: float = kappa * _u[j].dot(p); psi += 0.5 * cos(ph); grad -= 0.5 * kappa * sin(ph) * _u[j]
	v = (v - alpha * psi * grad * dt) * damp; p += v * dt
	if p.length_squared() > 1.0: p = p.normalized(); v *= -0.4
	_px[i] = p.x; _py[i] = p.y; _vx[i] = v.x; _vy[i] = v.y
	draw_rect(Rect2(center + p * radius - Vector2.ONE, Vector2(2, 2)), HeliosTelemetry.HYPE_GOLD if absf(psi) < 0.12 else HeliosTelemetry.SOLAR * Color(1, 1, 1, 0.55))
```
