#!/usr/bin/env python3
"""
Expertise Over Enthusiasm & Flight-Model Context Telemetry Hook.

Combines:
1. Expertise Gate: per-conversation consecutive command failures, edit-verify cycles,
   symptom-patching edits, and force/bypass CLI flags (Strike-2 warn, Strike-3 ask).
2. Flight-Model Telemetry & Calibration: parses transcript context trajectories into
   compaction epochs, maintains a JSONL calibration ledger, injects calibrated runway
   gates (50k climb, 80k/60k forecast, sprint budget exhaustion, 120k busted-sprint),
   and enforces media read_file guards and subagent 85k / main 120k safety nets.
"""

from __future__ import annotations

import argparse
import ast
import contextlib
import glob
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

_PLUGIN_ROOT = str(Path(__file__).resolve().parent.parent)
if _PLUGIN_ROOT not in sys.path:
    sys.path.insert(0, _PLUGIN_ROOT)

from hooks.lib.policy_gates import (  # noqa: E402
    _DEFAULT_STATE_DIR,
    FORCE_FLAG_RE,
    HIGH_COST_MODEL_KEYS,
    IMAGE_EXT_RE,
    NONZERO_EXIT_RE,
    RUFF_FAST_GATE_SELECT,
    RUFF_FAST_GATE_TIMEOUT_SEC,
    VIDEO_EXT_RE,
    _file_exceeds_lines,
    _is_carbon_model,
    _is_helium_model,
    _is_hydrogen_model,
    _is_neon_model,
    _is_plan_mode_active,
    _is_true_plan_spike,
    _main_lock_threshold,
    _normalize_read_range,
    _normalize_tool_call,
    _parse_opt_int,
    check_model_switch_advisory,
    classify_media_read_bloat,
    coerce_nonneg_int,
    command_failed,
    decode_arg_str,
    default_state,
    introduces_symptom_patch,
    is_scratch_or_state_path,
    is_skill_or_doc_read,
    load_state,
    normalize_tool_path,
    reset_for_compaction,
    reset_thrash_only,
    save_state,
)
from hooks.lib.policy_gates import (  # noqa: E402
    _SUBAGENT_110K_GATED_TOOLS as _SUBAGENT_110K_GATED_TOOLS,
)
from hooks.lib.policy_gates import _SWARM_BOARD_TOOLS as _SWARM_BOARD_TOOLS  # noqa: E402
from hooks.lib.policy_gates import CIRCUIT_BREAKERS as CIRCUIT_BREAKERS  # noqa: E402
from hooks.lib.policy_gates import FORKED_SWARM_MSG_RE as FORKED_SWARM_MSG_RE  # noqa: E402
from hooks.lib.policy_gates import MODEL_TIERS as MODEL_TIERS  # noqa: E402
from hooks.lib.policy_gates import S1_THRESHOLDS as S1_THRESHOLDS  # noqa: E402
from hooks.lib.policy_gates import SWARM_WORKER_TAG_RE as SWARM_WORKER_TAG_RE  # noqa: E402
from hooks.lib.policy_gates import TIER_TARGETS as TIER_TARGETS  # noqa: E402
from hooks.lib.policy_gates import V2_RUBRIC_WEIGHTS as V2_RUBRIC_WEIGHTS  # noqa: E402
from hooks.lib.policy_gates import _is_neon_target as _is_neon_target  # noqa: E402
from hooks.lib.policy_gates import classify_glide_path as classify_glide_path  # noqa: E402
from hooks.lib.policy_gates import classify_model_tier as classify_model_tier  # noqa: E402
from hooks.lib.policy_gates import grade_band_v2 as grade_band_v2  # noqa: E402
from hooks.lib.policy_gates import (  # noqa: E402
    is_intentional_neon_squadron as is_intentional_neon_squadron,
)
from hooks.lib.policy_gates import is_ops_log_path as is_ops_log_path  # noqa: E402
from hooks.lib.policy_gates import is_soul_doc_path as is_soul_doc_path  # noqa: E402
from hooks.lib.policy_gates import score_task_flight_v2 as score_task_flight_v2  # noqa: E402
from hooks.lib.policy_gates import state_file_for as _lib_state_file_for  # noqa: E402
from hooks.lib.transcript_telemetry import (  # noqa: E402
    DEFAULT_LEDGER_PATH as _LIB_DEFAULT_LEDGER_PATH,
)
from hooks.lib.transcript_telemetry import (  # noqa: E402
    TAIL_READ_BYTES,
    TRANSCRIPT_GLOB,
    _parse_flight_epochs_internal,
    _peek_latest_model,
    _peek_live_transcript_state,
    inspect_ledger_health,
    lookup_model_from_db,
    parse_flight_epochs,
)
from hooks.lib.transcript_telemetry import (  # noqa: E402
    compute_mode_fit_forensics as compute_mode_fit_forensics,
)
from hooks.lib.transcript_telemetry import detect_is_subagent as _lib_detect_is_subagent  # noqa: E402
from hooks.lib.transcript_telemetry import extract_ledger_month as extract_ledger_month  # noqa: E402
from hooks.lib.transcript_telemetry import list_ledger_shards as list_ledger_shards  # noqa: E402
from hooks.lib.transcript_telemetry import (  # noqa: E402
    load_calibration_summary as _lib_load_calibration_summary,
)
from hooks.lib.transcript_telemetry import (  # noqa: E402
    read_ledger_records as _lib_read_ledger_records,
)
from hooks.lib.transcript_telemetry import (  # noqa: E402
    rotate_ledger_monthly as _lib_rotate_ledger_monthly,
)
from hooks.lib.transcript_telemetry import (  # noqa: E402
    upsert_ledger_records as _lib_upsert_ledger_records,
)

SKILL_PATH = str(
    Path.home() / ".gemini/config/plugins/execution-director/skills/expertise-gate/SKILL.md"
)
_DEFAULT_LEDGER_PATH = str(_LIB_DEFAULT_LEDGER_PATH)

_INIT_LEDGER_ENV = os.environ.get("AGY_FLIGHT_LEDGER_PATH", _DEFAULT_LEDGER_PATH)
_INIT_STATE_ENV = os.environ.get("AGY_STATE_DIR", _DEFAULT_STATE_DIR)

LEDGER_PATH = Path(_INIT_LEDGER_ENV)
STATE_DIR = Path(_INIT_STATE_ENV)


def _get_ledger_path() -> Path:
    if str(LEDGER_PATH) != _INIT_LEDGER_ENV:
        return LEDGER_PATH
    return Path(os.environ.get("AGY_FLIGHT_LEDGER_PATH", str(LEDGER_PATH)))


def _get_state_dir() -> Path:
    if str(STATE_DIR) != _INIT_STATE_ENV:
        return STATE_DIR
    return Path(os.environ.get("AGY_STATE_DIR", str(STATE_DIR)))


def state_file_for(conversation_id: str) -> Path:
    return _lib_state_file_for(conversation_id, state_dir=_get_state_dir())


def detect_is_subagent(transcript_path: str | Path) -> bool:
    return _lib_detect_is_subagent(transcript_path, tail_read_bytes=TAIL_READ_BYTES)


def read_ledger_records(include_archives: bool = True) -> list[dict[str, Any]]:
    return _lib_read_ledger_records(
        ledger_path=_get_ledger_path(), include_archives=include_archives
    )


def upsert_ledger_records(
    records: list[dict[str, Any]], active_month: str | None = None
) -> int:
    return _lib_upsert_ledger_records(
        records, ledger_path=_get_ledger_path(), active_month=active_month
    )


def rotate_ledger_monthly(
    active_month: str | None = None, dry_run: bool = False
) -> dict[str, Any]:
    return _lib_rotate_ledger_monthly(
        ledger_path=_get_ledger_path(), active_month=active_month, dry_run=dry_run
    )


def inspect_active_ledger_health() -> dict[str, Any]:
    return inspect_ledger_health(_get_ledger_path())


def load_calibration_summary() -> dict[str, Any]:
    _, ops_by_soul = scan_ops_archive_ungraduated()
    return _lib_load_calibration_summary(
        ledger_path=_get_ledger_path(), ops_by_soul=ops_by_soul
    )


OPS_ARCHIVE_EVICT_RE = re.compile(r"^- \[evicted:[^\]]+\]")
OPS_ARCHIVE_DATE_RE = re.compile(r"\*\*(\d{4}-\d{2}-\d{2})(?: \[[^\]]+\])?:\*\*")


def _is_unreviewed_archive_line(line: str) -> bool:
    if not OPS_ARCHIVE_EVICT_RE.match(line):
        return False
    lower = line.lower()
    return "[graduated:" not in lower and "[wont-graduate:" not in lower


def scan_ops_archive_ungraduated(
    souls_dir: Path | None = None,
) -> tuple[int, dict[str, int]]:
    """Count ungraduated/undismissed `[evicted:...]` entries across soul/entity OPS_ARCHIVE.md files."""
    total, by_soul, _ = scan_ops_archive_debt(souls_dir=souls_dir)
    return total, by_soul


def scan_ops_archive_debt(
    souls_dir: Path | None = None,
) -> tuple[int, dict[str, int], int]:
    """Return (total_unreviewed, by_soul, oldest_age_days) excluding graduated/wont-graduate."""
    import datetime as _dt

    root = souls_dir or Path(
        os.environ.get("AGY_SOULS_DIR", str(Path.home() / ".gemini/config/souls"))
    ).expanduser()
    if not root.is_dir():
        return 0, {}, 0
    total = 0
    by_soul: dict[str, int] = {}
    oldest_age_days = 0
    today = _dt.date.today()
    try:
        entries = sorted(root.iterdir())
    except OSError:
        return 0, {}, 0
    for entry in entries:
        if not entry.is_dir():
            continue
        archive_path = entry / "OPS_ARCHIVE.md"
        if not archive_path.is_file():
            continue
        try:
            lines = archive_path.read_text(encoding="utf-8").splitlines()
        except OSError:
            continue
        count = 0
        for line in lines:
            if not _is_unreviewed_archive_line(line):
                continue
            count += 1
            date_match = OPS_ARCHIVE_DATE_RE.search(line)
            if date_match:
                try:
                    entry_date = _dt.date.fromisoformat(date_match.group(1))
                    age = (today - entry_date).days
                    if age > oldest_age_days:
                        oldest_age_days = age
                except ValueError:
                    pass
        if count > 0:
            by_soul[entry.name] = count
            total += count
    return total, by_soul, oldest_age_days


_SKIP_PRELOAD_AGENTS = (
    "game-modding",
    "game-dev",
    "web-dev",
    "flight-tracker",
    "edge-ops",
    "etl-scribe",
    "mesh-forge",
    "verify-gate",
)


def _resolve_active_soul(base: Path) -> str:
    candidate = (
        os.environ.get("AGY_ACTIVE_SOUL", "").strip()
        or str(_load_host_stack_env().get("active_soul", "")).strip()
        or "anansi"
    )
    if re.fullmatch(r"[a-z0-9-]+", candidate) and (base / candidate / "SOUL.md").is_file():
        return candidate
    return "anansi"


def _build_soul_session_preload(
    payload: dict[str, Any], souls_dir: Path | None = None
) -> str:
    agent_name = str(payload.get("agentName") or "").strip().lower()
    if agent_name in _SKIP_PRELOAD_AGENTS:
        return ""
    base = souls_dir or Path(
        os.environ.get("AGY_SOULS_DIR", str(Path.home() / ".gemini/config/souls"))
    ).expanduser()
    if agent_name in ("anansi", "kestrel") and (base / agent_name / "OPS_LOG.md").is_file():
        target_soul = agent_name
        targets = [base / target_soul / "OPS_LOG.md"]
    else:
        target_soul = _resolve_active_soul(base)
        targets = [base / target_soul / "SOUL.md", base / target_soul / "OPS_LOG.md"]
    blocks: list[str] = []
    for path in targets:
        if not path.is_file():
            continue
        try:
            raw = path.read_text(encoding="utf-8")
        except OSError:
            continue
        if len(raw) > 6000:
            continue
        stripped = re.sub(r"\A---\n.*?\n---\n+", "", raw, count=1, flags=re.DOTALL).strip()
        if stripped:
            blocks.append(stripped)
    if not blocks:
        return ""
    return (
        f"Active S.O.U.L Preloaded ({target_soul} — skip cold-start read_file on SOUL.md / OPS_LOG.md):\n\n"
        + "\n\n---\n\n".join(blocks)
    )


def _ensure_souls_fresh() -> None:
    import subprocess as _subprocess
    import sys as _sys

    souls_root = Path(
        os.environ.get("AGY_SOULS_DIR", str(Path.home() / ".gemini/config/souls"))
    ).expanduser()
    sync_script = souls_root / "scripts/sync_agents.py"
    if not sync_script.is_file():
        return
    with contextlib.suppress(OSError, _subprocess.SubprocessError):
        _subprocess.run(
            [_sys.executable, str(sync_script), "--ensure-fresh"],
            timeout=3,
            capture_output=True,
            check=False,
            env={**os.environ, "PATH": _augmented_exec_path()},
        )


def handle_session_start(payload: dict[str, Any], state: dict[str, Any]) -> dict[str, Any]:
    tp = payload.get("transcriptPath", "")
    is_subagent = detect_is_subagent(tp) if tp else state.get("is_subagent", False)
    state["is_subagent"] = is_subagent
    if is_subagent:
        return {}
    _ensure_souls_fresh()
    sections: list[str] = []
    summary = load_calibration_summary()
    has_scoreboard = summary["total_main"] >= 3
    ungrad_total, ungrad_by_soul, oldest_age_days = scan_ops_archive_debt()
    agent_name = str(payload.get("agentName") or "").strip().lower()
    if has_scoreboard:
        cal = summary
        ungrad_count = ungrad_total
        n_fl = cal.get("v2_flights_window") or cal.get("window_main") or 0
        v2_grade = cal.get("v2_grade")
        if v2_grade is None:
            v2_grade = "A"
        v2_score = cal.get("v2_score")
        if v2_score is None:
            v2_score = 100.0
        v2_median_t_task = cal.get("v2_median_t_task")
        if v2_median_t_task is None:
            v2_median_t_task = 0
        v2_s1_pct = cal.get("v2_s1_pct")
        if v2_s1_pct is None:
            v2_s1_pct = 100.0
        main_lock_pct = cal.get("main_within_lock_pct")
        if main_lock_pct is None:
            main_lock_pct = cal.get("main_under_85k_pct")
        if main_lock_pct is None:
            main_lock_pct = 100.0
        p75_slope = cal.get("p75_post80k_slope")
        if p75_slope is None:
            p75_slope = 0
        sb = (
            f"Flight Scoreboard (last {n_fl} main): "
            f"Grade {v2_grade} ({v2_score:.0f}) | "
            f"med T_task {v2_median_t_task:,} | "
            f"S_1 {v2_s1_pct:.0f}% | "
            f"lock(85k/120k) {main_lock_pct:.0f}% | "
            f"p75 post-80k +{p75_slope:,}/call | "
            f"archive {ungrad_count} ungrad"
        )
        if cal.get("top_driver") and cal["top_driver"] != "clean":
            sb += (
                f"\n#1 recent bloat pitfall: {cal['top_driver']} — "
                "delegate noisy loops to task-runner and respect 85k/120k model locks."
            )
        sections.append(sb)
    if (
        ungrad_total > 0
        and (ungrad_total > 5 or oldest_age_days > 7)
        and (has_scoreboard or agent_name not in ("game-modding", "game-dev", "web-dev", "flight-tracker"))
    ):
        breakdown = ", ".join(f"{k}:{v}" for k, v in sorted(ungrad_by_soul.items()))
        sections.append(
            f"OPS Archive Debt: {ungrad_total} ungraduated ({breakdown}) "
            "— promote recurring fixes to SKILL.md / FINDINGS.md "
            "(or use /learn for native rule/skill proposals; dispatch flight-tracker to triage)."
        )
    soul_preload = _build_soul_session_preload(payload)
    if soul_preload:
        sections.append(soul_preload)
    if not sections:
        return {}
    return {"injectSteps": [{"systemMessage": {"systemMessage": "\n\n".join(sections)}}]}


_USER_REQUEST_TAG_RE = re.compile(
    r"<USER_REQUEST>(.*?)</USER_REQUEST>", re.IGNORECASE | re.DOTALL
)


def _is_non_new_task_turn_input(text: str) -> bool:
    stripped = (text or "").strip()
    if not stripped:
        return True
    low = stripped.lower()
    if low.startswith(("[plan review]", "/compact")):
        return True
    if "run here anyway" in low:
        return True
    if "The user has approved this document." in stripped:
        m = _USER_REQUEST_TAG_RE.search(stripped)
        if m and not m.group(1).strip():
            return True
    return False


def handle_pre_invocation(payload: dict[str, Any], state: dict[str, Any]) -> dict[str, Any]:
    inject_steps: list[dict[str, Any]] = []
    state["subagent_90k_batch_ctx"] = 0
    state["subagent_90k_batch_count"] = 0
    new_user_turn = bool(state.pop("new_user_turn_pending", False))
    state["new_user_turn_pending"] = False
    raw_inv_num = coerce_nonneg_int(payload.get("invocationNum", 0))
    inv_num = raw_inv_num if raw_inv_num is not None else 0

    failures = state.get("consecutive_cmd_failures", 0)
    max_cycles = max(state.get("edit_cycles", {}).values(), default=0)
    max_raw = max(state.get("raw_edits", {}).values(), default=0)
    if (failures >= 2 or max_cycles >= 2 or max_raw >= 5) and not state.get(
        "warned_since_reset", False
    ):
        state["warned_since_reset"] = True
        inject_steps.append(
            {
                "systemMessage": {
                    "systemMessage": (
                        '🛑 EXPERTISE GATE TRIPPED ("Enthusiasm is a poor substitute for expertise"): '
                        "Detected 2+ consecutive command failures or repeated edit-test cycles on the same file. "
                        "STOP trial-and-error immediately. Before another edit or retry, read "
                        f"`{SKILL_PATH}` to reset this gate, state Knowns vs. Unknowns, and verify via "
                        "official docs, `--help`, or an isolated `task-runner` repro. "
                        "Escalate complex multi-hypothesis root causes via /boost or /plan, "
                        "and suggest /learn once a sticky correction is verified."
                    )
                }
            }
        )

    tp = payload.get("transcriptPath", "")
    model_name = payload.get("modelName", "") or ""
    epochs: list[dict[str, Any]] = []
    trailing_cp = False
    latest_cp_step = -1
    if tp and Path(tp).exists():
        is_subagent = detect_is_subagent(tp)
        state["is_subagent"] = is_subagent
        epochs, trailing_cp, latest_cp_step = _parse_flight_epochs_internal(
            tp, model_hint=model_name, full_scan=False
        )
    else:
        is_subagent = bool(state.get("is_subagent", False))

    prev_epoch = state.get("checkpoint_epoch", 0)
    prev_ctx = state.get("last_context_tokens", 0)
    prev_cp_step = state.get("last_checkpoint_step", -1)

    if epochs:
        cur = epochs[-1]
        is_subagent = cur["is_subagent"]
        state["is_subagent"] = is_subagent
        if trailing_cp and (latest_cp_step < 0 or latest_cp_step > prev_cp_step):
            epoch = prev_epoch + 1
            ctx = 0
            calls = 0
            recent_5_slope = 0
            sparkline = ""
            top_driver = "clean"
            model_name = model_name or cur["model"]
        else:
            ctx = cur["touchdown_ctx"]
            calls = cur["calls"]
            recent_5_slope = cur["slopes"]["recent_5"]
            sparkline = cur["sparkline"]
            top_driver = cur["top_driver"]
            model_name = model_name or cur["model"]
            compaction_drop = prev_ctx > 40_000 and (prev_ctx - ctx) > 25_000
            new_cp_seen = latest_cp_step >= 0 and prev_cp_step >= 0 and latest_cp_step > prev_cp_step
            if compaction_drop or new_cp_seen:
                epoch = max(prev_epoch + 1, cur["epoch_idx"])
            else:
                epoch = max(prev_epoch, cur["epoch_idx"])
    else:
        epoch = prev_epoch + (1 if (trailing_cp and latest_cp_step > prev_cp_step) else 0)
        ctx = 0 if trailing_cp else prev_ctx
        calls = 0
        recent_5_slope = 0
        sparkline = ""
        top_driver = "clean"

    if latest_cp_step >= 0:
        state["last_checkpoint_step"] = max(prev_cp_step, latest_cp_step)

    if epoch != prev_epoch:
        state["checkpoint_epoch"] = epoch
        state["gate_call_idx"] = 0
        state["gate_safe_runway_calls"] = 0
        reset_for_compaction(state)
        state["epoch_peak_context_tokens"] = ctx

    if model_name:
        state["model_name"] = model_name
    else:
        model_name = str(state.get("model_name") or "")
    main_hard_lock = _main_lock_threshold(model_name)
    state["last_context_tokens"] = ctx
    state["peak_context_tokens"] = max(state.get("peak_context_tokens", 0), ctx)
    state["epoch_peak_context_tokens"] = max(
        state.get("epoch_peak_context_tokens", 0), ctx
    )

    switch_advisory = check_model_switch_advisory(
        state, model_name, ctx, _is_plan_mode_active(payload, state)
    )
    if switch_advisory:
        inject_steps.append({"systemMessage": {"systemMessage": switch_advisory}})

    # At most ONE epoch-deduplicated Flight-Model message (highest severity first)
    if not is_subagent and ctx >= main_hard_lock and state.get("warned_85k_lock_epoch", -1) != epoch:
        state["warned_85k_lock_epoch"] = epoch
        lock_k = main_hard_lock // 1000
        if state.get("warned_gate_epoch", -1) != epoch:
            state["warned_gate_epoch"] = epoch
            state["gate_call_idx"] = calls
            state["gate_safe_runway_calls"] = 0
        card = (
            f"### {lock_k}k Hard Orchestrator Lock (`{ctx // 1000}k` tokens)\n"
            f"- **Trajectory:** `{sparkline or '█'}` (`{calls}` calls, recent `{recent_5_slope:+,}/call`, driver: `{top_driver}`)\n"
            "- **Lock Enforced:** Inline `run_command`, workspace `edit_file`/`write_file`, repeat/unsliced/`>150L` `read_file`, and `swarm(action=\"add\")` are `deny`. `invoke_subagent`, `swarm` (`status`/`kill`), plan mode, `/scratch/`/`brain/` writes, and `SKILL.md` reads stay `allow`."
        )
        sys_msg = (
            f"🚨 {lock_k}k HARD ORCHESTRATOR LOCK ({ctx:,} tokens): Inline `run_command`, non-scratch "
            "`edit_file`/`write_file`, repeat/unsliced/`>150L` `read_file`, and `swarm(action=\"add\")` are hard-denied (`deny`). "
            "`invoke_subagent`, non-`add` `swarm` (`status`/`kill`), plan mode, `/scratch/`/`CURRENT_STATE.md`/`brain/` writes, `SKILL.md` reads, "
            "and 1st-time `<=150L` sliced `read_file` stay `allow`. Pivot to `invoke_subagent`, New Chat Handoff, or `/compact`."
        )
        inject_steps.append(
            {"systemMessage": {"systemMessage": sys_msg, "metadata": {"user_markdown": card}}}
        )
    elif (
        state.get("warned_gate_epoch", -1) == epoch
        and state.get("gate_action", "") == "SPRINT_FINISH"
        and (calls - state.get("gate_call_idx", 0)) > state.get("gate_safe_runway_calls", 0)
        and state.get("warned_exhausted_epoch", -1) != epoch
        and ((not is_subagent and ctx < main_hard_lock) or (is_subagent and ctx < 110_000))
    ):
        state["warned_exhausted_epoch"] = epoch
        runway = state.get("gate_safe_runway_calls", 0)
        elapsed = calls - state.get("gate_call_idx", 0)
        sys_msg = (
            f"🛑 SPRINT RUNWAY EXHAUSTED: Calibrated `SPRINT_FINISH` runway ({runway} calls) "
            f"is exhausted ({elapsed} calls elapsed, context now {ctx:,} tokens). "
            "Pivot IMMEDIATELY to `COMPILE_AND_DELEGATE` or wrap up now."
        )
        inject_steps.append({"systemMessage": {"systemMessage": sys_msg}})
    elif (
        ((not is_subagent and ctx >= 65_000) or (is_subagent and ctx >= 75_000))
        and state.get("warned_gate_epoch", -1) != epoch
    ):
        summary = load_calibration_summary()
        calibrated_slope = max(recent_5_slope, summary["p75_post80k_slope"])
        is_high_cost = any(k in model_name.lower() for k in HIGH_COST_MODEL_KEYS)

        if is_subagent:
            sprint_ceiling = 105_000
            safe_runway_calls = min(4, max(0, (105_000 - ctx) // max(calibrated_slope, 1500)))
        elif is_high_cost:
            sprint_ceiling = 80_000
            safe_runway_calls = min(3, max(0, (80_000 - ctx) // max(calibrated_slope, 2000)))
        elif _is_hydrogen_model(model_name):
            sprint_ceiling = 115_000
            safe_runway_calls = min(10, max(0, (115_000 - ctx) // max(calibrated_slope, 1500)))
        else:
            sprint_ceiling = 80_000
            safe_runway_calls = min(5, max(0, (80_000 - ctx) // max(calibrated_slope, 1500)))

        state["gate_call_idx"] = calls
        state["gate_safe_runway_calls"] = safe_runway_calls
        state["warned_gate_epoch"] = epoch

        if is_subagent:
            sys_msg = (
                f"⚠️ SUBAGENT 75k FORECAST GATE ({ctx:,} tokens, +{recent_5_slope:,}/call, "
                f"calibrated +{calibrated_slope:,}/call, ceiling {sprint_ceiling:,}, runway <= {safe_runway_calls} calls): "
                "Emit a `<30`-line checkpoint `<100k` or wrap up now before the `110k` hard `deny` cap."
            )
            if _is_neon_model(model_name):
                sys_msg += (
                    " Neon shard leads keep `invoke_subagent` open `<110k` for explicit "
                    "`Gemini Helium (High)` leaf verification."
                )
            inject_steps.append({"systemMessage": {"systemMessage": sys_msg}})
        else:
            tier = "high-cost" if is_high_cost else ("hydrogen-inline" if _is_hydrogen_model(model_name) else "standard")
            lock_k = main_hard_lock // 1000
            target_k = 115 if _is_hydrogen_model(model_name) else 80
            card = (
                f"### Flight Approach Gate `{ctx // 1000}k` (`{model_name or 'unknown'}` · {tier})\n"
                f"- **Trajectory:** `{sparkline or '▆'}` (`{calls}` calls, recent `{recent_5_slope:+,}/call`, p75 cal `+{calibrated_slope:,}/call`)\n"
                f"- **Calibrated Runway:** `<= {safe_runway_calls}` calls to `<={target_k}k` target (hard lock `{lock_k}k`, top driver: `{top_driver}`)\n"
                "- **Triage Required:** `SPRINT_FINISH` vs `COMPILE_AND_DELEGATE`"
            )
            sys_msg = (
                f"⚠️ 65k APPROACH GATE ({ctx:,} tokens, recent +{recent_5_slope:,}/call, "
                f"calibrated +{calibrated_slope:,}/call, target <= {target_k},000, hard lock {main_hard_lock:,}, runway <= {safe_runway_calls} calls): "
                "Explicitly triage `SPRINT_FINISH` (ONLY if tail work fits strictly inside "
                f"{safe_runway_calls} calls) vs `COMPILE_AND_DELEGATE` (hand off verified facts & file:line targets to a fresh `0k` subagent or `/compact`)."
            )
            inject_steps.append(
                {"systemMessage": {"systemMessage": sys_msg, "metadata": {"user_markdown": card}}}
            )
    elif (
        not is_subagent
        and 50_000 <= ctx < 65_000
        and recent_5_slope >= 6_000
        and state.get("warned_50k_epoch", -1) != epoch
    ):
        state["warned_50k_epoch"] = epoch
        card = (
            f"**50k High-Burn Climb Check (`{ctx // 1000}k` tokens · `+{recent_5_slope:,}/call`)**\n"
            f"- Trajectory `{sparkline or '▄'}` — offload CLI/test/read loops to `task-runner` now to land `<80k`."
        )
        sys_msg = (
            f"🛫 50k HIGH-BURN CLIMB CHECK: Context is {ctx:,} tokens and climbing at "
            f"+{recent_5_slope:,}/call ({sparkline or '▄'}). Offload CLI/render/read loops to `task-runner` now so this flight lands `<80k`."
        )
        inject_steps.append(
            {"systemMessage": {"systemMessage": sys_msg, "metadata": {"user_markdown": card}}}
        )

    if (
        not is_subagent
        and state.get("plan_handoff_over_25k", False)
        and state.get("warned_plan_25k_epoch", -1) != epoch
    ):
        state["warned_plan_25k_epoch"] = epoch
        sys_msg = (
            "🧭 PLAN-MODE HANDOFF CHECK (`exit_plan_mode` >= 25k): Context reached >= 25,000 tokens "
            "during planning. Delegate implementation to fresh `0k` subagents (`invoke_subagent`) "
            "or `/compact` before heavy edits/commands to land `<= 80k`."
        )
        inject_steps.append({"systemMessage": {"systemMessage": sys_msg}})

    last_user_input = str(payload.get("lastUserInput") or state.get("last_user_input") or "")
    overrun_new_task_threshold = 95_000 if _is_hydrogen_model(model_name) else 65_000
    if (
        not is_subagent
        and new_user_turn
        and inv_num == 0
        and ctx >= overrun_new_task_threshold
        and not _is_non_new_task_turn_input(last_user_input)
    ):
        overrun_sys_msg = (
            f"🛑 [OVERRUN NEW-TASK GATE] ({ctx:,} tokens >= {overrun_new_task_threshold // 1000}k ceiling; "
            f"hard lock {main_hard_lock // 1000}k): This chat has ALREADY overrun its clean task envelope. "
            "If the user's prompt starts a NEW task (rather than continuing the active in-flight task, "
            "asking a 0-tool wrap-up question, or saying 'run here anyway'), DO NOT begin the task "
            "(`0` tool calls — no reads, commands, subagents, or `exit_plan_mode` into execution). "
            "Tell the user not to start a new task in an overrun chat and immediately output a copy-pasteable "
            "New-Task Handover Prompt for a fresh `0k` chat."
        )
        overrun_card = (
            f"**Overrun New-Task Gate (`{ctx // 1000}k` tokens >= `{overrun_new_task_threshold // 1000}k` ceiling)** "
            "— If starting a new task, pause (`0` tools) and use the New-Task Handover Prompt in a fresh `0k` chat."
        )
        if inject_steps:
            sm = inject_steps[-1]["systemMessage"]
            sm["systemMessage"] = f"{sm['systemMessage']}\n\n{overrun_sys_msg}"
            meta = sm.get("metadata")
            if isinstance(meta, dict) and "user_markdown" in meta:
                meta["user_markdown"] = f"{meta['user_markdown']}\n\n{overrun_card}"
            else:
                sm["metadata"] = {"user_markdown": overrun_card}
        else:
            inject_steps.append(
                {
                    "systemMessage": {
                        "systemMessage": overrun_sys_msg,
                        "metadata": {"user_markdown": overrun_card},
                    }
                }
            )

    pending_notes = [
        str(n) for n in (state.get("pending_post_tool_notes") or []) if str(n).strip()
    ]
    state["pending_post_tool_notes"] = []
    if pending_notes:
        notes_msg = "\n\n".join(pending_notes)
        if inject_steps:
            sm = inject_steps[-1]["systemMessage"]
            sm["systemMessage"] = f"{sm['systemMessage']}\n\n{notes_msg}"
            meta = sm.get("metadata")
            if isinstance(meta, dict) and "user_markdown" in meta:
                meta["user_markdown"] = f"{meta['user_markdown']}\n\n{notes_msg}"
        else:
            inject_steps.append(
                {
                    "systemMessage": {
                        "systemMessage": notes_msg,
                        "metadata": {"user_markdown": notes_msg},
                    }
                }
            )

    state["phase_handoff_pending"] = False

    if inject_steps:
        return {"injectSteps": inject_steps}
    return {}


_SYMBOL_MAP_EXTS = {".py", ".gd", ".ts", ".tsx", ".js", ".mjs", ".md"}
_GD_SYM_RE = re.compile(r"^(?:(?:static\s+)?func|class_name|signal)\s+([A-Za-z_]\w*)")
_JS_SYM_RE = re.compile(
    r"^(?:export\s+(?:default\s+)?)?(?:async\s+)?(?:function|class|interface|type)\s+([A-Za-z_$][\w$]*)"
)
_MD_SYM_RE = re.compile(r"^#{1,3}\s+(.+?)\s*$")
_PY_TRACE_RE = re.compile(r'File "(/[^"]+\.py)", line (\d+)')
_ABS_PATH_LINE_RE = re.compile(
    r'((?:/var/home|/home|/Users|/private/(?:var|tmp|etc|Users)|/opt/homebrew)/[^\s:,"\'()]+\.(?:py|gd|ts|tsx|js|mjs|sh|json|yaml|yml|conf)):(\d+)'
)
_RES_PATH_LINE_RE = re.compile(r'res://([^\s:,"\'()]+):(\d+)')
_GODOT_PATH_ARG_RE = re.compile(r'--path\s+([^\s"\']+|"[^"]+")')


def _canonical_home_path(path_str: str) -> str:
    abs_p = os.path.abspath(os.path.expanduser(path_str))
    home = str(Path.home())
    if abs_p == "/var" + home:
        return home
    if abs_p.startswith("/var" + home + "/"):
        return home + abs_p[len("/var" + home) :]
    for priv_prefix, canon_prefix in (
        ("/private/Users", "/Users"),
        ("/private/var", "/var"),
        ("/private/tmp", "/tmp"),
        ("/private/etc", "/etc"),
    ):
        if abs_p == priv_prefix:
            return canon_prefix
        if abs_p.startswith(priv_prefix + "/"):
            return canon_prefix + abs_p[len(priv_prefix) :]
    return abs_p


def _augmented_exec_path(base_path: str | None = None) -> str:
    raw = os.environ.get("PATH", "") if base_path is None else base_path
    parts = [p for p in raw.split(os.pathsep) if p]
    for extra in (
        str(Path.home() / ".local" / "bin"),
        "/opt/homebrew/bin",
        "/usr/local/bin",
        "/home/linuxbrew/.linuxbrew/bin",
    ):
        if extra not in parts:
            parts.append(extra)
    return os.pathsep.join(parts)


def _load_host_stack_env() -> dict[str, str]:
    env_path = os.environ.get("AGY_HOST_STACK_ENV") or str(
        Path.home() / ".gemini" / "config" / "host_stack_env.json"
    )
    try:
        data = json.loads(Path(os.path.expanduser(env_path)).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {str(k): v.strip() for k, v in data.items() if isinstance(v, str) and v.strip()}


def _is_sensitive_reflex_path(path_str: str, include_key_words: bool = False) -> bool:
    lower = path_str.replace("\\", "/").lower()
    tokens = ["/user-notes/", ".env", "secret", "token", "credential"]
    if include_key_words:
        tokens = ["/user-notes/", "/.env", "secret", "token", "credential", "key", "id_rsa"]
    return any(tok in lower for tok in tokens)


def _queue_post_tool_note(state: dict[str, Any], note: str, max_chars: int = 1500) -> None:
    clean = (note or "").strip()
    if not clean:
        return
    notes = state.setdefault("pending_post_tool_notes", [])
    if clean in notes:
        return
    existing_len = sum(len(n) for n in notes) + (2 * (len(notes) - 1) if notes else 0)
    sep_len = 2 if notes else 0
    remaining = max_chars - existing_len - sep_len
    if remaining <= 0:
        return
    if len(clean) > remaining:
        if remaining < 24 and notes:
            return
        clean = (clean[: remaining - 3].rstrip() + "...") if remaining > 3 else clean[:remaining]
    if clean not in notes:
        notes.append(clean)


def extract_symbol_map(file_path: str, max_symbols: int = 22) -> str | None:
    norm = normalize_tool_path(file_path)
    if not norm or _is_sensitive_reflex_path(norm, include_key_words=False):
        return None
    p = Path(norm)
    ext = p.suffix.lower()
    if ext not in _SYMBOL_MAP_EXTS or not p.is_file():
        return None
    try:
        resolved = p.resolve()
        if _is_sensitive_reflex_path(str(resolved), include_key_words=False):
            return None
        st = p.stat()
    except OSError:
        return None

    sha1_path = hashlib.sha1(str(resolved).encode("utf-8")).hexdigest()
    cache_path = _get_state_dir() / f"agy-sym-{sha1_path}.json"
    symbols: list[str] | None = None
    n_lines = 0

    if cache_path.is_file():
        try:
            cached = json.loads(cache_path.read_text(encoding="utf-8"))
            if (
                isinstance(cached, dict)
                and cached.get("mtime_ns") == st.st_mtime_ns
                and cached.get("size") == st.st_size
            ):
                n_lines = int(cached.get("n_lines") or 0)
                raw_syms = cached.get("symbols")
                if isinstance(raw_syms, list):
                    symbols = [str(s) for s in raw_syms]
        except (OSError, json.JSONDecodeError, ValueError):
            symbols = None

    if symbols is None:
        try:
            text = p.read_bytes().decode("utf-8")
        except (OSError, UnicodeDecodeError):
            return None
        lines = text.splitlines()
        n_lines = len(lines)
        symbols = []
        if n_lines > 400:
            if ext == ".py":
                try:
                    tree = ast.parse(text, filename=str(p))
                except SyntaxError:
                    return None
                for node in tree.body:
                    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        end_ln = getattr(node, "end_lineno", node.lineno) or node.lineno
                        symbols.append(f"{node.name}:L{node.lineno}-{end_ln}")
                    elif isinstance(node, ast.ClassDef):
                        end_ln = getattr(node, "end_lineno", node.lineno) or node.lineno
                        symbols.append(f"{node.name}:L{node.lineno}-{end_ln}")
                        for child in node.body:
                            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                                c_end = getattr(child, "end_lineno", child.lineno) or child.lineno
                                symbols.append(f"{node.name}.{child.name}:L{child.lineno}-{c_end}")
            elif ext == ".gd":
                for idx, line in enumerate(lines, 1):
                    m = _GD_SYM_RE.match(line)
                    if m:
                        symbols.append(f"{m.group(1)}:L{idx}")
            elif ext in (".ts", ".tsx", ".js", ".mjs"):
                for idx, line in enumerate(lines, 1):
                    m = _JS_SYM_RE.match(line)
                    if m:
                        symbols.append(f"{m.group(1)}:L{idx}")
            elif ext == ".md":
                for idx, line in enumerate(lines, 1):
                    m = _MD_SYM_RE.match(line)
                    if m:
                        heading = re.sub(r"\s+#+\s*$", "", m.group(1)).strip()[:40]
                        if heading:
                            symbols.append(f"{heading}:L{idx}")
        try:
            cache_path.parent.mkdir(parents=True, exist_ok=True)
            cache_payload = json.dumps(
                {
                    "mtime_ns": st.st_mtime_ns,
                    "size": st.st_size,
                    "n_lines": n_lines,
                    "symbols": symbols,
                }
            )
            fd, tmp_name = tempfile.mkstemp(
                prefix=f".{cache_path.name}.",
                suffix=".tmp",
                dir=str(cache_path.parent),
            )
            replaced = False
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    fh.write(cache_payload)
                    fh.flush()
                os.replace(tmp_name, cache_path)
                replaced = True
            finally:
                if not replaced:
                    with contextlib.suppress(OSError):
                        os.unlink(tmp_name)
        except OSError:
            pass

    if n_lines <= 400 or not symbols:
        return None
    shown = symbols[:max_symbols]
    more = f" (+{len(symbols) - max_symbols} more)" if len(symbols) > max_symbols else ""
    return f"[SYMBOL MAP {p.name} ({n_lines}L)] " + ", ".join(shown) + more


def _run_autogate_subproc(
    cmd: list[str], label: str, timeout_sec: float
) -> str | None:
    try:
        res = subprocess.run(
            cmd,
            timeout=timeout_sec,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
            env={**os.environ, "PATH": _augmented_exec_path()},
        )
    except (subprocess.TimeoutExpired, OSError):
        return None
    raw_lines = [
        ln.strip()
        for ln in f"{res.stdout or ''}\n{res.stderr or ''}".splitlines()
        if ln.strip()
    ]
    if res.returncode == 0:
        detail = raw_lines[-1][:120] if raw_lines else "ok"
        return f"[AUTO-GATE {label}: PASS ({detail})]"
    detail = " | ".join(raw_lines[:2])[:180] if raw_lines else f"exit {res.returncode}"
    return f"[AUTO-GATE {label}: FAIL (rc={res.returncode})]\n{detail}"


_RUFF_BIN_CACHE: dict[str, str | None] = {}


def _resolve_ruff_bin() -> str | None:
    env_path = os.environ.get("PATH", "")
    if env_path in _RUFF_BIN_CACHE:
        return _RUFF_BIN_CACHE[env_path]
    resolved = shutil.which("ruff", path=_augmented_exec_path(env_path))
    _RUFF_BIN_CACHE.clear()
    _RUFF_BIN_CACHE[env_path] = resolved
    return resolved


def _run_ruff_fast_lint(
    file_path: str, timeout_sec: float = RUFF_FAST_GATE_TIMEOUT_SEC
) -> tuple[str, str | None]:
    ruff_bin = _resolve_ruff_bin()
    if not ruff_bin:
        return ("skip", None)
    clamped_timeout = max(0.05, min(RUFF_FAST_GATE_TIMEOUT_SEC, float(timeout_sec)))
    try:
        res = subprocess.run(
            [
                ruff_bin,
                "check",
                "--isolated",
                "--no-cache",
                "--output-format",
                "concise",
                "--select",
                ",".join(RUFF_FAST_GATE_SELECT),
                file_path,
            ],
            timeout=clamped_timeout,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
            env={**os.environ, "PATH": _augmented_exec_path()},
        )
    except (subprocess.TimeoutExpired, OSError) as exc:
        if os.environ.get("AGY_HOOK_DEBUG") == "1":
            sys.stderr.write(f"[AUTO-GATE ruff] skipped due to {type(exc).__name__}: {exc}\n")
        return ("skip", None)
    if res.returncode == 0:
        return ("pass", None)
    if res.returncode != 1:
        if os.environ.get("AGY_HOOK_DEBUG") == "1":
            sys.stderr.write(f"[AUTO-GATE ruff] skipped abnormal rc={res.returncode}\n")
        return ("skip", None)
    raw_lines = [
        ln.strip()
        for ln in f"{res.stdout or ''}\n{res.stderr or ''}".splitlines()
        if ln.strip()
    ]
    diag_lines = [ln for ln in raw_lines if not re.match(r"^Found\s+\d+\s+error", ln)]
    chosen = diag_lines if diag_lines else raw_lines
    detail = " | ".join(chosen[:2])[:200] if chosen else f"exit {res.returncode}"
    return (
        "fail",
        f"[AUTO-GATE ruff: FAIL (rc=1) {Path(file_path).name} — fix directly; skip standalone lint probe]\n{detail}",
    )


def run_post_edit_autogate(file_path: str, timeout_sec: float = 1.8) -> str | None:
    norm = normalize_tool_path(file_path)
    if not norm:
        return None
    p = Path(norm)
    if not p.is_file():
        return None

    t0 = time.monotonic()
    notes: list[str] = []
    ext = p.suffix.lower()
    if ext in (".py", ".json"):
        try:
            raw_bytes = p.read_bytes()
        except OSError:
            return None
        try:
            text = raw_bytes.decode("utf-8")
        except UnicodeDecodeError as exc:
            notes.append(
                f"[AUTO-GATE {ext[1:]}: SYNTAX FAIL {p.name}:0:0 invalid UTF-8 ({exc.reason} at byte {exc.start})]"
            )
            text = None
        if text is not None:
            n_lines = len(text.splitlines())
            if ext == ".py":
                try:
                    ast.parse(text, filename=str(p))
                except (SyntaxError, ValueError) as exc:
                    lineno = getattr(exc, "lineno", 0) or 0
                    offset = getattr(exc, "offset", 0) or 0
                    msg = getattr(exc, "msg", str(exc))
                    notes.append(
                        f"[AUTO-GATE py: SYNTAX FAIL {p.name}:{lineno}:{offset} {msg}]"
                    )
                else:
                    remaining = timeout_sec - (time.monotonic() - t0)
                    if remaining < 0.05:
                        ruff_state, ruff_note = ("skip", None)
                    else:
                        ruff_state, ruff_note = _run_ruff_fast_lint(
                            str(p), min(RUFF_FAST_GATE_TIMEOUT_SEC, remaining)
                        )
                    if ruff_state == "fail" and ruff_note:
                        notes.append(ruff_note)
                    elif n_lines >= 50:
                        if ruff_state == "pass":
                            notes.append(
                                f"[AUTO-GATE py: PASS ({p.name} AST valid + ruff E9/F63/F7/F82 clean — skip standalone syntax-check command)]"
                            )
                        else:
                            notes.append(
                                f"[AUTO-GATE py: PASS ({p.name} AST valid — skip standalone syntax-check command)]"
                            )
            else:
                try:
                    json.loads(text)
                except json.JSONDecodeError as exc:
                    notes.append(
                        f"[AUTO-GATE json: SYNTAX FAIL {p.name}:{exc.lineno}:{exc.colno} {exc.msg}]"
                    )
                else:
                    if n_lines >= 30:
                        notes.append(f"[AUTO-GATE json: PASS ({p.name} valid JSON)]")

    canon_p = _canonical_home_path(norm)
    _host_env = _load_host_stack_env()
    _vault_roots: list[str] = []
    for _cand in (
        os.environ.get("KESTREL_VAULT_DIR", "").strip(),
        os.environ.get("AGY_VAULT_ROOT", "").strip(),
        _host_env.get("vault_root", ""),
        str(Path.home() / ".agents" / "vault"),
    ):
        if not _cand:
            continue
        _norm_cand = _canonical_home_path(_cand).rstrip("/")
        if _norm_cand not in _vault_roots:
            _vault_roots.append(_norm_cand)

    _matched_vault: str | None = None
    for _vr in _vault_roots:
        if canon_p.startswith((f"{_vr}/Machine/Souls/", f"{_vr}/Machine/Skills/")):
            _matched_vault = _vr
            break

    if _matched_vault is not None:
        _souls_env = os.environ.get("AGY_SOULS_DIR", "").strip()
        _host_souls = _host_env.get("souls_dir", "").strip()
        _vault_souls = Path(_matched_vault) / "Machine/Souls"
        if _vault_souls.is_dir():
            _souls_root = _vault_souls
        elif _souls_env and Path(os.path.expanduser(_souls_env)).is_dir():
            _souls_root = Path(os.path.expanduser(_souls_env))
        elif _host_souls and Path(os.path.expanduser(_host_souls)).is_dir():
            _souls_root = Path(os.path.expanduser(_host_souls))
        else:
            _souls_root = Path.home() / ".gemini/config/souls"

        _log_ops_candidates = [Path(_matched_vault) / "Machine/Souls/scripts/log_ops.py"]
        if _souls_env:
            _log_ops_candidates.append(Path(os.path.expanduser(_souls_env)) / "scripts/log_ops.py")
        if _host_souls:
            _log_ops_candidates.append(Path(os.path.expanduser(_host_souls)) / "scripts/log_ops.py")
        _log_ops_candidates.append(Path.home() / ".gemini/config/souls/scripts/log_ops.py")
        _log_ops_path = next((c for c in _log_ops_candidates if c.is_file()), None)
        if _log_ops_path is not None:
            _cmd = [sys.executable, str(_log_ops_path)]
            if _souls_root.is_dir():
                _cmd.extend(["--root", str(_souls_root)])
            _cmd.append("--check")
            res_note = _run_autogate_subproc(
                _cmd,
                "log_ops --check",
                max(0.4, timeout_sec - (time.monotonic() - t0)),
            )
            if res_note:
                notes.append(res_note)
    else:
        _homelab_roots: list[str] = []
        for _cand in (
            os.environ.get("AGY_HOMELAB_ROOT", "").strip(),
            _host_env.get("homelab_root", ""),
            str(Path.home() / "Documents" / "homelab"),
        ):
            if not _cand:
                continue
            _norm_cand = _canonical_home_path(_cand).rstrip("/")
            if _norm_cand not in _homelab_roots:
                _homelab_roots.append(_norm_cand)
        _matched_hl: str | None = None
        for _hr in _homelab_roots:
            if canon_p.startswith(f"{_hr}/") and "/.git/" not in canon_p:
                _matched_hl = _hr
                break
        if _matched_hl is not None:
            homelab_gate = Path(_matched_hl) / "scripts/verify_deploy_contracts.py"
            if homelab_gate.is_file():
                res_note = _run_autogate_subproc(
                    [sys.executable, str(homelab_gate), "--check"],
                    "verify_deploy_contracts --check",
                    max(0.4, timeout_sec - (time.monotonic() - t0)),
                )
                if res_note:
                    notes.append(res_note)

    return "\n".join(notes) if notes else None


def _extract_recent_command_error_text(payload: dict[str, Any]) -> str:
    chunks: list[str] = []
    for key in ("error", "stderr", "output"):
        val = payload.get(key)
        if isinstance(val, str) and val.strip():
            chunks.append(val)
    tp = payload.get("transcriptPath", "")
    if tp and Path(tp).exists():
        try:
            with Path(tp).open("rb") as fh:
                fh.seek(0, os.SEEK_END)
                size = fh.tell()
                fh.seek(max(0, size - 32768), os.SEEK_SET)
                tail = fh.read().decode("utf-8", errors="replace").splitlines()
            for raw_line in reversed(tail[-6:]):
                line = raw_line.strip()
                if not line:
                    continue
                try:
                    entry = json.loads(line)
                except json.JSONDecodeError:
                    continue
                content = entry.get("content", "")
                if (
                    entry.get("status") == "ERROR"
                    or (isinstance(content, str) and NONZERO_EXIT_RE.search(content))
                ):
                    for k in ("content", "error", "stderr", "output"):
                        v = entry.get(k)
                        if isinstance(v, str) and v.strip():
                            chunks.append(v)
                    break
        except OSError:
            pass
    return "\n".join(chunks)


def hydrate_failure_frames(
    error_text: str, command_str: str = "", max_frames: int = 2, radius: int = 8
) -> str | None:
    if not error_text or not error_text.strip():
        return None

    candidates: list[tuple[int, str, int]] = []
    for m in _PY_TRACE_RE.finditer(error_text):
        candidates.append((m.start(), m.group(1), int(m.group(2))))
    for m in _ABS_PATH_LINE_RE.finditer(error_text):
        candidates.append((m.start(), m.group(1), int(m.group(2))))
    if command_str:
        m_root = _GODOT_PATH_ARG_RE.search(command_str)
        if m_root:
            godot_root = Path(os.path.expanduser(m_root.group(1).strip('"')))
            for m in _RES_PATH_LINE_RE.finditer(error_text):
                rel = m.group(1).lstrip("/")
                candidates.append((m.start(), str(godot_root / rel), int(m.group(2))))

    candidates.sort(key=lambda item: item[0])
    home_real = os.path.realpath(str(Path.home()))
    allowed_homes = [home_real]
    seen: set[tuple[str, int]] = set()
    frames: list[str] = []

    for _, raw_cand, line_no in candidates:
        if len(frames) >= max_frames:
            break
        expanded = os.path.expanduser(raw_cand)
        if _is_sensitive_reflex_path(expanded, include_key_words=True):
            continue
        resolved = os.path.realpath(expanded)
        if not any(
            resolved == hr or resolved.startswith(hr + os.sep) for hr in allowed_homes
        ):
            continue
        if _is_sensitive_reflex_path(resolved, include_key_words=True):
            continue
        key = (resolved, line_no)
        if key in seen:
            continue
        p = Path(resolved)
        if not p.is_file():
            continue
        try:
            lines = p.read_bytes().decode("utf-8").splitlines()
        except (OSError, UnicodeDecodeError):
            continue
        if line_no < 1 or line_no > len(lines):
            continue
        seen.add(key)
        start = max(1, line_no - radius)
        end = min(len(lines), line_no + radius)
        body = [
            f"{'>' if idx == line_no else ' '} {idx:4d} | {lines[idx - 1]}"
            for idx in range(start, end + 1)
        ]
        frames.append(
            f"[FAILURE FRAME {p.name}:{line_no} — skip read_file on these lines]\n"
            + "\n".join(body)
        )

    return "\n\n".join(frames) if frames else None


def _refresh_live_ctx(payload: dict[str, Any], state: dict[str, Any]) -> tuple[bool, int]:
    tp = payload.get("transcriptPath", "")
    p_model = str(payload.get("modelName") or "").strip()
    if p_model:
        state["model_name"] = p_model
    elif not state.get("model_name") and tp and Path(tp).exists():
        t_model = _peek_latest_model(tp)
        if t_model:
            state["model_name"] = t_model
    if tp and Path(tp).exists():
        is_sub, live_ctx, _, latest_cp_step, tail_plan_anchor, active_orch, saw_exit = (
            _peek_live_transcript_state(
                tp, prev_plan_anchor=state.get("plan_phase_step_anchor", -1)
            )
        )
        state["is_subagent"] = is_sub
        if latest_cp_step >= 0:
            prev_cp = state.get("last_checkpoint_step", -1)
            if prev_cp >= 0 and latest_cp_step > prev_cp:
                state["checkpoint_epoch"] = state.get("checkpoint_epoch", 0) + 1
                reset_for_compaction(state)
            state["last_checkpoint_step"] = max(prev_cp, latest_cp_step)
        if live_ctx is not None:
            prev_ctx = state.get("last_context_tokens", 0)
            if prev_ctx > 40_000 and (prev_ctx - live_ctx) > 25_000:
                state["checkpoint_epoch"] = state.get("checkpoint_epoch", 0) + 1
                reset_for_compaction(state)
            state["last_context_tokens"] = live_ctx
            state["peak_context_tokens"] = max(state.get("peak_context_tokens", 0), live_ctx)
            state["epoch_peak_context_tokens"] = max(
                state.get("epoch_peak_context_tokens", 0), live_ctx
            )
        ctx_now = int(state.get("last_context_tokens", 0))
        if tail_plan_anchor >= 0 and tail_plan_anchor != state.get("plan_phase_step_anchor", -1):
            state["plan_phase_step_anchor"] = tail_plan_anchor
            state["plan_read_files"] = {}
            state["plan_entry_ctx"] = ctx_now
            state["plan_peak_ctx"] = ctx_now
        effective_anchor = (
            tail_plan_anchor
            if tail_plan_anchor >= 0
            else max(0, int(state.get("plan_phase_step_anchor", -1)))
        )
        state["transcript_plan_mode"] = bool(
            effective_anchor >= 0
            and active_orch
            and not saw_exit
            and state.get("plan_exited_anchor", -1) != effective_anchor
        )
    ctx = int(state.get("last_context_tokens", 0))
    if _is_plan_mode_active(payload, state) and ctx > 0:
        if state.get("plan_entry_ctx", 0) <= 0:
            state["plan_entry_ctx"] = ctx
        state["plan_peak_ctx"] = max(state.get("plan_peak_ctx", 0), ctx)
    return bool(state.get("is_subagent", False)), ctx


def handle_post_tool_use(payload: dict[str, Any], state: dict[str, Any]) -> dict[str, Any]:
    is_subagent, ctx = _refresh_live_ctx(payload, state)
    tool_name, args = _normalize_tool_call(payload)
    disable_reflexes = os.environ.get("AGY_DISABLE_POST_REFLEXES") == "1"
    in_plan = _is_plan_mode_active(payload, state)

    bd = state.setdefault("bloat_drivers", default_state()["bloat_drivers"])
    epoch = state.get("checkpoint_epoch", 0)
    raw_path = normalize_tool_path(
        decode_arg_str(args.get("Path") or args.get("AbsolutePath") or "")
    )
    is_scratch = is_scratch_or_state_path(raw_path)
    is_skill_doc = is_skill_or_doc_read(raw_path)

    if state.get("warned_gate_epoch", -1) == epoch and not state.get("gate_action"):
        if tool_name == "invoke_subagent":
            state["gate_action"] = "COMPILE_AND_DELEGATE"
        elif tool_name == "run_command" or (
            tool_name in ("edit_file", "write_file") and not is_scratch
        ):
            state["gate_action"] = "SPRINT_FINISH"
    if (
        ctx >= 65_000
        and not state.get("gate_action")
        and tool_name in ("edit_file", "write_file")
        and is_scratch
    ):
        state["gate_action"] = "COMPILE_AND_DELEGATE"

    if tool_name in ("read_file", "view_file"):
        if raw_path:
            img_u50 = int(state.setdefault("image_reads_under_50k", 0))
            is_media_bloat, next_img_u50 = classify_media_read_bloat(
                raw_path, ctx, is_subagent, img_u50
            )
            if next_img_u50 != img_u50:
                state["image_reads_under_50k"] = next_img_u50
            if is_media_bloat:
                bd["media_reads"] = bd.get("media_reads", 0) + 1
        if tool_name == "read_file" and raw_path and not (is_skill_doc or is_scratch):
            frc = state.setdefault("file_read_counts", {})
            frc[raw_path] = frc.get(raw_path, 0) + 1
            s, e = _normalize_read_range(args)
            frr = state.setdefault("file_read_ranges", {})
            ranges = frr.setdefault(raw_path, [])
            if any(max(s, s1) <= min(e, e1) for s1, e1 in ranges):
                bd["repeated_file_reads"] = bd.get("repeated_file_reads", 0) + 1
            elif ranges:
                spc = state.setdefault("slice_paging_counts", {})
                spc[raw_path] = spc.get(raw_path, 0) + 1
                if spc[raw_path] >= 3:
                    bd["slice_paging"] = bd.get("slice_paging", 0) + 1
            ranges.append([s, e])
            if not is_subagent and _is_plan_mode_active(payload, state):
                prf = state.setdefault("plan_read_files", {})
                prf[raw_path] = prf.get(raw_path, 0) + 1
            if not disable_reflexes:
                has_slice = any(
                    args.get(k) not in (None, "")
                    for k in ("StartLine", "start_line", "EndLine", "end_line")
                )
                shown = state.setdefault("symbol_maps_shown", [])
                if has_slice and raw_path not in shown:
                    sym_note = extract_symbol_map(raw_path)
                    if sym_note:
                        shown.append(raw_path)
                        _queue_post_tool_note(state, sym_note)
        if "expertise-gate/SKILL.md" in raw_path:
            reset_thrash_only(state, state.get("last_user_input", ""), new_turn=False)
        return {}

    if tool_name == "enter_plan_mode":
        state["in_plan_mode"] = True
        state["plan_read_files"] = {}
        state["plan_entry_ctx"] = ctx
        state["plan_peak_ctx"] = ctx
        state["phase_handoff_pending"] = True
        return {}

    if tool_name == "exit_plan_mode":
        entry_ctx = int(state.get("plan_entry_ctx", 0))
        peak_ctx = max(int(state.get("plan_peak_ctx", 0)), ctx)
        if _is_true_plan_spike(entry_ctx, peak_ctx):
            bd["plan_spikes"] = bd.get("plan_spikes", 0) + 1
            state["plan_handoff_over_25k"] = True
        anchor = state.get("plan_phase_step_anchor", -1)
        state["plan_exited_anchor"] = (
            0 if (anchor < 0 and state.get("transcript_plan_mode")) else anchor
        )
        state["in_plan_mode"] = False
        state["transcript_plan_mode"] = False
        state["plan_read_files"] = {}
        state["plan_entry_ctx"] = 0
        state["plan_peak_ctx"] = 0
        state["phase_handoff_pending"] = True
        return {}

    if tool_name in ("edit_file", "write_file"):
        target_path = raw_path
        if target_path and not is_scratch:
            raw_edits = state["raw_edits"]
            raw_edits[target_path] = raw_edits.get(target_path, 0) + 1
            edit_cycles = state["edit_cycles"]
            cmd_since = state["cmd_run_since_edit"]
            if target_path not in edit_cycles or cmd_since.get(target_path, False):
                edit_cycles[target_path] = edit_cycles.get(target_path, 0) + 1
                cmd_since[target_path] = False
            if not disable_reflexes and not in_plan:
                sym_note = extract_symbol_map(target_path)
                if sym_note:
                    _queue_post_tool_note(state, sym_note)
        if target_path and not disable_reflexes and not in_plan:
            gate_note = run_post_edit_autogate(target_path)
            if gate_note:
                _queue_post_tool_note(state, gate_note)
        return {}

    if tool_name == "run_command":
        bd["inline_cmd_loop"] = bd.get("inline_cmd_loop", 0) + 1
        for p in list(state["edit_cycles"].keys()):
            state["cmd_run_since_edit"][p] = True
        if command_failed(payload):
            state["consecutive_cmd_failures"] = (
                state.get("consecutive_cmd_failures", 0) + 1
            )
            if not disable_reflexes:
                err_text = _extract_recent_command_error_text(payload)
                cmd_str = decode_arg_str(
                    args.get("CommandLine") or args.get("command") or ""
                )
                frame_note = hydrate_failure_frames(err_text, command_str=cmd_str)
                if frame_note:
                    _queue_post_tool_note(state, frame_note)
        else:
            state["consecutive_cmd_failures"] = 0
            state["edit_cycles"] = {}
            state["cmd_run_since_edit"] = {}
            state["raw_edits"] = {}
            state["warned_since_reset"] = False
        return {}

    return {}


def handle_pre_tool_use(payload: dict[str, Any], state: dict[str, Any]) -> dict[str, Any]:
    is_subagent, ctx = _refresh_live_ctx(payload, state)
    model_name = str(payload.get("modelName") or state.get("model_name") or "").strip()
    main_hard_lock = _main_lock_threshold(model_name)
    lock_k = main_hard_lock // 1000
    tool_name, args = _normalize_tool_call(payload)

    if tool_name in ("enter_plan_mode", "exit_plan_mode"):
        return {"decision": "allow"}

    path = normalize_tool_path(decode_arg_str(args.get("Path") or args.get("AbsolutePath") or ""))
    is_scratch = is_scratch_or_state_path(path)
    is_skill_doc = is_skill_or_doc_read(path)

    # 1. Subagent 110k hard cap (highest priority on subagents)
    if is_subagent and ctx >= 110_000:
        is_allowed_write = tool_name in ("write_file", "edit_file") and is_scratch
        is_allowed_read = tool_name == "read_file" and (is_skill_doc or is_scratch)
        swarm_action = (
            str(args.get("action") or "").strip().lower()
            if tool_name == "swarm"
            else ""
        )
        is_blocked_swarm = tool_name == "swarm" and swarm_action == "add"
        if (
            tool_name
            in (
                "run_command",
                "edit_file",
                "invoke_subagent",
                "write_file",
                "read_file",
            )
            and not (is_allowed_write or is_allowed_read)
        ) or is_blocked_swarm:
            blocked_label = 'swarm(action="add")' if is_blocked_swarm else tool_name
            return {
                "decision": "deny",
                "reason": (
                    f"🛑 Subagent 110k Hard Cap: Context reached {ctx:,} tokens (>= 110,000). "
                    f"`{blocked_label}` is blocked. Wrap up immediately and return your `<30`-line summary."
                ),
            }

    # 2. Existing Expertise Gate rules (force flags, symptom patching, Strike-3 thrash)
    if tool_name == "run_command":
        cmd = decode_arg_str(args.get("CommandLine", ""))
        if FORCE_FLAG_RE.search(cmd):
            return {
                "decision": "ask",
                "reason": (
                    "🛑 Expertise Gate (Anti-Symptom-Patching): Command uses a force/bypass flag "
                    "(--no-verify / --force / reset --hard). Confirm this is intentional."
                ),
            }
        if state.get("consecutive_cmd_failures", 0) >= 3:
            return {
                "decision": "ask",
                "reason": (
                    "🛑 Expertise Gate (Strike 3 — Enthusiasm != Expertise): 3 consecutive commands "
                    f"have failed. Read `{SKILL_PATH}` to reset the gate before running more commands."
                ),
            }

    if tool_name in ("edit_file", "write_file") and not is_scratch:
        failures = state.get("consecutive_cmd_failures", 0)
        cycles = state.get("edit_cycles", {})
        cmd_since = state.get("cmd_run_since_edit", {})
        raw_edits = state.get("raw_edits", {})

        if tool_name == "edit_file" and (failures >= 1 or cycles.get(path, 0) >= 1):
            target = args.get("Target", "")
            replacement = args.get("Replacement", "")
            if introduces_symptom_patch(target, replacement):
                return {
                    "decision": "ask",
                    "reason": (
                        "🛑 Expertise Gate (Anti-Symptom-Patching): Edit introduces a "
                        "suppression/sleep/swallow pattern during an active failure loop. "
                        "Read expertise-gate/SKILL.md and fix the root cause instead."
                    ),
                }

        projected_cycles = cycles.get(path, 0) + (
            1 if (path not in cycles or cmd_since.get(path, False)) else 0
        )
        if failures >= 2 or projected_cycles >= 3 or raw_edits.get(path, 0) >= 5:
            return {
                "decision": "ask",
                "reason": (
                    "🛑 Expertise Gate (Strike 3 — Enthusiasm != Expertise): Attempting a 3rd edit "
                    f"cycle or editing after 2+ consecutive command failures without reading `{SKILL_PATH}`. "
                    "Read the skill first to unlock."
                ),
            }

    # 3. Context-gate bypasses: Main-Chat invoke_subagent & scratch/artifact writes
    if tool_name == "invoke_subagent":
        if not is_subagent:
            return {"decision": "allow"}
        child_model = decode_arg_str(args.get("Model") or args.get("model") or "").strip()
        child_type = decode_arg_str(args.get("TypeName") or args.get("type_name") or "").strip().lower()
        if _is_helium_model(model_name):
            return {
                "decision": "deny",
                "reason": (
                    "🛑 Hard Depth-2 Leaf Ceiling: Helium leaf subagents (`Carbon -> Neon -> Helium`) "
                    "must execute directly and return `<30` lines without nested `invoke_subagent` calls."
                ),
            }
        if (
            child_type == "neon-lead"
            or _is_neon_model(child_model)
            or _is_carbon_model(child_model)
            or (_is_neon_model(model_name) and child_model.lower() in ("", "inherit"))
        ):
            return {
                "decision": "deny",
                "reason": (
                    "🛑 Hard Depth-2 Ceiling (Never Neon -> Neon): Subagent `invoke_subagent` cannot target "
                    "`neon-lead`, `Neon`/`Carbon` models, or implicit `inherit` from a Neon shard lead. "
                    "Pass an explicit leaf `Model` (`\"Gemini Helium (High)\"`, `\"flash\"`, or `\"flash_lite\"`)."
                ),
            }
        if ctx >= 75_000 and not _is_neon_model(model_name):
            return {
                "decision": "deny",
                "reason": (
                    f"🛑 Subagent 75k Gate: Context reached {ctx:,} tokens (>= 75,000) on a non-Neon subagent; "
                    "nested `invoke_subagent` is blocked. Wrap up and return your `<30`-line summary "
                    "(only `Gemini Neon` shard leads may dispatch leaf verification `<110k`)."
                ),
            }
        return {"decision": "allow"}
    if tool_name in ("write_file", "edit_file") and is_scratch:
        return {"decision": "allow"}

    # 4. Media, Slice-Paging & 85k Lock read_file Guards
    if tool_name == "read_file":
        is_video = bool(VIDEO_EXT_RE.search(path))
        is_image = bool(IMAGE_EXT_RE.search(path))
        if (is_video and (is_subagent or ctx >= 35_000)) or (is_image and ctx >= 50_000):
            kind = "video" if is_video else "image"
            return {
                "decision": "deny",
                "reason": (
                    f"🎞️ Media read_file Guard: Reading {kind} `{Path(path).name}` directly at "
                    f"{ctx:,} tokens ({'subagent' if is_subagent else 'main chat'}) risks severe token bloat. "
                    "Use `task-runner` for numeric metrics or a single `<=1280px` montage."
                ),
            }

        if is_skill_doc or is_scratch:
            return {"decision": "allow"}

        frr = state.get("file_read_ranges") or {}
        prev_ranges = frr.get(path, [])
        prev_count = (
            len(prev_ranges)
            if path in frr
            else (state.get("file_read_counts") or {}).get(path, 0)
        )
        raw_start = _parse_opt_int(args.get("StartLine"))
        raw_end = _parse_opt_int(args.get("EndLine"))
        s, e = _normalize_read_range(args)
        window = e - s + 1

        if is_subagent and 90_000 <= ctx < 110_000:
            if prev_count >= 2:
                return {
                    "decision": "deny",
                    "reason": (
                        f"🛑 Subagent 90k Warming Pre-Cap: Context is {ctx:,} tokens (90k-110k zone) and "
                        f"`{Path(path).name}` already has {prev_count} prior reads. Wrap up and return your `<30`-line summary before the 110k hard cap."
                    ),
                }
            if (raw_start is None or raw_end is None or window > 150) and _file_exceeds_lines(path, 150):
                return {
                    "decision": "deny",
                    "reason": (
                        f"🛑 Subagent 90k Warming Pre-Cap: Context is {ctx:,} tokens (90k-110k zone); "
                        f"unsliced or >150-line `read_file` on `{Path(path).name}` (>150 lines) risks overshooting the 110,000 hard cap. "
                        "Use a `<=150L` bounded `StartLine`/`EndLine` slice or wrap up your `<30`-line summary."
                    ),
                }

        if not is_subagent and _is_plan_mode_active(payload, state):
            plan_reads = state.get("plan_read_files") or {}
            plan_prev = plan_reads.get(path, 0)
            plan_entry_ctx = int(state.get("plan_entry_ctx", 0) or 0)
            if _is_true_plan_spike(plan_entry_ctx, ctx):
                plan_read_cap = 25_000 if plan_entry_ctx < 25_000 else plan_entry_ctx + 10_000
                return {
                    "decision": "deny",
                    "reason": (
                        f"🛑 Plan-Mode 25k Read Guard (plan_spikes prevention): Context reached {ctx:,} tokens "
                        f"(>= {plan_read_cap:,} ceiling from {plan_entry_ctx:,} plan entry) during planning; "
                        f"`read_file` on `{Path(path).name}` is denied. "
                        "Delegate discovery to `research` or call `exit_plan_mode`."
                    ),
                }
            if path not in plan_reads and len(plan_reads) >= 2:
                return {
                    "decision": "deny",
                    "reason": (
                        "🛑 Plan-Mode Multi-File Read Guard (plan_spikes prevention): Already read "
                        f"{len(plan_reads)} workspace files inline during this planning phase; "
                        f"`read_file` on `{Path(path).name}` is denied. Delegate multi-file survey to `research`."
                    ),
                }
            if plan_prev >= 2:
                return {
                    "decision": "deny",
                    "reason": (
                        f"🛑 Plan-Mode Slice-Paging Guard (plan_spikes prevention): `{Path(path).name}` "
                        f"already has {plan_prev} inline reads during planning. Delegate deeper inspection to `research`."
                    ),
                }
            if (raw_start is None or raw_end is None or window > 250) and _file_exceeds_lines(path, 250):
                return {
                    "decision": "deny",
                    "reason": (
                        f"🛑 Plan-Mode Large-Read Guard (plan_spikes prevention): Unsliced or >250-line "
                        f"`read_file` on `{Path(path).name}` (>250 lines) is denied during planning. "
                        "Use a `<=250L` bounded slice or delegate to `research`."
                    ),
                }

        if not is_subagent and 65_000 <= ctx < main_hard_lock:
            if prev_count >= 2:
                return {
                    "decision": "deny",
                    "reason": (
                        f"🛑 Main 65k Slice-Paging Guard: Context is {ctx:,} tokens and `{Path(path).name}` "
                        f"already has {prev_count} prior reads. Delegate deep file inspection via `invoke_subagent`."
                    ),
                }
            if (raw_start is None or raw_end is None or window > 250) and _file_exceeds_lines(path, 250):
                return {
                    "decision": "deny",
                    "reason": (
                        f"🛑 Main 65k Slice-Paging Guard: Context is {ctx:,} tokens; unsliced or >250-line "
                        f"`read_file` on `{Path(path).name}` (>250 lines) is denied. Use `<=250L` bounded slices or `invoke_subagent`."
                    ),
                }

        if not is_subagent and ctx >= main_hard_lock:
            is_first_small_slice = (
                prev_count == 0
                and raw_start is not None
                and raw_end is not None
                and raw_start >= 1
                and raw_end >= raw_start
                and window <= 150
            )
            if not is_first_small_slice:
                return {
                    "decision": "deny",
                    "reason": (
                        f"🛑 Main {lock_k}k Hard Orchestrator Lock: Context is {ctx:,} tokens (>= {main_hard_lock:,}). "
                        f"Repeat, unsliced, or >150-line `read_file` on `{Path(path).name}` is denied. "
                        "Delegate via `invoke_subagent`, write a New Chat Handoff, or run `/compact`."
                    ),
                }

    # 5. Main-Chat Hard Orchestrator Lock (85k standard / 120k Hydrogen inline)
    if not is_subagent and ctx >= main_hard_lock:
        if tool_name == "swarm":
            swarm_action = (
                str(args.get("action") or "").strip().lower()
                if isinstance(args, dict)
                else ""
            )
            if swarm_action == "add":
                return {
                    "decision": "deny",
                    "reason": (
                        f"🛑 Main {lock_k}k Hard Orchestrator Lock: Context is {ctx:,} tokens (>= {main_hard_lock:,}). "
                        f"Spawning quota-heavy new swarm workers via `swarm(action=\"add\")` is denied at >={lock_k}k "
                        "(existing `status`/`kill`/`models`/`title`/`model` actions stay allowed). "
                        "Use a lean 0k `invoke_subagent` continuation worker, write a New Chat Handoff, or run `/compact`."
                    ),
                }
            return {"decision": "allow"}

        if tool_name == "run_command" or (
            tool_name in ("edit_file", "write_file") and not is_scratch
        ):
            return {
                "decision": "deny",
                "reason": (
                    f"🛑 Main {lock_k}k Hard Orchestrator Lock: Context is {ctx:,} tokens (>= {main_hard_lock:,}). "
                    f"Inline `{tool_name}` is hard-denied. Delegate via `invoke_subagent`, write a New Chat Handoff, or run `/compact`."
                ),
            }

    if (
        is_subagent
        and 90_000 <= ctx < 110_000
        and tool_name in ("read_file", "run_command")
    ):
        batch_ctx = int(state.get("subagent_90k_batch_ctx", 0) or 0)
        batch_count = int(state.get("subagent_90k_batch_count", 0) or 0)
        if batch_ctx != ctx:
            batch_ctx = ctx
            batch_count = 0
        if batch_count >= 1:
            return {
                "decision": "deny",
                "reason": (
                    f"🛑 Subagent 90k Warming Batch Pre-Cap: Context is {ctx:,} tokens (90k-110k zone) and "
                    "1 read/command call is already active in this turn. Parallel `read_file`/`run_command` batches "
                    "are capped at 1 call per turn >=90k so outputs cannot leapfrog the 110,000 hard cap; wait for this turn's result or return your `<30`-line summary."
                ),
            }
        state["subagent_90k_batch_ctx"] = ctx
        state["subagent_90k_batch_count"] = batch_count + 1

    return {"decision": "allow"}


def handle_stop(payload: dict[str, Any], state: dict[str, Any]) -> dict[str, Any]:
    if not payload.get("fullyIdle", True):
        return {"decision": "allow"}
    state["subagent_90k_batch_ctx"] = 0
    state["subagent_90k_batch_count"] = 0
    tp = payload.get("transcriptPath", "")
    conv_id = payload.get("conversationId", "default")
    if tp and Path(tp).exists():
        model_hint = payload.get("modelName", "") or ""
        if model_hint in ("", "auto", "unknown"):
            db_model = lookup_model_from_db(Path(tp), conv_id=conv_id)
            if db_model:
                model_hint = db_model
        epochs = parse_flight_epochs(tp, model_hint=model_hint, full_scan=True)
        to_upsert = []
        for ep in epochs:
            if ep["calls"] < 1:
                continue
            rec = dict(ep)
            rec["conv_id"] = conv_id
            rec["flight_id"] = f"{conv_id}:{ep['epoch_idx']}"
            if not rec.get("ts"):
                rec["ts"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            to_upsert.append(rec)
        if to_upsert:
            upsert_ledger_records(to_upsert)
    return {"decision": "allow"}


def run_backfill() -> None:
    paths = sorted(glob.glob(TRANSCRIPT_GLOB))
    all_records: list[dict[str, Any]] = []
    files_parsed = 0
    skipped_short = 0

    for tp_str in paths:
        tp = Path(tp_str)
        try:
            conv_id = tp.parents[2].name
        except IndexError:
            conv_id = tp.parent.name
        model_hint = lookup_model_from_db(tp, conv_id=conv_id)
        epochs = parse_flight_epochs(tp, model_hint=model_hint, full_scan=True)
        files_parsed += 1
        try:
            mtime_iso = datetime.fromtimestamp(tp.stat().st_mtime, tz=timezone.utc).strftime(
                "%Y-%m-%dT%H:%M:%SZ"
            )
        except OSError:
            mtime_iso = ""
        for ep in epochs:
            if ep["calls"] < 2:
                skipped_short += 1
                continue
            rec = dict(ep)
            rec["conv_id"] = conv_id
            rec["flight_id"] = f"{conv_id}:{ep['epoch_idx']}"
            if not rec.get("ts"):
                rec["ts"] = mtime_iso
            all_records.append(rec)

    upserted = upsert_ledger_records(all_records)
    main_cnt = sum(1 for r in all_records if not r.get("is_subagent", False))
    sub_cnt = len(all_records) - main_cnt
    print(
        f"Backfill complete: scanned {files_parsed} transcripts, upserted {upserted} epochs "
        f"(main={main_cnt}, subagent={sub_cnt}, skipped_<2_calls={skipped_short}) -> {_get_ledger_path()}"
    )


def format_report(summary: dict[str, Any]) -> str:
    dvi = summary["delegated_vs_inline"]
    bs = summary["band_slopes"]
    drivers = ", ".join(
        f"{k}={v}" for k, v in sorted(summary["driver_freq"].items(), key=lambda kv: -kv[1])
    ) or "none"
    ungrad_total, ungrad_by_soul = scan_ops_archive_ungraduated()
    if ungrad_total > 0:
        archive_detail = ", ".join(f"{k}={v}" for k, v in sorted(ungrad_by_soul.items()))
        archive_line = f"OPS Archive (ungraduated): {ungrad_total} ({archive_detail})"
    else:
        archive_line = "OPS Archive (ungraduated): 0 across all souls/entities"
    swarm_workers = int(summary.get("swarm_workers_recent") or 0)
    sub_line = (
        f"Subagent (last {summary['window_sub']}): <65k {summary['sub_under_65k_pct']:.1f}% | "
        f"<=110k {summary['sub_under_110k_pct']:.1f}%"
    )
    if swarm_workers > 0:
        sub_line += f" | swarm_workers {swarm_workers}"
    lines = [
        "=" * 72,
        "Flight-Model Context Telemetry & Calibration Report",
        "=" * 72,
        f"Ledger: {_get_ledger_path()}",
        f"Totals: {summary['total_main']} main epochs | {summary['total_sub']} subagent epochs",
        f"Main (last {summary['window_main']}): <=80k lean {summary['lean_landed_pct']:.1f}% | "
        f"<=85k lock {summary['main_under_85k_pct']:.1f}% | med {summary['median_calls']} calls",
        sub_line,
        f"Altitude Band Slopes (main avg tokens/call): 0-50k +{bs['climb_0_50k']:,} | "
        f"50-80k +{bs['mid_50_80k']:,} | post-80k +{bs['post_80k']:,} | p75 post-80k +{summary['p75_post80k_slope']:,}",
        f"Post-80k Outcomes (main): under_80k={dvi['under_80k']} | delegated={dvi['delegated']} | "
        f"sprint_hit={dvi['sprint_hit']} | sprint_busted={dvi['sprint_busted']}",
        f"Top Bloat Drivers (main): #1={summary['top_driver']} ({drivers})",
        archive_line,
    ]
    mf = summary.get("mode_fit") or {}
    mf_specs = [
        ("plan_candidates", "/plan", "plan_spikes > 0"),
        ("boost_candidates", "/boost", "strike_trips > 0 or >=4 inline cmds >=65k"),
        ("swarm_or_teamwork_candidates", "ask-first /swarm | /teamwork", ">=3 subagents without swarm(add)"),
        ("goal_candidates", "/goal", "multi-epoch (>=3) convs"),
        ("learn_candidates", "/learn", "ungraduated OPS_ARCHIVE lessons"),
    ]
    advisories = [
        f"  - {mode}: {int(mf.get(key) or 0)} ({desc})"
        for key, mode, desc in mf_specs
        if int(mf.get(key) or 0) > 0
    ]
    if advisories:
        lines.append("Mode-Fit Advisories:")
        lines.extend(advisories)
    else:
        lines.append("Mode-Fit Advisories: nominal (0 missed-mode signatures)")
    lh = inspect_active_ledger_health()
    lh_months = ",".join(lh["shard_months"]) if lh["shard_months"] else "none"
    lines.append(
        f"Ledger Health: records={lh['records_total']} | shards={lh_months} | "
        f"corrupt_json={lh['corrupt_json_lines']} | invalid={lh['invalid_record_lines']} | "
        f"read_errors={lh['read_errors']} | orphan_tmp={len(lh['orphan_tmp_files'])}"
    )
    lines.append("=" * 72)
    return "\n".join(lines)


def main() -> None:
    argv = sys.argv[1:]
    if any(
        a in argv
        for a in (
            "-h",
            "--help",
            "--backfill",
            "--report",
            "--rotate-ledger",
            "--ledger-health",
        )
    ):
        parser = argparse.ArgumentParser(add_help=False)
        parser.add_argument("-h", "--help", action="store_true", dest="help")
        parser.add_argument("--backfill", action="store_true")
        parser.add_argument("--report", action="store_true")
        parser.add_argument("--rotate-ledger", action="store_true")
        parser.add_argument("--ledger-health", action="store_true")
        parser.add_argument("--dry-run", action="store_true")
        parser.add_argument("--active-month", default=None)
        args, _ = parser.parse_known_args(argv)
        if args.help:
            print(
                "Usage: expertise_circuit_breaker.py "
                "[--report | --ledger-health | --rotate-ledger [--dry-run] [--active-month YYYY-MM] | --backfill]\n"
                "Without CLI flags, reads a hook event JSON object from stdin and writes JSON to stdout."
            )
            return
        if args.backfill:
            run_backfill()
            return
        if args.ledger_health:
            print(json.dumps(inspect_active_ledger_health(), sort_keys=True))
            return
        if args.rotate_ledger:
            res = rotate_ledger_monthly(
                active_month=args.active_month, dry_run=args.dry_run
            )
            print(json.dumps(res, sort_keys=True))
            return
        if args.report:
            print(format_report(load_calibration_summary()))
            return

    raw = sys.stdin.read()
    if not raw.strip():
        print("{}")
        return

    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as exc:
        if os.environ.get("AGY_HOOK_DEBUG"):
            print(
                f"[expertise_circuit_breaker] malformed stdin JSON: {exc}",
                file=sys.stderr,
            )
        print("{}")
        return
    if not isinstance(payload, dict):
        if os.environ.get("AGY_HOOK_DEBUG"):
            print(
                f"[expertise_circuit_breaker] expected JSON object on stdin, got {type(payload).__name__}",
                file=sys.stderr,
            )
        print("{}")
        return
    event = payload.get("hookEventName", "")
    conv_id = payload.get("conversationId", "default")
    last_user_input = payload.get("lastUserInput", "")

    sfile = state_file_for(conv_id)
    state = load_state(sfile, last_user_input)

    if event == "SessionStart":
        out = handle_session_start(payload, state)
    elif event == "PreInvocation":
        out = handle_pre_invocation(payload, state)
    elif event == "PostToolUse":
        out = handle_post_tool_use(payload, state)
    elif event == "PreToolUse":
        out = handle_pre_tool_use(payload, state)
    elif event == "Stop":
        out = handle_stop(payload, state)
    else:
        out = {}

    save_state(sfile, state)
    print(json.dumps(out))


if __name__ == "__main__":
    main()
