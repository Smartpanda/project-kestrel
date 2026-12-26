#!/usr/bin/env python3
"""Project Kestrel — Live/offline telemetry & prescription engine for Dyad."""

from __future__ import annotations

import inspect
import json
import math
import pathlib
import socket
import sys
import urllib.error
import urllib.request
from typing import Any

_APP_DIR = pathlib.Path(__file__).resolve().parent
if str(_APP_DIR) not in sys.path:
    sys.path.insert(0, str(_APP_DIR))

import dyad  # noqa: E402
import model_catalog  # noqa: E402
from security import read_existing_token  # noqa: E402
from token_lab_engine import normalize_window  # noqa: E402


def _fetch_live_with_reason(
    base_url: str,
    path: str,
    run_dir: str | pathlib.Path,
    timeout_s: float = 0.35,
) -> tuple[dict[str, Any] | None, str | None]:
    clean_base = str(base_url or "").strip().rstrip("/")
    if not clean_base:
        return None, "offline_requested"
    url = f"{clean_base}{path}"
    headers = {"Accept": "application/json"}
    try:
        tok = read_existing_token(pathlib.Path(run_dir).expanduser())
        if tok:
            headers["Authorization"] = f"Bearer {tok}"
    except OSError:
        pass
    req = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            if resp.status != 200:
                return None, f"live_http_{resp.status}"
            raw = json.loads(resp.read().decode("utf-8"))
            if not isinstance(raw, dict):
                return None, "live_bad_json"
            return raw, None
    except urllib.error.HTTPError as exc:
        return None, f"live_http_{exc.code}"
    except (TimeoutError, socket.timeout):
        return None, "live_timeout"
    except urllib.error.URLError as exc:
        if isinstance(exc.reason, (TimeoutError, socket.timeout)):
            return None, "live_timeout"
        return None, "live_unreachable"
    except OSError:
        return None, "live_unreachable"
    except (json.JSONDecodeError, ValueError):
        return None, "live_bad_json"


def _fetch_live_json(
    base_url: str,
    path: str,
    run_dir: str | pathlib.Path,
    timeout: float = 0.35,
) -> dict[str, Any] | None:
    data, _ = _fetch_live_with_reason(base_url, path, run_dir, timeout_s=timeout)
    return data


def _load_hook_tokens(run_dir: str | pathlib.Path) -> dict[str, dict[str, Any]]:
    path = pathlib.Path(run_dir).expanduser() / "hook_tokens.json"
    if not path.is_file():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, ValueError):
        return {}
    if not isinstance(raw, dict):
        return {}
    out: dict[str, dict[str, Any]] = {}
    for k, v in raw.items():
        if isinstance(k, str) and isinstance(v, dict):
            out[k] = v
    return out


def _first_present(rec: dict[str, Any], *keys: str) -> Any:
    for key in keys:
        if key in rec and rec[key] is not None:
            return rec[key]
    return None


def _normalize_hook_token_record(rec: Any) -> dict[str, Any]:
    """Normalize hook_tokens.json entry across hook_bridge and legacy offline schemas."""
    if not isinstance(rec, dict):
        return {"tokens": 0, "updated_at": 0.0, "model_name": "", "is_subagent": False}
    raw_model = _first_present(rec, "model_name", "model")
    model_name = dyad._collapse_ws(str(raw_model))[:64] if raw_model is not None else ""
    return {
        "tokens": dyad._safe_nonneg_int(
            _first_present(rec, "last_tokens", "last_context", "context_tokens"),
            0,
        ),
        "updated_at": dyad._safe_nonneg_float(_first_present(rec, "ts", "updated_at"), 0.0),
        "model_name": model_name,
        "is_subagent": bool(rec.get("is_subagent", False)),
    }


def _pick_offline_conv(
    hook_tokens: dict[str, dict[str, Any]],
    conversation_id: str | None = None,
) -> tuple[str, dict[str, Any] | None]:
    if not hook_tokens:
        return "", None
    if conversation_id and conversation_id in hook_tokens:
        return conversation_id, hook_tokens[conversation_id]
    best_id = ""
    best_rec: dict[str, Any] | None = None
    best_key = (-1.0, -1)
    for cid, rec in hook_tokens.items():
        norm = _normalize_hook_token_record(rec)
        key = (norm["updated_at"], norm["tokens"])
        if key > best_key:
            best_key = key
            best_id = cid
            best_rec = rec
    return best_id, best_rec


def _load_token_lab_engine(run_dir: str | pathlib.Path) -> Any:
    try:
        from token_lab_engine import TokenLabEngine
        return TokenLabEngine(run_dir=pathlib.Path(run_dir).expanduser())
    except Exception:
        return None


def _prescription_action(
    *,
    gate_bucket: str,
    glide_override: str,
    gate_directive: str,
    delta_g: str = "CRUISE",
) -> str:
    if gate_directive == "EMIT_HANDOFF":
        return "emit handoff now"
    if gate_bucket == "LOCK":
        return "compact or spawn fresh 0k worker"
    if gate_directive == "WRAP_AT_GATE" and gate_bucket == "APPROACH":
        return "wrap & checkpoint before lock"
    if glide_override == "STUDIO_16GB":
        return "keep RAM lean; no local LLM/builds"
    if gate_bucket == "APPROACH":
        return "prep handoff / offload noisy calls"
    if glide_override == "CONSERVE" or delta_g == "CONSERVE":
        return "single-lane lean execution"
    if glide_override == "AFTERBURNER":
        return "parallel fan-out cleared"
    return "proceed lean"


def _extract_quota_snapshot(quota: dict[str, Any] | None) -> tuple[float | None, str]:
    if not isinstance(quota, dict):
        return None, "CRUISE"
    remaining: float | None = None
    pools = quota.get("pools")
    if isinstance(pools, list) and pools:
        first = pools[0]
        if isinstance(first, dict) and first.get("remaining_pct") is not None:
            raw_rem = first["remaining_pct"]
            if not isinstance(raw_rem, bool):
                try:
                    val = float(raw_rem)
                    if math.isfinite(val):
                        remaining = round(max(0.0, min(100.0, val)), 1)
                except (TypeError, ValueError, OverflowError):
                    remaining = None
    delta_g = "CRUISE"
    if remaining is not None:
        if remaining <= 20.0:
            delta_g = "CONSERVE"
        elif remaining >= 60.0:
            delta_g = "AFTERBURNER"
    return remaining, delta_g


def kestrel_pulse(
    run_dir: str | pathlib.Path,
    *,
    conversation_id: str | None = None,
    live_url: str | None = None,
    live_glance: dict[str, Any] | None = None,
    live_quota: dict[str, Any] | None = None,
    prefer_live: bool = True,
) -> dict[str, Any]:
    """Return compact live-or-offline flight pulse prescription (<120 tokens)."""
    dyad_state = dyad.get_public_dyad_state(run_dir)
    glide_override = str(dyad_state["glide_override"])
    gate_directive = str(dyad_state["gate_directive"])
    whisper = dyad_state["whisper"]

    source = "offline"
    glance = live_glance
    quota = live_quota
    glance_reason: str | None = None
    quota_reason: str | None = None
    degraded: list[str] = []

    if prefer_live and live_url:
        if glance is None:
            glance, glance_reason = _fetch_live_with_reason(live_url, "/api/glance", run_dir)
        if quota is None:
            quota, quota_reason = _fetch_live_with_reason(live_url, "/api/quota", run_dir)
        if glance is not None:
            source = "live"
            if quota is None and quota_reason is not None:
                degraded.append("quota_unavailable")
    elif glance is not None:
        source = "live"

    fallback_reason: str | None = None
    if source == "offline" and prefer_live:
        fallback_reason = glance_reason if live_url else "offline_requested"

    cid = dyad._collapse_ws(str(conversation_id or ""))
    family = "OTHER"
    ctx = 0
    is_subagent = False
    active_subs = 0

    if isinstance(glance, dict) and isinstance(glance.get("main"), dict):
        main = glance["main"]
        cid = dyad._collapse_ws(str(main.get("cid") or cid))
        family = dyad._collapse_ws(str(main.get("family") or "OTHER")) or "OTHER"
        ctx = dyad._safe_nonneg_int(main.get("ctx"), 0)
        if isinstance(glance.get("agents"), dict):
            active_subs = dyad._safe_nonneg_int(glance["agents"].get("running"), 0)
        elif glance.get("active_subagents") is not None:
            active_subs = dyad._safe_nonneg_int(glance.get("active_subagents"), 0)
    else:
        hook_tokens = _load_hook_tokens(run_dir)
        picked_id, rec = _pick_offline_conv(hook_tokens, conversation_id)
        if rec is not None:
            cid = dyad._collapse_ws(picked_id)
            norm = _normalize_hook_token_record(rec)
            model_name = norm["model_name"]
            family = dyad._collapse_ws(model_catalog.classify(model_name)) if model_name else "OTHER"
            ctx = norm["tokens"]
            is_subagent = norm["is_subagent"]

    if quota is None and not (prefer_live and live_url and source == "live"):
        eng = _load_token_lab_engine(run_dir)
        if eng is not None:
            try:
                quota = eng.get_quota()
            except Exception as exc:
                quota = None
                degraded.append(f"token_lab_error:{type(exc).__name__}")

    gate_bucket, lock_tokens = dyad.classify_gate_bucket(ctx, tier=family, is_subagent=is_subagent)
    pct = round((ctx / lock_tokens) * 100.0, 1) if lock_tokens > 0 else 0.0
    remaining_pct, inferred_glide = _extract_quota_snapshot(quota)
    effective_glide = inferred_glide if glide_override == "AUTO" else glide_override
    action = _prescription_action(
        gate_bucket=gate_bucket,
        glide_override=glide_override,
        gate_directive=gate_directive,
        delta_g=inferred_glide,
    )

    whisper_part = ""
    if whisper.get("status") == "queued" and whisper.get("text"):
        w_snip = dyad._collapse_ws(str(whisper["text"]))[:48]
        if w_snip:
            whisper_part = f' whisper="{w_snip}"'

    summary = dyad._clip_summary(
        f"KESTREL PULSE [{source}] ctx={dyad._fmt_k(ctx)} ({pct}% of {dyad._fmt_k(lock_tokens)}, {gate_bucket}) "
        f"| glide={effective_glide} gate_dir={gate_directive}{whisper_part} | rx: {action}"
    )

    return {
        "ok": True,
        "source": source,
        "fallback_reason": fallback_reason,
        "degraded": degraded,
        "conversation_id": cid,
        "family": family,
        "context_tokens": ctx,
        "lock_tokens": lock_tokens,
        "pct_of_lock": pct,
        "gate_bucket": gate_bucket,
        "active_subagents": active_subs,
        "glide_override": glide_override,
        "effective_glide": effective_glide,
        "gate_directive": gate_directive,
        "quota_remaining_pct": remaining_pct,
        "whisper": dict(whisper),
        "action": action,
        "summary": summary,
        "summary_tokens": dyad.estimate_tokens(summary),
    }


def kestrel_fleet(
    run_dir: str | pathlib.Path,
    *,
    live_url: str | None = None,
    live_glance: dict[str, Any] | None = None,
    live_chats: dict[str, Any] | None = None,
    prefer_live: bool = True,
) -> dict[str, Any]:
    """Return compact fleet & subagent cap prescription (<120 tokens)."""
    dyad_state = dyad.get_public_dyad_state(run_dir)
    glide_override = str(dyad_state["glide_override"])
    sub_cap = int(model_catalog.GATES["subagent_cap"])
    approach = int(model_catalog.GATES["approach"])

    source = "offline"
    glance = live_glance
    chats_payload = live_chats
    glance_reason: str | None = None
    chats_reason: str | None = None
    degraded: list[str] = []

    if prefer_live and live_url:
        if glance is None:
            glance, glance_reason = _fetch_live_with_reason(live_url, "/api/glance", run_dir)
        if chats_payload is None:
            chats_payload, chats_reason = _fetch_live_with_reason(live_url, "/chats", run_dir)
        if glance is not None or chats_payload is not None:
            source = "live"
            if glance is None and glance_reason is not None:
                degraded.append("glance_unavailable")
            if chats_payload is None and chats_reason is not None:
                degraded.append("chats_unavailable")
    elif glance is not None or chats_payload is not None:
        source = "live"

    fallback_reason: str | None = None
    if source == "offline" and prefer_live:
        fallback_reason = (chats_reason or glance_reason) if live_url else "offline_requested"

    subagents: list[dict[str, Any]] = []
    total_convs = 0
    if isinstance(chats_payload, dict):
        items = chats_payload.get("chats")
        if isinstance(items, list):
            total_convs = len(items)
            for item in items:
                if not isinstance(item, dict):
                    continue
                if item.get("is_subagent"):
                    subagents.append(
                        {
                            "id": dyad._collapse_ws(str(item.get("id") or ""))[:24],
                            "context_tokens": dyad._safe_nonneg_int(item.get("context_tokens"), 0),
                            "state": dyad._collapse_ws(str(item.get("state") or "IDLE")) or "IDLE",
                        }
                    )
                nested = item.get("subagents")
                if isinstance(nested, list):
                    for sub in nested:
                        if isinstance(sub, dict):
                            subagents.append(
                                {
                                    "id": dyad._collapse_ws(str(sub.get("id") or ""))[:24],
                                    "context_tokens": dyad._safe_nonneg_int(sub.get("context_tokens") or sub.get("ctx"), 0),
                                    "state": dyad._collapse_ws(str(sub.get("state") or "IDLE")) or "IDLE",
                                }
                            )
    else:
        hook_tokens = _load_hook_tokens(run_dir)
        total_convs = len(hook_tokens)
        for cid, rec in hook_tokens.items():
            norm = _normalize_hook_token_record(rec)
            if norm["is_subagent"]:
                subagents.append(
                    {
                        "id": dyad._collapse_ws(cid)[:24],
                        "context_tokens": norm["tokens"],
                        "state": "TRACKED",
                    }
                )
        nodes_path = pathlib.Path(run_dir).expanduser() / "token_lab_nodes.json"
        if not subagents and nodes_path.is_file():
            try:
                nodes = json.loads(nodes_path.read_text(encoding="utf-8"))
                if isinstance(nodes, dict):
                    total_convs = max(total_convs, len(nodes))
            except (OSError, json.JSONDecodeError, ValueError):
                pass

    hottest_id = ""
    hottest_ctx = 0
    over_cap = 0
    for sub in subagents:
        s_ctx = dyad._safe_nonneg_int(sub.get("context_tokens"), 0)
        if s_ctx >= sub_cap:
            over_cap += 1
        if s_ctx >= hottest_ctx:
            hottest_ctx = s_ctx
            hottest_id = dyad._collapse_ws(str(sub.get("id") or ""))

    fanout_allowed = glide_override not in ("STUDIO_16GB", "CONSERVE")
    if over_cap > 0:
        rx = f"stop/replace subagent over {dyad._fmt_k(sub_cap)}"
    elif not fanout_allowed:
        rx = f"3-Neon fan-out locked ({glide_override}); single-lane only"
    elif hottest_ctx >= approach:
        rx = "watch hottest subagent before cap"
    else:
        rx = "fleet clear; fan-out permitted"

    hot_str = f"{hottest_id[:12]}:{dyad._fmt_k(hottest_ctx)}/{dyad._fmt_k(sub_cap)}" if hottest_id else f"none/{dyad._fmt_k(sub_cap)}"
    summary = dyad._clip_summary(
        f"KESTREL FLEET [{source}] convs={total_convs} subs={len(subagents)} "
        f"hottest={hot_str} over_cap={over_cap} glide={glide_override} | rx: {rx}"
    )

    return {
        "ok": True,
        "source": source,
        "fallback_reason": fallback_reason,
        "degraded": degraded,
        "total_conversations": total_convs,
        "subagent_count": len(subagents),
        "subagent_cap": sub_cap,
        "hottest_subagent_id": hottest_id,
        "hottest_subagent_tokens": hottest_ctx,
        "subagents_over_cap": over_cap,
        "glide_override": glide_override,
        "fanout_allowed": fanout_allowed,
        "action": rx,
        "summary": summary,
        "summary_tokens": dyad.estimate_tokens(summary),
    }


def kestrel_grade(
    run_dir: str | pathlib.Path,
    *,
    days: int = 7,
    window: str | None = None,
    live_url: str | None = None,
    live_usage: dict[str, Any] | None = None,
    prefer_live: bool = True,
) -> dict[str, Any]:
    """Return compact rubric v2 grade prescription (<120 tokens)."""
    if window is not None and str(window).strip():
        target_window, window_secs = normalize_window(window, default="7d")
    else:
        raw_days = dyad._safe_nonneg_int(days, 7)
        if raw_days == 0:
            target_window, window_secs = ("all", None)
        else:
            target_window, window_secs = normalize_window(max(1, min(365, raw_days)), default="7d")

    if target_window == "all" or window_secs is None:
        window_days = 0
    elif target_window == "24h":
        window_days = 1
    else:
        window_days = max(1, int(round(window_secs / 86400.0)))

    source = "offline"
    usage = live_usage
    usage_reason: str | None = None
    degraded: list[str] = []

    if prefer_live and live_url and usage is None:
        usage, usage_reason = _fetch_live_with_reason(live_url, f"/api/usage?window={target_window}", run_dir)
        if usage is not None:
            source = "live"
    elif usage is not None:
        source = "live"

    fallback_reason: str | None = None
    if source == "offline" and prefer_live:
        fallback_reason = usage_reason if live_url else "offline_requested"

    if usage is None:
        eng = _load_token_lab_engine(run_dir)
        if eng is not None:
            try:
                get_usage_fn = eng.get_usage
                accepts_window = False
                try:
                    sig = inspect.signature(get_usage_fn)
                    accepts_window = (
                        "window" in sig.parameters
                        or any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values())
                    )
                except (TypeError, ValueError):
                    accepts_window = False
                usage = get_usage_fn(window=target_window) if accepts_window else get_usage_fn()
            except Exception as exc:
                usage = None
                degraded.append(f"token_lab_error:{type(exc).__name__}")

    rubric = (usage.get("rubric_v2") if isinstance(usage, dict) else None) or {}
    grade = dyad._collapse_ws(str(rubric.get("grade") or "N/A")) or "N/A"
    score = dyad._safe_nonneg_int(rubric.get("score"), 0)
    median_t_task = dyad._safe_nonneg_int(rubric.get("median_t_task"), 0)
    s1_pct = round(dyad._safe_nonneg_float(rubric.get("s1_rate_pct"), 0.0), 1)
    lock_adh_pct = round(dyad._safe_nonneg_float(rubric.get("lean_call_rate_pct"), 0.0), 1)
    glide = rubric.get("glide_path") if isinstance(rubric.get("glide_path"), dict) else {}
    delta_g = dyad._collapse_ws(str(glide.get("mode") or "CRUISE")) or "CRUISE"
    raw_dg = glide.get("delta_g")
    delta_g_offset = (
        round(float(raw_dg), 2)
        if isinstance(raw_dg, (int, float)) and not isinstance(raw_dg, bool) and math.isfinite(raw_dg)
        else None
    )
    flags = rubric.get("anti_cobra_flags") if isinstance(rubric.get("anti_cobra_flags"), dict) else {}
    active_flags = [dyad._collapse_ws(str(k)) for k, v in flags.items() if v and dyad._collapse_ws(str(k))]
    top_flag = active_flags[0] if active_flags else "none"

    if top_flag != "none":
        rx = f"mitigate {top_flag}; tighten lock discipline"
    elif grade in ("D", "F"):
        rx = "reduce median task tokens; delegate noisy loops"
    elif grade == "N/A":
        rx = "no telemetry yet; continue lean"
    else:
        rx = "hold glide discipline"

    summary = dyad._clip_summary(
        f"KESTREL GRADE [{source} {target_window}] {grade} ({score}) "
        f"| med={dyad._fmt_k(median_t_task)} S1={s1_pct}% lock={lock_adh_pct}% "
        f"dG={delta_g} flag={top_flag} | rx: {rx}"
    )

    return {
        "ok": True,
        "source": source,
        "fallback_reason": fallback_reason,
        "degraded": degraded,
        "days": window_days,
        "window": target_window,
        "grade": grade,
        "score": score,
        "median_t_task": median_t_task,
        "s1_pct": s1_pct,
        "lock_adherence_pct": lock_adh_pct,
        "delta_g": delta_g,
        "delta_g_offset": delta_g_offset,
        "top_flag": top_flag,
        "active_flags": active_flags,
        "action": rx,
        "summary": summary,
        "summary_tokens": dyad.estimate_tokens(summary),
    }
