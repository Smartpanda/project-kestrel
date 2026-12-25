"""Transcript telemetry, protobuf metadata, and monthly-rotated calibration ledger.

Imports pure predicates and constants from hooks.lib.policy_gates (acyclic DAG).
"""

from __future__ import annotations

import contextlib
import fcntl
import json
import os
import re
import sqlite3
import statistics
import sys
import tempfile
from collections import deque
from datetime import datetime, timezone
from itertools import pairwise
from pathlib import Path
from typing import Any

from hooks.lib.policy_gates import (
    _FORKED_SWARM_RE,
    _SUBAGENT_110K_GATED_TOOLS,
    _SWARM_BOARD_TOOLS,
    CIRCUIT_BREAKERS,
    FORKED_SWARM_MSG_RE,
    NONZERO_EXIT_RE,
    SWARM_WORKER_TAG_RE,
    _coerce_nonneg_int,
    _is_neon_model,
    _is_neon_target,
    _is_true_plan_spike,
    _main_lock_threshold,
    _normalize_read_range,
    _normalize_tool_call,
    classify_flight_tier,
    classify_media_read_bloat,
    compute_main_clean_ceiling,
    decode_arg_str,
    grade_band_v2,
    is_intentional_neon_squadron,
    is_scratch_or_state_path,
    is_skill_or_doc_read,
    normalize_tool_path,
    score_task_flight_v2,
)
from hooks.lib.policy_gates import IMAGE_EXT_RE as IMAGE_EXT_RE
from hooks.lib.policy_gates import VIDEO_EXT_RE as VIDEO_EXT_RE

# ---------------------------------------------------------------------------
# Constants & Formatting
# ---------------------------------------------------------------------------

DEFAULT_LEDGER_PATH = Path(
    os.path.expanduser(
        "~/.gemini/config/plugins/execution-director/data/context_calibration_ledger.jsonl"
    )
)
_DEFAULT_LEDGER_PATH = DEFAULT_LEDGER_PATH

POSSIBLE_ROOTS = [
    os.path.expanduser("~/.gemini/antigravity"),
    os.path.expanduser("~/.gemini/antigravity"),
    os.path.expanduser("~/.gemini/antigravity-cli"),
]

TRANSCRIPT_GLOB = os.path.expanduser(
    "~/.gemini/antigravity*/brain/*/.system_generated/logs/transcript.jsonl"
)

SPARK_CHARS = "▁▂▃▄▅▆▇█"
MAX_FULL_READ_BYTES = 512 * 1024
HEAD_READ_BYTES = 8 * 1024
TAIL_READ_BYTES = 256 * 1024
_CONV_ID_RE = re.compile(r'"conversationId"\s*:\s*"([^"]+)"')


def _resolve_ledger_path(ledger_path: Path | None = None) -> Path:
    if ledger_path is not None:
        return Path(ledger_path)
    return Path(os.environ.get("AGY_FLIGHT_LEDGER_PATH", str(DEFAULT_LEDGER_PATH)))


def parse_iso_ts(ts_str: Any) -> float | None:
    if not ts_str or not isinstance(ts_str, str):
        return None
    s = ts_str.strip()
    if not s:
        return None
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    except ValueError:
        return None


_parse_iso_ts = parse_iso_ts


def fmt_tokens(n: int | float) -> str:
    if n >= 1_000_000_000:
        return f"{n / 1_000_000_000:.2f}B"
    if n >= 1_000_000:
        return f"{n / 1_000_000:.1f}M"
    if n >= 1_000:
        return f"{n / 1_000:.1f}k"
    return str(n)


def _percentile(sorted_vals: list[float | int], q: float) -> float:
    if not sorted_vals:
        return 0.0
    if len(sorted_vals) == 1:
        return float(sorted_vals[0])
    pos = q * (len(sorted_vals) - 1)
    lo = int(pos)
    hi = min(len(sorted_vals) - 1, lo + 1)
    frac = pos - lo
    return sorted_vals[lo] * (1.0 - frac) + sorted_vals[hi] * frac


# ---------------------------------------------------------------------------
# Protobuf & SQLite Metadata
# ---------------------------------------------------------------------------

def pb_varint(buf: bytes, idx: int) -> tuple[int, int]:
    res = shift = 0
    while idx < len(buf):
        b = buf[idx]
        idx += 1
        res |= (b & 0x7F) << shift
        shift += 7
        if not (b & 0x80):
            return res, idx
    raise ValueError("truncated varint")


def pb_fields(buf: bytes) -> dict[int, list[Any]]:
    out: dict[int, list[Any]] = {}
    idx = 0
    n = len(buf)
    while idx < n:
        key = shift = 0
        while idx < n:
            b = buf[idx]
            idx += 1
            key |= (b & 0x7F) << shift
            if not (b & 0x80):
                break
            shift += 7
        else:
            raise ValueError("truncated varint")
        field, wire = key >> 3, key & 7
        if wire == 0:
            val = shift = 0
            while idx < n:
                b = buf[idx]
                idx += 1
                val |= (b & 0x7F) << shift
                if not (b & 0x80):
                    break
                shift += 7
            else:
                raise ValueError("truncated varint")
        elif wire == 2:
            length = shift = 0
            while idx < n:
                b = buf[idx]
                idx += 1
                length |= (b & 0x7F) << shift
                if not (b & 0x80):
                    break
                shift += 7
            else:
                raise ValueError("truncated varint")
            if idx + length > n:
                raise ValueError("truncated length-delimited field")
            val = buf[idx : idx + length]
            idx += length
        elif wire == 1:
            if idx + 8 > n:
                raise ValueError("truncated fixed64 field")
            val = buf[idx : idx + 8]
            idx += 8
        elif wire == 5:
            if idx + 4 > n:
                raise ValueError("truncated fixed32 field")
            val = buf[idx : idx + 4]
            idx += 4
        else:
            break
        lst = out.get(field)
        if lst is None:
            out[field] = [val]
        else:
            lst.append(val)
    return out


_pb_varint = pb_varint
_pb_fields = pb_fields
_varint = pb_varint
pb = pb_fields


def lookup_model_from_db(transcript_path: Path, conv_id: str = "") -> str:
    """Best-effort read-only lookup of model name from sibling conversations/<id>.db."""
    try:
        cid = conv_id or transcript_path.parents[2].name
        root = transcript_path.parents[4]
        db_path = root / "conversations" / f"{cid}.db"
        if not db_path.exists():
            return ""
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=1)
        try:
            row = conn.execute(
                "SELECT data FROM gen_metadata ORDER BY idx LIMIT 1"
            ).fetchone()
        finally:
            conn.close()
        if not row:
            return ""
        top = pb_fields(row[0])
        meta = pb_fields(top[1][0])
        raw_model = meta.get(19, [b""])[0]
        if isinstance(raw_model, (bytes, bytearray)):
            return raw_model.decode("utf-8", errors="replace")
    except (OSError, sqlite3.Error, KeyError, IndexError, ValueError, TypeError) as exc:
        if os.environ.get("AGY_HOOK_DEBUG") == "1":
            sys.stderr.write(f"[telemetry] lookup_model_from_db failed: {type(exc).__name__}: {exc}\n")
        return ""
    return ""


def get_titles(roots: list[str] | None = None) -> dict[str, str]:
    roots = POSSIBLE_ROOTS if roots is None else roots
    titles: dict[str, str] = {}
    for r in roots:
        db_path = os.path.join(r, "conversation_summaries.db")
        if os.path.exists(db_path):
            try:
                c = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=1)
                try:
                    for cid, title in c.execute(
                        "select conversation_id, title from conversation_summaries"
                    ):
                        if cid not in titles:
                            titles[cid] = title
                finally:
                    c.close()
            except (OSError, sqlite3.Error) as exc:
                if os.environ.get("AGY_HOOK_DEBUG") == "1":
                    sys.stderr.write(f"[telemetry] get_titles failed: {type(exc).__name__}: {exc}\n")
    return titles


# ---------------------------------------------------------------------------
# Transcript & Flight Parsers
# ---------------------------------------------------------------------------

def _has_forked_swarm_worker_marker(text: str) -> bool:
    if not text or not isinstance(text, str):
        return False
    if "<swarm_worker>" in text and SWARM_WORKER_TAG_RE.search(text):
        return True
    return (
        "[Message]" in text
        and "sender=coordinator" in text
        and bool(FORKED_SWARM_MSG_RE.search(text))
    )


def _tail_has_forked_swarm_system_message(tail: str) -> bool:
    if not tail:
        return False
    for raw_line in tail.splitlines():
        s = raw_line.strip()
        if not s:
            continue
        try:
            entry = json.loads(s)
        except json.JSONDecodeError:
            # First line after tail seek may be a mid-line / mid-UTF-8 fragment.
            continue
        if (
            isinstance(entry, dict)
            and entry.get("type") == "SYSTEM_MESSAGE"
            and isinstance(entry.get("content"), str)
            and _has_forked_swarm_worker_marker(entry["content"])
        ):
            return True
    return False


def detect_is_subagent(
    transcript_path: str | Path, tail_read_bytes: int = TAIL_READ_BYTES
) -> bool:
    if not transcript_path:
        return False
    tp = Path(transcript_path)
    if not tp.exists():
        return False
    try:
        with tp.open("rb") as fh:
            head = fh.read(HEAD_READ_BYTES).decode("utf-8", errors="replace")
            first_is_user: bool | None = None
            for raw_line in head.splitlines():
                line = raw_line.strip()
                if not line:
                    continue
                first = json.loads(line)
                first_is_user = first.get("type") == "USER_INPUT"
                break
            if first_is_user is None:
                return False
            if not first_is_user:
                return True
            fh.seek(0, os.SEEK_END)
            size = fh.tell()
            tail_n = max(0, int(tail_read_bytes))
            if size > tail_n:
                fh.seek(-tail_n, os.SEEK_END)
            else:
                fh.seek(0, os.SEEK_SET)
            tail = fh.read().decode("utf-8", errors="replace")
            return _tail_has_forked_swarm_system_message(tail)
    except (OSError, json.JSONDecodeError):
        return False


def _peek_live_transcript_state(
    transcript_path: str | Path,
    prev_plan_anchor: int = -1,
) -> tuple[bool, int | None, bool, int, int, bool, bool]:
    """O(1) head+tail peek returning live ctx, checkpoint step, and plan-mode signals."""
    is_sub = detect_is_subagent(transcript_path)
    if not transcript_path:
        return is_sub, None, False, -1, -1, False, False
    tp = Path(transcript_path)
    if not tp.exists():
        return is_sub, None, False, -1, -1, False, False
    try:
        with tp.open("rb") as fh:
            fh.seek(0, os.SEEK_END)
            size = fh.tell()
            offset = max(0, size - TAIL_READ_BYTES)
            fh.seek(offset, os.SEEK_SET)
            raw = fh.read()
        if offset > 0:
            raw = raw.split(b"\n", 1)[1] if b"\n" in raw else b""
        lines = raw.decode("utf-8", errors="replace").splitlines()
    except OSError:
        return is_sub, None, False, -1, -1, False, False

    latest_ctx: int | None = None
    trailing_cp = False
    latest_cp_step = -1
    tail_plan_anchor = -1
    anchor_pos = 0
    parsed_entries: list[tuple[int, dict[str, Any]]] = []
    entry_idx = 0
    for raw_line in lines:
        line = raw_line.strip()
        if not line:
            continue
        try:
            entry = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(entry, dict):
            continue
        raw_step = entry.get("step_index")
        step_idx = (
            raw_step
            if isinstance(raw_step, int) and not isinstance(raw_step, bool)
            else entry_idx
        )
        entry_idx += 1
        parsed_entries.append((step_idx, entry))
        etype = entry.get("type")
        content = entry.get("content")
        content_str = content if isinstance(content, str) else ""
        content_lower = content_str.lower()

        if etype == "USER_INPUT" or (
            etype != "GENERIC" and "[plan review" in content_lower
        ):
            tail_plan_anchor = step_idx
            anchor_pos = len(parsed_entries) - 1

        if etype == "CHECKPOINT":
            trailing_cp = True
            latest_ctx = 0
            if isinstance(raw_step, int) and not isinstance(raw_step, bool):
                latest_cp_step = raw_step
        elif etype == "PLANNER_RESPONSE":
            ctx = (entry.get("input_tokens") or 0) + (
                entry.get("cache_read_tokens") or 0
            )
            if ctx > 0:
                latest_ctx = ctx
                trailing_cp = False

    effective_anchor = (
        tail_plan_anchor if tail_plan_anchor >= 0 else max(0, prev_plan_anchor)
    )
    active_orchestrator_plan = False
    saw_exit_since_anchor = False
    scan_slice = parsed_entries[anchor_pos:] if tail_plan_anchor >= 0 else parsed_entries
    for step_idx, entry in scan_slice:
        if tail_plan_anchor < 0 and step_idx < effective_anchor:
            continue
        etype = entry.get("type")
        content = entry.get("content")
        content_str = content if isinstance(content, str) else ""
        if etype == "PLANNER_RESPONSE":
            model_str = str(entry.get("model") or "").strip().lower()
            if model_str:
                active_orchestrator_plan = "orchestrator" in model_str
        tool_calls = entry.get("tool_calls") or []
        if any(
            isinstance(tc, dict) and tc.get("name") == "exit_plan_mode"
            for tc in tool_calls
        ) or "Plan mode is off" in content_str:
            saw_exit_since_anchor = True

    return (
        is_sub,
        latest_ctx,
        trailing_cp,
        latest_cp_step,
        tail_plan_anchor,
        active_orchestrator_plan,
        saw_exit_since_anchor,
    )


def peek_live_transcript(
    transcript_path: str | Path,
) -> tuple[bool, int | None, bool, int]:
    """O(1) head+tail peek returning (is_subagent, latest_ctx, trailing_checkpoint, latest_cp_step)."""
    is_sub, latest_ctx, trailing_cp, latest_cp_step, _, _, _ = (
        _peek_live_transcript_state(transcript_path)
    )
    return is_sub, latest_ctx, trailing_cp, latest_cp_step


def _peek_latest_model(transcript_path: str | Path) -> str:
    try:
        p = Path(transcript_path)
        size = p.stat().st_size
        with p.open("rb") as fh:
            if size > TAIL_READ_BYTES:
                fh.seek(-TAIL_READ_BYTES, os.SEEK_END)
                fh.readline()
            raw_lines = fh.read().decode("utf-8", errors="replace").splitlines()
        for raw_line in reversed(raw_lines):
            line = raw_line.strip()
            if not line:
                continue
            try:
                entry = json.loads(line)
            except json.JSONDecodeError:
                continue
            m = str(entry.get("model") or "").strip()
            if m:
                return m
    except OSError:
        pass
    return ""


def build_sparkline(ctxs: list[int], peak_ctx: int) -> str:
    if not ctxs:
        return ""
    denom = max(120_000, peak_ctx)
    n = len(ctxs)
    if n <= 16:
        sampled = ctxs
    else:
        sampled = []
        for i in range(16):
            lo = (i * n) // 16
            hi = max(lo + 1, ((i + 1) * n) // 16)
            sampled.append(max(ctxs[lo:hi]))
    chars = []
    for val in sampled:
        idx = min(
            len(SPARK_CHARS) - 1,
            max(0, int((val / denom) * (len(SPARK_CHARS) - 0.001))),
        )
        chars.append(SPARK_CHARS[idx])
    return "".join(chars)


def compute_slopes(ctxs: list[int]) -> dict[str, int]:
    if len(ctxs) < 2:
        return {
            "climb_0_50k": 0,
            "mid_50_80k": 0,
            "post_80k": 0,
            "overall": 0,
            "recent_5": 0,
            "max_spike": 0,
        }
    deltas = []
    climb_0_50k = []
    mid_50_80k = []
    post_80k = []
    for prev_c, cur_c in pairwise(ctxs):
        delta = cur_c - prev_c
        deltas.append(delta)
        if prev_c < 50_000:
            climb_0_50k.append(delta)
        elif prev_c < 80_000:
            mid_50_80k.append(delta)
        else:
            post_80k.append(delta)

    tail = ctxs[-6:]
    recent_5 = round((tail[-1] - tail[0]) / (len(tail) - 1)) if len(tail) >= 2 else 0
    overall = round((ctxs[-1] - ctxs[0]) / (len(ctxs) - 1))
    max_spike = max(0, round(max(deltas)))

    def avg_int(vals: list[int]) -> int:
        return round(sum(vals) / len(vals)) if vals else 0

    return {
        "climb_0_50k": avg_int(climb_0_50k),
        "mid_50_80k": avg_int(mid_50_80k),
        "post_80k": avg_int(post_80k),
        "overall": overall,
        "recent_5": recent_5,
        "max_spike": max_spike,
    }


def classify_top_driver(
    media_reads: int,
    plan_spikes: int,
    rep3_extra: int,
    run_commands: int,
    peak_ctx: int,
    is_subagent: bool,
    slice_paging_extra: int = 0,
) -> str:
    gate = 75_000 if is_subagent else 65_000
    scores: dict[str, int] = {}
    if media_reads > 0:
        # _parse_flight_epochs_internal and post_tool_use already apply the <=2 <50k image allowance.
        scores["media_reads"] = media_reads * 4
    if plan_spikes > 0:
        scores["plan_spikes"] = plan_spikes * 5
    if rep3_extra > 0:
        scores["repeated_file_reads"] = rep3_extra * 3
    if slice_paging_extra > 0 and peak_ctx > gate:
        scores["slice_paging"] = slice_paging_extra * 2
    if (run_commands >= 6 and peak_ctx > gate) or run_commands >= 12:
        scores["inline_cmd_loop"] = run_commands
    if not scores:
        return "clean"
    return max(scores.items(), key=lambda kv: kv[1])[0]


class _FlightEpochAccumulator:
    """Single-pass accumulator turning decoded transcript entries into epoch records."""

    __slots__ = (
        "cur_err_streak",
        "cur_events",
        "cur_steps",
        "cur_streak_tripped",
        "cur_strike_trips",
        "epoch_strike_trips",
        "first_seen",
        "first_step_not_user",
        "has_forked_worker_marker",
        "has_swarm_board_tools",
        "include_events",
        "initial_model",
        "latest_cp_step",
        "prev_ctx",
        "raw_epochs",
        "trailing_cp",
    )

    def __init__(
        self,
        model_hint: str = "",
        first_step_not_user: bool = False,
        include_events: bool = True,
    ) -> None:
        self.first_seen = False
        self.first_step_not_user = first_step_not_user
        self.has_swarm_board_tools = False
        self.has_forked_worker_marker = False
        self.initial_model = model_hint
        self.include_events = include_events
        self.raw_epochs: list[tuple[list[dict[str, Any]], list[dict[str, Any]]]] = []
        self.epoch_strike_trips: list[int] = []
        self.cur_steps: list[dict[str, Any]] = []
        self.cur_events: list[dict[str, Any]] = []
        self.cur_strike_trips = 0
        self.cur_err_streak = 0
        self.cur_streak_tripped = False
        self.prev_ctx = 0
        self.trailing_cp = False
        self.latest_cp_step = -1

    def _flush_epoch(self) -> None:
        self.raw_epochs.append((self.cur_steps, self.cur_events))
        self.epoch_strike_trips.append(self.cur_strike_trips)
        self.cur_steps = []
        self.cur_events = []
        self.cur_strike_trips = 0
        self.cur_err_streak = 0
        self.cur_streak_tripped = False

    def _record_strike_event(
        self, etype: Any, is_step_error: bool, entry: dict[str, Any]
    ) -> None:
        if is_step_error:
            self.cur_err_streak += 1
            if not self.cur_streak_tripped and self.cur_err_streak >= 2:
                self.cur_strike_trips += 1
                self.cur_streak_tripped = True
        elif etype in ("PLANNER_RESPONSE", "SYSTEM_MESSAGE"):
            pass
        elif str(entry.get("status") or "").upper() not in ("RUNNING", "PENDING"):
            self.cur_err_streak = 0
            self.cur_streak_tripped = False

    def feed(self, entry: dict[str, Any]) -> None:
        if not self.first_seen:
            self.first_seen = True
            self.first_step_not_user = entry.get("type") != "USER_INPUT"
            if not self.initial_model and entry.get("model"):
                self.initial_model = str(entry["model"])
        etype = entry.get("type")
        content = entry.get("content")
        content_str = content if isinstance(content, str) else ""
        if etype == "SYSTEM_MESSAGE" and _has_forked_swarm_worker_marker(content_str):
            self.has_forked_worker_marker = True
        is_step_error = (
            entry.get("status") == "ERROR"
            or bool(entry.get("error"))
            or etype == "ERROR_MESSAGE"
            or (
                bool(content_str)
                and "Command exited with code " in content_str
                and bool(NONZERO_EXIT_RE.search(content_str))
            )
        )
        if etype == "CHECKPOINT":
            self.trailing_cp = True
            step_idx = entry.get("step_index")
            if isinstance(step_idx, int):
                self.latest_cp_step = step_idx
            if self.cur_steps:
                self._flush_epoch()
            else:
                self.cur_events = []
                self.cur_strike_trips = 0
                self.cur_err_streak = 0
                self.cur_streak_tripped = False
            self.prev_ctx = 0
            return
        if etype == "PLANNER_RESPONSE":
            inp = _coerce_nonneg_int(entry.get("input_tokens")) or 0
            cache = _coerce_nonneg_int(entry.get("cache_read_tokens")) or 0
            ctx = inp + cache
            raw_model = str(entry.get("model") or "").strip()
            tool_calls = entry.get("tool_calls") or []
            for tc in tool_calls:
                if isinstance(tc, dict) and tc.get("name") in (
                    "post_message",
                    "read_board",
                    "swarm_wait",
                    "swarm",
                ):
                    self.has_swarm_board_tools = True
            if ctx > 0:
                self.trailing_cp = False
                if self.prev_ctx > 40_000 and (self.prev_ctx - ctx) > 25_000 and self.cur_steps:
                    self._flush_epoch()
                self.cur_steps.append(
                    {
                        "ctx": ctx,
                        "model": raw_model or self.initial_model or "",
                        "tool_calls": tool_calls,
                        "created_at": entry.get("created_at", ""),
                    }
                )
                self.prev_ctx = ctx
            if self.include_events:
                self.cur_events.append(
                    {
                        "type": "PLANNER_RESPONSE",
                        "ctx": ctx,
                        "model": raw_model,
                        "tool_calls": tool_calls,
                        "content": content_str,
                        "status": str(entry.get("status") or ""),
                        "is_error": is_step_error,
                    }
                )
            else:
                self._record_strike_event(etype, is_step_error, entry)
        else:
            if self.include_events:
                self.cur_events.append(
                    {
                        "type": etype,
                        "status": str(entry.get("status") or ""),
                        "is_error": is_step_error,
                        "content": (
                            content_str
                            if (etype != "GENERIC" or "Plan mode is off" in content_str)
                            else ""
                        ),
                    }
                )
            else:
                self._record_strike_event(etype, is_step_error, entry)

    def finalize(self) -> tuple[list[dict[str, Any]], bool, int]:
        if self.cur_steps:
            self._flush_epoch()
        return _finalize_flight_epochs(
            self.raw_epochs,
            first_step_not_user=self.first_step_not_user,
            has_swarm_board_tools=self.has_swarm_board_tools,
            has_forked_worker_marker=self.has_forked_worker_marker,
            trailing_cp=self.trailing_cp,
            latest_cp_step=self.latest_cp_step,
            strike_trips_list=None if self.include_events else self.epoch_strike_trips,
        )


def _parse_flight_epochs_internal(
    transcript_path: str | Path, model_hint: str = "", full_scan: bool = False
) -> tuple[list[dict[str, Any]], bool, int]:
    """Parse transcript into per-epoch flight records plus (trailing_cp, latest_cp_step)."""
    if not transcript_path:
        return [], False, -1
    tp = Path(transcript_path)
    if not tp.exists():
        return [], False, -1

    try:
        file_size = tp.stat().st_size
    except OSError:
        return [], False, -1
    if file_size == 0:
        return [], False, -1

    acc = _FlightEpochAccumulator(model_hint=model_hint)
    lines_to_scan: list[str] = []

    try:
        with tp.open("rb") as fh:
            if not full_scan and file_size > MAX_FULL_READ_BYTES:
                head_text = fh.read(HEAD_READ_BYTES).decode("utf-8", errors="replace")
                for raw_line in head_text.splitlines():
                    line = raw_line.strip()
                    if not line:
                        continue
                    try:
                        first = json.loads(line)
                        if isinstance(first, dict):
                            acc.first_step_not_user = first.get("type") != "USER_INPUT"
                            if not acc.initial_model and first.get("model"):
                                acc.initial_model = str(first["model"])
                    except json.JSONDecodeError:
                        pass
                    acc.first_seen = True
                    break
                offset = max(0, file_size - TAIL_READ_BYTES)
                fh.seek(offset, os.SEEK_SET)
                tail_raw = fh.read()
                if offset > 0:
                    tail_raw = tail_raw.split(b"\n", 1)[1] if b"\n" in tail_raw else b""
                lines_to_scan = tail_raw.decode("utf-8", errors="replace").splitlines()
            else:
                lines_to_scan = fh.read().decode("utf-8", errors="replace").splitlines()
    except OSError:
        return [], False, -1

    for line in lines_to_scan:
        s = line.strip()
        if not s:
            continue
        try:
            entry = json.loads(s)
        except json.JSONDecodeError:
            continue
        if isinstance(entry, dict):
            acc.feed(entry)

    return acc.finalize()


def _finalize_flight_epochs(
    raw_epochs: list[tuple[list[dict[str, Any]], list[dict[str, Any]]]],
    *,
    first_step_not_user: bool,
    has_swarm_board_tools: bool,
    has_forked_worker_marker: bool,
    trailing_cp: bool,
    latest_cp_step: int,
    strike_trips_list: list[int] | None = None,
) -> tuple[list[dict[str, Any]], bool, int]:

    is_swarm_worker = (
        first_step_not_user and (has_swarm_board_tools or has_forked_worker_marker)
    ) or has_forked_worker_marker
    is_subagent = first_step_not_user or is_swarm_worker
    gate_thresh = 75_000 if is_subagent else 65_000
    records: list[dict[str, Any]] = []

    for epoch_idx, (steps, events) in enumerate(raw_epochs):
        ctxs = [st["ctx"] for st in steps]
        peak_ctx = max(ctxs)
        calls = len(ctxs)
        model = next((st["model"] for st in reversed(steps) if st["model"]), "") or "unknown"

        waypoints: dict[str, int | None] = {
            "40k": None,
            "60k": None,
            "80k": None,
            "120k": None,
        }
        thresholds = (
            ("40k", 40_000),
            ("60k", 60_000),
            ("80k", 80_000),
            ("120k", 120_000),
        )
        for i, c in enumerate(ctxs, start=1):
            for label, thresh in thresholds:
                if waypoints[label] is None and c >= thresh:
                    waypoints[label] = i

        buckets = {"under_40k": 0, "40k_to_80k": 0, "80k_to_120k": 0, "over_120k": 0}
        calls_over_110k = sum(1 for c in ctxs if c > 110_000)
        for c in ctxs:
            if c < 40_000:
                buckets["under_40k"] += 1
            elif c < 80_000:
                buckets["40k_to_80k"] += 1
            elif c < 120_000:
                buckets["80k_to_120k"] += 1
            else:
                buckets["over_120k"] += 1

        media_reads = 0
        epoch_image_reads_under_50k = 0
        plan_spikes = 0
        run_commands = 0
        subagent_calls = 0
        neon_subagent_calls = 0
        subagent_calls_after_gate = 0
        swarm_add_calls = 0
        read_counts: dict[str, int] = {}
        read_ranges: dict[str, list[list[int]]] = {}
        slice_paging_counts: dict[str, int] = {}
        overlap_repeats = 0
        hit_gate = False

        for st in steps:
            c = st["ctx"]
            if c >= gate_thresh:
                hit_gate = True
            for tc in st["tool_calls"]:
                if not isinstance(tc, dict):
                    continue
                tname, args = _normalize_tool_call({"toolCall": tc})
                if tname in ("read_file", "view_file"):
                    rpath = normalize_tool_path(
                        decode_arg_str(args.get("Path") or args.get("AbsolutePath") or "")
                    )
                    if (
                        tname == "read_file"
                        and rpath
                        and not (
                            is_skill_or_doc_read(rpath) or is_scratch_or_state_path(rpath)
                        )
                    ):
                        read_counts[rpath] = read_counts.get(rpath, 0) + 1
                        s, e = _normalize_read_range(args)
                        ranges = read_ranges.setdefault(rpath, [])
                        if any(max(s, s1) <= min(e, e1) for s1, e1 in ranges):
                            overlap_repeats += 1
                        elif ranges:
                            slice_paging_counts[rpath] = (
                                slice_paging_counts.get(rpath, 0) + 1
                            )
                        ranges.append([s, e])
                    if rpath:
                        is_media_bloat, epoch_image_reads_under_50k = (
                            classify_media_read_bloat(
                                rpath, c, is_subagent, epoch_image_reads_under_50k
                            )
                        )
                        if is_media_bloat:
                            media_reads += 1
                elif tname == "run_command":
                    run_commands += 1
                elif tname == "invoke_subagent":
                    subagent_calls += 1
                    sub_model = decode_arg_str(
                        args.get("Model") or args.get("model") or ""
                    ).strip()
                    sub_type = decode_arg_str(
                        args.get("TypeName") or args.get("type_name") or ""
                    ).strip().lower()
                    if _is_neon_model(sub_model) or sub_type == "neon-lead":
                        neon_subagent_calls += 1
                    if hit_gate:
                        subagent_calls_after_gate += 1
                elif tname == "swarm" and str(args.get("action") or "").strip().lower() == "add":
                    swarm_add_calls += 1

        if strike_trips_list is not None and epoch_idx < len(strike_trips_list):
            strike_trips = strike_trips_list[epoch_idx]
        else:
            strike_trips = 0
            err_streak = 0
            streak_tripped = False
            for ev in events:
                ev_t = ev.get("type")
                if ev.get("is_error"):
                    err_streak += 1
                    if not streak_tripped and err_streak >= 2:
                        strike_trips += 1
                        streak_tripped = True
                elif ev_t in ("PLANNER_RESPONSE", "SYSTEM_MESSAGE"):
                    pass
                elif str(ev.get("status") or "").upper() not in ("RUNNING", "PENDING"):
                    err_streak = 0
                    streak_tripped = False

        if events:
            phase_active = False
            phase_opened_by_orch = False
            phase_entry_ctx = 0
            phase_peak_ctx = 0
            latest_epoch_ctx = 0

            def _close_plan_phase() -> None:
                nonlocal plan_spikes, phase_active, phase_opened_by_orch, phase_entry_ctx, phase_peak_ctx
                if phase_active and _is_true_plan_spike(phase_entry_ctx, phase_peak_ctx):
                    plan_spikes += 1
                phase_active = False
                phase_opened_by_orch = False
                phase_entry_ctx = 0
                phase_peak_ctx = 0

            for ev in events:
                ev_type = ev.get("type")
                ev_content = ev.get("content", "")
                ev_content_lower = ev_content.lower()
                if ev_type == "USER_INPUT" or (
                    ev_type != "GENERIC" and "[plan review" in ev_content_lower
                ):
                    _close_plan_phase()
                    continue
                if ev_type != "PLANNER_RESPONSE":
                    if "Plan mode is off" in ev_content:
                        _close_plan_phase()
                    continue

                ev_ctx = int(ev.get("ctx") or 0)
                if ev_ctx > 0:
                    latest_epoch_ctx = ev_ctx
                seed_ctx = ev_ctx if ev_ctx > 0 else latest_epoch_ctx
                ev_model = str(ev.get("model") or "").strip().lower()
                if ev_model:
                    if "orchestrator" not in ev_model:
                        if phase_active and phase_opened_by_orch:
                            _close_plan_phase()
                    elif not phase_active:
                        phase_active = True
                        phase_opened_by_orch = True
                        phase_entry_ctx = seed_ctx
                        phase_peak_ctx = seed_ctx

                if phase_active and seed_ctx > 0:
                    if phase_entry_ctx <= 0:
                        phase_entry_ctx = seed_ctx
                    phase_peak_ctx = max(phase_peak_ctx, seed_ctx)

                for tc in ev.get("tool_calls") or []:
                    if not isinstance(tc, dict):
                        continue
                    tname = tc.get("name", "")
                    if tname == "enter_plan_mode":
                        if not phase_active:
                            phase_active = True
                            phase_opened_by_orch = "orchestrator" in ev_model
                            phase_entry_ctx = seed_ctx
                            phase_peak_ctx = seed_ctx
                    elif tname == "exit_plan_mode":
                        _close_plan_phase()

                if "Plan mode is off" in ev_content:
                    _close_plan_phase()

            _close_plan_phase()

        slice_paging_extra = sum(
            cnt - 2 for cnt in slice_paging_counts.values() if cnt >= 3
        )
        top_driver = classify_top_driver(
            media_reads,
            plan_spikes,
            overlap_repeats,
            run_commands,
            peak_ctx,
            is_subagent,
            slice_paging_extra=slice_paging_extra,
        )
        slopes = compute_slopes(ctxs)
        ts = next((st["created_at"] for st in reversed(steps) if st["created_at"]), "")

        records.append(
            {
                "epoch_idx": epoch_idx,
                "is_subagent": is_subagent,
                "is_swarm_worker": is_swarm_worker,
                "model": model,
                "takeoff_ctx": ctxs[0],
                "touchdown_ctx": ctxs[-1],
                "peak_ctx": peak_ctx,
                "calls": calls,
                "calls_over_110k": calls_over_110k,
                "sparkline": build_sparkline(ctxs, peak_ctx),
                "waypoints": waypoints,
                "slopes": slopes,
                "buckets": buckets,
                "delegated_after_gate": subagent_calls_after_gate > 0,
                "subagent_calls": subagent_calls,
                "neon_subagent_calls": neon_subagent_calls,
                "subagent_calls_after_gate": subagent_calls_after_gate,
                "swarm_add_calls": swarm_add_calls,
                "strike_trips": strike_trips,
                "driver_counts": {
                    "media_reads": media_reads,
                    "plan_spikes": plan_spikes,
                    "repeated_file_reads": overlap_repeats,
                    "slice_paging": slice_paging_extra,
                    "inline_cmd_loop": run_commands,
                },
                "top_driver": top_driver,
                "ts": ts,
            }
        )

    return records, trailing_cp, latest_cp_step


def parse_flight_epochs(
    transcript_path: str | Path, model_hint: str = "", full_scan: bool = False
) -> list[dict[str, Any]]:
    records, _, _ = _parse_flight_epochs_internal(
        transcript_path, model_hint=model_hint, full_scan=full_scan
    )
    return records


def _is_110k_denial_frame(entry: dict[str, Any]) -> bool:
    """Return True if a transcript entry is a real 110k pre-tool hook denial frame."""
    etype = str(entry.get("type") or "")
    status = str(entry.get("status") or "").upper()
    if etype in ("USER_INPUT", "PLANNER_RESPONSE") or status == "DONE":
        return False
    err_str = str(entry.get("error") or "")
    if "Subagent 110k Hard Cap" in err_str:
        return (
            "tool call denied by pre-tool hook" in err_str.lower()
            or status == "ERROR"
            or bool(err_str.strip())
        )
    content_str = str(entry.get("content") or "")
    if "Subagent 110k Hard Cap" not in content_str:
        return False
    return etype in ("ERROR_MESSAGE", "SYSTEM_MESSAGE") or status == "ERROR"


def parse_transcript_for_three_tier(
    path: str | Path,
    *,
    include_epochs: bool = False,
) -> dict[str, Any]:
    first_step_not_user = False
    first_seen = False
    has_forked_worker_marker = False
    has_swarm_board_tools = False
    models: set[str] = set()
    peak_ctx = 0
    calls_le_110k = 0
    calls_over_110k = 0
    breaker_halted_110k = False
    gt_110k_gated_tool_calls = 0
    gt_110k_executed_gated_tool_calls = 0
    last_gt_110k_gated_tool_calls = 0
    pending_gt_110k_gated = 0
    denied_in_turn = 0
    dispatches: list[dict[str, Any]] = []
    pending_dispatches: deque[dict[str, Any]] = deque()
    swarm_add_calls = 0
    planner_turn_idx = 0
    max_same_step_sub_calls = 0
    same_step_fanouts: list[dict[str, int]] = []
    self_cid = Path(path).parent.parent.parent.name
    epoch_acc = (
        _FlightEpochAccumulator(include_events=False) if include_epochs else None
    )

    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            for line in fh:
                s = line.strip()
                if not s:
                    continue
                if first_seen and (
                    "PLANNER_RESPONSE" not in s
                    and "SYSTEM_MESSAGE" not in s
                    and "Subagent 110k Hard Cap" not in s
                    and not (pending_dispatches and "conversationId" in s)
                    and not (
                        epoch_acc is not None
                        and (
                            epoch_acc.cur_err_streak > 0
                            or "CHECKPOINT" in s
                            or '"ERROR"' in s
                            or '"ERROR_MESSAGE"' in s
                            or '"error":' in s
                            or '"error" :' in s
                            or "Command exited with code " in s
                        )
                    )
                ):
                    continue
                try:
                    entry = json.loads(s)
                except json.JSONDecodeError:
                    continue
                if not isinstance(entry, dict):
                    continue
                if epoch_acc is not None:
                    epoch_acc.feed(entry)
                etype = str(entry.get("type") or "")
                if not first_seen:
                    first_seen = True
                    first_step_not_user = etype != "USER_INPUT"

                if etype == "SYSTEM_MESSAGE":
                    content = str(entry.get("content") or "")
                    if not has_forked_worker_marker and content:
                        cl = content.lower()
                        if ("worker" in cl or "swarm" in cl) and _FORKED_SWARM_RE.search(content):
                            has_forked_worker_marker = True
                    if _is_110k_denial_frame(entry):
                        breaker_halted_110k = True
                        if pending_gt_110k_gated > 0:
                            denied_in_turn += 1
                elif etype == "PLANNER_RESPONSE":
                    if pending_gt_110k_gated > 0:
                        gt_110k_executed_gated_tool_calls += max(
                            0, pending_gt_110k_gated - denied_in_turn
                        )
                        pending_gt_110k_gated = 0
                        denied_in_turn = 0
                    cur_turn_idx = planner_turn_idx
                    planner_turn_idx += 1
                    m = str(entry.get("model") or "").strip()
                    if m:
                        models.add(m)
                    inp = _coerce_nonneg_int(entry.get("input_tokens")) or 0
                    cache = _coerce_nonneg_int(entry.get("cache_read_tokens")) or 0
                    ctx_val = inp + cache
                    if ctx_val > peak_ctx:
                        peak_ctx = ctx_val
                    tcs = entry.get("tool_calls") or []
                    if ctx_val > 0:
                        if ctx_val <= CIRCUIT_BREAKERS["subagent_hard_cap"]:
                            calls_le_110k += 1
                        else:
                            calls_over_110k += 1
                            gated_cnt = 0
                            if isinstance(tcs, list):
                                for tc in tcs:
                                    if not isinstance(tc, dict):
                                        continue
                                    tname = str(tc.get("name") or "")
                                    if tname not in _SUBAGENT_110K_GATED_TOOLS:
                                        continue
                                    args = (
                                        tc.get("args")
                                        if isinstance(tc.get("args"), dict)
                                        else {}
                                    )
                                    if tname == "swarm":
                                        action = (
                                            decode_arg_str(args.get("action") or "")
                                            .strip()
                                            .lower()
                                        )
                                        if action != "add":
                                            continue
                                    elif tname == "read_file":
                                        rpath = normalize_tool_path(
                                            decode_arg_str(
                                                args.get("Path")
                                                or args.get("AbsolutePath")
                                                or ""
                                            )
                                        )
                                        if rpath and (
                                            is_skill_or_doc_read(rpath)
                                            or is_scratch_or_state_path(rpath)
                                        ):
                                            continue
                                    elif tname in ("write_file", "edit_file"):
                                        rpath = normalize_tool_path(
                                            decode_arg_str(
                                                args.get("Path")
                                                or args.get("AbsolutePath")
                                                or args.get("TargetFile")
                                                or ""
                                            )
                                        )
                                        if rpath and is_scratch_or_state_path(rpath):
                                            continue
                                    gated_cnt += 1
                            gt_110k_gated_tool_calls += gated_cnt
                            last_gt_110k_gated_tool_calls = gated_cnt
                            pending_gt_110k_gated = gated_cnt
                            denied_in_turn = 0
                    step_sub_calls = 0
                    step_neon_sub_calls = 0
                    if isinstance(tcs, list):
                        for tc in tcs:
                            if not isinstance(tc, dict):
                                continue
                            tname = str(tc.get("name") or "")
                            args = (
                                tc.get("args") if isinstance(tc.get("args"), dict) else {}
                            )
                            if tname == "invoke_subagent":
                                child_model = decode_arg_str(
                                    args.get("Model")
                                    if "Model" in args
                                    else args.get("model")
                                ).strip()
                                child_type = decode_arg_str(
                                    args.get("TypeName")
                                    if "TypeName" in args
                                    else args.get("type_name")
                                ).strip()
                                is_neon = _is_neon_target(child_model, child_type)
                                d: dict[str, Any] = {
                                    "child_cid": None,
                                    "child_type": child_type,
                                    "child_model": child_model,
                                    "is_neon_target": is_neon,
                                    "turn_idx": cur_turn_idx,
                                }
                                dispatches.append(d)
                                pending_dispatches.append(d)
                                step_sub_calls += 1
                                if is_neon:
                                    step_neon_sub_calls += 1
                            elif tname == "swarm":
                                action = (
                                    decode_arg_str(args.get("action") or "")
                                    .strip()
                                    .lower()
                                )
                                if action == "add":
                                    swarm_add_calls += 1
                            elif tname in _SWARM_BOARD_TOOLS:
                                has_swarm_board_tools = True
                    if step_sub_calls > max_same_step_sub_calls:
                        max_same_step_sub_calls = step_sub_calls
                    if step_sub_calls >= 3:
                        same_step_fanouts.append(
                            {
                                "turn_idx": cur_turn_idx,
                                "sub_calls": step_sub_calls,
                                "neon_sub_calls": step_neon_sub_calls,
                            }
                        )
                else:
                    if _is_110k_denial_frame(entry):
                        breaker_halted_110k = True
                        if pending_gt_110k_gated > 0:
                            denied_in_turn += 1
                    content = str(entry.get("content") or "")
                    if pending_dispatches and '"conversationId"' in content:
                        tool_meta = str(
                            entry.get("tool_name") or entry.get("name") or ""
                        )
                        if (
                            "Created the following subagent" in content
                            or tool_meta == "invoke_subagent"
                        ):
                            for child_cid in _CONV_ID_RE.findall(content):
                                if not pending_dispatches:
                                    break
                                if child_cid == self_cid:
                                    continue
                                pending_dispatches.popleft()["child_cid"] = child_cid
    except OSError:
        pass

    if pending_gt_110k_gated > 0:
        gt_110k_executed_gated_tool_calls += max(
            0, pending_gt_110k_gated - denied_in_turn
        )

    is_swarm_worker = (
        first_step_not_user and (has_swarm_board_tools or has_forked_worker_marker)
    ) or has_forked_worker_marker
    is_subagent = first_step_not_user or is_swarm_worker
    result: dict[str, Any] = {
        "is_subagent": is_subagent,
        "is_swarm_worker": is_swarm_worker,
        "models": models,
        "peak_ctx": peak_ctx,
        "calls_le_110k": calls_le_110k,
        "calls_over_110k": calls_over_110k,
        "breaker_halted_110k": breaker_halted_110k,
        "gt_110k_gated_tool_calls": gt_110k_gated_tool_calls,
        "gt_110k_executed_gated_tool_calls": gt_110k_executed_gated_tool_calls,
        "last_gt_110k_gated_tool_calls": last_gt_110k_gated_tool_calls,
        "dispatches": dispatches,
        "swarm_add_calls": swarm_add_calls,
        "max_same_step_sub_calls": max_same_step_sub_calls,
        "same_step_fanouts": same_step_fanouts,
    }
    if epoch_acc is not None:
        result["tr_epochs"] = epoch_acc.finalize()[0]
    return result


_parse_transcript_for_three_tier = parse_transcript_for_three_tier


# ---------------------------------------------------------------------------
# Monthly Atomic Ledger Rotation & Multi-Shard Reader
# ---------------------------------------------------------------------------

def extract_ledger_month(rec_or_ts: dict[str, Any] | str | None) -> str:
    """Return UTC 'YYYY-MM' extracted from a record's ts field or ISO timestamp."""
    raw = rec_or_ts.get("ts") if isinstance(rec_or_ts, dict) else rec_or_ts
    if not raw or not isinstance(raw, str):
        return ""
    s = raw.strip()
    if not s:
        return ""
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        else:
            dt = dt.astimezone(timezone.utc)
        return dt.strftime("%Y-%m")
    except ValueError:
        return ""


def list_ledger_shards(ledger_path: Path) -> list[tuple[str, Path]]:
    """List monthly archive shards '<stem>.YYYY-MM.jsonl' sorted ascending by month."""
    parent = ledger_path.parent
    if not parent.exists():
        return []
    pat = re.compile(rf"^{re.escape(ledger_path.stem)}\.(\d{{4}}-\d{{2}})\.jsonl$")
    shards: list[tuple[str, Path]] = []
    try:
        for entry in parent.iterdir():
            if not entry.is_file():
                continue
            m = pat.match(entry.name)
            if m:
                shards.append((m.group(1), entry))
    except OSError:
        return []
    shards.sort(key=lambda item: item[0])
    return shards


def _write_jsonl_atomic(target_path: Path, rows: list[dict[str, Any]]) -> None:
    target_path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{target_path.name}.", suffix=".tmp", dir=str(target_path.parent)
    )
    replaced = False
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            for rec in rows:
                fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, target_path)
        replaced = True
    finally:
        if not replaced:
            with contextlib.suppress(OSError):
                os.unlink(tmp_name)


def _read_single_jsonl_with_stats(
    path: Path,
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    stats = {
        "corrupt_json_lines": 0,
        "invalid_record_lines": 0,
        "read_errors": 0,
    }
    if not path.exists():
        return [], stats
    records: list[dict[str, Any]] = []
    try:
        with path.open("r", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                s = line.strip()
                if not s:
                    continue
                try:
                    obj = json.loads(s)
                except json.JSONDecodeError:
                    stats["corrupt_json_lines"] += 1
                    continue
                if not isinstance(obj, dict):
                    stats["invalid_record_lines"] += 1
                    continue
                fid = obj.get("flight_id")
                cid = obj.get("conv_id")
                if not fid:
                    if not cid:
                        stats["invalid_record_lines"] += 1
                        continue
                    obj = dict(obj)
                    obj["flight_id"] = f"{cid}:{obj.get('epoch_idx', 0)}"
                records.append(obj)
    except OSError:
        stats["read_errors"] += 1
        return [], stats
    return records, stats


def _read_single_jsonl(path: Path) -> list[dict[str, Any]]:
    return _read_single_jsonl_with_stats(path)[0]


def inspect_ledger_health(
    ledger_path: Path | None = None, include_archives: bool = True
) -> dict[str, Any]:
    ledger = _resolve_ledger_path(ledger_path)
    shards = list_ledger_shards(ledger)
    sources: list[Path] = [p for _, p in shards] if include_archives else []
    sources.append(ledger)

    records: list[dict[str, Any]] = []
    corrupt_json_lines = 0
    invalid_record_lines = 0
    read_errors = 0
    for src in sources:
        rows, src_stats = _read_single_jsonl_with_stats(src)
        records.extend(rows)
        corrupt_json_lines += src_stats["corrupt_json_lines"]
        invalid_record_lines += src_stats["invalid_record_lines"]
        read_errors += src_stats["read_errors"]

    orphan_tmp_files: list[str] = []
    if ledger.parent.exists():
        prefix = f".{ledger.name}."
        try:
            orphan_tmp_files = sorted(
                str(p)
                for p in ledger.parent.iterdir()
                if p.is_file() and p.name.startswith(prefix) and p.name.endswith(".tmp")
            )
        except OSError:
            read_errors += 1

    return {
        "active_path": str(ledger),
        "shard_months": [m for m, _ in shards],
        "records_total": len(records),
        "corrupt_json_lines": corrupt_json_lines,
        "invalid_record_lines": invalid_record_lines,
        "read_errors": read_errors,
        "orphan_tmp_files": orphan_tmp_files,
    }


def read_ledger_records(
    ledger_path: Path | None = None, include_archives: bool = True
) -> list[dict[str, Any]]:
    ledger = _resolve_ledger_path(ledger_path)
    if not include_archives:
        return _read_single_jsonl(ledger)

    sources: list[Path] = [p for _, p in list_ledger_shards(ledger)]
    sources.append(ledger)

    best: dict[str, tuple[tuple[str, int], dict[str, Any]]] = {}
    seq_idx = 0
    for src in sources:
        for rec in _read_single_jsonl(src):
            fid = str(rec["flight_id"])
            cand_key = (str(rec.get("ts") or ""), seq_idx)
            prev = best.get(fid)
            if prev is None or cand_key >= prev[0]:
                best[fid] = (cand_key, rec)
            seq_idx += 1

    out = [item[1] for item in best.values()]
    out.sort(key=lambda r: (str(r.get("ts") or ""), str(r.get("flight_id") or "")))
    return out


def _normalize_incoming_record(rec: dict[str, Any]) -> dict[str, Any] | None:
    if not isinstance(rec, dict):
        return None
    fid = rec.get("flight_id")
    if fid:
        return rec
    cid = rec.get("conv_id")
    if not cid:
        return None
    copy = dict(rec)
    copy["flight_id"] = f"{cid}:{copy.get('epoch_idx', 0)}"
    return copy


def _merge_shard_atomic(
    ledger: Path, ym: str, new_rows: list[dict[str, Any]]
) -> Path:
    shard_path = ledger.parent / f"{ledger.stem}.{ym}.jsonl"
    existing = _read_single_jsonl(shard_path)
    by_id: dict[str, dict[str, Any]] = {str(r["flight_id"]): r for r in existing}
    for r in new_rows:
        by_id[str(r["flight_id"])] = r
    merged_shard = list(by_id.values())
    merged_shard.sort(
        key=lambda r: (str(r.get("ts") or ""), str(r.get("flight_id") or ""))
    )
    _write_jsonl_atomic(shard_path, merged_shard)
    return shard_path


def upsert_ledger_records(
    records: list[dict[str, Any]],
    ledger_path: Path | None = None,
    active_month: str | None = None,
) -> int:
    if not records:
        return 0
    ledger = _resolve_ledger_path(ledger_path)
    ledger.parent.mkdir(parents=True, exist_ok=True)
    lock_path = Path(f"{ledger}.lock")
    with lock_path.open("a+", encoding="utf-8") as lock_fh:
        fcntl.flock(lock_fh.fileno(), fcntl.LOCK_EX)
        try:
            existing = read_ledger_records(ledger, include_archives=False)
            by_id: dict[str, dict[str, Any]] = {
                str(r["flight_id"]): r for r in existing
            }
            for raw_rec in records:
                rec = _normalize_incoming_record(raw_rec)
                if rec is None:
                    continue
                by_id[str(rec["flight_id"])] = rec

            merged = list(by_id.values())
            merged.sort(
                key=lambda r: (str(r.get("ts") or ""), str(r.get("flight_id") or ""))
            )

            if active_month is not None:
                cutoff_month = active_month
            else:
                merged_months = [
                    m for m in (extract_ledger_month(r) for r in merged) if m
                ]
                shard_months = [m for m, _ in list_ledger_shards(ledger)]
                if shard_months and max(shard_months) >= max(merged_months, default=""):
                    cutoff_month = max(
                        [
                            *merged_months,
                            *shard_months,
                            datetime.now(timezone.utc).strftime("%Y-%m"),
                        ]
                    )
                else:
                    cutoff_month = max(merged_months, default="")

            archive_buckets: dict[str, list[dict[str, Any]]] = {}
            active_rows: list[dict[str, Any]] = []
            for rec in merged:
                ym = extract_ledger_month(rec)
                if ym and cutoff_month and ym < cutoff_month:
                    archive_buckets.setdefault(ym, []).append(rec)
                else:
                    active_rows.append(rec)

            # Archive-first crash safety: persist all monthly shards before shrinking active.
            for ym in sorted(archive_buckets):
                _merge_shard_atomic(ledger, ym, archive_buckets[ym])
            _write_jsonl_atomic(ledger, active_rows)
        finally:
            fcntl.flock(lock_fh.fileno(), fcntl.LOCK_UN)
    return len(records)


def rotate_ledger_monthly(
    ledger_path: Path | None = None,
    active_month: str | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    ledger = _resolve_ledger_path(ledger_path)
    target_ym = active_month or datetime.now(timezone.utc).strftime("%Y-%m")
    if dry_run and not ledger.parent.exists():
        return {
            "active_month": target_ym,
            "before_active_rows": 0,
            "after_active_rows": 0,
            "archived_by_month": {},
            "archive_paths": [],
            "dry_run": True,
            "corrupt_lines_skipped": 0,
            "invalid_lines_skipped": 0,
        }

    if not dry_run:
        ledger.parent.mkdir(parents=True, exist_ok=True)
    lock_path = Path(f"{ledger}.lock")
    lock_mode = fcntl.LOCK_SH if dry_run else fcntl.LOCK_EX
    open_mode = "r" if (dry_run and not lock_path.exists()) else "a+"
    if dry_run and not lock_path.exists():
        existing, stats = _read_single_jsonl_with_stats(ledger)
        archive_buckets: dict[str, list[dict[str, Any]]] = {}
        active_rows: list[dict[str, Any]] = []
        for rec in existing:
            ym = extract_ledger_month(rec)
            if ym and ym < target_ym:
                archive_buckets.setdefault(ym, []).append(rec)
            else:
                active_rows.append(rec)
        return {
            "active_month": target_ym,
            "before_active_rows": len(existing),
            "after_active_rows": len(active_rows),
            "archived_by_month": {
                ym: len(rows) for ym, rows in sorted(archive_buckets.items())
            },
            "archive_paths": [
                str(ledger.parent / f"{ledger.stem}.{ym}.jsonl")
                for ym in sorted(archive_buckets)
            ],
            "dry_run": True,
            "corrupt_lines_skipped": stats["corrupt_json_lines"],
            "invalid_lines_skipped": stats["invalid_record_lines"],
        }

    with lock_path.open(open_mode, encoding="utf-8") as lock_fh:
        fcntl.flock(lock_fh.fileno(), lock_mode)
        try:
            existing, stats = _read_single_jsonl_with_stats(ledger)
            archive_buckets = {}
            active_rows = []
            for rec in existing:
                ym = extract_ledger_month(rec)
                if ym and ym < target_ym:
                    archive_buckets.setdefault(ym, []).append(rec)
                else:
                    active_rows.append(rec)
            archived_by_month = {
                ym: len(rows) for ym, rows in sorted(archive_buckets.items())
            }
            archive_paths = [
                str(ledger.parent / f"{ledger.stem}.{ym}.jsonl")
                for ym in sorted(archive_buckets)
            ]
            if not dry_run and archive_buckets:
                for ym in sorted(archive_buckets):
                    _merge_shard_atomic(ledger, ym, archive_buckets[ym])
                active_rows.sort(
                    key=lambda r: (str(r.get("ts") or ""), str(r.get("flight_id") or ""))
                )
                _write_jsonl_atomic(ledger, active_rows)
        finally:
            fcntl.flock(lock_fh.fileno(), fcntl.LOCK_UN)

    return {
        "active_month": target_ym,
        "before_active_rows": len(existing),
        "after_active_rows": len(active_rows),
        "archived_by_month": archived_by_month,
        "archive_paths": archive_paths,
        "dry_run": dry_run,
        "corrupt_lines_skipped": stats["corrupt_json_lines"],
        "invalid_lines_skipped": stats["invalid_record_lines"],
    }


# ---------------------------------------------------------------------------
# Mode-Fit Forensics & Calibration Summary
# ---------------------------------------------------------------------------

def compute_mode_fit_forensics(
    main_all: list[dict[str, Any]],
    main_recent: list[dict[str, Any]],
    ops_ungraduated: dict[str, int] | None = None,
) -> dict[str, Any]:
    plan_candidates = 0
    boost_candidates = 0
    swarm_or_teamwork_candidates = 0
    for r in main_recent:
        dc = r.get("driver_counts") or {}
        if not isinstance(dc, dict):
            dc = {}
        raw_plan = dc.get("plan_spikes")
        if raw_plan is None:
            raw_plan = r.get("plan_spikes")
        plan_spikes = _coerce_nonneg_int(raw_plan) or 0
        raw_inline = dc.get("inline_cmd_loop")
        if raw_inline is None:
            raw_inline = r.get("inline_cmd_loop")
        inline_cmds = _coerce_nonneg_int(raw_inline) or 0
        peak_ctx = _coerce_nonneg_int(r.get("peak_ctx")) or 0
        strike_trips = _coerce_nonneg_int(r.get("strike_trips")) or 0
        sub_calls = _coerce_nonneg_int(r.get("subagent_calls")) or 0
        neon_sub_calls = _coerce_nonneg_int(r.get("neon_subagent_calls")) or 0
        swarm_adds = _coerce_nonneg_int(r.get("swarm_add_calls")) or 0

        if plan_spikes > 0:
            plan_candidates += 1
        if strike_trips > 0 or (inline_cmds >= 4 and peak_ctx >= 65_000):
            boost_candidates += 1
        if (
            sub_calls >= 3
            and swarm_adds == 0
            and not is_intentional_neon_squadron(sub_calls, neon_sub_calls)
        ):
            swarm_or_teamwork_candidates += 1

    conv_totals: dict[str, int] = {}
    for r in main_all:
        cid = str(r.get("conv_id") or "").strip()
        if cid:
            conv_totals[cid] = conv_totals.get(cid, 0) + 1
    recent_convs = {
        str(r.get("conv_id") or "").strip()
        for r in main_recent
        if str(r.get("conv_id") or "").strip()
    }
    goal_candidates = sum(1 for cid in recent_convs if conv_totals.get(cid, 0) >= 3)
    learn_candidates = sum(
        _coerce_nonneg_int(v) or 0 for v in (ops_ungraduated or {}).values()
    )

    return {
        "plan_candidates": plan_candidates,
        "boost_candidates": boost_candidates,
        "swarm_or_teamwork_candidates": swarm_or_teamwork_candidates,
        "goal_candidates": goal_candidates,
        "learn_candidates": learn_candidates,
    }


def load_calibration_summary(
    ledger_path: Path | None = None,
    ops_by_soul: dict[str, int] | None = None,
    include_archives: bool = True,
) -> dict[str, Any]:
    records = read_ledger_records(
        ledger_path=ledger_path, include_archives=include_archives
    )
    main_all = [r for r in records if not bool(r.get("is_subagent"))]
    sub_all = [r for r in records if bool(r.get("is_subagent"))]

    main_recent = main_all[-20:]
    sub_recent = sub_all[-20:]

    n_main = len(main_recent)
    n_sub = len(sub_recent)

    def _safe_peak(rec: dict[str, Any]) -> int:
        return _coerce_nonneg_int(rec.get("peak_ctx")) or 0

    def _safe_calls(rec: dict[str, Any]) -> int:
        return _coerce_nonneg_int(rec.get("calls")) or 0

    lean_landed = sum(1 for r in main_recent if _safe_peak(r) <= 80_000)
    lean_landed_pct = round(lean_landed / n_main * 100.0, 1) if n_main else 0.0

    main_under_85 = sum(1 for r in main_recent if _safe_peak(r) <= 85_000)
    main_under_85k_pct = round(main_under_85 / n_main * 100.0, 1) if n_main else 0.0

    sprints_reached = [
        r
        for r in main_recent
        if _safe_peak(r) >= 80_000 and not bool(r.get("delegated_after_gate"))
    ]
    sprint_hits = sum(1 for r in sprints_reached if _safe_peak(r) <= 120_000)
    sprint_success_pct = (
        round(sprint_hits / len(sprints_reached) * 100.0, 1) if sprints_reached else 0.0
    )

    post80_samples = []
    for r in main_recent:
        wp80 = (r.get("waypoints") or {}).get("80k")
        calls = _safe_calls(r)
        if wp80 is not None and wp80 < calls:
            post80_samples.append((r.get("slopes") or {}).get("post_80k") or 0)

    if len(post80_samples) < 3:
        p75_post80k_slope = 6000
    else:
        p75_post80k_slope = max(2000, round(_percentile(sorted(post80_samples), 0.75)))

    median_calls = (
        round(statistics.median([_safe_calls(r) for r in main_recent]))
        if main_recent
        else 0
    )

    delegated_after_80k = sum(
        1
        for r in main_recent
        if _safe_peak(r) >= 80_000 and bool(r.get("delegated_after_gate"))
    )
    under_80k = sum(1 for r in main_recent if _safe_peak(r) < 80_000)
    delegated_vs_inline = {
        "delegated": delegated_after_80k,
        "inline_sprint": len(sprints_reached),
        "sprint_hit": sprint_hits,
        "sprint_busted": len(sprints_reached) - sprint_hits,
        "under_80k": under_80k,
    }

    driver_freq: dict[str, int] = {}
    for r in main_recent:
        drv = r.get("top_driver") or "clean"
        if drv and drv != "clean":
            driver_freq[drv] = driver_freq.get(drv, 0) + 1
    top_driver = (
        max(driver_freq.items(), key=lambda kv: kv[1])[0] if driver_freq else "clean"
    )

    sub_under_65 = sum(1 for r in sub_recent if _safe_peak(r) < 65_000)
    sub_under_110 = sum(1 for r in sub_recent if _safe_peak(r) <= 110_000)
    sub_under_65k_pct = round(sub_under_65 / n_sub * 100.0, 1) if n_sub else 0.0
    sub_under_110k_pct = round(sub_under_110 / n_sub * 100.0, 1) if n_sub else 0.0
    swarm_workers_recent = sum(1 for r in sub_recent if bool(r.get("is_swarm_worker")))
    mode_fit = compute_mode_fit_forensics(main_all, main_recent, ops_by_soul)

    def _band_avg(
        recs: list[dict[str, Any]], key: str, wp_key: str | None = None
    ) -> int:
        vals = []
        for r in recs:
            calls = _safe_calls(r)
            if wp_key is not None:
                wp = (r.get("waypoints") or {}).get(wp_key)
                if wp is None or wp >= calls:
                    continue
            if calls >= 2:
                vals.append((r.get("slopes") or {}).get(key) or 0)
        return round(sum(vals) / len(vals)) if vals else 0

    flights: list[list[dict[str, Any]]] = []
    cid_to_idx: dict[str, int] = {}
    for r in main_recent:
        if _coerce_nonneg_int(r.get("peak_ctx")) is None:
            continue
        cid = str(r.get("cid") or r.get("conv_id") or "").strip()
        if cid:
            if cid in cid_to_idx:
                flights[cid_to_idx[cid]].append(r)
            else:
                cid_to_idx[cid] = len(flights)
                flights.append([r])
        else:
            flights.append([r])

    v2_flights_window = len(flights)
    v2_scores: list[float] = []
    v2_t_tasks: list[int] = []
    v2_s1_hits = 0
    v2_within_lock_hits = 0
    v2_flag_counts: dict[str, int] = {}

    for eps in flights:
        epoch_peaks = [_coerce_nonneg_int(ep.get("peak_ctx")) or 0 for ep in eps]
        flight_peak = max(epoch_peaks, default=0)
        flight_calls = sum(_coerce_nonneg_int(ep.get("calls")) or 0 for ep in eps)
        strike_trips = sum(_coerce_nonneg_int(ep.get("strike_trips")) or 0 for ep in eps)
        sub_calls = sum(_coerce_nonneg_int(ep.get("subagent_calls")) or 0 for ep in eps)
        delegated_after_gate = any(bool(ep.get("delegated_after_gate")) for ep in eps)
        lock_limit = max(
            (_main_lock_threshold(str(ep.get("model") or "")) for ep in eps),
            default=CIRCUIT_BREAKERS["carbon_main"],
        )
        clean_ceiling = compute_main_clean_ceiling(
            lock_limit, delegated_after_gate, strike_trips
        )
        within_lock = flight_peak <= clean_ceiling
        is_s1 = len(eps) == 1 and strike_trips == 0 and within_lock
        t_env = sum(epoch_peaks)
        tier = classify_flight_tier(flight_calls, t_env, sub_calls)
        window_minutes: float | None = None
        if len(eps) > 1:
            parsed_ts = [
                ts_val
                for ep in eps
                if (ts_val := parse_iso_ts(ep.get("ts"))) is not None
            ]
            if len(parsed_ts) >= 2:
                max_ts = max(parsed_ts)
                min_ts = min(parsed_ts)
                if max_ts >= min_ts:
                    window_minutes = (max_ts - min_ts) / 60.0
        sc = score_task_flight_v2(
            call_peaks=epoch_peaks or [0],
            tier=tier,
            verified=True,
            first_pass_clean=is_s1,
            window_minutes=window_minutes,
            strike1_retries=strike_trips,
        )
        v2_scores.append(float(sc["score"]))
        v2_t_tasks.append(int(sc["t_task"]))
        if is_s1:
            v2_s1_hits += 1
        if within_lock:
            v2_within_lock_hits += 1
        for flg in sc["flags"]:
            v2_flag_counts[flg] = v2_flag_counts.get(flg, 0) + 1

    if v2_flights_window:
        main_within_lock_pct = round(v2_within_lock_hits / v2_flights_window * 100.0, 1)
        v2_median_t_task = round(statistics.median(v2_t_tasks))
        v2_s1_pct = round(v2_s1_hits / v2_flights_window * 100.0, 1)
        v2_score = round(sum(v2_scores) / v2_flights_window, 1)
        v2_grade = grade_band_v2(v2_score)
    else:
        main_within_lock_pct = 100.0
        v2_median_t_task = 0
        v2_s1_pct = 100.0
        v2_score = 100.0
        v2_grade = "A"

    return {
        "total_main": len(main_all),
        "total_sub": len(sub_all),
        "window_main": n_main,
        "window_sub": n_sub,
        "lean_landed_pct": lean_landed_pct,
        "main_under_85k_pct": main_under_85k_pct,
        "sprint_success_pct": sprint_success_pct,
        "p75_post80k_slope": p75_post80k_slope,
        "median_calls": median_calls,
        "delegated_vs_inline": delegated_vs_inline,
        "top_driver": top_driver,
        "driver_freq": driver_freq,
        "sub_under_65k_pct": sub_under_65k_pct,
        "sub_under_110k_pct": sub_under_110k_pct,
        "swarm_workers_recent": swarm_workers_recent,
        "mode_fit": mode_fit,
        "band_slopes": {
            "climb_0_50k": _band_avg(main_recent, "climb_0_50k"),
            "mid_50_80k": _band_avg(main_recent, "mid_50_80k"),
            "post_80k": _band_avg(main_recent, "post_80k", wp_key="80k"),
        },
        "v2_flights_window": v2_flights_window,
        "main_within_lock_pct": main_within_lock_pct,
        "v2_median_t_task": v2_median_t_task,
        "v2_s1_pct": v2_s1_pct,
        "v2_score": v2_score,
        "v2_grade": v2_grade,
        "v2_flag_counts": v2_flag_counts,
    }


__all__ = [
    "DEFAULT_LEDGER_PATH",
    "HEAD_READ_BYTES",
    "MAX_FULL_READ_BYTES",
    "POSSIBLE_ROOTS",
    "SPARK_CHARS",
    "TAIL_READ_BYTES",
    "TRANSCRIPT_GLOB",
    "_CONV_ID_RE",
    "_DEFAULT_LEDGER_PATH",
    "_has_forked_swarm_worker_marker",
    "_parse_flight_epochs_internal",
    "_parse_iso_ts",
    "_parse_transcript_for_three_tier",
    "_pb_fields",
    "_pb_varint",
    "_peek_latest_model",
    "_peek_live_transcript_state",
    "_percentile",
    "_read_single_jsonl_with_stats",
    "_tail_has_forked_swarm_system_message",
    "_varint",
    "build_sparkline",
    "classify_top_driver",
    "compute_mode_fit_forensics",
    "compute_slopes",
    "detect_is_subagent",
    "extract_ledger_month",
    "fmt_tokens",
    "get_titles",
    "inspect_ledger_health",
    "list_ledger_shards",
    "load_calibration_summary",
    "lookup_model_from_db",
    "parse_flight_epochs",
    "parse_iso_ts",
    "parse_transcript_for_three_tier",
    "pb",
    "pb_fields",
    "pb_varint",
    "peek_live_transcript",
    "read_ledger_records",
    "rotate_ledger_monthly",
    "upsert_ledger_records",
]
