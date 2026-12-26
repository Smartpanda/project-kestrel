#!/usr/bin/env python3
"""Stdlib-only Token Lab telemetry, Rubric v2, quota, push, and toy-feed engine."""

from __future__ import annotations

import datetime as dt
import json
import math
import os
import pathlib
import socket
import statistics
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

_ENGINE_DIR = pathlib.Path(__file__).resolve().parent
if str(_ENGINE_DIR) not in sys.path:
    sys.path.insert(0, str(_ENGINE_DIR))

from adapters import UsageEvent, enabled_adapters  # noqa: E402
import model_catalog  # noqa: E402

MODEL_CATALOG: tuple[str, ...] = model_catalog.FAMILY_IDS

STANDARD_LOCK_LIMIT = model_catalog.GATES["lock"]
HYDROGEN_LOCK_LIMIT = model_catalog.lock_for("HYDROGEN", is_subagent=False)
SUBAGENT_CAP_LIMIT = model_catalog.GATES["subagent_cap"]

DEFAULT_TOY_FEED_URLS: tuple[str, ...] = (
    "https://www.sundogsyndicate.com/tools/toys/toys-manifest.json",
    "https://www.sundogsyndicate.com/tools/toy/toys-manifest.json",
)
TOY_FEED_CACHE_TTL_S = 15 * 60
TOY_FEED_ERROR_TTL_S = 15 * 60
TOY_FEED_TIMEOUT_S = 2.5
UPSTREAM_TIMEOUT_S = 2.0
MAX_CONVERSATIONS = 300
SPARK_SAMPLES = 24
NODE_ONLINE_TTL_S = 15 * 60

VALID_WINDOWS: tuple[str, ...] = ("24h", "7d", "30d", "all")


def _parse_window_token(raw: str | int | None) -> tuple[str, float | None] | None:
    if isinstance(raw, bool):
        return None
    if isinstance(raw, int):
        if raw == 0:
            return ("all", None)
        if 1 <= raw <= 365:
            return ("24h", 86400.0) if raw == 1 else (f"{raw}d", float(raw) * 86400.0)
        return None
    if not isinstance(raw, str):
        return None
    s = raw.strip().lower()
    if not s:
        return None
    if s in ("all", "max", "0"):
        return ("all", None)
    if s in ("24h", "1d", "1"):
        return ("24h", 86400.0)
    num_s = s[:-1] if s.endswith("d") else s
    if num_s.isascii() and num_s.isdigit():
        n = int(num_s)
        if 1 <= n <= 365:
            return ("24h", 86400.0) if n == 1 else (f"{n}d", float(n) * 86400.0)
    return None


def normalize_window(raw: str | int | None, default: str = "7d") -> tuple[str, float | None]:
    """Normalize a cohort window token to (canonical_label, window_seconds_or_None)."""
    fallback = _parse_window_token(default) or ("7d", 7 * 86400.0)
    if raw is None:
        return fallback
    parsed = _parse_window_token(raw)
    return parsed if parsed is not None else fallback


def classify_model(model_name: str, default: str = "OTHER") -> str:
    """Map model string case-insensitively to the Project Kestrel model catalog."""
    return model_catalog.classify(model_name, fallback=default)


def _now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _epoch_to_iso(ts: float) -> str:
    if not ts or ts <= 0.0:
        return ""
    return dt.datetime.fromtimestamp(ts, tz=dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _parse_iso_ts(value: Any) -> float:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        v = float(value)
        return v / 1000.0 if v > 1e12 else v
    if not isinstance(value, str) or not value.strip():
        return 0.0
    raw = value.strip()
    try:
        num = float(raw)
        if math.isfinite(num) and num >= 0.0:
            return num / 1000.0 if num > 1e12 else num
    except ValueError:
        pass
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


def _limit_for_conv(family: str, is_subagent: bool, context_limit: int | None = None) -> int:
    if isinstance(context_limit, int) and not isinstance(context_limit, bool) and context_limit > 0:
        return context_limit
    return model_catalog.lock_for(family, is_subagent=is_subagent)


def _conv_from_events(events: list[UsageEvent], host_name: str = "") -> dict[str, Any] | None:
    """Build legacy Token Lab conversation + call-row dicts from normalized UsageEvents."""
    if not events:
        return None
    first = events[0]
    conv_id = first.session_id
    title = ""
    is_subagent = False
    calls: list[dict[str, Any]] = []
    last_model = "unknown"
    last_ts = 0.0
    total_tokens = 0
    peak_ctx = 0
    last_ctx = 0

    for idx, ev in enumerate(events, start=1):
        if not title and ev.title:
            title = ev.title
        if ev.is_subagent:
            is_subagent = True
        if ev.model:
            last_model = ev.model
        if ev.ts > 0.0:
            last_ts = ev.ts

        ctx_tok = ev.context_tokens
        out_tok = ev.output_tokens
        cached_tok = ev.cached_input_tokens
        row_total = ev.input_tokens + ev.output_tokens + ev.cached_input_tokens + ev.cache_write_tokens
        if row_total == 0:
            row_total = ctx_tok

        fam = classify_model(last_model)
        limit = _limit_for_conv(fam, is_subagent, ev.context_limit)
        calls.append(
            {
                "turn": ev.turn or idx,
                "ts": _epoch_to_iso(ev.ts),
                "model": last_model,
                "family": fam,
                "context_tokens": ctx_tok,
                "output_tokens": out_tok,
                "cached_tokens": cached_tok,
                "total_tokens": row_total,
                "tool_name": ev.tool_name,
                "gate_flag": "LOCK_BREACH" if ctx_tok > limit else "",
            }
        )
        total_tokens += row_total
        last_ctx = ctx_tok
        if ctx_tok > peak_ctx:
            peak_ctx = ctx_tok

    family = classify_model(last_model)
    last_ts_iso = _epoch_to_iso(last_ts)
    return {
        "id": conv_id,
        "source": first.source,
        "title": title or conv_id[:12],
        "host": first.host or host_name,
        "model": last_model,
        "family": family,
        "call_count": len(calls),
        "total_tokens": total_tokens,
        "peak_context": peak_ctx,
        "last_context": last_ctx,
        "updated_at": last_ts_iso,
        "updated_ts": last_ts,
        "is_subagent": is_subagent,
        "spark": _downsample([c["context_tokens"] for c in calls], SPARK_SAMPLES),
        "calls": calls,
    }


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
        self._adapters = enabled_adapters(
            host_name=self.host_name,
            roots_overrides={"antigravity": [self.gemini_dir]},
        )
        self._nodes: dict[str, dict[str, Any]] = {}
        self._nodes_mtime_ns: int = -1
        self._last_push_iso: str | None = None
        self._toy_cache: tuple[float, dict[str, Any]] | None = None
        self._toy_cache_ttl: float = TOY_FEED_CACHE_TTL_S
        self._toy_refreshing: bool = False
        self._toy_refresh_thread: threading.Thread | None = None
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
        convs: list[dict[str, Any]] = []
        for adapter in self._adapters:
            for path in adapter.iter_session_files():
                events = adapter.parse_file(path)
                if not events:
                    continue
                grouped: dict[str, list[UsageEvent]] = {}
                for ev in events:
                    grouped.setdefault(ev.session_id, []).append(ev)
                for evs in grouped.values():
                    conv = _conv_from_events(evs, host_name=self.host_name)
                    if conv is not None:
                        convs.append(conv)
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
        convs_24h: list[dict[str, Any]] | None = None,
        *,
        now_dt: dt.datetime | None = None,
    ) -> dict[str, Any]:
        if now_dt is not None:
            now_utc = (
                now_dt.astimezone(dt.timezone.utc)
                if now_dt.tzinfo is not None
                else now_dt.replace(tzinfo=dt.timezone.utc)
            )
            now_ts = now_utc.timestamp()
        else:
            now_utc = dt.datetime.now(dt.timezone.utc)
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
        if subagent_count > 0:
            depth2_pct = round((depth2_ok / subagent_count) * 100.0, 1)
        elif lock_breaches_total > 0 or subagent_over_110k > 0:
            depth2_pct = 0.0
        else:
            depth2_pct = 100.0

        # Glide path derived from recent 24h utilization heuristic
        skew_ceiling = now_ts + 300.0
        glide_convs = convs_24h if convs_24h is not None else convs
        tokens_24h = 0
        for c in glide_convs:
            ts = _parse_iso_ts(c.get("updated_at")) or _safe_float(c.get("updated_ts"))
            if cutoff_24h <= ts <= skew_ceiling:
                tokens_24h += _safe_int(c.get("total_tokens"))
        quota_used_pct = round(min(100.0, (tokens_24h / 5_000_000.0) * 100.0), 1)
        elapsed_hours = now_utc.hour + now_utc.minute / 60.0 + now_utc.second / 3600.0
        hours_to_reset = round(max(0.5, 24.0 - elapsed_hours), 1)
        target_burn_pct = round(min(100.0, ((24.0 - hours_to_reset) / 24.0) * 100.0), 1)
        delta_g = round(max(-1.0, min(1.0, (quota_used_pct - target_burn_pct) / 100.0)), 2)
        if quota_used_pct >= 90.0 or delta_g > 0.15:
            mode = "CONSERVE"
        elif delta_g < -0.15 and quota_used_pct < 65.0:
            mode = "AFTERBURNER"
        else:
            mode = "CRUISE"

        # Anti-cobra heuristics
        small_multi_turn = sum(1 for c in convs if _safe_int(c.get("call_count")) >= 12 and _safe_int(c.get("peak_context")) < 35_000)
        salami_slice = bool(conv_count >= 5 and (small_multi_turn / max(1, conv_count)) > 0.35)
        starvation_loop = bool(lock_breaches_24h >= 3 and s1_rate < 60.0)
        shuttle_tax = bool(subagent_count >= 4 and depth2_pct < 75.0)
        in_final_quarter = (hours_to_reset <= 6.0) or (target_burn_pct >= 75.0)
        has_subagents = (subagent_count > 0) or (neon_shard_flights > 0) or (helium_leaf_flights > 0)
        thrust_hoarding = bool(
            in_final_quarter
            and delta_g < -0.25
            and quota_used_pct < 50.0
            and total_calls >= 10
            and not has_subagents
        )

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

    def get_usage(
        self,
        conversation_id: str | None = None,
        window: str | int | None = "7d",
    ) -> dict[str, Any]:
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

        norm_window, window_secs = normalize_window(window, default="7d")
        if window_secs is not None:
            cutoff_ts = now_ts - window_secs
            window_convs = [
                c
                for c in all_convs
                if (c_ts := (_parse_iso_ts(c.get("updated_at")) or _safe_float(c.get("updated_ts")))) > 0
                and c_ts >= cutoff_ts
            ]
            window_flights = []
            for fl in flights:
                fl_ts = (
                    _parse_iso_ts(fl.get("timestamp"))
                    or _parse_iso_ts(fl.get("ts"))
                    or _parse_iso_ts(fl.get("updated_at"))
                    or _parse_iso_ts(fl.get("created_at"))
                )
                if fl_ts > 0 and fl_ts < cutoff_ts:
                    continue
                window_flights.append(fl)
        else:
            window_convs = list(all_convs)
            window_flights = list(flights)

        family_totals: dict[str, int] = {k: 0 for k in MODEL_CATALOG}
        recent_family_totals: dict[str, int] = {k: 0 for k in MODEL_CATALOG}
        model_agg: dict[str, dict[str, Any]] = {}
        cutoff_24h = now_ts - 86400.0
        total_calls = 0
        total_tokens = 0

        for c in window_convs:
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

        conv_rows = []
        for c in window_convs[:MAX_CONVERSATIONS]:
            row = {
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
            if "source" in c:
                row["source"] = c["source"]
            conv_rows.append(row)

        return {
            "generated": _now_iso(),
            "last_push": last_push,
            "host_name": self.host_name,
            "window": norm_window,
            "all_time_conversations": len(all_convs),
            "total_conversations": len(window_convs),
            "total_calls": total_calls,
            "total_tokens": total_tokens,
            "family_totals": family_totals,
            "recent_family_totals": recent_family_totals,
            "model_stats": model_stats,
            "nodes": node_summaries,
            "conversations": conv_rows,
            "models": sorted(model_agg.keys()),
            "model_catalog": list(MODEL_CATALOG),
            "rubric_v2": self._compute_rubric_v2(window_convs, window_flights, convs_24h=all_convs),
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
        remaining_pct = round(max(0.0, 100.0 - used_pct), 1)
        reset_h = _safe_float(glide.get("hours_to_reset"), 12.0)

        recent = usage.get("recent_family_totals") or {}
        total_tokens_24h = sum(max(0, _safe_int(v)) for v in recent.values())
        groups = []
        for fam in MODEL_CATALOG:
            tok = _safe_int(recent.get(fam))
            if tok > 0 or fam in ("CARBON", "NEON", "HELIUM", "HYDROGEN", "CLAUDE", "FLASH"):
                share_pct = (
                    round((tok / total_tokens_24h) * 100.0, 1)
                    if total_tokens_24h > 0 and tok > 0
                    else 0.0
                )
                groups.append(
                    {
                        "id": fam.lower(),
                        "label": fam,
                        "tokens_24h": tok,
                        "used_pct": round(min(100.0, (tok / 2_000_000.0) * 100.0), 1),
                        "remaining_pct": round(max(0.0, 100.0 - min(100.0, (tok / 2_000_000.0) * 100.0)), 1),
                        "share_pct": share_pct,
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
            "telemetry_only": True,
            "total_tokens_24h": total_tokens_24h,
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

    def _build_toy_result(
        self,
        local_items: list[dict[str, Any]],
        remote_items: list[dict[str, Any]] | None,
    ) -> dict[str, Any]:
        if remote_items is None:
            return {
                "ok": True,
                "source": "local_fallback",
                "fetched": _now_iso(),
                "toys": local_items,
            }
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
        return {
            "ok": True,
            "source": "merged",
            "fetched": _now_iso(),
            "toys": [merged[k] for k in order],
        }

    def _refresh_remote_toys_async(self) -> None:
        if not self._toy_feed_urls:
            return
        with self._lock:
            if self._toy_refreshing:
                return
            self._toy_refreshing = True

        def _worker() -> None:
            try:
                remote_items = self._fetch_remote_toys()
                local_items = self._load_local_toys()
                result = self._build_toy_result(local_items, remote_items)
                ttl = TOY_FEED_CACHE_TTL_S if remote_items is not None else TOY_FEED_ERROR_TTL_S
                with self._lock:
                    self._toy_cache = (time.monotonic(), result)
                    self._toy_cache_ttl = ttl
            finally:
                with self._lock:
                    self._toy_refreshing = False

        thread = threading.Thread(target=_worker, name="kestrel-toy-refresh", daemon=True)
        with self._lock:
            self._toy_refresh_thread = thread
        try:
            thread.start()
        except Exception:
            with self._lock:
                self._toy_refreshing = False
                self._toy_refresh_thread = None

    def get_toys(self, refresh: bool = False) -> dict[str, Any]:
        now = time.monotonic()
        with self._lock:
            cached = self._toy_cache
            cache_ttl = self._toy_cache_ttl
            if not refresh and cached is not None and (now - cached[0]) < cache_ttl:
                return cached[1]

        if not self._toy_feed_urls:
            result = self._build_toy_result(self._load_local_toys(), None)
            with self._lock:
                self._toy_cache = (now, result)
                self._toy_cache_ttl = TOY_FEED_CACHE_TTL_S
            return result

        self._refresh_remote_toys_async()
        if cached is not None:
            return cached[1]
        return self._build_toy_result(self._load_local_toys(), None)
