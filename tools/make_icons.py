#!/usr/bin/env python3
"""Deterministic pure-stdlib PNG icon generator for Project Kestrel PWA.

Writes Helios-palette PNG icons (dark #050508 void, amber #f59e0b / gold #ffcc00
kestrel wing chevron telemetry glyph, cyan #00b4cc reticle core):
  - app/icons/icon-192.png (192x192, any)
  - app/icons/icon-512.png (512x512, any)
  - app/icons/icon-maskable-512.png (512x512, maskable safe-zone padded)
  - app/icons/apple-touch-icon-180.png (180x180)
  - app/icons/kestrel.ico (multi-res PNG-in-ICO: 16, 32, 48, 256)
"""

from __future__ import annotations

import math
import pathlib
import struct
import zlib

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
ICONS_DIR = REPO_ROOT / "app" / "icons"

# Helios palette (:root / body[data-theme="helios"] in app/index.html)
BG_VOID = (0x05, 0x05, 0x08)       # #050508
BG_PANEL = (0x0B, 0x0C, 0x12)      # #0b0c12
AMBER = (0xF5, 0x9E, 0x0B)         # #f59e0b (--eva-frame)
GOLD = (0xFF, 0xCC, 0x00)          # #ffcc00 (--eva-sub)
CYAN = (0x00, 0xB4, 0xCC)          # #00b4cc (--eva-idle)
DONE = (0x5E, 0xE3, 0x9B)          # #5ee39b (--eva-done)


def _clamp01(v: float) -> float:
    if v <= 0.0:
        return 0.0
    if v >= 1.0:
        return 1.0
    return v


def _mix_rgb(
    a: tuple[float, float, float],
    b: tuple[float, float, float],
    t: float,
) -> tuple[float, float, float]:
    t = _clamp01(t)
    return (
        a[0] + (b[0] - a[0]) * t,
        a[1] + (b[1] - a[1]) * t,
        a[2] + (b[2] - a[2]) * t,
    )


def _blend_over(
    dst: tuple[float, float, float],
    src: tuple[int, int, int],
    alpha: float,
) -> tuple[float, float, float]:
    a = _clamp01(alpha)
    if a <= 0.0:
        return dst
    return (
        dst[0] * (1.0 - a) + src[0] * a,
        dst[1] * (1.0 - a) + src[1] * a,
        dst[2] * (1.0 - a) + src[2] * a,
    )


def _sd_segment(px: float, py: float, ax: float, ay: float, bx: float, by: float) -> float:
    pax, pay = px - ax, py - ay
    bax, bay = bx - ax, by - ay
    denom = bax * bax + bay * bay
    h = 0.0 if denom == 0.0 else _clamp01((pax * bax + pay * bay) / denom)
    dx = pax - bax * h
    dy = pay - bay * h
    return math.hypot(dx, dy)


def _point_in_poly(px: float, py: float, pts: list[tuple[float, float]]) -> bool:
    inside = False
    n = len(pts)
    j = n - 1
    for i in range(n):
        xi, yi = pts[i]
        xj, yj = pts[j]
        if ((yi > py) != (yj > py)) and (px < (xj - xi) * (py - yi) / (yj - yi) + xi):
            inside = not inside
        j = i
    return inside


def _sd_poly(px: float, py: float, pts: list[tuple[float, float]]) -> float:
    min_d = 1e9
    n = len(pts)
    for i in range(n):
        ax, ay = pts[i]
        bx, by = pts[(i + 1) % n]
        d = _sd_segment(px, py, ax, ay, bx, by)
        if d < min_d:
            min_d = d
    return -min_d if _point_in_poly(px, py, pts) else min_d


def _sd_box(px: float, py: float, half_w: float, half_h: float) -> float:
    dx = abs(px) - half_w
    dy = abs(py) - half_h
    outside = math.hypot(max(dx, 0.0), max(dy, 0.0))
    inside = min(max(dx, dy), 0.0)
    return outside + inside


def _cov(sd: float, aa: float) -> float:
    return _clamp01(0.5 - sd / aa)


def _render_icon(size: int, *, maskable: bool = False) -> bytes:
    """Render an RGB PNG of the Kestrel telemetry emblem at `size` x `size`."""
    # Scale all glyph geometry around (0, 0) in normalized coords [-1, 1].
    # Maskable safe zone is the inner circle of radius 0.8 (diameter 80%);
    # keep all non-background marks inside radius ~0.62 to stay crisp on any mask.
    s = 0.72 if maskable else 0.90
    aa = 2.0 / size  # 1px anti-aliasing band in normalized space

    # Outer diamond telemetry reticle
    diamond_r = 0.80 * s
    diamond = [
        (0.0, -diamond_r),
        (diamond_r, 0.0),
        (0.0, diamond_r),
        (-diamond_r, 0.0),
    ]

    # Upper swept kestrel wing chevron (pointing up like a hovering windhover)
    wing_outer = [
        (0.0, -0.56 * s),
        (0.60 * s, 0.14 * s),
        (0.42 * s, 0.22 * s),
        (0.0, -0.22 * s),
        (-0.42 * s, 0.22 * s),
        (-0.60 * s, 0.14 * s),
    ]

    # Inner lower secondary telemetry chevron
    wing_inner = [
        (0.0, -0.08 * s),
        (0.32 * s, 0.32 * s),
        (0.18 * s, 0.38 * s),
        (0.0, 0.15 * s),
        (-0.18 * s, 0.38 * s),
        (-0.32 * s, 0.32 * s),
    ]

    # Central tail / needle diamond pip
    core_r = 0.105 * s
    core_cy = -0.31 * s
    core = [
        (0.0, core_cy - core_r),
        (core_r, core_cy),
        (0.0, core_cy + core_r),
        (-core_r, core_cy),
    ]

    # Corner hairline frame brackets (non-maskable icons only)
    frame_half = 0.86
    frame_thick = 0.022
    corner_len = 0.26

    # Background scanline / radial center
    inv_half = 2.0 / size
    raw = bytearray(size * (1 + size * 3))
    pos = 0

    for y in range(size):
        raw[pos] = 0  # PNG filter type 0 (None)
        pos += 1
        py = (y + 0.5) * inv_half - 1.0
        # Subtle static CRT hairline modulation (1px-scale calm texture)
        scan = -1.2 if (y % 4 == 0) else 0.0

        for x in range(size):
            px = (x + 0.5) * inv_half - 1.0
            dist = math.hypot(px, py)

            # Deep space observatory radial glow
            glow = _clamp01(1.0 - dist / 1.15)
            col = _mix_rgb(BG_VOID, BG_PANEL, glow * glow * 0.95)

            # Faint warm amber halo behind glyph
            amber_halo = math.exp(-((dist / (0.68 * s)) ** 2)) * 0.09
            col = _blend_over(col, AMBER, amber_halo)

            # Outer subtle square hairline border (non-maskable only)
            if not maskable:
                sd_border = abs(_sd_box(px, py, frame_half, frame_half)) - 0.010
                col = _blend_over(col, AMBER, _cov(sd_border, aa) * 0.30)
                # Brighter corner L-ticks
                if (abs(px) > frame_half - corner_len) and (abs(py) > frame_half - corner_len):
                    sd_corner = abs(_sd_box(px, py, frame_half, frame_half)) - frame_thick * 0.5
                    col = _blend_over(col, AMBER, _cov(sd_corner, aa) * 0.85)

            # Subtle crosshair tick marks along diamond axes
            sd_tick_top = _sd_segment(px, py, 0.0, -0.88 * s, 0.0, -0.68 * s) - 0.012 * s
            sd_tick_bot = _sd_segment(px, py, 0.0, 0.68 * s, 0.0, 0.88 * s) - 0.012 * s
            sd_tick_l = _sd_segment(px, py, -0.88 * s, 0.0, -0.68 * s, 0.0) - 0.012 * s
            sd_tick_r = _sd_segment(px, py, 0.68 * s, 0.0, 0.88 * s, 0.0) - 0.012 * s
            sd_ticks = min(sd_tick_top, sd_tick_bot, sd_tick_l, sd_tick_r)
            col = _blend_over(col, CYAN, _cov(sd_ticks, aa) * 0.72)

            # Outer diamond reticle outline
            sd_diamond = abs(_sd_poly(px, py, diamond)) - 0.022 * s
            col = _blend_over(col, AMBER, _cov(sd_diamond, aa) * 0.68)

            # Secondary lower telemetry chevron (amber)
            sd_inner = _sd_poly(px, py, wing_inner)
            if sd_inner < aa:
                grad_t = _clamp01((py + 0.1 * s) / (0.5 * s))
                chev_col = (
                    int(AMBER[0] * (1.0 - grad_t * 0.25) + GOLD[0] * (grad_t * 0.25)),
                    int(AMBER[1] * (1.0 - grad_t * 0.25) + GOLD[1] * (grad_t * 0.25)),
                    int(AMBER[2] * (1.0 - grad_t * 0.25) + GOLD[2] * (grad_t * 0.25)),
                )
                col = _blend_over(col, chev_col, _cov(sd_inner, aa) * 0.90)

            # Primary swept kestrel wing chevron (amber -> gold ridge gradient)
            sd_outer = _sd_poly(px, py, wing_outer)
            if sd_outer < aa:
                ridge_t = _clamp01(1.0 - abs(py + 0.15 * s) / (0.45 * s))
                wing_col = (
                    int(AMBER[0] + (GOLD[0] - AMBER[0]) * ridge_t),
                    int(AMBER[1] + (GOLD[1] - AMBER[1]) * ridge_t),
                    int(AMBER[2] + (GOLD[2] - AMBER[2]) * ridge_t),
                )
                col = _blend_over(col, wing_col, _cov(sd_outer, aa))

            # Center telemetry lock pip (signal green/cyan)
            sd_core = _sd_poly(px, py, core)
            if sd_core < aa:
                pip_col = (
                    int(CYAN[0] * 0.4 + DONE[0] * 0.6),
                    int(CYAN[1] * 0.4 + DONE[1] * 0.6),
                    int(CYAN[2] * 0.4 + DONE[2] * 0.6),
                )
                col = _blend_over(col, pip_col, _cov(sd_core, aa))

            r = max(0, min(255, int(round(col[0] + scan))))
            g = max(0, min(255, int(round(col[1] + scan))))
            b = max(0, min(255, int(round(col[2] + scan))))
            raw[pos] = r
            raw[pos + 1] = g
            raw[pos + 2] = b
            pos += 3

    return _encode_png_rgb(size, size, bytes(raw))


def _png_chunk(tag: bytes, data: bytes) -> bytes:
    crc = zlib.crc32(tag + data) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)


def _encode_png_rgb(width: int, height: int, scanlines: bytes) -> bytes:
    sig = b"\x89PNG\r\n\x1a\n"
    # IHDR: width, height, bit depth 8, color type 2 (RGB), compression 0, filter 0, interlace 0
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    idat = zlib.compress(scanlines, level=9)
    return sig + _png_chunk(b"IHDR", ihdr) + _png_chunk(b"IDAT", idat) + _png_chunk(b"IEND", b"")


def _encode_ico(frames: list[tuple[int, bytes]]) -> bytes:
    """Encode PNG payloads into a multi-resolution PNG-in-ICO container."""
    if not frames:
        raise ValueError("ICO requires at least one frame")
    count = len(frames)
    header = struct.pack("<HHH", 0, 1, count)
    entries = bytearray()
    payloads = bytearray()
    offset = 6 + 16 * count
    for size, png_data in frames:
        if size <= 0 or size > 256:
            raise ValueError(f"ICO frame size out of range (1..256): {size}")
        dim_byte = 0 if size == 256 else size
        entries.extend(
            struct.pack(
                "<BBBBHHII",
                dim_byte,
                dim_byte,
                0,
                0,
                1,
                32,
                len(png_data),
                offset,
            )
        )
        payloads.extend(png_data)
        offset += len(png_data)
    return header + bytes(entries) + bytes(payloads)


def main() -> int:
    ICONS_DIR.mkdir(parents=True, exist_ok=True)
    specs = [
        ("icon-192.png", 192, False),
        ("icon-512.png", 512, False),
        ("icon-maskable-512.png", 512, True),
        ("apple-touch-icon-180.png", 180, False),
    ]
    for filename, size, maskable in specs:
        out_path = ICONS_DIR / filename
        data = _render_icon(size, maskable=maskable)
        out_path.write_bytes(data)
        print(f"wrote {out_path.relative_to(REPO_ROOT)} ({size}x{size}, {len(data)} bytes)")

    ico_sizes = (16, 32, 48, 256)
    ico_frames = [(size, _render_icon(size, maskable=False)) for size in ico_sizes]
    ico_data = _encode_ico(ico_frames)
    ico_path = ICONS_DIR / "kestrel.ico"
    ico_path.write_bytes(ico_data)
    sizes_label = ",".join(str(s) for s in ico_sizes)
    print(f"wrote {ico_path.relative_to(REPO_ROOT)} ({sizes_label}, {len(ico_data)} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
