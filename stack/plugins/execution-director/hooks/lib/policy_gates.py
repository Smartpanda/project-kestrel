"""Pure stdlib policy gates, thresholds, rubric scoring, and hook state helpers.

Acyclic base module: ZERO imports from transcript_telemetry.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import sys
import tempfile
from pathlib import Path
from typing import Any

# ---------------------------------------------------------------------------
# Constants & Thresholds
# ---------------------------------------------------------------------------

MODEL_TIERS = ("carbon", "neon", "helium", "hydrogen", "flash", "claude", "other")
HIGH_COST_MODEL_KEYS = ("carbon", "argon", "opus", "sonnet")

V2_RUBRIC_WEIGHTS = {
    "task_economy": 40,
    "first_pass_survival": 30,
    "glide_path": 20,
    "telemetry_overhead": 10,
}

TIER_TARGETS = {
    1: (65_000, 90_000),
    2: (110_000, 155_000),
    3: (160_000, 220_000),
}

S1_THRESHOLDS = {
    "target_pct": 75.0,
    "warning_min_pct": 55.0,
}

CIRCUIT_BREAKERS = {
    "standard": 85_000,
    "carbon_main": 85_000,
    "hydrogen_inline": 120_000,
    "subagent_gate": 75_000,
    "subagent_hard_cap": 110_000,
}

RUFF_FAST_GATE_SELECT: tuple[str, ...] = ("E9", "F63", "F7", "F82")
RUFF_FAST_GATE_TIMEOUT_SEC: float = 0.45

_SWARM_BOARD_TOOLS = frozenset({"read_board", "post_board", "swarm_board", "claim_task"})
_SUBAGENT_110K_GATED_TOOLS = frozenset(
    {"run_command", "edit_file", "invoke_subagent", "write_file", "read_file", "swarm"}
)

FORCE_FLAG_RE = re.compile(
    r"(--no-verify|git\s+push\s+[^\n]*--force|git\s+reset\s+--hard)"
)

SYMPTOM_PATTERNS = [
    re.compile(r"@ts-ignore"),
    re.compile(r"@ts-expect-error"),
    re.compile(r"eslint-disable"),
    re.compile(r"except:\s*pass"),
    re.compile(r"catch\s*\([^)]*\)\s*\{\s*\}"),
    re.compile(r"time\.sleep\("),
    re.compile(r"setTimeout\("),
]

NONZERO_EXIT_RE = re.compile(r"Command exited with code ([1-9]\d*)")
SWARM_WORKER_TAG_RE = re.compile(
    r"(?:^|\n)\s*<swarm_worker>(?:[\s\S]*?</swarm_worker>|\s*\n)"
)
FORKED_SWARM_MSG_RE = re.compile(
    r"(?:^|\n)\[Message\]\s+timestamp=\S+\s+sender=coordinator\b"
)
_FORKED_SWARM_RE = re.compile(
    r"you are (?:running as )?(?:a )?(?:swarm|forked) worker|swarm_worker_id|swarm board protocol",
    re.IGNORECASE,
)
VIDEO_EXT_RE = re.compile(r"\.(mp4|webm|mov|mkv|avi|m4v)$", re.IGNORECASE)
IMAGE_EXT_RE = re.compile(r"\.(png|jpe?g|webp|gif|bmp|tiff?)$", re.IGNORECASE)

_DEFAULT_STATE_DIR = "/tmp"


# ---------------------------------------------------------------------------
# Model & Tier Gates
# ---------------------------------------------------------------------------

def _is_hydrogen_model(model_name: str) -> bool:
    return "hydrogen" in str(model_name or "").lower()


def _is_carbon_model(model_name: str) -> bool:
    return "carbon" in str(model_name or "").lower()


def _is_neon_model(model_name: str) -> bool:
    return "neon" in str(model_name or "").lower()


def _is_helium_model(model_name: str) -> bool:
    return "helium" in str(model_name or "").lower()


def classify_model_tier(model_name: str) -> str:
    """Classify a model string into one of the 3-tier telemetry buckets."""
    m = str(model_name or "").lower()
    if "hydrogen" in m:
        return "hydrogen"
    if "carbon" in m:
        return "carbon"
    if "neon" in m:
        return "neon"
    if "helium" in m:
        return "helium"
    if "flash" in m:
        return "flash"
    if any(k in m for k in ("opus", "sonnet", "haiku", "claude")):
        return "claude"
    return "other"


def _is_neon_target(child_model: str, child_type: str) -> bool:
    return (
        "neon" in str(child_model or "").lower()
        or str(child_type or "").strip().lower() == "neon-lead"
    )


def is_intentional_neon_squadron(subagent_calls: int, neon_subagent_calls: int) -> bool:
    """True when Main dispatched 1-3 Neon leads with <3 non-Neon direct subagents."""
    non_neon = max(0, int(subagent_calls) - int(neon_subagent_calls))
    return 1 <= int(neon_subagent_calls) <= 3 and non_neon < 3


def _main_lock_threshold(model_name: str) -> int:
    return (
        CIRCUIT_BREAKERS["hydrogen_inline"]
        if _is_hydrogen_model(model_name)
        else CIRCUIT_BREAKERS["standard"]
    )


# ---------------------------------------------------------------------------
# v2 Rubric & Glide Path
# ---------------------------------------------------------------------------

def grade_band_v2(score: float) -> str:
    if score >= 85:
        return "A"
    if score >= 70:
        return "B"
    if score >= 55:
        return "C"
    return "D"


def classify_glide_path(
    quota_used_pct: float,
    hours_since_reset: float,
    hours_to_reset: float | None = None,
) -> dict[str, Any]:
    """Compute Delta_G = Quota_Used_Pct - (Hours_Since_Reset / 168) and mode."""
    h_since = max(0.0, min(168.0, float(hours_since_reset)))
    h_rem = (
        max(0.0, 168.0 - h_since)
        if hours_to_reset is None
        else max(0.0, float(hours_to_reset))
    )
    q_raw = float(quota_used_pct)
    if q_raw > 1.0:
        q_raw /= 100.0
    q_used = max(0.0, min(1.0, q_raw))
    q_rem = 1.0 - q_used
    delta_g = round(q_used - (h_since / 168.0), 4)
    if h_rem <= 36.0 and q_rem >= 0.20:
        state = "AFTERBURNER"
    elif q_rem <= 0.10 or (delta_g > 0.15 and h_rem > 36.0):
        state = "CONSERVE"
    elif delta_g <= 0.15:
        state = "CRUISE"
    else:
        state = "CONSERVE"
    return {
        "delta_g": delta_g,
        "state": state,
        "quota_remaining_pct": round(q_rem * 100.0, 1),
        "hours_to_reset": round(h_rem, 1),
    }


def coerce_nonneg_int(val: Any) -> int | None:
    """Parse a non-negative int, rejecting bool/None and unparseable values."""
    if val is None or isinstance(val, bool):
        return None
    try:
        return max(0, int(val))
    except (TypeError, ValueError):
        return None


_coerce_nonneg_int = coerce_nonneg_int


def classify_media_read_bloat(
    raw_path: str,
    ctx: int,
    is_subagent: bool,
    image_reads_under_50k: int,
) -> tuple[bool, int]:
    """Return (is_bloat, next_image_reads_under_50k) using the shared video/image rule."""
    if not raw_path:
        return False, image_reads_under_50k
    if VIDEO_EXT_RE.search(raw_path):
        return (is_subagent or ctx >= 35_000), image_reads_under_50k
    if IMAGE_EXT_RE.search(raw_path):
        if ctx < 50_000 and image_reads_under_50k < 2:
            return False, image_reads_under_50k + 1
        return True, image_reads_under_50k
    return False, image_reads_under_50k


def classify_flight_tier(calls: int, t_env: int, sub_calls: int) -> int:
    """Classify a task flight into Tier 1, Tier 2, or Tier 3."""
    if calls <= 4 and t_env <= 75_000 and sub_calls == 0:
        return 1
    if sub_calls >= 3 or calls >= 18 or t_env > 155_000:
        return 3
    return 2


def compute_main_clean_ceiling(
    lock_limit: int,
    delegated_after_gate: bool,
    strike_trips: int,
) -> int:
    """Return the clean context ceiling for a Main flight."""
    bonus = (
        10_000
        if (
            delegated_after_gate
            and strike_trips == 0
            and lock_limit < CIRCUIT_BREAKERS["hydrogen_inline"]
        )
        else 0
    )
    return lock_limit + bonus


def extract_epoch_peaks(
    call_contexts: list[int],
    compaction_drop_tokens: int = 15_000,
    compaction_ratio: float = 0.75,
) -> list[int]:
    """Split a flat call context sequence into epochs at compaction drops and return each epoch peak."""
    if not call_contexts:
        return []
    peaks: list[int] = []
    cur_peak = 0
    prev_ctx = 0
    seen_any = False
    for raw_ctx in call_contexts:
        ctx = _coerce_nonneg_int(raw_ctx)
        if ctx is None:
            continue
        if not seen_any:
            seen_any = True
            cur_peak = ctx
        elif prev_ctx - ctx >= compaction_drop_tokens or (
            prev_ctx > 0 and ctx < prev_ctx * compaction_ratio
        ):
            peaks.append(cur_peak)
            cur_peak = ctx
        else:
            cur_peak = max(cur_peak, ctx)
        prev_ctx = ctx
    if not seen_any:
        return []
    peaks.append(cur_peak)
    return peaks


def score_task_flight_v2(
    call_peaks: list[int],
    tier: int = 2,
    verified: bool = True,
    first_pass_clean: bool | None = None,
    delta_g: float = 0.0,
    hours_to_reset: float = 100.0,
    same_file_repeat_calls: int = 0,
    manual_shuttle_minutes: float = 0.0,
    throttled_frontline: bool = False,
    window_minutes: float | None = None,
    strike1_retries: int = 0,
) -> dict[str, Any]:
    """Score a single task_flight under the v2 100-pt Outcome-Weighted Rubric."""
    target, ceiling = TIER_TARGETS.get(tier, TIER_TARGETS[2])
    clean_peaks = [
        p for raw_p in (call_peaks or []) if (p := _coerce_nonneg_int(raw_p)) is not None
    ]
    flags: list[str] = []
    if not clean_peaks:
        if manual_shuttle_minutes > 2.0 and delta_g <= 0.15:
            flags.append("SHUTTLE_TAX")
        if throttled_frontline and (delta_g < -0.10 or hours_to_reset <= 36.0):
            flags.append("THRUST_HOARDING")
        glide_pts = 20.0 - (8.0 if "THRUST_HOARDING" in flags else 0.0)
        overhead_penalty = 4.0 * sum(
            1 for f in ("STARVATION_LOOP", "SALAMI_SLICE", "SHUTTLE_TAX") if f in flags
        )
        overhead_pts = max(0.0, 10.0 - overhead_penalty)
        total = round(max(0.0, min(100.0, glide_pts + overhead_pts)), 1)
        return {
            "t_task": 0,
            "tier": tier,
            "calls": 0,
            "first_pass_clean": False,
            "score": total,
            "grade": grade_band_v2(total),
            "breakdown": {
                "task_economy": 0.0,
                "first_pass_survival": 0.0,
                "glide_path": glide_pts,
                "telemetry_overhead": overhead_pts,
            },
            "flags": flags,
        }

    n_calls = len(clean_peaks)
    t_task = sum(clean_peaks)
    max_peak = max(clean_peaks, default=0)
    is_s1 = bool(verified) and (
        first_pass_clean
        if first_pass_clean is not None
        else (n_calls == 1 and strike1_retries == 0)
    )

    avg_call = t_task / n_calls
    if avg_call <= 80_000 and (
        strike1_retries > 0
        or n_calls >= 3
        or (n_calls > 1 and not is_s1)
    ):
        flags.append("STARVATION_LOOP")
    if n_calls > 1 and (
        (
            window_minutes is not None
            and window_minutes <= 15.0
            and max_peak <= 80_000
            and t_task > 85_000
        )
        or same_file_repeat_calls >= 2
    ):
        flags.append("SALAMI_SLICE")
    if manual_shuttle_minutes > 2.0 and delta_g <= 0.15:
        flags.append("SHUTTLE_TAX")
    if throttled_frontline and (delta_g < -0.10 or hours_to_reset <= 36.0):
        flags.append("THRUST_HOARDING")

    if not verified:
        econ_pts = 0.0
    elif t_task <= target:
        econ_pts = float(V2_RUBRIC_WEIGHTS["task_economy"])
    elif t_task <= ceiling:
        ratio = (t_task - target) / max(1, ceiling - target)
        econ_pts = round(40.0 - 25.0 * ratio, 1)
    else:
        over = min(1.0, (t_task - ceiling) / max(1, ceiling))
        econ_pts = round(max(0.0, 15.0 * (1.0 - over)), 1)

    s1_pts = 30.0 if is_s1 else (12.0 if verified else 0.0)
    glide_pts = 20.0 - (8.0 if "THRUST_HOARDING" in flags else 0.0)
    overhead_penalty = 4.0 * sum(
        1 for f in ("STARVATION_LOOP", "SALAMI_SLICE", "SHUTTLE_TAX") if f in flags
    )
    overhead_pts = max(0.0, 10.0 - overhead_penalty)

    total = round(max(0.0, min(100.0, econ_pts + s1_pts + glide_pts + overhead_pts)), 1)
    return {
        "t_task": t_task,
        "tier": tier,
        "calls": n_calls,
        "first_pass_clean": is_s1,
        "score": total,
        "grade": grade_band_v2(total),
        "breakdown": {
            "task_economy": econ_pts,
            "first_pass_survival": s1_pts,
            "glide_path": glide_pts,
            "telemetry_overhead": overhead_pts,
        },
        "flags": flags,
    }


# ---------------------------------------------------------------------------
# Tool / Path / Advisory Helpers
# ---------------------------------------------------------------------------

def decode_arg_str(val: Any) -> str:
    """Decode transcript tool_calls args that may be JSON-quoted strings."""
    if val is None:
        return ""
    if isinstance(val, str):
        s = val.strip()
        if len(s) >= 2 and s[0] == '"' and s[-1] == '"':
            try:
                parsed = json.loads(s)
                if isinstance(parsed, str):
                    return parsed
            except json.JSONDecodeError:
                pass
        return val
    return str(val)


_decode_arg_str = decode_arg_str


def normalize_tool_path(path: str) -> str:
    """Strip whitespace and expand leading ~ in a tool path argument."""
    if not path:
        return ""
    return os.path.expanduser(path.strip())


def is_ops_log_path(path: str) -> bool:
    expanded = normalize_tool_path(path)
    if not expanded:
        return False
    norm = expanded.replace("\\", "/").lower()
    return Path(expanded).name == "OPS_LOG.md" and "/souls/" in norm


def is_soul_doc_path(path: str) -> bool:
    expanded = normalize_tool_path(path)
    if not expanded:
        return False
    norm = expanded.replace("\\", "/").lower()
    return (
        "/souls/" in norm
        and "/scripts/" not in norm
        and "/tests/" not in norm
        and Path(expanded).name
        in (
            "SOUL.md",
            "ENTITY.md",
            "OPS_LOG.md",
            "OPS_ARCHIVE.md",
            "AVATAR_SPEC.md",
            "REGISTRY.yaml",
            "README.md",
            "skills.json",
        )
    )


def is_scratch_or_state_path(path: str) -> bool:
    expanded = normalize_tool_path(path)
    if not expanded:
        return False
    if is_ops_log_path(expanded):
        return True
    if "/scratch/" in expanded or expanded.startswith("scratch/"):
        return True
    if Path(expanded).name == "CURRENT_STATE.md":
        return True
    return (
        "/.gemini/antigravity" in expanded
        and "/brain/" in expanded
        and ".system_generated/logs/" not in expanded
    )


def is_skill_or_doc_read(path: str) -> bool:
    expanded = normalize_tool_path(path)
    if not expanded:
        return False
    if is_soul_doc_path(expanded):
        return True
    if Path(expanded).name in ("SKILL.md", "AGENTS.md", "GEMINI.md"):
        return True
    if (
        "/.gemini/antigravity/builtin/skills/" in expanded
        or "/.gemini/antigravity/builtin/skills/" in expanded
    ):
        return True
    return (
        "/.gemini/config/" in expanded
        and "/skills" in expanded
        and "/scripts/" not in expanded
        and "/hooks/" not in expanded
    )


def _parse_opt_int(val: Any) -> int | None:
    if val is None or val == "" or isinstance(val, bool):
        return None
    if isinstance(val, int):
        return val
    try:
        s = decode_arg_str(val).strip()
        return int(s) if s else None
    except (TypeError, ValueError):
        return None


def _normalize_read_range(args: dict[str, Any]) -> tuple[int, int]:
    s = _parse_opt_int(args.get("StartLine"))
    e = _parse_opt_int(args.get("EndLine"))
    start = int(s) if s else 1
    end = int(e) if e else 10**9
    if start < 1:
        start = 1
    if end < start:
        end = start
    return start, end


def _file_exceeds_lines(path: str, max_lines: int) -> bool:
    if not path:
        return False
    p = Path(path)
    if not p.is_file():
        return False
    try:
        count = 0
        with p.open("rb") as fh:
            for _ in fh:
                count += 1
                if count > max_lines:
                    return True
    except OSError:
        return False
    return False


def _normalize_tool_call(payload: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    if not isinstance(payload, dict):
        return "", {}
    raw_tc = payload.get("toolCall")
    if not isinstance(raw_tc, dict):
        raw_tc = {}
    tool_name = str(raw_tc.get("name") or payload.get("toolName") or "")
    raw_args = raw_tc.get("args")
    if raw_args is None:
        raw_args = payload.get("toolArgs") or payload.get("tool_input")
    if isinstance(raw_args, dict):
        args: dict[str, Any] = raw_args
    elif isinstance(raw_args, str):
        try:
            parsed = json.loads(raw_args)
            args = parsed if isinstance(parsed, dict) else {}
        except (ValueError, TypeError):
            args = {}
    else:
        args = {}
    return tool_name, args


def _is_true_plan_spike(entry_ctx: int, peak_ctx: int) -> bool:
    return (entry_ctx < 25_000 and peak_ctx >= 25_000) or (
        entry_ctx >= 25_000 and (peak_ctx - entry_ctx) >= 10_000
    )


def _is_plan_mode_active(payload: dict[str, Any], state: dict[str, Any]) -> bool:
    return (
        payload.get("planMode") is True
        or payload.get("isPlanMode") is True
        or bool(state.get("in_plan_mode"))
        or bool(state.get("transcript_plan_mode"))
    )


def check_model_switch_advisory(
    state: dict[str, Any], model_name: str, current_ctx: int, is_plan_mode: bool
) -> str | None:
    norm = str(model_name or "").strip().lower()
    if not norm or norm == "unknown":
        return None
    prev_model = str(state.get("last_invoked_model") or "").strip().lower()
    prev_plan = state.get("last_invoked_plan_mode")
    state["last_invoked_model"] = norm
    state["last_invoked_plan_mode"] = bool(is_plan_mode)
    if (
        prev_model
        and norm != prev_model
        and current_ctx >= 40_000
        and bool(is_plan_mode) == bool(prev_plan)
        and not state.get("phase_handoff_pending")
    ):
        return (
            f"⚡ KV-CACHE PREFIX RESET: Model switched ({prev_model} -> {norm}) at "
            f"{current_ctx:,} tokens, forcing an uncached prefix re-prefill. "
            "Past 40k, stay on one model per thread or emit a New Chat Handoff."
        )
    return None


def command_failed(payload: dict[str, Any]) -> bool:
    if payload.get("error"):
        return True
    transcript_path = payload.get("transcriptPath", "")
    if not transcript_path:
        return False
    tp = Path(transcript_path)
    if not tp.exists():
        return False
    try:
        with tp.open("rb") as fh:
            fh.seek(0, os.SEEK_END)
            size = fh.tell()
            fh.seek(max(0, size - 8192), os.SEEK_SET)
            tail = fh.read().decode("utf-8", errors="replace").splitlines()
        for raw_line in tail[-3:]:
            line = raw_line.strip()
            if not line:
                continue
            try:
                entry = json.loads(line)
            except json.JSONDecodeError:
                continue
            if entry.get("status") == "ERROR":
                return True
            content = entry.get("content", "")
            if isinstance(content, str) and NONZERO_EXIT_RE.search(content):
                return True
    except OSError:
        return False
    return False


def introduces_symptom_patch(target: str, replacement: str) -> bool:
    for pattern in SYMPTOM_PATTERNS:
        if pattern.search(replacement) and not pattern.search(target):
            return True
    return False


# ---------------------------------------------------------------------------
# State Helpers
# ---------------------------------------------------------------------------

def default_state(last_user_input: str = "") -> dict[str, Any]:
    return {
        "last_user_input": last_user_input,
        "consecutive_cmd_failures": 0,
        "cmd_run_since_edit": {},
        "edit_cycles": {},
        "raw_edits": {},
        "warned_since_reset": False,
        "skill_read_since_trip": False,
        "is_subagent": False,
        "model_name": "",
        "checkpoint_epoch": 0,
        "last_checkpoint_step": -1,
        "last_context_tokens": 0,
        "peak_context_tokens": 0,
        "epoch_peak_context_tokens": 0,
        "warned_50k_epoch": -1,
        "warned_gate_epoch": -1,
        "warned_exhausted_epoch": -1,
        "warned_85k_lock_epoch": -1,
        "warned_120k_epoch": -1,
        "warned_plan_25k_epoch": -1,
        "plan_handoff_over_25k": False,
        "in_plan_mode": False,
        "plan_read_files": {},
        "plan_entry_ctx": 0,
        "plan_peak_ctx": 0,
        "plan_phase_step_anchor": -1,
        "plan_exited_anchor": -1,
        "transcript_plan_mode": False,
        "gate_action": "",
        "gate_call_idx": 0,
        "gate_safe_runway_calls": 0,
        "deep_bloat_ack_turn": False,
        "file_read_counts": {},
        "file_read_ranges": {},
        "slice_paging_counts": {},
        "pending_post_tool_notes": [],
        "symbol_maps_shown": [],
        "phase_handoff_pending": False,
        "new_user_turn_pending": False,
        "last_invoked_model": "",
        "last_invoked_plan_mode": False,
        "subagent_90k_batch_ctx": 0,
        "subagent_90k_batch_count": 0,
        "bloat_drivers": {
            "media_reads": 0,
            "plan_spikes": 0,
            "repeated_file_reads": 0,
            "slice_paging": 0,
            "inline_cmd_loop": 0,
        },
    }


def reset_thrash_only(
    state: dict[str, Any], last_user_input: str, new_turn: bool = True
) -> dict[str, Any]:
    """Reset only Expertise Gate thrash fields; preserve flight/epoch/gate/bloat state."""
    state["last_user_input"] = last_user_input
    state["consecutive_cmd_failures"] = 0
    state["cmd_run_since_edit"] = {}
    state["edit_cycles"] = {}
    state["raw_edits"] = {}
    state["warned_since_reset"] = False
    state["skill_read_since_trip"] = not new_turn
    if new_turn:
        state["deep_bloat_ack_turn"] = False
        state["new_user_turn_pending"] = True
    return state


def reset_for_compaction(state: dict[str, Any]) -> dict[str, Any]:
    """Reset epoch-scoped gate and plan-tracking fields on compaction."""
    state["gate_action"] = ""
    state["deep_bloat_ack_turn"] = False
    state["new_user_turn_pending"] = False
    state["plan_handoff_over_25k"] = False
    state["in_plan_mode"] = False
    state["transcript_plan_mode"] = False
    state["plan_read_files"] = {}
    state["plan_entry_ctx"] = 0
    state["plan_peak_ctx"] = 0
    state["subagent_90k_batch_ctx"] = 0
    state["subagent_90k_batch_count"] = 0
    return state


def state_file_for(conversation_id: str, state_dir: Path | None = None) -> Path:
    safe_id = re.sub(r"[^a-zA-Z0-9_.-]", "_", conversation_id or "default")
    base = (
        Path(state_dir)
        if state_dir is not None
        else Path(os.environ.get("AGY_STATE_DIR", _DEFAULT_STATE_DIR))
    )
    return base / f"agy-expertise-gate-{safe_id}.json"


def load_state(path: Path, last_user_input: str) -> dict[str, Any]:
    if path.exists():
        corrupt = False
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                base = default_state(data.get("last_user_input", last_user_input))
                merged = dict(base)
                merged.update(data)
                if not isinstance(merged.get("bloat_drivers"), dict):
                    merged["bloat_drivers"] = dict(base["bloat_drivers"])
                else:
                    merged_bd = dict(base["bloat_drivers"])
                    merged_bd.update(merged["bloat_drivers"])
                    merged["bloat_drivers"] = merged_bd
                if not isinstance(merged.get("file_read_counts"), dict):
                    merged["file_read_counts"] = {}
                if not isinstance(merged.get("file_read_ranges"), dict):
                    merged["file_read_ranges"] = {}
                if not isinstance(merged.get("slice_paging_counts"), dict):
                    merged["slice_paging_counts"] = {}
                if not isinstance(merged.get("plan_read_files"), dict):
                    merged["plan_read_files"] = {}
                if not isinstance(merged.get("pending_post_tool_notes"), list):
                    merged["pending_post_tool_notes"] = []
                if not isinstance(merged.get("symbol_maps_shown"), list):
                    merged["symbol_maps_shown"] = []
                if last_user_input and merged.get("last_user_input") != last_user_input:
                    return reset_thrash_only(merged, last_user_input, new_turn=True)
                return merged
            corrupt = True
        except json.JSONDecodeError:
            corrupt = True
        except OSError:
            pass
        if corrupt:
            with contextlib.suppress(OSError):
                os.replace(path, path.with_suffix(".corrupt"))
            if os.environ.get("AGY_HOOK_DEBUG"):
                sys.stderr.write(f"[expertise-gate] recovered corrupt state: {path}\n")
    return default_state(last_user_input)


def save_state(path: Path, state: dict[str, Any]) -> None:
    payload = json.dumps(state)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent)
    )
    replaced = False
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(payload)
            fh.flush()
        os.replace(tmp_name, path)
        replaced = True
    finally:
        if not replaced:
            with contextlib.suppress(OSError):
                os.unlink(tmp_name)


__all__ = [
    "CIRCUIT_BREAKERS",
    "FORCE_FLAG_RE",
    "FORKED_SWARM_MSG_RE",
    "HIGH_COST_MODEL_KEYS",
    "IMAGE_EXT_RE",
    "MODEL_TIERS",
    "NONZERO_EXIT_RE",
    "RUFF_FAST_GATE_SELECT",
    "RUFF_FAST_GATE_TIMEOUT_SEC",
    "S1_THRESHOLDS",
    "SWARM_WORKER_TAG_RE",
    "SYMPTOM_PATTERNS",
    "TIER_TARGETS",
    "V2_RUBRIC_WEIGHTS",
    "VIDEO_EXT_RE",
    "_DEFAULT_STATE_DIR",
    "_FORKED_SWARM_RE",
    "_SUBAGENT_110K_GATED_TOOLS",
    "_SWARM_BOARD_TOOLS",
    "_coerce_nonneg_int",
    "_decode_arg_str",
    "_file_exceeds_lines",
    "_is_carbon_model",
    "_is_helium_model",
    "_is_hydrogen_model",
    "_is_neon_model",
    "_is_neon_target",
    "_is_plan_mode_active",
    "_is_true_plan_spike",
    "_main_lock_threshold",
    "_normalize_read_range",
    "_normalize_tool_call",
    "_parse_opt_int",
    "check_model_switch_advisory",
    "classify_flight_tier",
    "classify_glide_path",
    "classify_media_read_bloat",
    "classify_model_tier",
    "coerce_nonneg_int",
    "command_failed",
    "compute_main_clean_ceiling",
    "decode_arg_str",
    "default_state",
    "extract_epoch_peaks",
    "grade_band_v2",
    "introduces_symptom_patch",
    "is_intentional_neon_squadron",
    "is_ops_log_path",
    "is_scratch_or_state_path",
    "is_skill_or_doc_read",
    "is_soul_doc_path",
    "load_state",
    "normalize_tool_path",
    "reset_for_compaction",
    "reset_thrash_only",
    "save_state",
    "score_task_flight_v2",
    "state_file_for",
]
