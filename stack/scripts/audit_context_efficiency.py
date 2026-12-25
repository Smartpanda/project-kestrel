#!/usr/bin/env python3
"""
Antigravity Context Window Efficiency & Token Stewardship Auditor.
Analyzes local conversation databases to evaluate context window discipline,
quantify token waste from bloated sessions (>80k/120k), track compaction events,
and generate actionable skill refinement recommendations.

Usage:
    python3 Machine/Scripts/audit_context_efficiency.py [--days 7] [--json] [--top 5]
"""

import os, sys, glob, sqlite3, json, time, argparse, statistics, stat, re, socket, tempfile
from collections import deque
from datetime import datetime, timezone
from pathlib import Path

_EXEC_DIRECTOR_ROOT = os.path.expanduser("~/.gemini/config/plugins/execution-director")
if _EXEC_DIRECTOR_ROOT not in sys.path:
    sys.path.insert(0, _EXEC_DIRECTOR_ROOT)

from hooks.lib.policy_gates import (
    CIRCUIT_BREAKERS,
    MODEL_TIERS,
    V2_RUBRIC_WEIGHTS,
    _is_carbon_model,
    _is_helium_model,
    _is_neon_model,
    _is_neon_target,
    _main_lock_threshold,
    classify_flight_tier,
    classify_glide_path,
    classify_model_tier,
    compute_main_clean_ceiling,
    extract_epoch_peaks,
    grade_band_v2,
    is_intentional_neon_squadron,
    score_task_flight_v2,
)
from hooks.lib.transcript_telemetry import (
    DEFAULT_LEDGER_PATH as _LIB_DEFAULT_LEDGER_PATH,
    POSSIBLE_ROOTS,
    _parse_iso_ts,
    _parse_transcript_for_three_tier,
    fmt_tokens,
    get_titles,
    inspect_ledger_health,
    parse_flight_epochs,
    parse_transcript_for_three_tier,
    pb,
    read_ledger_records,
)

DEFAULT_LEDGER_PATH = str(_LIB_DEFAULT_LEDGER_PATH)


def _count_ledger_corrupt_lines(ledger_path: str | None) -> int:
    if not ledger_path:
        return 0
    health = inspect_ledger_health(Path(ledger_path))
    return int(health["corrupt_json_lines"]) + int(health["invalid_record_lines"])


def collect_three_tier_telemetry(
    db_calls_by_cid: dict[str, list[dict]],
    roots: list[str],
    ledger_path: str | None,
    cutoff: float,
    days: int,
    conv_info_out: dict[str, dict] | None = None,
    epoch_cids: set[str] | None = None,
) -> dict:
    # 1. Tier distribution from SQLite gen_metadata calls
    tier_distribution = {
        t: {"calls": 0, "tokens": 0, "tokens_fmt": "0", "sessions": 0, "peak_ctx_max": 0}
        for t in MODEL_TIERS
    }
    tier_sessions = {t: set() for t in MODEL_TIERS}
    db_meta: dict[str, dict] = {}
    for cid, calls in db_calls_by_cid.items():
        mset = set()
        peak = 0
        db_le_110k = 0
        db_over_110k = 0
        for c in calls:
            t = classify_model_tier(c["model"])
            td = tier_distribution[t]
            td["calls"] += 1
            td["tokens"] += c["burn"]
            if c["ctx"] > td["peak_ctx_max"]:
                td["peak_ctx_max"] = c["ctx"]
            tier_sessions[t].add(cid)
            if c["model"]:
                mset.add(c["model"])
            if c["ctx"] > peak:
                peak = c["ctx"]
            if 0 < c["ctx"] <= CIRCUIT_BREAKERS["subagent_hard_cap"]:
                db_le_110k += 1
            elif c["ctx"] > CIRCUIT_BREAKERS["subagent_hard_cap"]:
                db_over_110k += 1
        db_meta[cid] = {
            "models": mset,
            "peak_ctx": peak,
            "calls_le_110k": db_le_110k,
            "calls_over_110k": db_over_110k,
        }
    for t in MODEL_TIERS:
        tier_distribution[t]["sessions"] = len(tier_sessions[t])
        tier_distribution[t]["tokens_fmt"] = fmt_tokens(tier_distribution[t]["tokens"])

    # 2. Load and deduplicate ledger rows across rotated shards + active ledger
    active_db_cids = set(db_calls_by_cid.keys())
    ledger_rows_by_cid: dict[str, list[dict]] = {}
    if ledger_path:
        for rec in read_ledger_records(ledger_path=Path(ledger_path), include_archives=True):
            cid = str(rec.get("conv_id") or "").strip()
            if not cid:
                continue
            ts_val = _parse_iso_ts(rec.get("ts"))
            in_window = (
                days <= 0
                or cid in active_db_cids
                or (ts_val is not None and ts_val >= cutoff)
            )
            if in_window:
                ledger_rows_by_cid.setdefault(cid, []).append(rec)

    # 3. Discover transcripts under roots and scan active + referenced children
    transcript_paths: dict[str, str] = {}
    transcript_mtimes: dict[str, float] = {}
    for root in roots:
        brain_dir = os.path.join(root, "brain")
        if not os.path.isdir(brain_dir):
            continue
        try:
            with os.scandir(brain_dir) as entries:
                for entry in entries:
                    if not entry.is_dir(follow_symlinks=False):
                        continue
                    cid = entry.name
                    if cid in transcript_paths:
                        continue
                    tp = os.path.join(
                        entry.path, ".system_generated", "logs", "transcript.jsonl"
                    )
                    try:
                        st = os.stat(tp)
                        if stat.S_ISREG(st.st_mode):
                            transcript_paths[cid] = tp
                            transcript_mtimes[cid] = st.st_mtime
                    except OSError:
                        pass
        except OSError:
            continue

    scan_queue = deque()
    queued = set()

    def _enqueue(cid: str) -> None:
        if cid in transcript_paths and cid not in queued:
            queued.add(cid)
            scan_queue.append(cid)

    for cid in transcript_paths:
        if cid in active_db_cids or cid in ledger_rows_by_cid or days <= 0:
            _enqueue(cid)
        elif transcript_mtimes.get(cid, 0.0) >= cutoff:
            _enqueue(cid)

    transcript_data: dict[str, dict] = {}
    spawned_child_cids: set[str] = set()
    while scan_queue:
        cid = scan_queue.popleft()
        want_epochs = True if epoch_cids is None else (cid in epoch_cids)
        parsed = _parse_transcript_for_three_tier(
            transcript_paths[cid], include_epochs=want_epochs
        )
        transcript_data[cid] = parsed
        for d in parsed["dispatches"]:
            child_cid = d.get("child_cid")
            if child_cid:
                spawned_child_cids.add(child_cid)
                _enqueue(child_cid)

    # 4. Merge per-conversation telemetry without double-counting
    all_cids = active_db_cids | set(ledger_rows_by_cid.keys()) | set(transcript_data.keys()) | spawned_child_cids
    conv_info: dict[str, dict] = {}
    for cid in sorted(all_cids):
        dbm = db_meta.get(cid, {"models": set(), "peak_ctx": 0, "calls_le_110k": 0, "calls_over_110k": 0})
        tr = transcript_data.get(cid)
        lrows = ledger_rows_by_cid.get(cid, [])
        l_over_110k = sum(int(r["calls_over_110k"]) for r in lrows if "calls_over_110k" in r)

        models = set(dbm["models"])
        peak_ctx = int(dbm["peak_ctx"])
        is_swarm_worker = False
        is_subagent = cid in spawned_child_cids
        dispatches = tr["dispatches"] if tr else []
        tr_sub_calls = len(dispatches)
        tr_neon_calls = sum(1 for d in dispatches if d["is_neon_target"])
        tr_swarm_adds = tr["swarm_add_calls"] if tr else 0

        if tr:
            models |= tr["models"]
            peak_ctx = max(peak_ctx, int(tr["peak_ctx"]))
            is_subagent = is_subagent or tr["is_subagent"]
            is_swarm_worker = is_swarm_worker or tr["is_swarm_worker"]

        if lrows:
            for r in lrows:
                m = str(r.get("model") or "").strip()
                if m:
                    models.add(m)
                peak_ctx = max(peak_ctx, int(r.get("peak_ctx") or 0))
                if r.get("is_subagent"):
                    is_subagent = True
                if r.get("is_swarm_worker"):
                    is_swarm_worker = True

            all_have_neon = all("neon_subagent_calls" in r for r in lrows)
            l_sub = sum(int(r.get("subagent_calls") or 0) for r in lrows)
            l_neon = sum(int(r.get("neon_subagent_calls") or 0) for r in lrows)
            l_swarm = sum(int(r.get("swarm_add_calls") or 0) for r in lrows)

            if not all_have_neon:
                if tr is not None:
                    sub_calls = tr_sub_calls
                    neon_sub_calls = tr_neon_calls
                    swarm_adds = max(l_swarm, tr_swarm_adds)
                else:
                    sub_calls = l_sub
                    neon_sub_calls = l_neon
                    swarm_adds = l_swarm
            else:
                sub_calls = max(l_sub, tr_sub_calls)
                neon_sub_calls = max(l_neon, tr_neon_calls)
                swarm_adds = max(l_swarm, tr_swarm_adds)
        else:
            sub_calls = tr_sub_calls
            neon_sub_calls = tr_neon_calls
            swarm_adds = tr_swarm_adds

        conv_info[cid] = {
            "cid": cid,
            "is_subagent": is_subagent,
            "is_swarm_worker": is_swarm_worker,
            "models": models,
            "peak_ctx": peak_ctx,
            "dispatches": dispatches,
            "sub_calls": sub_calls,
            "neon_sub_calls": neon_sub_calls,
            "swarm_adds": swarm_adds,
            "calls_le_110k": max(dbm.get("calls_le_110k", 0), tr["calls_le_110k"] if tr else 0),
            "calls_over_110k": max(dbm.get("calls_over_110k", 0), tr["calls_over_110k"] if tr else 0, l_over_110k),
            "tr_calls_over_110k": tr["calls_over_110k"] if tr else 0,
            "has_transcript": tr is not None,
            "breaker_halted_110k": bool(tr and tr["breaker_halted_110k"]),
            "gt_110k_gated_tool_calls": tr["gt_110k_gated_tool_calls"] if tr else None,
            "gt_110k_executed_gated_tool_calls": (
                tr.get("gt_110k_executed_gated_tool_calls", tr["gt_110k_gated_tool_calls"])
                if tr
                else None
            ),
            "last_gt_110k_gated_tool_calls": tr["last_gt_110k_gated_tool_calls"] if tr else None,
            "same_step_fanouts": tr.get("same_step_fanouts", []) if tr else [],
            "max_same_step_sub_calls": int(tr.get("max_same_step_sub_calls", 0)) if tr else 0,
            "tr_epochs": tr.get("tr_epochs", []) if tr else [],
        }

    if conv_info_out is not None:
        conv_info_out.update(conv_info)

    # 5. Main dispatch metrics & shard exemptions
    neon_subagent_calls = 0
    total_main_subagent_calls = 0
    swarm_add_calls = 0
    intentional_neon_squadrons = 0
    exempt_from_missed_swarm = 0
    unexempt_missed_swarm_flights = 0
    sequential_multi_sub_flights = 0

    for info in conv_info.values():
        if info["is_subagent"]:
            continue
        sc = info["sub_calls"]
        nc = info["neon_sub_calls"]
        sw = info["swarm_adds"]
        total_main_subagent_calls += sc
        neon_subagent_calls += nc
        swarm_add_calls += sw
        if info["has_transcript"]:
            fanouts = info.get("same_step_fanouts", [])
            if fanouts:
                all_neon_squadrons = all(
                    is_intentional_neon_squadron(f["sub_calls"], f["neon_sub_calls"])
                    for f in fanouts
                )
                if all_neon_squadrons:
                    intentional_neon_squadrons += 1
                    if sw == 0:
                        exempt_from_missed_swarm += 1
                elif sw == 0:
                    unexempt_missed_swarm_flights += 1
            else:
                if sc >= 3:
                    sequential_multi_sub_flights += 1
                if is_intentional_neon_squadron(sc, nc):
                    intentional_neon_squadrons += 1
        else:
            intentional = is_intentional_neon_squadron(sc, nc)
            if intentional:
                intentional_neon_squadrons += 1
            if sc >= 3 and sw == 0:
                if intentional:
                    exempt_from_missed_swarm += 1
                else:
                    unexempt_missed_swarm_flights += 1

    direct_leaf_subagent_calls = max(0, total_main_subagent_calls - neon_subagent_calls)

    # 6. Cycle-safe depth walk & Depth-2 integrity audit
    root_cids = sorted(cid for cid, info in conv_info.items() if not info["is_subagent"])
    node_depth: dict[str, int] = {}
    depth_gt2_nodes: set[str] = set()

    def _walk(cid: str, depth: int, path: set[str]) -> None:
        if depth <= node_depth.get(cid, -1):
            return
        clamped = min(depth, 8)
        node_depth[cid] = clamped
        if clamped > 2:
            depth_gt2_nodes.add(cid)
        if clamped >= 8:
            return
        info = conv_info.get(cid)
        if not info:
            return
        for d in info["dispatches"]:
            child = d.get("child_cid")
            if not child:
                continue
            if child in path:
                depth_gt2_nodes.add(child)
                node_depth[child] = max(node_depth.get(child, 0), max(3, clamped + 1))
                continue
            path.add(child)
            _walk(child, min(clamped + 1, 8), path)
            path.remove(child)

    for rcid in root_cids:
        _walk(rcid, 0, {rcid})

    # Include any orphaned subagent roots (depth >= 1) not reachable from a Main root
    for cid in sorted(conv_info.keys()):
        if cid not in node_depth and conv_info[cid]["is_subagent"]:
            _walk(cid, 1, {cid})

    max_observed_depth = max(node_depth.values(), default=0)

    depth_gt2_nodes |= {cid for cid, d in node_depth.items() if d > 2}
    depth_gt2_violations = len(depth_gt2_nodes)
    for cid, d in node_depth.items():
        if d >= 2:
            info = conv_info.get(cid)
            if not info:
                continue
            unresolved = sum(1 for disp in info["dispatches"] if not disp.get("child_cid"))
            extra = max(0, info["sub_calls"] - len(info["dispatches"]))
            depth_gt2_violations += unresolved + extra

    helium_nested_subagent_violations = 0
    neon_to_neon_or_carbon_violations = 0
    subagent_over_110k_violations = 0
    subagent_terminal_110k_overshoots = 0

    for cid, info in conv_info.items():
        eff_depth = node_depth.get(cid, 1 if info["is_subagent"] else 0)
        is_sub = info["is_subagent"] or eff_depth >= 1
        if not is_sub:
            continue
        has_helium = any(_is_helium_model(m) for m in info["models"])
        has_neon = any(_is_neon_model(m) for m in info["models"])
        if has_helium and info["sub_calls"] > 0:
            helium_nested_subagent_violations += 1
        if info["peak_ctx"] > CIRCUIT_BREAKERS["subagent_hard_cap"]:
            executed_gt_110k = info.get(
                "gt_110k_executed_gated_tool_calls",
                info["gt_110k_gated_tool_calls"],
            )
            is_terminal_overshoot = (
                info["has_transcript"]
                and info["tr_calls_over_110k"] >= 1
                and info["tr_calls_over_110k"] == info["calls_over_110k"]
                and info["calls_le_110k"] >= 1
                and (
                    (info["calls_over_110k"] == 1 and executed_gt_110k == 0)
                    or (
                        info["breaker_halted_110k"]
                        and executed_gt_110k == 0
                        and info["last_gt_110k_gated_tool_calls"] == 0
                    )
                )
            )
            if is_terminal_overshoot:
                subagent_terminal_110k_overshoots += 1
            else:
                subagent_over_110k_violations += 1
        for disp in info["dispatches"]:
            cm = disp["child_model"]
            ct = disp["child_type"]
            implicit_inherit = cm == "" or cm.lower() == "inherit"
            if (
                _is_neon_target(cm, ct)
                or _is_carbon_model(cm)
                or (has_neon and implicit_inherit)
            ):
                neon_to_neon_or_carbon_violations += 1

    # Verified 3-tier chains: Depth 0 Main -> Depth 1 Neon -> Depth 2 Helium/flash leaf (0 nested calls)
    verified_chains = set()
    carbon_rooted_chains = set()
    for d0_cid in root_cids:
        d0_info = conv_info.get(d0_cid)
        if not d0_info:
            continue
        d0_is_carbon = any(_is_carbon_model(m) for m in d0_info["models"])
        for disp1 in d0_info["dispatches"]:
            d1_cid = disp1.get("child_cid")
            if not d1_cid or d1_cid not in conv_info:
                continue
            d1_info = conv_info[d1_cid]
            d1_is_neon = disp1["is_neon_target"] or any(_is_neon_model(m) for m in d1_info["models"])
            if not d1_is_neon:
                continue
            for disp2 in d1_info["dispatches"]:
                d2_cid = disp2.get("child_cid")
                if not d2_cid or d2_cid not in conv_info:
                    continue
                d2_info = conv_info[d2_cid]
                d2_is_leaf = (
                    classify_model_tier(disp2["child_model"]) in ("helium", "flash")
                    or any(classify_model_tier(m) in ("helium", "flash") for m in d2_info["models"])
                )
                if d2_is_leaf and d2_info["sub_calls"] == 0:
                    triple = (d0_cid, d1_cid, d2_cid)
                    verified_chains.add(triple)
                    if d0_is_carbon:
                        carbon_rooted_chains.add(triple)

    compliant = (
        depth_gt2_violations == 0
        and helium_nested_subagent_violations == 0
        and neon_to_neon_or_carbon_violations == 0
        and subagent_over_110k_violations == 0
    )

    return {
        "architecture": "Carbon -> 3 Neon -> Helium",
        "tier_distribution": tier_distribution,
        "neon_dispatch": {
            "neon_subagent_calls": neon_subagent_calls,
            "total_main_subagent_calls": total_main_subagent_calls,
            "direct_leaf_subagent_calls": direct_leaf_subagent_calls,
            "swarm_add_calls": swarm_add_calls,
        },
        "shard_exemption": {
            "rule": "1 <= neon_subagent_calls <= 3 and non_neon_subagent_calls < 3",
            "intentional_neon_squadrons": intentional_neon_squadrons,
            "exempt_from_missed_swarm": exempt_from_missed_swarm,
            "unexempt_missed_swarm_flights": unexempt_missed_swarm_flights,
            "sequential_multi_sub_flights": sequential_multi_sub_flights,
        },
        "depth2_integrity": {
            "max_observed_depth": max_observed_depth,
            "verified_3tier_chains": len(verified_chains),
            "carbon_rooted_3tier_chains": len(carbon_rooted_chains),
            "depth_gt2_violations": depth_gt2_violations,
            "helium_nested_subagent_violations": helium_nested_subagent_violations,
            "neon_to_neon_or_carbon_violations": neon_to_neon_or_carbon_violations,
            "subagent_over_110k_violations": subagent_over_110k_violations,
            "subagent_terminal_110k_overshoots": subagent_terminal_110k_overshoots,
            "compliant": compliant,
        },
    }


def _normalized_host(explicit: str | None = None) -> str:
    raw = (explicit or socket.gethostname()).lower().split(".")[0]
    cleaned = re.sub(r"[^a-z0-9_-]+", "-", raw).strip("-")
    return cleaned or "unknown-host"


def _atomic_write_json(path: str | Path, payload: dict) -> Path:
    dest = Path(path).expanduser()
    dest.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{dest.name}.", suffix=".tmp", dir=dest.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, indent=2, sort_keys=True)
            fh.write("\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, dest)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
    return dest


def _compute_cohort_split(convs: list[dict], task_flights: list[dict], ledger_path: str | None) -> dict:
    """Bucket sessions using actual ledger inception timestamp + 24h rollout window."""
    lp = Path(ledger_path or DEFAULT_LEDGER_PATH)
    first_ts: float | None = None
    if lp.is_file():
        for rec in read_ledger_records(lp):
            ts_val = _parse_iso_ts(rec.get("ts"))
            if ts_val is not None and (first_ts is None or ts_val < first_ts):
                first_ts = ts_val

    buckets: dict[str, list[tuple[dict, dict]]] = {
        "pre_hook_vanilla": [],
        "transition": [],
        "post_hook_steady_state": [],
    }
    for c, f in zip(convs, task_flights):
        mtime = float(c.get("mtime", 0.0) or 0.0)
        if first_ts is None or mtime < first_ts:
            buckets["pre_hook_vanilla"].append((c, f))
        elif mtime < first_ts + 86400.0:
            buckets["transition"].append((c, f))
        else:
            buckets["post_hook_steady_state"].append((c, f))

    cohorts: dict[str, dict] = {}
    for name, pairs in buckets.items():
        if not pairs:
            cohorts[name] = {
                "sessions": 0,
                "median_t_task": 0,
                "mean_score": None,
                "s_1_pct": None,
                "calls_gt_120k_pct": None,
            }
            continue
        flights = [f for _, f in pairs]
        conv_items = [c for c, _ in pairs]
        total_c_calls = sum(int(c.get("calls", 0) or 0) for c in conv_items)
        gt_120k_calls = sum(
            1 for c in conv_items for ctx in (c.get("call_ctxs") or []) if ctx >= 120_000
        )
        cohorts[name] = {
            "sessions": len(pairs),
            "median_t_task": round(statistics.median(f["t_task"] for f in flights)),
            "mean_score": round(sum(f["score"] for f in flights) / len(flights), 1),
            "s_1_pct": round(
                sum(1 for f in flights if f["first_pass_clean"]) / len(flights) * 100.0, 1
            ),
            "calls_gt_120k_pct": (
                round(gt_120k_calls / total_c_calls * 100.0, 1) if total_c_calls > 0 else 0.0
            ),
        }

    return {
        "basis": "ledger_first_ts_plus_24h_window" if first_ts is not None else "no_ledger_records",
        "ledger_first_ts": (
            datetime.fromtimestamp(first_ts, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            if first_ts is not None
            else None
        ),
        "cohorts": cohorts,
    }


def _build_host_rollup(
    res: dict,
    *,
    host: str,
    ledger_path: str | None = None,
) -> dict:
    lh = inspect_ledger_health(Path(ledger_path or DEFAULT_LEDGER_PATH))
    cohort_split = res.get("_cohort_split")
    return {
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "host": host,
        "days": res["days"],
        "score": res["score"],
        "grade": res["grade"],
        "median_t_task": res["median_t_task"],
        "s_1_pct": res["s1_rate_pct"],
        "total_flights": res.get("_total_flights", res["total_sessions"]),
        "calls_gt_120k_pct": res["bloat_pct"],
        "v2_flag_counts": dict(res["anti_cobra_flags"]),
        "ledger_health": lh,
        "cohort_split": cohort_split,
    }


def analyze_efficiency(
    days=7,
    roots=None,
    ledger_path=None,
    top_n=10,
    quota_used_pct=0.5,
    hours_since_reset=84.0,
    quota_remaining_pct=None,
    include_rollup_meta=False,
):
    roots = POSSIBLE_ROOTS if roots is None else roots
    ledger_path = DEFAULT_LEDGER_PATH if ledger_path is None else ledger_path
    titles = get_titles(roots=roots)
    now = time.time()
    cutoff = now - (days * 86400) if days > 0 else 0

    seen_ids = set()
    convs = []
    db_calls_by_cid = {}

    total_calls = 0
    total_tokens = 0
    tokens_wasted_over_80k = 0
    tokens_wasted_over_120k = 0

    buckets = {"under_40k": 0, "40k_to_80k": 0, "80k_to_120k": 0, "over_120k": 0}
    compactions_total = 0
    high_cost_models_bloated = 0  # calls using Carbon/Argon/Opus when ctx > 80k
    skipped_corrupt_dbs = 0
    skipped_corrupt_pb_rows = 0

    for root in roots:
        conv_dir = os.path.join(root, "conversations")
        if not os.path.exists(conv_dir):
            continue
        try:
            with os.scandir(conv_dir) as entries:
                db_entries = sorted(
                    (e for e in entries if e.name.endswith(".db")),
                    key=lambda e: e.name,
                )
        except OSError:
            continue
        for entry in db_entries:
            db = entry.path
            cid = entry.name[:-3]
            if cid in seen_ids:
                continue
            seen_ids.add(cid)

            try:
                mtime = entry.stat().st_mtime
            except OSError:
                skipped_corrupt_dbs += 1
                continue
            if days > 0 and mtime < cutoff:
                continue

            conn = None
            try:
                conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=2)
                rows = conn.execute("select idx, data from gen_metadata order by idx").fetchall()
            except (OSError, sqlite3.Error):
                skipped_corrupt_dbs += 1
                continue
            finally:
                if conn is not None:
                    conn.close()

            if not rows:
                continue

            calls = []
            prev_ctx = 0
            session_compactions = 0
            session_tokens_over_80k = 0
            session_tokens_over_120k = 0

            for idx, data in rows:
                try:
                    top = pb(data)
                    m = pb(top[1][0])
                    usage = pb(m[4][0]) if 4 in m else {}
                    model = m.get(19, [b"unknown"])[0].decode(errors="replace")
                    inp = usage.get(2, [0])[0]
                    out = usage.get(3, [0])[0]
                    cache = usage.get(5, [0])[0]
                    ctx = inp + cache
                    burn = inp + out + cache

                    # Check for compaction (context drop of >25k)
                    if prev_ctx > 40000 and (prev_ctx - ctx) > 25000:
                        session_compactions += 1
                    prev_ctx = ctx

                    if ctx < 40000:
                        buckets["under_40k"] += 1
                    elif ctx < 80000:
                        buckets["40k_to_80k"] += 1
                    elif ctx < 120000:
                        buckets["80k_to_120k"] += 1
                    else:
                        buckets["over_120k"] += 1

                    if ctx > 80000:
                        tokens_wasted_over_80k += burn
                        session_tokens_over_80k += burn
                        if any(k in model.lower() for k in ["carbon", "argon", "opus", "sonnet"]):
                            high_cost_models_bloated += 1
                    if ctx > 120000:
                        tokens_wasted_over_120k += burn
                        session_tokens_over_120k += burn

                    total_calls += 1
                    total_tokens += burn

                    calls.append({
                        "idx": idx,
                        "model": model,
                        "ctx": ctx,
                        "burn": burn
                    })
                except Exception:
                    skipped_corrupt_pb_rows += 1
                    continue

            if calls:
                db_calls_by_cid[cid] = calls
                contexts = [c["ctx"] for c in calls]
                peak = max(contexts)
                avg = sum(contexts) / len(contexts)
                compactions_total += session_compactions

                # Classify session health
                if peak <= 80000:
                    health = "LEAN"
                elif peak <= 120000:
                    health = "WARNING"
                else:
                    health = "BLOATED"

                convs.append({
                    "id": cid,
                    "title": titles.get(cid) or cid[:8],
                    "mtime": mtime,
                    "calls": len(calls),
                    "peak_ctx": peak,
                    "avg_ctx": round(avg),
                    "final_ctx": calls[-1]["ctx"],
                    "total_tokens": sum(c["burn"] for c in calls),
                    "tokens_over_80k": session_tokens_over_80k,
                    "tokens_over_120k": session_tokens_over_120k,
                    "compactions": session_compactions,
                    "health": health,
                    "models": sorted({c["model"] for c in calls if c.get("model")}),
                    "call_ctxs": [c["ctx"] for c in calls],
                })

    # Secondary diagnostic footnote (<=80k per-call histogram; deprecated as primary KPI)
    lean_calls = buckets["under_40k"] + buckets["40k_to_80k"]
    lean_pct = (lean_calls / total_calls * 100.0) if total_calls > 0 else 100.0
    bloat_pct = (buckets["over_120k"] / total_calls * 100.0) if total_calls > 0 else 0.0

    ledger_corrupt_lines = _count_ledger_corrupt_lines(ledger_path)

    conv_info_map: dict[str, dict] = {}
    three_tier = collect_three_tier_telemetry(
        db_calls_by_cid=db_calls_by_cid,
        roots=roots,
        ledger_path=ledger_path,
        cutoff=cutoff,
        days=days,
        conv_info_out=conv_info_map,
        epoch_cids=set(db_calls_by_cid.keys()),
    )
    d2 = three_tier["depth2_integrity"]
    se = three_tier["shard_exemption"]

    # v2 Outcome-Weighted Evaluation across session task_flights
    eff_quota_used = quota_used_pct
    if quota_remaining_pct is not None:
        qr = float(quota_remaining_pct)
        if qr > 1.0:
            qr /= 100.0
        eff_quota_used = max(0.0, min(1.0, 1.0 - max(0.0, min(1.0, qr))))
    glide_default = classify_glide_path(eff_quota_used, hours_since_reset)
    task_flights = []
    anti_cobra_counts = {"STARVATION_LOOP": 0, "SALAMI_SLICE": 0, "SHUTTLE_TAX": 0, "THRUST_HOARDING": 0}
    for c in convs:
        cid = c["id"]
        info = conv_info_map.get(cid, {})
        if info.get("has_transcript"):
            tr_epochs = info.get("tr_epochs", [])
        else:
            tr_epochs = []
            for root in roots:
                tp = os.path.join(root, "brain", cid, ".system_generated", "logs", "transcript.jsonl")
                if os.path.isfile(tp):
                    tr_epochs = parse_flight_epochs(tp, full_scan=True)
                    break

        strike_trips = sum(int(ep.get("strike_trips", 0) or 0) for ep in tr_epochs)
        delegated_after_gate = any(bool(ep.get("delegated_after_gate", False)) for ep in tr_epochs)
        repeat_calls = sum(
            int((ep.get("driver_counts") or {}).get("repeated_file_reads", 0) or 0)
            for ep in tr_epochs
        )
        window_minutes: float | None = None
        if len(tr_epochs) > 1:
            ts_vals = [t for t in (_parse_iso_ts(ep.get("ts")) for ep in tr_epochs) if t is not None]
            if len(ts_vals) >= 2:
                window_minutes = round((max(ts_vals) - min(ts_vals)) / 60.0, 2)

        sub_calls = int(info.get("sub_calls", 0) or 0)
        if not info and tr_epochs:
            sub_calls = sum(int(ep.get("subagent_calls", 0) or 0) for ep in tr_epochs)
        is_subagent = bool(info.get("is_subagent", False)) or any(
            bool(ep.get("is_subagent", False)) for ep in tr_epochs
        )

        epoch_peaks = extract_epoch_peaks(c["call_ctxs"]) or [c["peak_ctx"]]
        if len(tr_epochs) > len(epoch_peaks):
            tr_peaks = [int(ep.get("peak_ctx", 0) or 0) for ep in tr_epochs if int(ep.get("peak_ctx", 0) or 0) > 0]
            if tr_peaks:
                epoch_peaks = tr_peaks

        t_env = sum(epoch_peaks)
        tier = classify_flight_tier(c["calls"], t_env, sub_calls)
        if is_subagent:
            clean_ceiling = CIRCUIT_BREAKERS["subagent_hard_cap"]
        else:
            lock_lim = max(
                (_main_lock_threshold(m) for m in c["models"]),
                default=CIRCUIT_BREAKERS["hydrogen_inline"],
            )
            clean_ceiling = compute_main_clean_ceiling(
                lock_lim, delegated_after_gate, strike_trips
            )
        first_pass_clean = (
            len(epoch_peaks) == 1
            and c["compactions"] == 0
            and strike_trips == 0
            and c["peak_ctx"] <= clean_ceiling
        )
        flight = score_task_flight_v2(
            call_peaks=epoch_peaks,
            tier=tier,
            verified=True,
            first_pass_clean=first_pass_clean,
            delta_g=glide_default["delta_g"],
            hours_to_reset=glide_default["hours_to_reset"],
            same_file_repeat_calls=repeat_calls,
            window_minutes=window_minutes,
            strike1_retries=strike_trips,
        )
        for fl in flight["flags"]:
            anti_cobra_counts[fl] = anti_cobra_counts.get(fl, 0) + 1
        task_flights.append(flight)

    if task_flights:
        score = round(sum(f["score"] for f in task_flights) / len(task_flights), 1)
        s1_rate = round(sum(1 for f in task_flights if f["first_pass_clean"]) / len(task_flights) * 100.0, 1)
        median_t_task = round(statistics.median(f["t_task"] for f in task_flights))
    else:
        score = 100.0
        s1_rate = 100.0
        median_t_task = 0
    grade = grade_band_v2(score)

    # Identify top bloated sessions
    bloated_sessions = [c for c in convs if c["peak_ctx"] > 120_000]
    bloated_sessions.sort(key=lambda x: (-x["peak_ctx"], -x["total_tokens"], x["id"]))

    # Generate actionable skill recommendations (v2 Anti-Cobra + 3-tier aware)
    recommendations = []
    if not d2["compliant"] or se["unexempt_missed_swarm_flights"] > 0:
        recommendations.append({
            "target": "execution-director",
            "rule": "Enforce Depth-2 ceiling (Carbon -> <=3 Neon -> Helium leaf, <=110k subagent cap) and Swarm on unexempt fan-outs.",
            "reason": (
                f"depth_gt2={d2['depth_gt2_violations']}, "
                f"helium_nested={d2['helium_nested_subagent_violations']}, "
                f"neon_to_neon_or_carbon={d2['neon_to_neon_or_carbon_violations']}, "
                f"subagent_over_110k={d2['subagent_over_110k_violations']}, "
                f"terminal_110k_overshoots={d2['subagent_terminal_110k_overshoots']}, "
                f"unexempt_missed_swarm={se['unexempt_missed_swarm_flights']}."
            ),
        })
    if anti_cobra_counts["SALAMI_SLICE"] > 0 or anti_cobra_counts["STARVATION_LOOP"] > 0:
        recommendations.append({
            "target": "execution-director",
            "rule": "Do not salami-slice coherent 85k-115k Hydrogen strikes; bundle headers + tests for S_1 >= 75%.",
            "reason": f"Detected {anti_cobra_counts['SALAMI_SLICE']} SALAMI_SLICE and {anti_cobra_counts['STARVATION_LOOP']} STARVATION_LOOP flights."
        })
    if bloat_pct > 25:
        recommendations.append({
            "target": "execution-director",
            "rule": "Enforce 85k standard / 120k Hydrogen hard circuit breakers and phase-gate handoffs.",
            "reason": f"{bloat_pct:.1f}% of calls exceeded 120k lock, burning {fmt_tokens(tokens_wasted_over_120k)} tokens."
        })
    if s1_rate < 75.0 and task_flights:
        recommendations.append({
            "target": "flight-tracker",
            "rule": "Raise First-Pass Survival (S_1 >= 75%) by bundling verification tests upfront.",
            "reason": f"Current S_1 is {s1_rate:.1f}% across {len(task_flights)} task_flights."
        })

    result = {
        "days": days,
        "rubric_version": "v2",
        "rubric_weights": V2_RUBRIC_WEIGHTS,
        "grade": grade,
        "score": score,
        "s1_rate_pct": s1_rate,
        "median_t_task": median_t_task,
        "glide_path": glide_default,
        "anti_cobra_flags": anti_cobra_counts,
        "total_sessions": len(convs),
        "total_calls": total_calls,
        "total_tokens": total_tokens,
        "total_tokens_fmt": fmt_tokens(total_tokens),
        "lean_calls": lean_calls,
        "lean_pct": round(lean_pct, 1),
        "lean_call_rate_footnote_pct": round(lean_pct, 1),
        "bloat_calls": buckets["over_120k"],
        "bloat_pct": round(bloat_pct, 1),
        "tokens_wasted_over_80k": tokens_wasted_over_80k,
        "tokens_wasted_over_80k_fmt": fmt_tokens(tokens_wasted_over_80k),
        "tokens_wasted_over_120k": tokens_wasted_over_120k,
        "tokens_wasted_over_120k_fmt": fmt_tokens(tokens_wasted_over_120k),
        "compactions": compactions_total,
        "high_cost_models_bloated": high_cost_models_bloated,
        "buckets": buckets,
        "top_bloated": [
            {k: v for k, v in s.items() if k != "call_ctxs"}
            for s in bloated_sessions[:max(1, top_n)]
        ],
        "diagnostics": {
            "skipped_corrupt_dbs": skipped_corrupt_dbs,
            "skipped_corrupt_pb_rows": skipped_corrupt_pb_rows,
            "ledger_corrupt_lines": ledger_corrupt_lines,
        },
        "recommendations": recommendations,
        "three_tier": three_tier,
    }
    if include_rollup_meta:
        result["_total_flights"] = len(task_flights)
        result["_cohort_split"] = _compute_cohort_split(convs, task_flights, ledger_path)
    return result

def print_report(res, top_n=5, show_diagnostics=False, ledger_path=None):
    days_label = f"Last {res['days']} Days" if res['days'] > 0 else "All Time"
    print("=" * 70)
    print(f"📊 Antigravity v2 Outcome-Weighted Flight Audit ({days_label})")
    print(
        f"Grade: {res['grade']} ({res['score']}/100) · "
        f"S_1: {res['s1_rate_pct']}% · Median T_task: {fmt_tokens(res['median_t_task'])}"
    )
    print(
        f"Anti-Cobra Flags: {res['anti_cobra_flags']} | "
        f"Footnote (<=80k lean_call_rate, deprecated): {res['lean_pct']}%"
    )
    gp = res.get("glide_path") or {}
    gp_mode = gp.get("state") or gp.get("mode") or "UNKNOWN"
    gp_dg = float(gp.get("delta_g") or 0.0)
    gp_htr = float(gp.get("hours_to_reset") or 0.0)
    print(f"Glide Path: {gp_mode} (Delta_G {gp_dg:+.3f} | {gp_htr:.1f}h to reset)")
    print("=" * 70)
    print(f"Total Flights:    {res['total_sessions']}")
    print(f"Total Calls:      {res['total_calls']}")
    print(f"Total Tokens:     {res['total_tokens_fmt']}")
    print(f"Tokens > 80k:     {res['tokens_wasted_over_80k_fmt']} (diagnostic threshold)")
    print(f"Tokens > 120k:    {res['tokens_wasted_over_120k_fmt']} (Hydrogen lock zone)")
    print(f"Compactions:      {res['compactions']} detected")
    diag = res.get("diagnostics") or {}
    if show_diagnostics or any(v > 0 for v in diag.values()):
        print(
            f"Diagnostics:      skipped_corrupt_dbs={diag.get('skipped_corrupt_dbs', 0)}, "
            f"skipped_corrupt_pb_rows={diag.get('skipped_corrupt_pb_rows', 0)}, "
            f"ledger_corrupt_lines={diag.get('ledger_corrupt_lines', 0)}"
        )
    if show_diagnostics:
        lh = inspect_ledger_health(Path(ledger_path or DEFAULT_LEDGER_PATH))
        lh_months = ",".join(lh["shard_months"]) if lh["shard_months"] else "none"
        print(
            f"Ledger Health:    records_total={lh['records_total']}, "
            f"shard_months={lh_months}, "
            f"read_errors={lh['read_errors']}, "
            f"orphan_tmp_files={len(lh['orphan_tmp_files'])}"
        )
    print("-" * 70)
    print("Context Distribution (Secondary Per-Call Diagnostic Footnote):")
    b = res["buckets"]
    total = max(1, res["total_calls"])
    print(f"  🟢 Lean (< 40k):        {b['under_40k']:>6} calls ({b['under_40k']/total*100:4.1f}%)")
    print(f"  🔵 Healthy (40k-80k):   {b['40k_to_80k']:>6} calls ({b['40k_to_80k']/total*100:4.1f}%)")
    print(f"  🟡 Warning (80k-120k):  {b['80k_to_120k']:>6} calls ({b['80k_to_120k']/total*100:4.1f}%)")
    print(f"  🔴 Bloated (> 120k):    {b['over_120k']:>6} calls ({b['over_120k']/total*100:4.1f}%)")
    print("-" * 70)

    tt = res.get("three_tier")
    if tt:
        print("3-Tier Command Telemetry (Carbon -> Neon -> Helium):")
        td = tt["tier_distribution"]
        tot_t_calls = max(1, sum(v["calls"] for v in td.values()))
        parts = [
            f"{t}:{td[t]['calls']}({td[t]['calls']/tot_t_calls*100:.0f}%)"
            for t in MODEL_TIERS
            if td[t]["calls"] > 0
        ]
        print(f"  Tiers:            {' | '.join(parts) if parts else 'none'}")
        nd = tt["neon_dispatch"]
        se = tt["shard_exemption"]
        print(
            f"  Neon Dispatch:    neon_subagent_calls={nd['neon_subagent_calls']} / "
            f"main_subagent_calls={nd['total_main_subagent_calls']} | "
            f"direct_leaf={nd['direct_leaf_subagent_calls']} | swarm_add={nd['swarm_add_calls']}"
        )
        print(
            f"  Shard Exemption:  intentional={se['intentional_neon_squadrons']} | "
            f"exempt={se['exempt_from_missed_swarm']} | "
            f"unexempt_missed_swarm={se['unexempt_missed_swarm_flights']}"
        )
        d2 = tt["depth2_integrity"]
        status = "PASS" if d2["compliant"] else "VIOLATION"
        print(
            f"  Depth-2 Integrity: {status} | max_depth={d2['max_observed_depth']} | "
            f"verified_3tier_chains={d2['verified_3tier_chains']} "
            f"(carbon_rooted={d2['carbon_rooted_3tier_chains']}) | "
            f"violations[gt2={d2['depth_gt2_violations']}, helium_nest={d2['helium_nested_subagent_violations']}, "
            f"neon_up={d2['neon_to_neon_or_carbon_violations']}, "
            f"sub_110k={d2['subagent_over_110k_violations']} "
            f"(terminal_overshoots={d2['subagent_terminal_110k_overshoots']})]"
        )
        print("-" * 70)

    if res["top_bloated"]:
        print(f"Top {min(top_n, len(res['top_bloated']))} Bloated Sessions (Actionable for Skills):")
        for s in res["top_bloated"][:top_n]:
            prefix = f"[{s['id'][:8]}] "
            comp_tag = f" [comp:{s['compactions']}]" if s.get("compactions", 0) > 0 else ""
            label = f"{prefix}{s['title']}"
            print(
                f"  • {label[:40]:<40} Peak: {s['peak_ctx']//1000}k | "
                f"Avg: {s['avg_ctx']//1000}k | Calls: {s['calls']:<3} | "
                f"Wasted >80k: {fmt_tokens(s['tokens_over_80k'])}{comp_tag}"
            )
        print("-" * 70)

    if res["recommendations"]:
        print("💡 Recommended Skill Adjustments:")
        for r in res["recommendations"]:
            print(f"  👉 [{r['target']}] {r['rule']}")
            print(f"     Why: {r['reason']}")
        print("=" * 70)
    else:
        print("✅ No critical skill adjustments needed — context discipline is optimal!")
        print("=" * 70)

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Audit Antigravity Context Window Efficiency")
    parser.add_argument("--days", type=int, default=7, help="Days to analyze (default: 7, 0 for all)")
    parser.add_argument("--json", action="store_true", help="Output raw JSON")
    parser.add_argument("--top", type=int, default=5, help="Number of top sessions to show")
    parser.add_argument("--ledger", type=str, default=None, help="Path to context_calibration_ledger.jsonl")
    parser.add_argument("--roots", nargs="*", default=None, help="Conversation roots to scan")
    parser.add_argument("--quota-used-pct", type=float, default=0.5, help="Fraction/percent of weekly quota used (default: 0.5)")
    parser.add_argument("--hours-since-reset", type=float, default=84.0, help="Hours elapsed since weekly quota reset (default: 84.0)")
    parser.add_argument("--quota-remaining-pct", type=float, default=None, help="Optional remaining weekly quota override (0..1 or 0..100)")
    parser.add_argument("--diagnostics", action="store_true", help="Always print Diagnostics and Ledger Health lines")
    parser.add_argument("--host", type=str, default=None, help="Host label for --export-rollup (default: normalized hostname)")
    parser.add_argument("--export-rollup", type=str, default=None, help="Atomically write compact per-host JSON rollup to this path")
    args = parser.parse_args()

    results = analyze_efficiency(
        days=args.days,
        roots=args.roots or None,
        ledger_path=args.ledger,
        top_n=max(10, args.top),
        quota_used_pct=args.quota_used_pct,
        hours_since_reset=args.hours_since_reset,
        quota_remaining_pct=args.quota_remaining_pct,
        include_rollup_meta=bool(args.export_rollup),
    )
    if args.export_rollup:
        host_name = _normalized_host(args.host)
        rollup = _build_host_rollup(results, host=host_name, ledger_path=args.ledger)
        _atomic_write_json(args.export_rollup, rollup)
    # Strip internal keys before printing stdout JSON
    results.pop("_total_flights", None)
    results.pop("_cohort_split", None)
    if args.json:
        print(json.dumps(results, indent=2))
    else:
        print_report(
            results,
            top_n=args.top,
            show_diagnostics=args.diagnostics,
            ledger_path=args.ledger,
        )
