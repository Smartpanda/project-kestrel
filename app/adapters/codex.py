"""OpenAI Codex CLI rollout JSONL session adapter."""

from __future__ import annotations

import dataclasses
import json
import math
import os
import pathlib
from typing import Any

from .antigravity import _parse_iso_ts, _safe_int
from .base import Adapter
from .schema import SCHEMA, UsageEvent


def _parse_context_window(value: Any) -> int | None:
    """Accept model_context_window as either an int or {context_window_size: int} dict."""
    if isinstance(value, dict):
        return _parse_context_window(value.get("context_window_size"))
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value if value > 0 else None
    if isinstance(value, float) and math.isfinite(value):
        iv = int(value)
        return iv if iv > 0 else None
    return None


class CodexAdapter(Adapter):
    """Reads Codex CLI rollout-*.jsonl files from $CODEX_HOME/{sessions,archived_sessions}."""

    name = "codex"

    def roots(self) -> list[pathlib.Path]:
        if self._roots_override is not None:
            return list(self._roots_override)
        codex_home = os.environ.get("CODEX_HOME", "").strip()
        base = pathlib.Path(codex_home).expanduser() if codex_home else (pathlib.Path.home() / ".codex")
        return [base / "sessions", base / "archived_sessions"]

    def iter_session_files(self) -> list[pathlib.Path]:
        seen: set[str] = set()
        out: list[pathlib.Path] = []
        for root in self.roots():
            if not root.is_dir():
                continue
            for path in sorted(root.rglob("rollout-*.jsonl")):
                if not path.is_file():
                    continue
                p_str = str(path)
                if p_str not in seen:
                    seen.add(p_str)
                    out.append(path)
        return out

    def _parse_file_uncached(self, path: pathlib.Path) -> tuple[list[UsageEvent], int]:
        try:
            st = path.stat()
        except OSError:
            return [], 0

        session_id = path.stem
        cwd_title = ""
        current_model = "unknown"
        current_ctx_limit: int | None = None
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

                    rec_type = str(rec.get("type") or "")
                    payload = rec.get("payload")
                    if not isinstance(payload, dict):
                        continue

                    if rec_type == "session_meta":
                        sid = payload.get("id")
                        if isinstance(sid, str) and sid.strip():
                            session_id = sid.strip()
                        cwd = payload.get("cwd")
                        if isinstance(cwd, str) and cwd.strip() and not cwd_title:
                            cwd_title = pathlib.Path(cwd.strip()).name
                        continue

                    if rec_type == "turn_context":
                        model_val = payload.get("model")
                        if isinstance(model_val, str) and model_val.strip():
                            current_model = model_val.strip()
                        cwd = payload.get("cwd")
                        if isinstance(cwd, str) and cwd.strip() and not cwd_title:
                            cwd_title = pathlib.Path(cwd.strip()).name
                        tc_limit = _parse_context_window(payload.get("model_context_window"))
                        if tc_limit is not None:
                            current_ctx_limit = tc_limit
                        continue

                    if rec_type != "event_msg" or payload.get("type") != "token_count":
                        continue

                    info = payload.get("info")
                    if not isinstance(info, dict):
                        continue
                    # Always use per-turn last_token_usage; never sum total_token_usage.
                    last = info.get("last_token_usage")
                    if not isinstance(last, dict):
                        continue

                    in_tok = _safe_int(last.get("input_tokens"))
                    cached_tok = _safe_int(last.get("cached_input_tokens"))
                    out_tok = _safe_int(last.get("output_tokens"))
                    reasoning_tok = _safe_int(last.get("reasoning_output_tokens"))
                    if in_tok == 0 and cached_tok == 0 and out_tok == 0 and reasoning_tok == 0:
                        continue

                    # OpenAI usage already includes cached tokens inside input_tokens.
                    ctx_tok = in_tok
                    ctx_limit = (
                        _parse_context_window(info.get("model_context_window"))
                        or _parse_context_window(payload.get("model_context_window"))
                        or current_ctx_limit
                    )
                    ts_val = _parse_iso_ts(rec.get("timestamp") or rec.get("ts") or payload.get("timestamp") or "")
                    turn = len(events) + 1

                    events.append(
                        UsageEvent(
                            schema=SCHEMA,
                            source=self.name,
                            host=self.host_name,
                            session_id=session_id,
                            parent_session_id="",
                            is_subagent=False,
                            title=cwd_title,
                            ts=ts_val if ts_val > 0 else float(st.st_mtime),
                            turn=turn,
                            model=current_model,
                            input_tokens=in_tok,
                            cached_input_tokens=cached_tok,
                            cache_write_tokens=0,
                            output_tokens=out_tok,
                            reasoning_tokens=reasoning_tok,
                            context_tokens=ctx_tok,
                            context_limit=ctx_limit,
                            tool_name="",
                            prompt_snippet="",
                            dedupe_key=f"{self.name}:{session_id}:{turn}",
                        )
                    )
        except OSError:
            return [], skipped

        if events and (any(ev.session_id != session_id for ev in events) or (cwd_title and any(not ev.title for ev in events))):
            events = [
                dataclasses.replace(
                    ev,
                    session_id=session_id,
                    title=cwd_title or ev.title,
                    dedupe_key=f"{self.name}:{session_id}:{ev.turn}",
                )
                for ev in events
            ]
        return events, skipped
