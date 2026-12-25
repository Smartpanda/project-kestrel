"""Antigravity transcript adapter and shared root definitions."""

from __future__ import annotations

import datetime as dt
import glob
import json
import math
import os
import pathlib
from typing import Any

from .base import Adapter
from .schema import SCHEMA, UsageEvent

_DEFAULT_ANTIGRAVITY_ROOTS: tuple[str, ...] = (
    os.path.expanduser("~/.gemini/antigravity"),
    os.path.expanduser("~/.gemini/antigravity-obsidian"),
    os.path.expanduser("~/.gemini/antigravity-cli"),
)


def _build_antigravity_roots() -> tuple[str, ...]:
    roots: list[str] = []
    env_dir = os.environ.get("KESTREL_GEMINI_DIR", "").strip()
    if env_dir:
        roots.append(os.path.expanduser(env_dir))
    for path in _DEFAULT_ANTIGRAVITY_ROOTS:
        if path not in roots:
            roots.append(path)
    return tuple(roots)


# Single canonical root list shared by server.py, hook_bridge.py, and token_lab_engine.py.
ANTIGRAVITY_ROOTS: tuple[str, ...] = _build_antigravity_roots()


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


class AntigravityAdapter(Adapter):
    """Reads Antigravity brain/*/transcript.jsonl files into UsageEvents."""

    name = "antigravity"

    def roots(self) -> list[pathlib.Path]:
        if self._roots_override is not None:
            return list(self._roots_override)
        env_dir = os.environ.get("KESTREL_GEMINI_DIR", "").strip()
        if env_dir:
            return [pathlib.Path(env_dir).expanduser()]
        return [pathlib.Path(p) for p in _DEFAULT_ANTIGRAVITY_ROOTS]

    def iter_session_files(self) -> list[pathlib.Path]:
        seen: set[str] = set()
        out: list[pathlib.Path] = []
        for root in self.roots():
            pattern = str(root / "brain" / "*" / ".system_generated" / "logs" / "transcript.jsonl")
            for p_str in sorted(glob.glob(pattern)):
                if p_str not in seen:
                    seen.add(p_str)
                    out.append(pathlib.Path(p_str))
        return out

    def _parse_file_uncached(self, path: pathlib.Path) -> tuple[list[UsageEvent], int]:
        try:
            st = path.stat()
        except OSError:
            return [], 0

        # brain/<conv_id>/.system_generated/logs/transcript.jsonl
        conv_id = path.parent.parent.parent.name if len(path.parts) >= 4 else path.stem
        title = ""
        is_subagent = False
        last_model = "unknown"
        turn_idx = 0
        skipped = 0
        events: list[UsageEvent] = []

        try:
            with path.open("r", encoding="utf-8", errors="replace") as fh:
                for raw_line in fh:
                    line = raw_line.strip()
                    if not line:
                        continue
                    try:
                        rec = json.loads(line)
                    except json.JSONDecodeError:
                        skipped += 1
                        continue
                    if not isinstance(rec, dict):
                        skipped += 1
                        continue

                    ts_raw = rec.get("created_at") or rec.get("ts") or rec.get("timestamp") or ""
                    ts_val = _parse_iso_ts(ts_raw)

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
                    turn = _safe_int(rec.get("step_index"), turn_idx) or turn_idx
                    tool_name = ""
                    tcs = rec.get("tool_calls")
                    if isinstance(tcs, list) and tcs:
                        first_tc = tcs[0]
                        if isinstance(first_tc, dict):
                            tool_name = str(first_tc.get("name") or first_tc.get("tool") or "")
                    elif isinstance(rec.get("tool_name"), str):
                        tool_name = rec["tool_name"]

                    events.append(
                        UsageEvent(
                            schema=SCHEMA,
                            source=self.name,
                            host=self.host_name,
                            session_id=conv_id,
                            parent_session_id="",
                            is_subagent=is_subagent,
                            title=title,
                            ts=ts_val if ts_val > 0 else float(st.st_mtime),
                            turn=turn,
                            model=last_model,
                            input_tokens=in_tok,
                            cached_input_tokens=cached_tok,
                            cache_write_tokens=0,
                            output_tokens=out_tok,
                            reasoning_tokens=0,
                            context_tokens=ctx_tok,
                            context_limit=None,
                            tool_name=tool_name,
                            prompt_snippet="",
                            dedupe_key=f"{self.name}:{conv_id}:{turn}:{turn_idx}",
                        )
                    )
        except OSError:
            return [], skipped

        return events, skipped
