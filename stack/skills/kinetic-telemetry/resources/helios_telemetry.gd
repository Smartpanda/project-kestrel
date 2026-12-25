class_name HeliosTelemetry
extends RefCounted
## Example Web Helios (Example Web x Evangelion UI x Hype) shared telemetry micro-kernel.
## Zero allocations per draw call; frame-rate-independent exp smoothing; deterministic PRNG.

const VOID := Color("050508")
const PANEL := Color("0b0c12")
const PANEL_ALT := Color("12141f")
const CELL := Color("181b2a")

const TEXT_MAIN := Color("f4f5f8")
const TEXT_MID := Color("9ca3b8")
const TEXT_DIM := Color("5c637a")

const LINE_SOFT := Color(0.9608, 0.6196, 0.0431, 0.22)
const LINE_STRONG := Color(0.9608, 0.6196, 0.0431, 0.48)
const LINE_QUIET := Color(1.0, 1.0, 1.0, 0.10)

const SOLAR := Color("f59e0b")
const SOLAR_HI := Color("fbbf24")
const UV := Color("b948ff")
const HYPE_VERMILION := Color("ff3300")
const HYPE_CYAN := Color("00b4cc")
const HYPE_GOLD := Color("ffcc00")
const MINT := Color("5ee39b")


static func exp_smooth(curr: float, target: float, k: float, dt: float, motion_scale: float = 1.0) -> float:
	if motion_scale <= 0.0:
		return curr
	var clamped_dt: float = clampf(dt, 0.0, 0.05) * motion_scale
	return lerpf(curr, target, 1.0 - exp(-k * clamped_dt))


static func r_hash(a: int, b: int) -> int:
	var h: int = (a * 374761393 + b * 668265263) & 0xffffffff
	h = ((h ^ (h >> 13)) * 1274126177) & 0xffffffff
	return (h ^ (h >> 16)) & 0xffffffff


static func mulberry01(seed_val: int) -> float:
	var t: int = (seed_val + 0x6D2B79F5) & 0xffffffff
	t = ((t ^ (t >> 15)) * (t | 1)) & 0xffffffff
	t = (t ^ (t + (((t ^ (t >> 7)) * (t | 61)) & 0xffffffff))) & 0xffffffff
	var out: int = (t ^ (t >> 14)) & 0xffffffff
	return float(out) / 4294967296.0


static func draw_vernier_bar(
	ci: CanvasItem,
	rect: Rect2,
	norm: float,
	segments: int = 24,
	fill_color: Color = SOLAR,
	empty_color: Color = CELL,
	gap: float = 2.0,
	major_every: int = 6
) -> void:
	var clamped: float = clampf(norm, 0.0, 1.0)
	var count: int = maxi(segments, 1)
	var seg_w: float = (rect.size.x - gap * float(count - 1)) / float(count)
	var lit: int = int(floor(clamped * float(count) + 0.0001))
	var frac: float = clamped * float(count) - float(lit)

	for i in range(count):
		var x: float = rect.position.x + float(i) * (seg_w + gap)
		var is_major: bool = major_every > 0 and (i % major_every == 0)
		var h: float = rect.size.y * (1.0 if is_major else 0.72)
		var y: float = rect.position.y + (rect.size.y - h)
		var seg_rect := Rect2(x, y, seg_w, h)
		if i < lit:
			ci.draw_rect(seg_rect, fill_color)
		elif i == lit and frac > 0.02:
			ci.draw_rect(seg_rect, empty_color)
			var part_rect := Rect2(x, y + h * (1.0 - frac), seg_w, h * frac)
			ci.draw_rect(part_rect, fill_color * Color(1.0, 1.0, 1.0, 0.85))
		else:
			ci.draw_rect(seg_rect, empty_color)
		if is_major:
			ci.draw_line(
				Vector2(x, rect.position.y - 3.0),
				Vector2(x, rect.position.y - 1.0),
				LINE_STRONG,
				1.0
			)


static func draw_vernier_arc(
	ci: CanvasItem,
	center: Vector2,
	radius: float,
	norm: float,
	start_rad: float = deg_to_rad(135.0),
	sweep_rad: float = deg_to_rad(270.0),
	ticks: int = 36,
	active_color: Color = SOLAR,
	track_color: Color = LINE_QUIET,
	thickness: float = 4.0
) -> void:
	var clamped: float = clampf(norm, 0.0, 1.0)
	var end_rad: float = start_rad + sweep_rad
	var active_end: float = start_rad + sweep_rad * clamped
	ci.draw_arc(center, radius, start_rad, end_rad, 64, track_color, thickness, true)
	if clamped > 0.002:
		ci.draw_arc(center, radius, start_rad, active_end, maxi(4, int(64.0 * clamped)), active_color, thickness, true)
	var inner: float = radius - thickness - 3.0
	for i in range(ticks + 1):
		var t: float = float(i) / float(maxi(ticks, 1))
		var a: float = start_rad + sweep_rad * t
		var dir := Vector2(cos(a), sin(a))
		var is_major: bool = (i % 6 == 0)
		var len_px: float = 7.0 if is_major else 3.5
		var col: Color = active_color if t <= clamped else LINE_QUIET
		ci.draw_line(center + dir * inner, center + dir * (inner - len_px), col, 1.5 if is_major else 1.0)


static func draw_hazard_rect(
	ci: CanvasItem,
	rect: Rect2,
	phase_px: float = 0.0,
	stripe_color: Color = SOLAR,
	bg_color: Color = VOID,
	pitch: float = 12.0,
	stripe_w: float = 6.0
) -> void:
	ci.draw_rect(rect, bg_color)
	var h: float = rect.size.y
	var shift: float = fposmod(phase_px, pitch)
	var x: float = -h - pitch + shift
	var max_x: float = rect.size.x + h + pitch
	var pts := PackedVector2Array()
	pts.resize(4)
	while x < max_x:
		var x0: float = x
		var x1: float = x + stripe_w
		var x2: float = x1 + h
		var x3: float = x0 + h
		var cl_l: float = rect.position.x
		var cl_r: float = rect.position.x + rect.size.x
		if cl_l + x2 >= cl_l and cl_l + x0 <= cl_r:
			pts[0] = Vector2(clampf(cl_l + x0, cl_l, cl_r), rect.position.y + h)
			pts[1] = Vector2(clampf(cl_l + x1, cl_l, cl_r), rect.position.y + h)
			pts[2] = Vector2(clampf(cl_l + x2, cl_l, cl_r), rect.position.y)
			pts[3] = Vector2(clampf(cl_l + x3, cl_l, cl_r), rect.position.y)
			ci.draw_colored_polygon(pts, stripe_color)
		x += pitch


static func split_ghost_zero(val: int, width: int = 6) -> Dictionary:
	var sign_str: String = "-" if val < 0 else ""
	var abs_str: String = str(absi(val))
	var pad_len: int = maxi(0, width - abs_str.length())
	return {
		"sign": sign_str,
		"ghost": "0".repeat(pad_len),
		"active": abs_str,
	}
