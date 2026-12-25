#!/usr/bin/env python3
"""Deterministic offline WAV conditioning pipeline for Project Kestrel UI SFX & drone beds.

Zero external dependencies (Python 3 stdlib only).
Usage:
    KESTREL_SFX_SRC_DIR=/path/to/raw-sfx python3 tools/prepare-sfx.py --out app/sfx
    python3 tools/prepare-sfx.py --src /path/to/raw-sfx --out app/sfx
    python3 tools/prepare-sfx.py --out app/sfx --check
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import pathlib
import struct
import sys
import wave
from typing import Any

_ENV_SRC = os.environ.get("KESTREL_SFX_SRC_DIR")
DEFAULT_SRC: pathlib.Path | None = pathlib.Path(_ENV_SRC).expanduser() if _ENV_SRC else None
DEFAULT_OUT = pathlib.Path(__file__).resolve().parent.parent / "app" / "sfx"

ONE_SHOT_SPECS: list[dict[str, Any]] = [
    {"slug": "ui-tick", "src": "helios-raw/ui-tick.wav", "target_peak_db": -10.0},
    {"slug": "ui-press", "src": "helios-raw/ui-press.wav", "target_peak_db": -7.5},
    {"slug": "ui-detent", "src": "helios-raw/ui-detent.wav", "target_peak_db": -8.5},
    {"slug": "ui-latch-on", "src": "helios-raw/ui-latch-on.wav", "target_peak_db": -8.0},
    {"slug": "ui-latch-off", "src": "helios-raw/ui-latch-off.wav", "target_peak_db": -8.0},
    {"slug": "state-thinking", "src": "helios-raw/state-thinking.wav", "target_peak_db": -7.5},
    {"slug": "state-executing", "src": "helios-raw/state-executing.wav", "target_peak_db": -6.5},
    {"slug": "state-subagent", "src": "helios-raw/state-subagent.wav", "target_peak_db": -7.0},
]

LOOP_SPECS: list[dict[str, Any]] = [
    {
        "slug": "drone-bed-mid",
        "src": "helios-raw/drone-bed-mid.wav",
        "start_sec": 3.0,
        "end_sec": 12.0,
        "fade_sec": 1.0,
        "target_rms_db": -16.0,
        "peak_ceiling_db": -4.0,
        "fund_min_hz": 45.0,
        "fund_max_hz": 110.0,
    },
    {
        "slug": "drone-bed-sub",
        "src": "helios-raw/drone-bed-sub.wav",
        "start_sec": 0.25,
        "end_sec": 4.40,
        "fade_sec": 0.75,
        "target_rms_db": -15.0,
        "peak_ceiling_db": -4.0,
        "fund_min_hz": 25.0,
        "fund_max_hz": 65.0,
    },
]

SILENCE_DB = -70.0
SILENCE_LIN = 10.0 ** (SILENCE_DB / 20.0)
PRE_ATTACK_MS = 2.0
FADE_IN_MS = 2.5
FADE_OUT_MS = 18.0
MAX_SEAM_DELTA = 0.005
MAX_PEAK_LIN = 0.98
MAX_TOTAL_BYTES = 3 * 1024 * 1024


def db_to_lin(db: float) -> float:
    return 10.0 ** (db / 20.0)


def lin_to_db(val: float) -> float:
    return 20.0 * math.log10(max(val, 1e-12))


def sha256_file(path: pathlib.Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def read_wav_stereo_f(path: pathlib.Path) -> tuple[int, list[float], list[float]]:
    with wave.open(str(path), "rb") as w:
        sr = w.getframerate()
        ch = w.getnchannels()
        sw = w.getsampwidth()
        n = w.getnframes()
        raw = w.readframes(n)
    if ch != 2 or sw != 2:
        raise ValueError(f"{path.name}: expected 16-bit stereo PCM, got {sw*8}-bit {ch}ch")
    samples = struct.unpack(f"<{n * 2}h", raw)
    inv = 1.0 / 32768.0
    left = [samples[i] * inv for i in range(0, n * 2, 2)]
    right = [samples[i + 1] * inv for i in range(0, n * 2, 2)]
    return sr, left, right


def write_wav_stereo_f(path: pathlib.Path, sr: int, left: list[float], right: list[float]) -> tuple[list[int], list[int]]:
    n = len(left)
    packed = bytearray(n * 4)
    ql: list[int] = [0] * n
    qr: list[int] = [0] * n
    pack_into = struct.pack_into
    for i in range(n):
        lv = max(-32767, min(32767, int(round(left[i] * 32768.0))))
        rv = max(-32767, min(32767, int(round(right[i] * 32768.0))))
        ql[i] = lv
        qr[i] = rv
        pack_into("<hh", packed, i * 4, lv, rv)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(packed)
    return ql, qr


def remove_dc(left: list[float], right: list[float]) -> tuple[list[float], list[float]]:
    n = len(left)
    if n == 0:
        return left, right
    mean_l = sum(left) / n
    mean_r = sum(right) / n
    return [x - mean_l for x in left], [x - mean_r for x in right]


def peak_lin(left: list[float], right: list[float]) -> float:
    p = 0.0
    for a, b in zip(left, right):
        aa = abs(a)
        bb = abs(b)
        if aa > p:
            p = aa
        if bb > p:
            p = bb
    return p


def rms_lin(left: list[float], right: list[float]) -> float:
    n = len(left)
    if n == 0:
        return 0.0
    acc = 0.0
    for a, b in zip(left, right):
        acc += a * a + b * b
    return math.sqrt(acc / (2.0 * n))


def apply_half_cosine_fades(
    left: list[float],
    right: list[float],
    sr: int,
    *,
    fade_in_ms: float,
    fade_out_ms: float,
    fade_in_only_if_nonzero: bool = True,
) -> tuple[list[float], list[float]]:
    n = len(left)
    if n == 0:
        return left, right
    out_l = list(left)
    out_r = list(right)

    should_fade_in = (not fade_in_only_if_nonzero) or (max(abs(out_l[0]), abs(out_r[0])) > 1e-4)
    if should_fade_in:
        fin = min(max(1, int(round(sr * fade_in_ms / 1000.0))), max(1, n // 3))
        for i in range(fin):
            g = 0.5 * (1.0 - math.cos(math.pi * i / fin))
            out_l[i] *= g
            out_r[i] *= g

    fout = min(max(1, int(round(sr * fade_out_ms / 1000.0))), max(1, n // 2))
    start = n - fout
    for i in range(fout):
        g = 0.5 * (1.0 + math.cos(math.pi * (i + 1) / fout))
        out_l[start + i] *= g
        out_r[start + i] *= g
    return out_l, out_r


def decimate_2to1_fir(ch: list[float]) -> list[float]:
    n = len(ch)
    if n < 3:
        return ch[::2]
    out_len = n // 2
    out = [0.0] * out_len
    for k in range(out_len):
        idx = k * 2
        prev_s = ch[idx - 1] if idx > 0 else ch[0]
        cur_s = ch[idx]
        next_s = ch[idx + 1] if idx + 1 < n else ch[-1]
        out[k] = 0.25 * prev_s + 0.5 * cur_s + 0.25 * next_s
    return out


def measure_fundamental_hz(
    left: list[float],
    right: list[float],
    sr: int,
    f_min: float,
    f_max: float,
) -> float:
    # Anti-aliased downsample via block averaging (24kHz -> 1.5kHz, factor=16; Nyquist=750Hz >> 110Hz)
    factor = max(1, sr // 1500)
    ds_sr = sr / factor
    n_ds = len(left) // factor
    mono = [0.0] * n_ds
    inv_f = 1.0 / (2.0 * factor)
    for k in range(n_ds):
        base = k * factor
        s = 0.0
        for j in range(factor):
            s += left[base + j] + right[base + j]
        mono[k] = s * inv_f

    # Remove mean and apply Hann window
    mean_m = sum(mono) / max(1, n_ds)
    windowed = [
        (mono[i] - mean_m) * (0.5 - 0.5 * math.cos(2.0 * math.pi * i / max(1, n_ds - 1)))
        for i in range(n_ds)
    ]

    # Fine-step DFT scan (0.25 Hz grid) via Goertzel algorithm
    step = 0.25
    freqs: list[float] = []
    mags: list[float] = []
    f = f_min
    two_pi_over_sr = 2.0 * math.pi / ds_sr
    while f <= f_max + 1e-9:
        omega = two_pi_over_sr * f
        coeff = 2.0 * math.cos(omega)
        s_prev = 0.0
        s_prev2 = 0.0
        for sample in windowed:
            s = sample + coeff * s_prev - s_prev2
            s_prev2 = s_prev
            s_prev = s
        power = s_prev2 * s_prev2 + s_prev * s_prev - coeff * s_prev * s_prev2
        freqs.append(f)
        mags.append(math.sqrt(max(0.0, power)))
        f += step

    peak_idx = max(range(len(mags)), key=lambda i: mags[i])
    peak_hz = freqs[peak_idx]
    if 0 < peak_idx < len(mags) - 1:
        y0 = mags[peak_idx - 1]
        y1 = mags[peak_idx]
        y2 = mags[peak_idx + 1]
        denom = y0 - 2.0 * y1 + y2
        if abs(denom) > 1e-12:
            delta = 0.5 * (y0 - y2) / denom
            delta = max(-0.5, min(0.5, delta))
            peak_hz = freqs[peak_idx] + delta * step
    return round(peak_hz, 3)


def process_one_shot(spec: dict[str, Any], src_dir: pathlib.Path, out_dir: pathlib.Path) -> dict[str, Any]:
    src_path = src_dir / spec["src"]
    sr, left, right = read_wav_stereo_f(src_path)
    n = len(left)

    first = 0
    while first < n and max(abs(left[first]), abs(right[first])) < SILENCE_LIN:
        first += 1
    last = n - 1
    while last > first and max(abs(left[last]), abs(right[last])) < SILENCE_LIN:
        last -= 1

    guard = int(round(sr * PRE_ATTACK_MS / 1000.0))
    trim_start = max(0, first - guard)
    trim_end = min(n, last + 1)

    max_dur = spec.get("max_duration_sec")
    if max_dur is not None:
        max_frames = int(round(sr * float(max_dur)))
        if (trim_end - trim_start) > max_frames:
            trim_end = trim_start + max_frames

    tl = left[trim_start:trim_end]
    tr = right[trim_start:trim_end]
    tl, tr = remove_dc(tl, tr)
    tl, tr = apply_half_cosine_fades(
        tl,
        tr,
        sr,
        fade_in_ms=FADE_IN_MS,
        fade_out_ms=FADE_OUT_MS,
        fade_in_only_if_nonzero=True,
    )

    cur_peak = peak_lin(tl, tr)
    target_peak = db_to_lin(float(spec["target_peak_db"]))
    if cur_peak > 1e-9:
        gain = target_peak / cur_peak
        tl = [x * gain for x in tl]
        tr = [x * gain for x in tr]

    out_name = f"{spec['slug']}.wav"
    out_path = out_dir / out_name
    write_wav_stereo_f(out_path, sr, tl, tr)

    actual_peak = peak_lin(tl, tr)
    actual_rms = rms_lin(tl, tr)
    return {
        "file": out_name,
        "source": spec["src"],
        "sha256": sha256_file(out_path),
        "bytes": out_path.stat().st_size,
        "durationSec": round(len(tl) / sr, 4),
        "sampleRate": sr,
        "channels": 2,
        "peakDb": round(lin_to_db(actual_peak), 2),
        "rmsDb": round(lin_to_db(actual_rms), 2),
        "loop": False,
    }


def process_loop(spec: dict[str, Any], src_dir: pathlib.Path, out_dir: pathlib.Path) -> dict[str, Any]:
    src_path = src_dir / spec["src"]
    sr_in, left_in, right_in = read_wav_stereo_f(src_path)
    if sr_in != 48000:
        raise ValueError(f"{src_path.name}: expected 48kHz source, got {sr_in}Hz")

    left_ds = decimate_2to1_fir(left_in)
    right_ds = decimate_2to1_fir(right_in)
    sr = 24000

    i_start = max(0, int(round(float(spec["start_sec"]) * sr)))
    i_end = min(len(left_ds), int(round(float(spec["end_sec"]) * sr)))
    fade_frames = int(round(float(spec["fade_sec"]) * sr))

    seg_l = left_ds[i_start:i_end]
    seg_r = right_ds[i_start:i_end]
    seg_len = len(seg_l)
    if seg_len <= fade_frames * 2:
        raise ValueError(f"{spec['slug']}: segment too short ({seg_len}) for fade ({fade_frames})")

    out_len = seg_len - fade_frames
    loop_l = [0.0] * out_len
    loop_r = [0.0] * out_len

    # Equal-power circular overlap-add:
    # out[0] = tail[0] (= seg[out_len]), immediately following out[out_len-1] (= seg[out_len-1]).
    # out[fade-1] ~= head[fade-1] (= seg[fade-1]), immediately preceding out[fade] (= seg[fade]).
    for i in range(fade_frames):
        theta = (i / fade_frames) * (math.pi * 0.5)
        w_tail = math.cos(theta)
        w_head = math.sin(theta)
        loop_l[i] = seg_l[out_len + i] * w_tail + seg_l[i] * w_head
        loop_r[i] = seg_r[out_len + i] * w_tail + seg_r[i] * w_head
    for i in range(fade_frames, out_len):
        loop_l[i] = seg_l[i]
        loop_r[i] = seg_r[i]

    loop_l, loop_r = remove_dc(loop_l, loop_r)

    # Rotate circular loop buffer to a deterministic minimum-slope seam (near-zero wrap delta)
    # with a mild preference for low amplitude to avoid initial playback click.
    best_idx = 0
    best_cost = float("inf")
    for k in range(out_len):
        prev_k = (k - 1) % out_len
        jump = max(abs(loop_l[k] - loop_l[prev_k]), abs(loop_r[k] - loop_r[prev_k]))
        amp = max(abs(loop_l[k]), abs(loop_r[k]))
        cost = jump + 0.05 * amp
        if cost < best_cost:
            best_cost = cost
            best_idx = k
    if best_idx:
        loop_l = loop_l[best_idx:] + loop_l[:best_idx]
        loop_r = loop_r[best_idx:] + loop_r[:best_idx]

    cur_rms = rms_lin(loop_l, loop_r)
    target_rms = db_to_lin(float(spec["target_rms_db"]))
    peak_ceiling = db_to_lin(float(spec["peak_ceiling_db"]))
    if cur_rms > 1e-9:
        gain = target_rms / cur_rms
        if peak_lin(loop_l, loop_r) * gain > peak_ceiling:
            gain = peak_ceiling / peak_lin(loop_l, loop_r)
        loop_l = [x * gain for x in loop_l]
        loop_r = [x * gain for x in loop_r]

    fund_hz = measure_fundamental_hz(
        loop_l,
        loop_r,
        sr,
        float(spec["fund_min_hz"]),
        float(spec["fund_max_hz"]),
    )

    out_name = f"{spec['slug']}.wav"
    out_path = out_dir / out_name
    ql, qr = write_wav_stereo_f(out_path, sr, loop_l, loop_r)

    seam_l = abs(ql[0] - ql[-1]) / 32768.0
    seam_r = abs(qr[0] - qr[-1]) / 32768.0
    actual_peak = peak_lin(loop_l, loop_r)
    actual_rms = rms_lin(loop_l, loop_r)

    return {
        "file": out_name,
        "source": spec["src"],
        "sha256": sha256_file(out_path),
        "bytes": out_path.stat().st_size,
        "durationSec": round(out_len / sr, 4),
        "sampleRate": sr,
        "channels": 2,
        "peakDb": round(lin_to_db(actual_peak), 2),
        "rmsDb": round(lin_to_db(actual_rms), 2),
        "loop": True,
        "fundamentalHz": fund_hz,
        "seamDelta": round(max(seam_l, seam_r), 6),
    }


def check_manifest(out_dir: pathlib.Path) -> int:
    manifest_path = out_dir / "manifest.json"
    if not manifest_path.is_file():
        print(f"FAIL: missing manifest at {manifest_path}", file=sys.stderr)
        return 1
    data = json.loads(manifest_path.read_text(encoding="utf-8"))
    assets = data.get("assets", {})
    expected = [s["slug"] for s in ONE_SHOT_SPECS] + [s["slug"] for s in LOOP_SPECS]
    errors: list[str] = []
    total_bytes = 0

    for slug in expected:
        entry = assets.get(slug)
        if not entry:
            errors.append(f"{slug}: missing from manifest")
            continue
        p = out_dir / entry["file"]
        if not p.is_file():
            errors.append(f"{slug}: file missing ({p})")
            continue
        total_bytes += p.stat().st_size
        actual_sha = sha256_file(p)
        if actual_sha != entry.get("sha256"):
            errors.append(f"{slug}: sha256 mismatch")
        sr, fl, fr = read_wav_stereo_f(p)
        if sr != entry.get("sampleRate"):
            errors.append(f"{slug}: sampleRate {sr} != {entry.get('sampleRate')}")
        pk = peak_lin(fl, fr)
        rms = rms_lin(fl, fr)
        if pk >= MAX_PEAK_LIN:
            errors.append(f"{slug}: clipping/ceiling exceeded peak={pk:.4f}")
        if pk <= 0.01 or rms <= 0.0005:
            errors.append(f"{slug}: abnormally quiet peak={pk:.4f} rms={rms:.5f}")
        if entry.get("loop"):
            with wave.open(str(p), "rb") as w:
                n = w.getnframes()
                raw = w.readframes(n)
            s = struct.unpack(f"<{n * 2}h", raw)
            seam_l = abs(s[0] - s[(n - 1) * 2]) / 32768.0
            seam_r = abs(s[1] - s[(n - 1) * 2 + 1]) / 32768.0
            if seam_l >= MAX_SEAM_DELTA or seam_r >= MAX_SEAM_DELTA:
                errors.append(f"{slug}: seam delta too high L={seam_l:.5f} R={seam_r:.5f}")
            hz = entry.get("fundamentalHz")
            if not isinstance(hz, (int, float)) or not (20.0 <= hz <= 150.0):
                errors.append(f"{slug}: invalid fundamentalHz={hz}")

    if total_bytes >= MAX_TOTAL_BYTES:
        errors.append(f"total WAV size {total_bytes} >= {MAX_TOTAL_BYTES} limit")

    if errors:
        for e in errors:
            print(f"FAIL: {e}", file=sys.stderr)
        return 1

    print(
        f"OK: verified {len(expected)} assets, total={total_bytes / (1024*1024):.2f} MB, "
        f"zero clipping, loop seams < {MAX_SEAM_DELTA}"
    )
    return 0


def build(src_dir: pathlib.Path, out_dir: pathlib.Path) -> int:
    if not src_dir.is_dir():
        print(f"FAIL: source directory not found: {src_dir}", file=sys.stderr)
        return 1
    out_dir.mkdir(parents=True, exist_ok=True)
    assets: dict[str, dict[str, Any]] = {}
    for spec in ONE_SHOT_SPECS:
        assets[spec["slug"]] = process_one_shot(spec, src_dir, out_dir)
    for spec in LOOP_SPECS:
        assets[spec["slug"]] = process_loop(spec, src_dir, out_dir)

    total_bytes = sum(a["bytes"] for a in assets.values())
    manifest = {
        "version": 1,
        "assetCount": len(assets),
        "totalBytes": total_bytes,
        "assets": assets,
    }
    manifest_path = out_dir / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")

    print(f"BUILT: {len(assets)} WAVs + manifest.json ({total_bytes / (1024*1024):.2f} MB)")
    for slug, a in assets.items():
        extra = ""
        if a["loop"]:
            extra = f" fund={a['fundamentalHz']:.3f}Hz seam={a['seamDelta']:.6f}"
        print(
            f"  {slug:22s} {a['durationSec']:6.3f}s {a['sampleRate']:5d}Hz "
            f"pk={a['peakDb']:6.2f}dB rms={a['rmsDb']:6.2f}dB{extra}"
        )
    return check_manifest(out_dir)


def main() -> int:
    ap = argparse.ArgumentParser(description="Condition Project Kestrel UI SFX & drone loop beds.")
    ap.add_argument(
        "--src",
        type=pathlib.Path,
        default=DEFAULT_SRC,
        help="Raw SFX source directory (defaults to KESTREL_SFX_SRC_DIR; required when rebuilding).",
    )
    ap.add_argument("--out", type=pathlib.Path, default=DEFAULT_OUT)
    ap.add_argument("--check", action="store_true", help="Verify existing manifest & WAVs without rewriting.")
    args = ap.parse_args()
    if args.check:
        return check_manifest(args.out)
    if args.src is None:
        print("FAIL: --src or KESTREL_SFX_SRC_DIR is required when rebuilding SFX outputs", file=sys.stderr)
        return 1
    return build(args.src.expanduser(), args.out)


if __name__ == "__main__":
    raise SystemExit(main())
