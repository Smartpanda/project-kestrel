#!/usr/bin/env python3
"""Stdlib-only Token Lab telemetry, Rubric v2, quota, push, and toy-feed engine."""

from __future__ import annotations

import datetime as dt
import glob
import json
import math
import os
import pathlib
import socket
import statistics
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

MODEL_CATALOG: tuple[str, ...] = (
    "CARBON",
    "NEON",
    "HELIUM",
    "HYDROGEN",
    "ARGON",
    "CLAUDE",
    "FLASH",
    "LOCAL",
    "OTHER",
)

STANDARD_LOCK_LIMIT = 85_000
HYDROGEN_LOCK_LIMIT = 120_000
SUBAGENT_CAP_LIMIT = 110_000

DEFAULT_TOY_FEED_URLS: tuple[str, ...] = (
    "https://www.sundogsyndicate.com/tools/toys/toys-manifest.json",
    "https://www.sundogsyndicate.com/tools/toy/toys-manifest.json",
)
TOY_FEED_CACHE_TTL_S = 15 * 60
TOY_FEED_TIMEOUT_S = 2.5
UPSTREAM_TIMEOUT_S = 2.0
MAX_CONVERSATIONS = 300
SPARK_SAMPLES = 24
NODE_ONLINE_TTL_S = 15 * 60


def classify_model(model_name: str, default: str = "OTHER") -> str:
    """Map model string case-insensitively to the 9-tier Project Kestrel catalog."""
    low = str(model_name or "").strip().lower()
    if not low:
        return default if default in MODEL_CATALOG else "OTHER"
    if "carbon" in low:
        return "CARBON"
    if "neon" in low:
        return "NEON"
    if "helium" in low:
        return "HELIUM"
    if "hydrogen" in low:
        return "HYDROGEN"
    if "argon" in low:
        return "ARGON"
    if any(tok in low for tok in ("claude", "opus", "sonnet", "haiku")):
        return "CLAUDE"
    if "flash" in low:
        return "FLASH"
    if any(tok in low for tok in ("ollama", "qwen", "llama", "mlx", "local")):
        return "LOCAL"
    return "OTHER"


def _now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _parse_iso_ts(value: Any) -> float:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        v = float(value)
        return v / 1000.0 if v > 1e12 else v
    if not isinstance(value, str) or not value.strip():
        return 0.0
    raw = value.strip()
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    try:
        parsed = dt.datetime.fromisoformat(raw)
    except ValueError:
        return 0.0
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=dt.timezone.utc)
    return parsed.timestamp()


def _safe_int(value: Any, default: int = 0) -> int:
    if isinstance(value, bool):
        return default
    if isinstance(value, int):
        return max(0, value)
    if isinstance(value, float) and math.isfinite(value):
        return max(0, int(value))
    if isinstance(value, str):
        try:
            return max(0, int(float(value.strip())))
        except ValueError:
            return default
    return default


def _safe_float(value: Any, default: float = 0.0) -> float:
    if isinstance(value, bool):
        return default
    if isinstance(value, (int, float)) and math.isfinite(float(value)):
        return float(value)
    if isinstance(value, str):
        try:
            val = float(value.strip())
            return val if math.isfinite(val) else default
        except ValueError:
            return default
    return default


def _clean_title(text: Any, max_len: int = 72) -> str:
    if not isinstance(text, str):
        return ""
    s = text.strip()
    if "<USER_REQUEST>" in s:
        start = s.find("<USER_REQUEST>") + len("<USER_REQUEST>")
        end = s.find("</USER_REQUEST>", start)
        s = s[start:end] if end != -1 else s[start:]
    s = " ".join(s.replace("\r", " ").replace("\n", " ").split())
    if len(s) > max_len:
        return s[: max_len - 1].rstrip() + "…"
    return s


def _downsample(values: list[int], max_points: int = SPARK_SAMPLES) -> list[int]:
    if not values:
        return []
    if len(values) <= max_points:
        return [max(0, int(v)) for v in values]
    out: list[int] = []
    span = len(values) - 1
    for i in range(max_points):
        idx = int(round((i / (max_points - 1)) * span))
        out.append(max(0, int(values[idx])))
    return out


def _atomic_write_json(path: pathlib.Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2, sort_keys=False)
            fh.write("\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _grade_from_score(score: int) -> str:
    if score >= 90:
        return "A"
    if score >= 80:
        return "B"
    if score >= 70:
        return "C"
    if score >= 60:
        return "D"
    return "F"


def _is_safe_rel_href(href: str) -> bool:
    if not isinstance(href, str) or not href.strip():
        return False
    h = href.strip()
    if h.startswith(("http://", "https://", "//", "/", "javascript:", "data:")):
        return False
    if "\\" in h:
        return False
    parts = pathlib.PurePosixPath(h).parts
    return ".." not in parts


def _default_host_name() -> str:
    raw = socket.gethostname().split(".")[0].strip()
    return raw or "local-host"


def _limit_for_conv(family: str, is_subagent: bool) -> int:
    if is_subagent:
        return SUBAGENT_CAP_LIMIT
    if family == "HYDROGEN":
        return HYDROGEN_LOCK_LIMIT
    return STANDARD_LOCK_LIMIT


class TokenLabEngine:
    """Cached local transcript + flight telemetry + pushed node merger."""

    def __init__(
        self,
        *,
        gemini_dir: str | pathlib.Path | None = None,
        run_dir: str | pathlib.Path | None = None,
        toys_dir: str | pathlib.Path | None = None,
        upstream_url: str | None = None,
        host_name: str | None = None,
        toy_feed_urls: tuple[str, ...] | list[str] | None = None,
    ) -> None:
        base_dir = pathlib.Path(__file__).resolve().parent
        env_gemini = os.environ.get("KESTREL_GEMINI_DIR", "").strip()
        env_run = os.environ.get("KESTREL_RUN_DIR", "").strip()
        env_upstream = os.environ.get("KESTREL_TOKEN_LAB_URL", "").strip()
        env_toy_url = os.environ.get("KESTREL_TOY_FEED_URL", "").strip()

        self.gemini_dir = pathlib.Path(gemini_dir or env_gemini or (pathlib.Path.home() / ".gemini" / "antigravity")).expanduser()
        self.run_dir = pathlib.Path(run_dir or env_run or (base_dir / ".run")).expanduser()
        self.toys_dir = pathlib.Path(toys_dir or (base_dir / "toys")).expanduser()
        self.nodes_path = self.run_dir / "token_lab_nodes.json"
        self.upstream_url = (upstream_url if upstream_url is not None else env_upstream).strip()
        self.host_name = (host_name or os.environ.get("KESTREL_MACHINE_NAME", "").strip() or _default_host_name())

        if toy_feed_urls is not None:
            self._toy_feed_urls = tuple(str(u).strip() for u in toy_feed_urls if str(u).strip())
        elif env_toy_url:
            if env_toy_url.lower() in ("off", "none", "disabled", "0"):
                self._toy_feed_urls = ()
            else:
                self._toy_feed_urls = (env_toy_url,)
        else:
            self._toy_feed_urls = DEFAULT_TOY_FEED_URLS

        self._lock = threading.RLock()
        self._file_cache: dict[str, tuple[int, int, Any]] = {}
        self._nodes: dict[str, dict[str, Any]] = {}
        self._nodes_mtime_ns: int = -1
        self._last_push_iso: str | None = None
        self._toy_cache: tuple[float, dict[str, Any]] | None = None
        self._upstream_cache: tuple[float, dict[str, Any] | None] | None = None
        self._load_nodes_locked()

    def _load_nodes_locked(self) -> None:
        if not self.nodes_path.is_file():
            return
        try:
            st = self.nodes_path.stat()
            if st.st_mtime_ns == self._nodes_mtime_ns:
                return
            data = json.loads(self.nodes_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return
        if isinstance(data, dict):
            raw_nodes = data.get("nodes") if isinstance(data.get("nodes"), dict) else data
            cleaned: dict[str, dict[str, Any]] = {}
            latest_ts = 0.0
            latest_iso: str | None = None
            for k, v in raw_nodes.items():
                if not isinstance(k, str) or not isinstance(v, dict):
                    continue
                cleaned[k] = v
                ts_val = _parse_iso_ts(v.get("timestamp"))
                if ts_val >= latest_ts and isinstance(v.get("timestamp"), str):
                    latest_ts = ts_val
                    latest_iso = v["timestamp"]
            self._nodes = cleaned
            self._nodes_mtime_ns = st.st_mtime_ns
            if latest_iso:
                self._last_push_iso = latest_iso

    def _save_nodes_locked(self) -> None:
        payload = {"updated": _now_iso(), "nodes": self._nodes}
        _atomic_write_json(self.nodes_path, payload)
        try:
            self._nodes_mtime_ns = self.nodes_path.stat().st_mtime_ns
        except OSError:
            pass

    def _parse_transcript(self, path: pathlib.Path) -> dict[str, Any] | None:
        key = str(path)
        try:
            st = path.stat()
        except OSError:
            return None
        cached = self._file_cache.get(key)
        if cached is not None and cached[0] == st.st_mtime_ns and cached[1] == st.st_size:
            return cached[2]

        # brain/<conv_id>/.system_generated/logs/transcript.jsonl
        conv_id = path.parent.parent.parent.name if len(path.parts) >= 4 else path.stem
        title = ""
        is_subagent = False
        calls: list[dict[str, Any]] = []
        last_model = "unknown"
        last_ts_iso = ""
        turn_idx = 0
        total_tokens = 0
        peak_ctx = 0
        last_ctx = 0

        try:
            with path.open("r", encoding="utf-8", errors="replace") as fh:
                for raw_line in fh:
                    line = raw_line.strip()
                    if not line:
                        continue
                    try:
                        rec = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if not isinstance(rec, dict):
                        continue

                    ts_raw = rec.get("created_at") or rec.get("ts") or rec.get("timestamp") or ""
                    if isinstance(ts_raw, str) and ts_raw:
                        last_ts_iso = ts_raw

                    rec_type = str(rec.get("type") or "").upper()
                    rec_source = str(rec.get("source") or "").upper()
                    content = rec.get("content")
                    if not title and rec_type in ("USER_INPUT", "USER") and isinstance(content, str):
                        if "<swarm_worker>" in content.lower() or "sender=" in content.lower()[:240]:
                            is_subagent = True
                        title = _clean_title(content)
                    if rec_source == "SUBAGENT" or rec.get("is_subagent") is True:
                        is_subagent = True

                    model_val = rec.get("model")
                    if isinstance(model_val, str) and model_val.strip():
                        last_model = model_val.strip()

                    in_tok = _safe_int(rec.get("input_tokens") or rec.get("prompt_tokens"))
                    out_tok = _safe_int(rec.get("output_tokens") or rec.get("completion_tokens"))
                    cached_tok = _safe_int(rec.get("cache_read_tokens") or rec.get("cached_tokens"))
                    ctx_tok = _safe_int(rec.get("context_tokens"))
                    if ctx_tok == 0 and (in_tok or cached_tok):
                        ctx_tok = in_tok + cached_tok
                    if in_tok == 0 and out_tok == 0 and cached_tok == 0 and ctx_tok == 0:
                        continue

                    turn_idx += 1
                    row_total = in_tok + out_tok + cached_tok
                    if row_total == 0:
                        row_total = ctx_tok
                    fam = classify_model(last_model)
                    limit = _limit_for_conv(fam, is_subagent)
                    tool_name = ""
                    tcs = rec.get("tool_calls")
                    if isinstance(tcs, list) and tcs:
                        first_tc = tcs[0]
                        if isinstance(first_tc, dict):
                            tool_name = str(first_tc.get("name") or first_tc.get("tool") or "")
                    elif isinstance(rec.get("tool_name"), str):
                        tool_name = rec["tool_name"]

                    calls.append(
                        {
                            "turn": _safe_int(rec.get("step_index"), turn_idx) or turn_idx,
                            "ts": ts_raw if isinstance(ts_raw, str) else "",
                            "model": last_model,
                            "family": fam,
                            "context_tokens": ctx_tok,
                            "output_tokens": out_tok,
                            "cached_tokens": cached_tok,
                            "total_tokens": row_total,
                            "tool_name": tool_name,
                            "gate_flag": "LOCK_BREACH" if ctx_tok > limit else "",
                        }
                    )
                    total_tokens += row_total
                    last_ctx = ctx_tok
                    if ctx_tok > peak_ctx:
                        peak_ctx = ctx_tok
        except OSError:
            return None

        if not last_ts_iso:
            last_ts_iso = dt.datetime.fromtimestamp(st.st_mtime, tz=dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")

        family = classify_model(last_model)
        parsed: dict[str, Any] = {
            "id": conv_id,
            "title": title or conv_id[:12],
            "host": self.host_name,
            "model": last_model,
            "family": family,
            "call_count": len(calls),
            "total_tokens": total_tokens,
            "peak_context": peak_ctx,
            "last_context": last_ctx,
            "updated_at": last_ts_iso,
            "updated_ts": _parse_iso_ts(last_ts_iso) or st.st_mtime,
            "is_subagent": is_subagent,
            "spark": _downsample([c["context_tokens"] for c in calls], SPARK_SAMPLES),
            "calls": calls,
        }
        self._file_cache[key] = (st.st_mtime_ns, st.st_size, parsed)
        return parsed

    def _parse_flight_telemetry(self) -> list[dict[str, Any]]:
        ft_path = self.gemini_dir / "scratch" / "flight_telemetry.jsonl"
        if not ft_path.is_file():
            return []
        key = str(ft_path)
        try:
            st = ft_path.stat()
        except OSError:
            return []
        cached = self._file_cache.get(key)
        if cached is not None and cached[0] == st.st_mtime_ns and cached[1] == st.st_size:
            return cached[2]
        rows: list[dict[str, Any]] = []
        try:
            with ft_path.open("r", encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        rec = json.loads(line)
                        if isinstance(rec, dict):
                            rows.append(rec)
                    except json.JSONDecodeError:
                        continue
        except OSError:
            return []
        self._file_cache[key] = (st.st_mtime_ns, st.st_size, rows)
        return rows

    def _scan_local_conversations(self) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        pattern = str(self.gemini_dir / "brain" / "*" / ".system_generated" / "logs" / "transcript.jsonl")
        paths = glob.glob(pattern)
        convs: list[dict[str, Any]] = []
        for p in paths:
            parsed = self._parse_transcript(pathlib.Path(p))
            if parsed is not None:
                convs.append(parsed)
        convs.sort(key=lambda c: c.get("updated_ts", 0.0), reverse=True)
        flights = self._parse_flight_telemetry()
        return convs, flights

    def _fetch_upstream(self) -> dict[str, Any] | None:
        if not self.upstream_url:
            return None
        now = time.monotonic()
        with self._lock:
            if self._upstream_cache is not None and (now - self._upstream_cache[0]) < 15.0:
                return self._upstream_cache[1]
        url = self.upstream_url
        if not url.rstrip("/").endswith("/api/usage"):
            url = url.rstrip("/") + "/api/usage"
        try:
            req = urllib.request.Request(url, headers={"Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=UPSTREAM_TIMEOUT_S) as resp:
                if resp.status != 200:
                    result = None
                else:
                    raw = json.loads(resp.read().decode("utf-8"))
                    result = raw if isinstance(raw, dict) else None
        except Exception:
            result = None
        with self._lock:
            self._upstream_cache = (now, result)
        return result

    def _compute_rubric_v2(
        self,
        convs: list[dict[str, Any]],
        flights: list[dict[str, Any]],
    ) -> dict[str, Any]:
        now_ts = time.time()
        cutoff_24h = now_ts - 86400.0
        total_calls = 0
        lean_calls = 0
        lock_breaches_total = 0
        lock_breaches_24h = 0
        subagent_over_110k = 0
        neon_shard_flights = 0
        helium_leaf_flights = 0
        s1_hits = 0
        task_totals: list[int] = []
        subagent_count = 0
        depth2_ok = 0

        for c in convs:
            fam = str(c.get("family") or "OTHER")
            is_sub = bool(c.get("is_subagent"))
            peak = _safe_int(c.get("peak_context"))
            tot = _safe_int(c.get("total_tokens"))
            c_calls = _safe_int(c.get("call_count"))
            c_ts = _parse_iso_ts(c.get("updated_at")) or _safe_float(c.get("updated_ts"))
            limit = _limit_for_conv(fam, is_sub)

            total_calls += c_calls
            if tot > 0:
                task_totals.append(tot)
            if peak <= limit and c_calls > 0:
                s1_hits += 1
            if peak > limit:
                lock_breaches_total += 1
                if c_ts >= cutoff_24h:
                    lock_breaches_24h += 1
            if is_sub:
                subagent_count += 1
                if fam == "NEON":
                    neon_shard_flights += 1
                if fam == "HELIUM":
                    helium_leaf_flights += 1
                if peak > SUBAGENT_CAP_LIMIT:
                    subagent_over_110k += 1
                else:
                    depth2_ok += 1

            for call in c.get("calls") or ():
                if _safe_int(call.get("context_tokens")) <= limit:
                    lean_calls += 1

        # Incorporate flight_telemetry.jsonl entries if present
        for fl in flights:
            fam = classify_model(str(fl.get("model") or fl.get("family") or ""))
            peak = _safe_int(fl.get("peak_context") or fl.get("max_context"))
            is_sub = bool(fl.get("is_subagent") or fl.get("role") in ("leaf", "shard", "subagent"))
            if is_sub and fam == "NEON":
                neon_shard_flights += 1
            if is_sub and fam == "HELIUM":
                helium_leaf_flights += 1
            if is_sub and peak > SUBAGENT_CAP_LIMIT:
                subagent_over_110k += 1

        conv_count = len(convs)
        s1_rate = round((s1_hits / conv_count) * 100.0, 1) if conv_count else 100.0
        lean_rate = round((lean_calls / total_calls) * 100.0, 1) if total_calls else 100.0
        median_t_task = int(statistics.median(task_totals)) if task_totals else 0
        depth2_pct = round((depth2_ok / subagent_count) * 100.0, 1) if subagent_count else 100.0

        # Anti-cobra heuristics
        small_multi_turn = sum(1 for c in convs if _safe_int(c.get("call_count")) >= 12 and _safe_int(c.get("peak_context")) < 35_000)
        salami_slice = bool(conv_count >= 5 and (small_multi_turn / max(1, conv_count)) > 0.35)
        starvation_loop = bool(lock_breaches_24h >= 3 and s1_rate < 60.0)
        shuttle_tax = bool(subagent_count >= 4 and depth2_pct < 75.0)
        thrust_hoarding = bool(total_calls >= 20 and lean_rate < 55.0)

        penalty = 0.0
        penalty += min(30.0, (100.0 - s1_rate) * 0.4)
        penalty += min(25.0, (100.0 - lean_rate) * 0.35)
        penalty += min(20.0, lock_breaches_24h * 4.0)
        if salami_slice:
            penalty += 5.0
        if starvation_loop:
            penalty += 5.0
        if shuttle_tax:
            penalty += 5.0
        if thrust_hoarding:
            penalty += 5.0
        score = int(max(0, min(100, round(100.0 - penalty))))
        grade = _grade_from_score(score)

        # Glide path derived from recent 24h utilization heuristic
        tokens_24h = sum(
            _safe_int(c.get("total_tokens"))
            for c in convs
            if (_parse_iso_ts(c.get("updated_at")) or _safe_float(c.get("updated_ts"))) >= cutoff_24h
        )
        quota_used_pct = round(min(100.0, (tokens_24h / 5_000_000.0) * 100.0), 1)
        hours_to_reset = round(max(0.5, 24.0 - (dt.datetime.now(dt.timezone.utc).hour + dt.datetime.now(dt.timezone.utc).minute / 60.0)), 1)
        target_burn_pct = round(min(100.0, ((24.0 - hours_to_reset) / 24.0) * 100.0), 1)
        delta_g = round(quota_used_pct - target_burn_pct, 1)
        if quota_used_pct >= 90.0 or delta_g > 15.0:
            mode = "CONSERVE"
        elif delta_g < -15.0 and quota_used_pct < 65.0:
            mode = "AFTERBURNER"
        else:
            mode = "CRUISE"

        return {
            "version": "2.0",
            "score": score,
            "grade": grade,
            "s1_rate_pct": s1_rate,
            "median_t_task": median_t_task,
            "lean_call_rate_pct": lean_rate,
            "lock_breaches_total": lock_breaches_total,
            "lock_breaches_24h": lock_breaches_24h,
            "standard_lock_limit": STANDARD_LOCK_LIMIT,
            "hydrogen_lock_limit": HYDROGEN_LOCK_LIMIT,
            "subagent_cap_limit": SUBAGENT_CAP_LIMIT,
            "glide_path": {
                "mode": mode,
                "delta_g": delta_g,
                "quota_used_pct": quota_used_pct,
                "hours_to_reset": hours_to_reset,
            },
            "anti_cobra_flags": {
                "SALAMI_SLICE": salami_slice,
                "STARVATION_LOOP": starvation_loop,
                "SHUTTLE_TAX": shuttle_tax,
                "THRUST_HOARDING": thrust_hoarding,
            },
            "three_tier": {
                "neon_shard_flights": neon_shard_flights,
                "helium_leaf_flights": helium_leaf_flights,
                "depth2_compliant_pct": depth2_pct,
                "subagent_over_110k": subagent_over_110k,
            },
        }

    def get_usage(self, conversation_id: str | None = None) -> dict[str, Any]:
        with self._lock:
            self._load_nodes_locked()
            nodes_copy = dict(self._nodes)
            last_push = self._last_push_iso

        local_convs, flights = self._scan_local_conversations()
        all_convs: list[dict[str, Any]] = list(local_convs)
        seen_ids: set[str] = {c["id"] for c in local_convs}

        # Merge pushed node conversations
        now_ts = time.time()
        node_summaries: list[dict[str, Any]] = []
        local_total_calls = sum(_safe_int(c.get("call_count")) for c in local_convs)
        local_total_tokens = sum(_safe_int(c.get("total_tokens")) for c in local_convs)
        node_summaries.append(
            {
                "name": self.host_name,
                "source": "local",
                "last_seen": _now_iso(),
                "total_conversations": len(local_convs),
                "total_calls": local_total_calls,
                "total_tokens": local_total_tokens,
                "status": "online",
            }
        )

        for name, node_rec in sorted(nodes_copy.items()):
            usage_obj = node_rec.get("usage") if isinstance(node_rec.get("usage"), dict) else {}
            ts_str = str(node_rec.get("timestamp") or "")
            ts_val = _parse_iso_ts(ts_str)
            status = "online" if (ts_val > 0 and (now_ts - ts_val) <= NODE_ONLINE_TTL_S) else "stale"
            n_convs = usage_obj.get("conversations") if isinstance(usage_obj.get("conversations"), list) else []
            for nc in n_convs:
                if not isinstance(nc, dict) or not nc.get("id"):
                    continue
                cid = str(nc["id"])
                if cid in seen_ids:
                    continue
                seen_ids.add(cid)
                fam = str(nc.get("family") or classify_model(str(nc.get("model") or "")))
                if fam not in MODEL_CATALOG:
                    fam = classify_model(str(nc.get("model") or ""))
                merged_c = {
                    "id": cid,
                    "title": _clean_title(nc.get("title") or cid[:12]),
                    "host": str(nc.get("host") or name),
                    "model": str(nc.get("model") or "unknown"),
                    "family": fam,
                    "call_count": _safe_int(nc.get("call_count")),
                    "total_tokens": _safe_int(nc.get("total_tokens")),
                    "peak_context": _safe_int(nc.get("peak_context")),
                    "last_context": _safe_int(nc.get("last_context")),
                    "updated_at": str(nc.get("updated_at") or ts_str or _now_iso()),
                    "updated_ts": _parse_iso_ts(nc.get("updated_at") or ts_str),
                    "is_subagent": bool(nc.get("is_subagent")),
                    "spark": _downsample([_safe_int(x) for x in (nc.get("spark") or [])], SPARK_SAMPLES),
                    "calls": nc.get("calls") if isinstance(nc.get("calls"), list) else [],
                }
                all_convs.append(merged_c)

            if name != self.host_name:
                node_summaries.append(
                    {
                        "name": name,
                        "source": "push",
                        "last_seen": ts_str or "",
                        "total_conversations": _safe_int(usage_obj.get("total_conversations"), len(n_convs)),
                        "total_calls": _safe_int(usage_obj.get("total_calls")),
                        "total_tokens": _safe_int(usage_obj.get("total_tokens")),
                        "status": status,
                    }
                )

        upstream = self._fetch_upstream()
        if isinstance(upstream, dict):
            u_convs = upstream.get("conversations")
            if isinstance(u_convs, list):
                for uc in u_convs:
                    if not isinstance(uc, dict) or not uc.get("id"):
                        continue
                    cid = str(uc["id"])
                    if cid in seen_ids:
                        continue
                    seen_ids.add(cid)
                    fam = str(uc.get("family") or classify_model(str(uc.get("model") or "")))
                    if fam not in MODEL_CATALOG:
                        fam = classify_model(str(uc.get("model") or ""))
                    all_convs.append(
                        {
                            "id": cid,
                            "title": _clean_title(uc.get("title") or cid[:12]),
                            "host": str(uc.get("host") or "upstream"),
                            "model": str(uc.get("model") or "unknown"),
                            "family": fam,
                            "call_count": _safe_int(uc.get("call_count")),
                            "total_tokens": _safe_int(uc.get("total_tokens")),
                            "peak_context": _safe_int(uc.get("peak_context")),
                            "last_context": _safe_int(uc.get("last_context")),
                            "updated_at": str(uc.get("updated_at") or _now_iso()),
                            "updated_ts": _parse_iso_ts(uc.get("updated_at")),
                            "is_subagent": bool(uc.get("is_subagent")),
                            "spark": _downsample([_safe_int(x) for x in (uc.get("spark") or [])], SPARK_SAMPLES),
                            "calls": uc.get("calls") if isinstance(uc.get("calls"), list) else [],
                        }
                    )

        all_convs.sort(key=lambda c: _parse_iso_ts(c.get("updated_at")) or _safe_float(c.get("updated_ts")), reverse=True)

        if conversation_id is not None:
            target = str(conversation_id).strip()
            for c in all_convs:
                if c["id"] == target:
                    public_c = {k: v for k, v in c.items() if k != "updated_ts"}
                    public_c["calls"] = list(c.get("calls") or [])
                    return {"ok": True, "conversation": public_c}
            return {"ok": False, "error": "not_found"}

        family_totals: dict[str, int] = {k: 0 for k in MODEL_CATALOG}
        recent_family_totals: dict[str, int] = {k: 0 for k in MODEL_CATALOG}
        model_agg: dict[str, dict[str, Any]] = {}
        cutoff_24h = now_ts - 86400.0
        total_calls = 0
        total_tokens = 0

        for c in all_convs:
            fam = str(c.get("family") or "OTHER")
            if fam not in family_totals:
                fam = "OTHER"
            tok = _safe_int(c.get("total_tokens"))
            cc = _safe_int(c.get("call_count"))
            peak = _safe_int(c.get("peak_context"))
            model_name = str(c.get("model") or "unknown")
            c_ts = _parse_iso_ts(c.get("updated_at")) or _safe_float(c.get("updated_ts"))

            total_calls += cc
            total_tokens += tok
            family_totals[fam] += tok
            if c_ts >= cutoff_24h:
                recent_family_totals[fam] += tok

            m = model_agg.get(model_name)
            if m is None:
                m = {
                    "model": model_name,
                    "family": fam,
                    "calls": 0,
                    "tokens": 0,
                    "ctx_sum": 0,
                    "ctx_n": 0,
                    "peak_context": 0,
                }
                model_agg[model_name] = m
            m["calls"] += cc
            m["tokens"] += tok
            if peak > m["peak_context"]:
                m["peak_context"] = peak
            calls_list = c.get("calls") or ()
            if calls_list:
                for call in calls_list:
                    ctx_v = _safe_int(call.get("context_tokens"))
                    if ctx_v > 0:
                        m["ctx_sum"] += ctx_v
                        m["ctx_n"] += 1
            elif peak > 0:
                m["ctx_sum"] += peak
                m["ctx_n"] += 1

        model_stats: list[dict[str, Any]] = []
        for m in sorted(model_agg.values(), key=lambda x: x["tokens"], reverse=True):
            avg_ctx = int(round(m["ctx_sum"] / m["ctx_n"])) if m["ctx_n"] else 0
            share = round((m["tokens"] / total_tokens) * 100.0, 1) if total_tokens else 0.0
            model_stats.append(
                {
                    "model": m["model"],
                    "family": m["family"],
                    "calls": m["calls"],
                    "tokens": m["tokens"],
                    "avg_context": avg_ctx,
                    "peak_context": m["peak_context"],
                    "share_pct": share,
                }
            )

        conv_rows = [
            {
                "id": c["id"],
                "title": c["title"],
                "host": c["host"],
                "model": c["model"],
                "family": c["family"],
                "call_count": c["call_count"],
                "total_tokens": c["total_tokens"],
                "peak_context": c["peak_context"],
                "last_context": c["last_context"],
                "updated_at": c["updated_at"],
                "is_subagent": c["is_subagent"],
                "spark": c["spark"],
            }
            for c in all_convs[:MAX_CONVERSATIONS]
        ]

        return {
            "generated": _now_iso(),
            "last_push": last_push,
            "host_name": self.host_name,
            "total_conversations": len(all_convs),
            "total_calls": total_calls,
            "total_tokens": total_tokens,
            "family_totals": family_totals,
            "recent_family_totals": recent_family_totals,
            "model_stats": model_stats,
            "nodes": node_summaries,
            "conversations": conv_rows,
            "models": sorted(model_agg.keys()),
            "model_catalog": list(MODEL_CATALOG),
            "rubric_v2": self._compute_rubric_v2(all_convs, flights),
        }

    def get_quota(self, live_state: dict[str, Any] | None = None) -> dict[str, Any]:
        with self._lock:
            self._load_nodes_locked()
            nodes_copy = dict(self._nodes)

        # Prefer freshest pushed quota if available
        freshest_quota: dict[str, Any] | None = None
        freshest_ts = 0.0
        for node_rec in nodes_copy.values():
            q = node_rec.get("quota")
            if isinstance(q, dict) and (q.get("pools") or q.get("groups") or q.get("models")):
                ts = _parse_iso_ts(node_rec.get("timestamp"))
                if ts >= freshest_ts:
                    freshest_ts = ts
                    freshest_quota = q

        if freshest_quota is not None:
            out = dict(freshest_quota)
            out.setdefault("ok", True)
            out.setdefault("plan", "push")
            out.setdefault("fetched", _now_iso())
            out.setdefault("pools", [])
            out.setdefault("groups", [])
            out.setdefault("models", [])
            return out

        usage = self.get_usage()
        rubric = usage.get("rubric_v2") or {}
        glide = rubric.get("glide_path") or {}
        used_pct = _safe_float(glide.get("quota_used_pct"))
        if isinstance(live_state, dict) and live_state.get("quota_pct") is not None:
            used_pct = max(0.0, min(100.0, _safe_float(live_state.get("quota_pct"))))
        remaining_pct = round(max(0.0, 100.0 - used_pct), 1)
        reset_h = _safe_float(glide.get("hours_to_reset"), 12.0)

        recent = usage.get("recent_family_totals") or {}
        groups = []
        for fam in MODEL_CATALOG:
            tok = _safe_int(recent.get(fam))
            if tok > 0 or fam in ("CARBON", "NEON", "HELIUM", "HYDROGEN", "CLAUDE", "FLASH"):
                groups.append(
                    {
                        "id": fam.lower(),
                        "label": fam,
                        "tokens_24h": tok,
                        "used_pct": round(min(100.0, (tok / 2_000_000.0) * 100.0), 1),
                        "remaining_pct": round(max(0.0, 100.0 - min(100.0, (tok / 2_000_000.0) * 100.0)), 1),
                    }
                )

        models_out = [
            {
                "model": m["model"],
                "family": m["family"],
                "tokens": m["tokens"],
                "share_pct": m["share_pct"],
            }
            for m in (usage.get("model_stats") or [])[:12]
        ]

        return {
            "ok": True,
            "plan": "local-telemetry",
            "fetched": _now_iso(),
            "pools": [
                {
                    "id": "daily-glide",
                    "label": "Daily Flight Pool",
                    "used_pct": round(used_pct, 1),
                    "remaining_pct": remaining_pct,
                    "hours_to_reset": reset_h,
                    "mode": glide.get("mode", "CRUISE"),
                }
            ],
            "groups": groups,
            "models": models_out,
        }

    def ingest_push(self, payload: Any) -> dict[str, Any]:
        if not isinstance(payload, dict):
            raise ValueError("Push payload must be a JSON object.")
        machine_name = payload.get("machine_name")
        if not isinstance(machine_name, str) or not machine_name.strip():
            raise ValueError("Missing required non-empty 'machine_name'.")
        machine_name = machine_name.strip()[:64]

        timestamp = payload.get("timestamp")
        if not isinstance(timestamp, str) or not timestamp.strip():
            timestamp = _now_iso()

        record = {
            "machine_name": machine_name,
            "timestamp": timestamp.strip(),
            "usage": payload.get("usage") if isinstance(payload.get("usage"), dict) else {},
            "quota": payload.get("quota") if isinstance(payload.get("quota"), dict) else {},
            "context_health": payload.get("context_health") if isinstance(payload.get("context_health"), dict) else {},
            "orchestrator_efficiency": (
                payload.get("orchestrator_efficiency")
                if isinstance(payload.get("orchestrator_efficiency"), dict)
                else {}
            ),
        }

        with self._lock:
            self._load_nodes_locked()
            self._nodes[machine_name] = record
            self._last_push_iso = record["timestamp"]
            self._save_nodes_locked()

        return {"status": "ok", "machine_name": machine_name}

    def _load_local_toys(self) -> list[dict[str, Any]]:
        manifest_path = self.toys_dir / "toys-manifest.json"
        if not manifest_path.is_file():
            return []
        try:
            raw = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return []
        items = raw.get("toys") if isinstance(raw, dict) else raw
        if not isinstance(items, list):
            return []
        out: list[dict[str, Any]] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            tid = item.get("id")
            name = item.get("name")
            if not isinstance(tid, str) or not tid.strip() or not isinstance(name, str) or not name.strip():
                continue
            rel = str(item.get("standaloneHref") or item.get("href") or "").strip()
            if rel.startswith("./"):
                rel = rel[2:]
            if not rel:
                rel = "index.html"
            if not _is_safe_rel_href(rel):
                continue
            entry = dict(item)
            entry["id"] = tid.strip()
            entry["name"] = name.strip()
            entry["href"] = f"/toys/{rel}"
            entry["source"] = "bundled"
            out.append(entry)
        return out

    def _fetch_remote_toys(self) -> list[dict[str, Any]] | None:
        if not self._toy_feed_urls:
            return None
        token = os.environ.get("KESTREL_TOY_FEED_TOKEN", "").strip()
        headers = {"Accept": "application/json", "User-Agent": "ProjectKestrel/1.0"}
        if token:
            headers["Authorization"] = f"Bearer {token}"

        for url in self._toy_feed_urls:
            try:
                req = urllib.request.Request(url, headers=headers)
                with urllib.request.urlopen(req, timeout=TOY_FEED_TIMEOUT_S) as resp:
                    if resp.status != 200:
                        continue
                    data = json.loads(resp.read().decode("utf-8"))
            except Exception:
                continue

            raw_items = data.get("toys") if isinstance(data, dict) else data
            if not isinstance(raw_items, list):
                continue

            base_url = urllib.parse.urljoin(url, ".")
            parsed: list[dict[str, Any]] = []
            for item in raw_items:
                if not isinstance(item, dict):
                    continue
                tid = item.get("id")
                name = item.get("name")
                if not isinstance(tid, str) or not tid.strip() or not isinstance(name, str) or not name.strip():
                    continue
                raw_href = str(item.get("standaloneHref") or item.get("href") or "").strip()
                if not raw_href or not _is_safe_rel_href(raw_href):
                    continue
                entry = dict(item)
                entry["id"] = tid.strip()
                entry["name"] = name.strip()
                entry["href"] = urllib.parse.urljoin(base_url, raw_href)
                entry["source"] = "remote"
                parsed.append(entry)
            return parsed
        return None

    def get_toys(self, refresh: bool = False) -> dict[str, Any]:
        now = time.monotonic()
        with self._lock:
            if not refresh and self._toy_cache is not None and (now - self._toy_cache[0]) < TOY_FEED_CACHE_TTL_S:
                return self._toy_cache[1]

        local_items = self._load_local_toys()
        remote_items = self._fetch_remote_toys()

        if remote_items is None:
            result = {
                "ok": True,
                "source": "local_fallback",
                "fetched": _now_iso(),
                "toys": local_items,
            }
        else:
            merged: dict[str, dict[str, Any]] = {}
            order: list[str] = []
            for item in local_items:
                tid = item["id"]
                merged[tid] = item
                order.append(tid)
            for item in remote_items:
                tid = item["id"]
                if tid not in merged:
                    order.append(tid)
                    merged[tid] = item
            result = {
                "ok": True,
                "source": "merged",
                "fetched": _now_iso(),
                "toys": [merged[k] for k in order],
            }

        with self._lock:
            self._toy_cache = (now, result)
        return result
