#!/usr/bin/env python3
"""Project Kestrel — Dual-Mode Human-AI Dyad state, hook trim evaluator, and lazy prescription/MCP delegators."""

from __future__ import annotations

import contextlib
import errno
import json
import math
import os
import pathlib
import re
import sys
import tempfile
import time
from typing import Any, IO

try:
    import fcntl as _fcntl
except ImportError:
    _fcntl = None

try:
    import msvcrt as _msvcrt
except ImportError:
    _msvcrt = None

_APP_DIR = pathlib.Path(__file__).resolve().parent
if str(_APP_DIR) not in sys.path:
    sys.path.insert(0, str(_APP_DIR))

import model_catalog  # noqa: E402

DYAD_SCHEMA = "kestrel.dyad/1"
GLIDE_OVERRIDES: tuple[str, ...] = ("AUTO", "CRUISE", "CONSERVE", "AFTERBURNER", "STUDIO_16GB")
GATE_DIRECTIVES: tuple[str, ...] = ("RUN", "WRAP_AT_GATE", "EMIT_HANDOFF")
WHISPER_STATUSES: tuple[str, ...] = ("none", "queued", "delivered")
INJECTABLE_HOOK_EVENTS: tuple[str, ...] = ("SessionStart", "PreInvocation")
MAX_WHISPER_CHARS = 140
MAX_TRACKED_CONVS = 64
MAX_SUMMARY_CHARS = 420

DYAD_STATE_FILENAME = "dyad_state.json"
DYAD_CORRUPT_FILENAME = "dyad_state.json.corrupt"
DYAD_LOCK_FILENAME = "dyad_state.lock"
STALE_HOOK_TOKENS_S = 3600.0
ALLOWED_TRIM_KEYS = frozenset({"glide_override", "gate_directive", "whisper", "clear_whisper"})
_GATE_RANK: dict[str, int] = {"OK": 0, "APPROACH": 1, "LOCK": 2}
_WS_RE = re.compile(r"\s+")
_ANSI_OSC_RE = re.compile(r"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)")
_ANSI_CSI_RE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
_ANSI_FE_RE = re.compile(r"\x1b[@-Z\\^_]")
_CTRL_CHAR_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")

MCP_PROTOCOL_VERSION = "2024-11-05"


class DyadLockError(RuntimeError):
    """Raised when an exclusive dyad state lock cannot be acquired before deadline."""


_GLIDE_HINTS: dict[str, str] = {
    "STUDIO_16GB": "16GB unified RAM guard; no heavy local LLM/builds",
    "CONSERVE": "lean single-lane; no 3-Neon fan-out",
    "AFTERBURNER": "parallel headroom enabled",
    "CRUISE": "steady cadence",
}
_GATE_HINTS: dict[str, str] = {
    "WRAP_AT_GATE": "wrap & checkpoint at gate",
    "EMIT_HANDOFF": "emit handoff now",
}


@contextlib.contextmanager
def _file_lock(fh: IO[Any], timeout_s: float = 0.25):
    """Deadline-bounded non-blocking exclusive advisory file lock yielding acquired bool."""
    deadline = time.monotonic() + max(0.0, float(timeout_s))
    backoff = (0.0015, 0.003, 0.005)
    attempt = 0

    if _fcntl is not None:
        acquired = False
        while True:
            try:
                _fcntl.flock(fh.fileno(), _fcntl.LOCK_EX | _fcntl.LOCK_NB)
                acquired = True
                break
            except OSError as exc:
                if exc.errno not in (errno.EACCES, errno.EAGAIN, errno.EWOULDBLOCK):
                    break
                rem = deadline - time.monotonic()
                if rem <= 0.0:
                    break
                step = backoff[min(attempt, len(backoff) - 1)]
                attempt += 1
                time.sleep(min(step, rem))
        try:
            yield acquired
        finally:
            if acquired:
                try:
                    _fcntl.flock(fh.fileno(), _fcntl.LOCK_UN)
                except OSError:
                    pass
    elif _msvcrt is not None:
        acquired = False
        lock_mode = getattr(_msvcrt, "LK_NBLCK", getattr(_msvcrt, "LK_LOCK", 0))
        while True:
            try:
                fh.seek(0)
                _msvcrt.locking(fh.fileno(), lock_mode, 1)
                acquired = True
                break
            except OSError:
                rem = deadline - time.monotonic()
                if rem <= 0.0:
                    break
                step = backoff[min(attempt, len(backoff) - 1)]
                attempt += 1
                time.sleep(min(step, rem))
        try:
            yield acquired
        finally:
            if acquired:
                try:
                    fh.seek(0)
                    _msvcrt.locking(fh.fileno(), _msvcrt.LK_UNLCK, 1)
                except OSError:
                    pass
    else:
        yield True


def _atomic_write_json(path: pathlib.Path, data: dict[str, Any]) -> None:
    """Write compact UTF-8 JSON atomically via temp file + fsync + replace."""
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = json.dumps(
        data,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{path.name}.",
        suffix=".tmp",
        dir=str(path.parent),
    )
    try:
        os.write(fd, raw)
        try:
            os.fsync(fd)
        except OSError:
            pass
        os.close(fd)
        fd = -1
        os.replace(tmp_name, path)
    except Exception:
        if fd >= 0:
            try:
                os.close(fd)
            except OSError:
                pass
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _collapse_ws(text: str) -> str:
    cleaned = _ANSI_OSC_RE.sub("", text)
    cleaned = _ANSI_CSI_RE.sub("", cleaned)
    cleaned = _ANSI_FE_RE.sub("", cleaned)
    cleaned = _CTRL_CHAR_RE.sub("", cleaned)
    cleaned = cleaned.replace("\x1b", "")
    return _WS_RE.sub(" ", cleaned).strip()


def _enforce_token_budget(
    text: str,
    max_tokens: int = 119,
    max_chars: int = MAX_SUMMARY_CHARS,
) -> str:
    out = _collapse_ws(text)
    if len(out) <= max_chars and estimate_tokens(out) <= max_tokens:
        return out
    cap = max(4, min(len(out), max_chars))
    while cap > 3:
        candidate = out[: cap - 3].rstrip() + "..."
        if len(candidate) <= max_chars and estimate_tokens(candidate) <= max_tokens:
            return candidate
        # Trim aggressively on word boundary or step back
        next_sp = out.rfind(" ", 0, max(4, cap - 4))
        cap = next_sp if next_sp >= 4 else cap - max(1, (cap // 8))
    return out[: max(0, max_chars)]


def _clip_summary(text: str, max_chars: int = MAX_SUMMARY_CHARS) -> str:
    return _enforce_token_budget(text, max_tokens=119, max_chars=max_chars)


def _fmt_k(tokens: int) -> str:
    t = max(0, int(tokens))
    if t >= 1000:
        return f"{t // 1000}k"
    return str(t)


def estimate_tokens(text: str) -> int:
    """Conservative token estimate (word count vs char/4)."""
    if not text:
        return 0
    return max(len(text.split()), (len(text) + 3) // 4)


def _paths(run_dir: str | pathlib.Path) -> tuple[pathlib.Path, pathlib.Path]:
    base = pathlib.Path(run_dir).expanduser()
    return base / DYAD_STATE_FILENAME, base / DYAD_LOCK_FILENAME


def _safe_nonneg_int(val: Any, default: int = 0) -> int:
    if isinstance(val, bool):
        return default
    if isinstance(val, float) and not math.isfinite(val):
        return default
    try:
        n = int(val)
    except (TypeError, ValueError, OverflowError):
        return default
    return n if n >= 0 else default


def _safe_nonneg_float(val: Any, default: float = 0.0) -> float:
    if isinstance(val, bool):
        return default
    try:
        f = float(val)
    except (TypeError, ValueError, OverflowError):
        return default
    return f if (math.isfinite(f) and f >= 0.0) else default


def _prune_cursors(
    cursors: dict[str, Any],
    limit: int = MAX_TRACKED_CONVS,
) -> dict[str, dict[str, Any]]:
    if len(cursors) <= limit:
        return cursors
    ordered = sorted(
        cursors.items(),
        key=lambda item: _safe_nonneg_float(item[1].get("updated_at"), 0.0)
        if isinstance(item[1], dict)
        else 0.0,
        reverse=True,
    )[:limit]
    return dict(ordered)


def default_dyad_state() -> dict[str, Any]:
    """Return a fresh default kestrel.dyad/1 state document."""
    return {
        "schema": DYAD_SCHEMA,
        "trim_rev": 0,
        "updated_at": 0.0,
        "glide_override": "AUTO",
        "gate_directive": "RUN",
        "whisper": {
            "id": 0,
            "text": "",
            "status": "none",
            "queued_at": 0.0,
            "delivered_at": 0.0,
            "delivered_to": "",
        },
        "cursors": {},
    }


def _sanitize_state(raw: Any) -> dict[str, Any]:
    state = default_dyad_state()
    if not isinstance(raw, dict):
        return state

    state["trim_rev"] = _safe_nonneg_int(raw.get("trim_rev"), 0)
    state["updated_at"] = _safe_nonneg_float(raw.get("updated_at"), 0.0)

    glide = str(raw.get("glide_override") or "AUTO").strip().upper()
    state["glide_override"] = glide if glide in GLIDE_OVERRIDES else "AUTO"

    gate_dir = str(raw.get("gate_directive") or "RUN").strip().upper()
    state["gate_directive"] = gate_dir if gate_dir in GATE_DIRECTIVES else "RUN"

    w_raw = raw.get("whisper")
    if isinstance(w_raw, dict):
        w_text = _collapse_ws(str(w_raw.get("text") or ""))[:MAX_WHISPER_CHARS]
        w_status = str(w_raw.get("status") or "none").strip().lower()
        if w_status not in WHISPER_STATUSES:
            w_status = "none"
        if not w_text and w_status != "none":
            w_status = "none"
        state["whisper"] = {
            "id": _safe_nonneg_int(w_raw.get("id"), 0),
            "text": w_text,
            "status": w_status,
            "queued_at": _safe_nonneg_float(w_raw.get("queued_at"), 0.0),
            "delivered_at": _safe_nonneg_float(w_raw.get("delivered_at"), 0.0),
            "delivered_to": str(w_raw.get("delivered_to") or "")[:96],
        }

    c_raw = raw.get("cursors")
    if isinstance(c_raw, dict):
        cursors: dict[str, dict[str, Any]] = {}
        for k, v in c_raw.items():
            if not isinstance(k, str) or not isinstance(v, dict):
                continue
            key = k.strip()[:96]
            if not key:
                continue
            gb = str(v.get("gate_bucket") or "OK").strip().upper()
            if gb not in _GATE_RANK:
                gb = "OK"
            cursors[key] = {
                "seen_trim_rev": _safe_nonneg_int(v.get("seen_trim_rev"), 0),
                "gate_bucket": gb,
                "updated_at": _safe_nonneg_float(v.get("updated_at"), 0.0),
            }
        state["cursors"] = _prune_cursors(cursors, MAX_TRACKED_CONVS)
    return state


def _public_view(state: dict[str, Any]) -> dict[str, Any]:
    return {
        "schema": DYAD_SCHEMA,
        "trim_rev": int(state["trim_rev"]),
        "updated_at": float(state["updated_at"]),
        "glide_override": state["glide_override"],
        "gate_directive": state["gate_directive"],
        "whisper": dict(state["whisper"]),
        "tracked_conversations": len(state["cursors"]),
    }


def _read_state_unlocked(state_path: pathlib.Path) -> dict[str, Any]:
    if not state_path.is_file():
        return default_dyad_state()
    try:
        raw_text = state_path.read_text(encoding="utf-8")
    except OSError:
        return default_dyad_state()
    if not raw_text.strip():
        return default_dyad_state()
    try:
        raw = json.loads(raw_text)
    except (json.JSONDecodeError, ValueError):
        try:
            os.replace(state_path, state_path.with_name(DYAD_CORRUPT_FILENAME))
        except OSError:
            pass
        return default_dyad_state()
    if not isinstance(raw, dict):
        try:
            os.replace(state_path, state_path.with_name(DYAD_CORRUPT_FILENAME))
        except OSError:
            pass
        return default_dyad_state()
    return _sanitize_state(raw)


def load_dyad_state(
    run_dir: str | pathlib.Path,
    *,
    timeout_s: float = 0.040,
) -> dict[str, Any]:
    """Fail-open load of sanitized kestrel.dyad/1 state."""
    state_path, lock_path = _paths(run_dir)
    if not state_path.is_file():
        return default_dyad_state()
    if lock_path.is_file():
        try:
            with open(lock_path, "r", encoding="utf-8") as lock_fh:
                with _file_lock(lock_fh, timeout_s=timeout_s):
                    return _read_state_unlocked(state_path)
        except (DyadLockError, OSError):
            pass
    try:
        return _read_state_unlocked(state_path)
    except OSError:
        return default_dyad_state()


def get_dyad_diagnostics(run_dir: str | pathlib.Path) -> dict[str, Any]:
    """Return non-destructive diagnostics and recovery hint for a dyad run_dir."""
    base = pathlib.Path(run_dir).expanduser()
    state_path, lock_path = _paths(base)
    corrupt_path = state_path.with_name(DYAD_CORRUPT_FILENAME)
    hook_tokens_path = base / "hook_tokens.json"

    state_exists = state_path.is_file()
    corrupt_quarantined = corrupt_path.is_file()
    corrupt_mtime = 0.0
    if corrupt_quarantined:
        try:
            corrupt_mtime = round(corrupt_path.stat().st_mtime, 3)
        except OSError:
            corrupt_mtime = 0.0

    lock_status = "ready"
    if base.exists():
        if lock_path.is_file():
            try:
                with open(lock_path, "r", encoding="utf-8") as lock_fh:
                    with _file_lock(lock_fh, timeout_s=0.005) as acquired:
                        lock_status = "ready" if acquired else "contended"
            except OSError:
                lock_status = "io_error"
        elif not os.access(base, os.W_OK):
            lock_status = "io_error"
    else:
        probe = base
        while not probe.exists() and probe != probe.parent:
            probe = probe.parent
        if not os.access(probe, os.W_OK):
            lock_status = "io_error"

    warnings: list[str] = []
    if corrupt_quarantined:
        warnings.append("corrupt_state_quarantined")
    if lock_status == "contended":
        warnings.append("lock_contended")

    hook_tokens_exists = hook_tokens_path.is_file()
    hook_tokens_age_s: float | None = None
    if hook_tokens_exists:
        try:
            st = hook_tokens_path.stat()
            hook_tokens_age_s = round(max(0.0, time.time() - st.st_mtime), 1)
            if hook_tokens_age_s > STALE_HOOK_TOKENS_S:
                warnings.append("stale_hook_tokens")
            parsed_ht = json.loads(hook_tokens_path.read_text(encoding="utf-8"))
            if not isinstance(parsed_ht, dict):
                warnings.append("hook_tokens_corrupt")
        except (OSError, json.JSONDecodeError, ValueError):
            warnings.append("hook_tokens_corrupt")

    state = _read_state_unlocked(state_path) if (state_exists and lock_status != "contended") else default_dyad_state()
    if lock_status == "contended" and state_exists:
        try:
            raw_text = state_path.read_text(encoding="utf-8")
            parsed = json.loads(raw_text) if raw_text.strip() else {}
            state = _sanitize_state(parsed) if isinstance(parsed, dict) else default_dyad_state()
        except (OSError, json.JSONDecodeError, ValueError):
            state = default_dyad_state()

    if corrupt_quarantined and not state_path.is_file():
        recovery_hint = "corrupt dyad_state.json quarantined; inspect .corrupt or run kestrel.py trim to re-seed"
    elif lock_status == "contended":
        recovery_hint = "dyad lock contended; wait for active writer to finish and retry"
    elif lock_status == "io_error":
        recovery_hint = "run_dir not writable or lock I/O error; verify directory permissions"
    elif "hook_tokens_corrupt" in warnings:
        recovery_hint = "hook_tokens.json unreadable; next hook event will rewrite it"
    elif "stale_hook_tokens" in warnings:
        recovery_hint = "hook_tokens.json is stale; confirm hook bridge is active"
    elif corrupt_quarantined:
        recovery_hint = "previous corrupt dyad_state.json was quarantined to dyad_state.json.corrupt"
    else:
        recovery_hint = ""

    whisper = state.get("whisper") if isinstance(state.get("whisper"), dict) else {}
    return {
        "ok": not warnings and lock_status == "ready",
        "state_exists": state_exists,
        "corrupt_quarantined": corrupt_quarantined,
        "corrupt_mtime": corrupt_mtime,
        "lock_status": lock_status,
        "hook_tokens_exists": hook_tokens_exists,
        "tracked_conversations": len(state.get("cursors") or {}),
        "hook_tokens_age_s": hook_tokens_age_s,
        "trim_rev": int(state.get("trim_rev", 0)),
        "glide_override": str(state.get("glide_override", "AUTO")),
        "gate_directive": str(state.get("gate_directive", "RUN")),
        "whisper_status": str(whisper.get("status", "none")),
        "warnings": warnings,
        "recovery_hint": recovery_hint,
    }


def get_public_dyad_state(run_dir: str | pathlib.Path) -> dict[str, Any]:
    """Return public API view of persisted dyad state (without raw cursor map)."""
    return _public_view(load_dyad_state(run_dir))


def update_trim(
    run_dir: str | pathlib.Path,
    payload: dict[str, Any],
    *,
    lock_timeout_s: float = 0.500,
) -> tuple[dict[str, Any], bool]:
    """Validate and atomically persist a human dyad trim update.

    Returns (public_state, changed). Raises ValueError on invalid input.
    """
    if not isinstance(payload, dict) or not payload:
        raise ValueError("Trim payload must be a non-empty JSON object.")

    unknown = sorted(set(payload.keys()) - ALLOWED_TRIM_KEYS)
    if unknown:
        raise ValueError(f"Unknown trim field(s): {', '.join(unknown)}.")

    new_glide: str | None = None
    if "glide_override" in payload:
        val = payload["glide_override"]
        if not isinstance(val, str):
            raise ValueError("glide_override must be a string.")
        norm = val.strip().upper()
        if norm not in GLIDE_OVERRIDES:
            raise ValueError(
                f"Invalid glide_override {val!r}; expected one of {', '.join(GLIDE_OVERRIDES)}."
            )
        new_glide = norm

    new_gate: str | None = None
    if "gate_directive" in payload:
        val = payload["gate_directive"]
        if not isinstance(val, str):
            raise ValueError("gate_directive must be a string.")
        norm = val.strip().upper()
        if norm not in GATE_DIRECTIVES:
            raise ValueError(
                f"Invalid gate_directive {val!r}; expected one of {', '.join(GATE_DIRECTIVES)}."
            )
        new_gate = norm

    clear_whisper = False
    if "clear_whisper" in payload:
        cw = payload["clear_whisper"]
        if not isinstance(cw, bool):
            raise ValueError("clear_whisper must be a boolean.")
        clear_whisper = cw

    has_whisper = "whisper" in payload and payload["whisper"] is not None
    cleaned_whisper = ""
    if has_whisper:
        w_val = payload["whisper"]
        if not isinstance(w_val, str):
            raise ValueError("whisper must be a string or null.")
        cleaned_whisper = _collapse_ws(w_val)
        if w_val != "" and not cleaned_whisper and _WS_RE.sub("", w_val) != "":
            raise ValueError("whisper contains only control/escape characters.")
        if len(cleaned_whisper) > MAX_WHISPER_CHARS:
            raise ValueError(
                f"whisper exceeds {MAX_WHISPER_CHARS} character limit ({len(cleaned_whisper)} chars)."
            )

    if clear_whisper and cleaned_whisper:
        raise ValueError("Cannot combine clear_whisper=true with non-empty whisper.")

    state_path, lock_path = _paths(run_dir)
    state_path.parent.mkdir(parents=True, exist_ok=True)
    now = round(time.time(), 3)

    with open(lock_path, "a+", encoding="utf-8") as lock_fh:
        with _file_lock(lock_fh, timeout_s=lock_timeout_s) as acquired:
            if not acquired:
                raise DyadLockError("dyad state lock busy")
            state = _read_state_unlocked(state_path)
            changed = False
            trim_changed = False

            if new_glide is not None and new_glide != state["glide_override"]:
                state["glide_override"] = new_glide
                trim_changed = True
            if new_gate is not None and new_gate != state["gate_directive"]:
                state["gate_directive"] = new_gate
                trim_changed = True
            if trim_changed:
                state["trim_rev"] = int(state["trim_rev"]) + 1
                changed = True

            whisper = state["whisper"]
            if clear_whisper or (has_whisper and cleaned_whisper == ""):
                defaults = default_dyad_state()["whisper"]
                if (
                    whisper["text"]
                    or whisper["status"] != defaults["status"]
                    or whisper["queued_at"] != defaults["queued_at"]
                    or whisper["delivered_at"] != defaults["delivered_at"]
                    or whisper["delivered_to"] != defaults["delivered_to"]
                ):
                    whisper["text"] = defaults["text"]
                    whisper["status"] = defaults["status"]
                    whisper["queued_at"] = defaults["queued_at"]
                    whisper["delivered_at"] = defaults["delivered_at"]
                    whisper["delivered_to"] = defaults["delivered_to"]
                    changed = True
            elif has_whisper and cleaned_whisper:
                whisper["id"] = int(whisper.get("id", 0)) + 1
                whisper["text"] = cleaned_whisper
                whisper["status"] = "queued"
                whisper["queued_at"] = now
                whisper["delivered_at"] = 0.0
                whisper["delivered_to"] = ""
                changed = True

            if changed:
                state["updated_at"] = now
                _atomic_write_json(state_path, state)
            return _public_view(state), changed


def classify_gate_bucket(
    context_tokens: int,
    tier: str = "OTHER",
    is_subagent: bool = False,
) -> tuple[str, int]:
    """Classify context token count against catalog approach/lock thresholds."""
    ctx = max(0, _safe_nonneg_int(context_tokens, 0))
    approach = int(model_catalog.GATES["approach"])
    lock_limit = int(model_catalog.lock_for(tier, is_subagent=is_subagent))
    if ctx >= lock_limit:
        return "LOCK", lock_limit
    if ctx >= min(approach, lock_limit):
        return "APPROACH", lock_limit
    return "OK", lock_limit


def _build_notice_text(
    *,
    reasons: list[str],
    glide_override: str,
    gate_directive: str,
    prev_gate: str,
    curr_gate: str,
    ctx: int,
    lock_tokens: int,
    whisper_text: str,
) -> str:
    parts: list[str] = []
    if "trim" in reasons or gate_directive in _GATE_HINTS:
        hint_bits: list[str] = []
        if glide_override in _GLIDE_HINTS:
            hint_bits.append(_GLIDE_HINTS[glide_override])
        if gate_directive in _GATE_HINTS:
            hint_bits.append(_GATE_HINTS[gate_directive])
        trim_seg = f"trim={glide_override}/{gate_directive}"
        if hint_bits:
            trim_seg = f"{trim_seg} ({'; '.join(hint_bits)})"
        parts.append(trim_seg)
    if "gate" in reasons:
        parts.append(f"gate={prev_gate}->{curr_gate} ({_fmt_k(ctx)}/{_fmt_k(lock_tokens)})")
    if "whisper" in reasons and whisper_text:
        parts.append(f'whisper="{whisper_text}"')
    if not parts:
        return ""
    return _clip_summary(f"[KESTREL DYAD] {' | '.join(parts)}")


def evaluate_hook_dyad(
    run_dir: str | pathlib.Path,
    *,
    conversation_id: str = "",
    hook_event: str = "",
    context_tokens: int = 0,
    tier: str = "OTHER",
    is_subagent: bool = False,
    consume: bool | None = None,
    lock_timeout_s: float = 0.025,
) -> dict[str, Any]:
    """Evaluate edge-triggered dyad notices for a hook turn (KV-cache friendly)."""
    should_consume = (hook_event in INJECTABLE_HOOK_EVENTS) if consume is None else bool(consume)
    ctx = max(0, _safe_nonneg_int(context_tokens, 0))
    conv_key = str(conversation_id or "").strip()[:96] or "_default"
    curr_gate, lock_tokens = classify_gate_bucket(ctx, tier=tier, is_subagent=bool(is_subagent))

    state_path, lock_path = _paths(run_dir)
    lock_fh_ctx: Any = contextlib.nullcontext(None)
    if should_consume:
        try:
            state_path.parent.mkdir(parents=True, exist_ok=True)
            lock_fh_ctx = open(lock_path, "a+", encoding="utf-8")
        except OSError:
            lock_fh_ctx = contextlib.nullcontext(None)

    now = round(time.time(), 3)
    with lock_fh_ctx as lock_fh:
        guard = (
            _file_lock(lock_fh, timeout_s=lock_timeout_s)
            if lock_fh is not None
            else contextlib.nullcontext(False)
        )
        with guard as acquired:
            can_write = should_consume and bool(acquired)
            state = _read_state_unlocked(state_path)
            cursors: dict[str, dict[str, Any]] = state["cursors"]
            cursor = cursors.get(conv_key)
            prev_gate = str(cursor.get("gate_bucket") or "OK") if cursor is not None else "OK"
            prev_seen_rev = _safe_nonneg_int(cursor.get("seen_trim_rev"), 0) if cursor is not None else 0

            trim_rev = int(state["trim_rev"])
            glide_override = str(state["glide_override"])
            gate_directive = str(state["gate_directive"])
            whisper = state["whisper"]
            non_default_trim = glide_override != "AUTO" or gate_directive != "RUN"

            trim_edge = (
                (cursor is None and trim_rev > 0 and non_default_trim)
                or (cursor is not None and trim_rev > prev_seen_rev)
            )
            whisper_edge = (
                whisper["status"] == "queued"
                and bool(whisper["text"])
                and not bool(is_subagent)
            )
            gate_edge = ctx > 0 and _GATE_RANK[curr_gate] > _GATE_RANK[prev_gate]

            reasons: list[str] = []
            if trim_edge:
                reasons.append("trim")
            if gate_edge:
                reasons.append("gate")
            if whisper_edge:
                reasons.append("whisper")

            triggered = bool(reasons)
            notice_text = ""
            if triggered:
                notice_text = _build_notice_text(
                    reasons=reasons,
                    glide_override=glide_override,
                    gate_directive=gate_directive,
                    prev_gate=prev_gate,
                    curr_gate=curr_gate,
                    ctx=ctx,
                    lock_tokens=lock_tokens,
                    whisper_text=whisper["text"],
                )

            consumed = False
            whisper_acked = False
            if can_write:
                dirty = False
                stored_gate = curr_gate if ctx > 0 else prev_gate
                should_write_cursor = (
                    triggered
                    or cursor is not None
                    or stored_gate != "OK"
                    or trim_rev > 0
                )
                if should_write_cursor:
                    if (
                        cursor is None
                        or prev_seen_rev != trim_rev
                        or prev_gate != stored_gate
                    ):
                        cursors[conv_key] = {
                            "seen_trim_rev": trim_rev,
                            "gate_bucket": stored_gate,
                            "updated_at": now,
                        }
                        dirty = True
                    if len(cursors) > MAX_TRACKED_CONVS:
                        state["cursors"] = _prune_cursors(cursors, MAX_TRACKED_CONVS)
                        dirty = True

                if whisper_edge:
                    whisper["status"] = "delivered"
                    whisper["delivered_at"] = now
                    whisper["delivered_to"] = conv_key
                    whisper_acked = True
                    dirty = True

                if dirty:
                    state["updated_at"] = now
                    _atomic_write_json(state_path, state)
                if triggered:
                    consumed = True

            return {
                "ok": True,
                "triggered": triggered,
                "consumed": consumed,
                "whisper_acked": whisper_acked,
                "reasons": reasons,
                "trim_rev": trim_rev,
                "glide_override": glide_override,
                "gate_directive": gate_directive,
                "gate_bucket": curr_gate,
                "lock_tokens": lock_tokens,
                "whisper": dict(whisper),
                "inject_text": notice_text if (triggered and can_write) else "",
                "pending_text": notice_text if (triggered and not can_write) else "",
            }


def kestrel_pulse(
    run_dir: str | pathlib.Path,
    *,
    conversation_id: str | None = None,
    live_url: str | None = None,
    live_glance: dict[str, Any] | None = None,
    live_quota: dict[str, Any] | None = None,
    prefer_live: bool = True,
) -> dict[str, Any]:
    """Return compact live-or-offline flight pulse prescription (lazy-loads dyad_prescriptions)."""
    import dyad_prescriptions

    return dyad_prescriptions.kestrel_pulse(
        run_dir,
        conversation_id=conversation_id,
        live_url=live_url,
        live_glance=live_glance,
        live_quota=live_quota,
        prefer_live=prefer_live,
    )


def kestrel_fleet(
    run_dir: str | pathlib.Path,
    *,
    live_url: str | None = None,
    live_glance: dict[str, Any] | None = None,
    live_chats: dict[str, Any] | None = None,
    prefer_live: bool = True,
) -> dict[str, Any]:
    """Return compact fleet & subagent cap prescription (lazy-loads dyad_prescriptions)."""
    import dyad_prescriptions

    return dyad_prescriptions.kestrel_fleet(
        run_dir,
        live_url=live_url,
        live_glance=live_glance,
        live_chats=live_chats,
        prefer_live=prefer_live,
    )


def kestrel_grade(
    run_dir: str | pathlib.Path,
    *,
    days: int = 7,
    live_url: str | None = None,
    live_usage: dict[str, Any] | None = None,
    prefer_live: bool = True,
) -> dict[str, Any]:
    """Return compact rubric v2 grade prescription (lazy-loads dyad_prescriptions)."""
    import dyad_prescriptions

    return dyad_prescriptions.kestrel_grade(
        run_dir,
        days=days,
        live_url=live_url,
        live_usage=live_usage,
        prefer_live=prefer_live,
    )


def run_mcp_stdio(
    run_dir: str | pathlib.Path,
    *,
    live_url: str | None = None,
    stdin: Any = None,
    stdout: Any = None,
    stats_out: dict[str, int] | None = None,
) -> int:
    """Run JSON-RPC 2.0 MCP server over stdio (lazy-loads dyad_mcp)."""
    import dyad_mcp

    return dyad_mcp.run_mcp_stdio(
        run_dir,
        live_url=live_url,
        stdin=stdin,
        stdout=stdout,
        stats_out=stats_out,
    )
