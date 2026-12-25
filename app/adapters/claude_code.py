"""Claude Code CLI JSONL session adapter."""

from __future__ import annotations

import dataclasses
import glob
import json
import os
import pathlib
from typing import Any

from .antigravity import _clean_title, _parse_iso_ts, _safe_int
from .base import Adapter
from .schema import SCHEMA, UsageEvent


def _extract_tool_name(message: dict[str, Any]) -> str:
    content = message.get("content")
    if not isinstance(content, list):
        return ""
    for block in content:
        if isinstance(block, dict) and block.get("type") == "tool_use":
            name = block.get("name")
            if isinstance(name, str) and name.strip():
                return name.strip()
    return ""


class ClaudeCodeAdapter(Adapter):
    """Reads Claude Code JSONL transcripts from $CLAUDE_CONFIG_DIR/projects or ~/.claude/projects."""

    name = "claude_code"

    def roots(self) -> list[pathlib.Path]:
        if self._roots_override is not None:
            return list(self._roots_override)
        cfg_dir = os.environ.get("CLAUDE_CONFIG_DIR", "").strip()
        if cfg_dir:
            return [pathlib.Path(cfg_dir).expanduser() / "projects"]
        return [pathlib.Path.home() / ".claude" / "projects"]

    def iter_session_files(self) -> list[pathlib.Path]:
        seen: set[str] = set()
        out: list[pathlib.Path] = []
        for root in self.roots():
            if not root.is_dir():
                continue
            pattern = str(root / "*" / "*.jsonl")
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

        fallback_session_id = path.stem
        session_id = fallback_session_id
        summary_title = ""
        cwd_title = ""
        skipped = 0
        # Ordered events list + map message.id -> index so streamed duplicates update in-place.
        events: list[UsageEvent] = []
        msg_id_to_idx: dict[str, int] = {}
        line_num = 0

        try:
            with path.open("r", encoding="utf-8", errors="replace") as fh:
                for raw_line in fh:
                    line = raw_line.strip()
                    if not line:
                        continue
                    line_num += 1
                    try:
                        rec = json.loads(line)
                    except json.JSONDecodeError:
                        skipped += 1
                        continue
                    if not isinstance(rec, dict):
                        skipped += 1
                        continue

                    sid = rec.get("sessionId")
                    if isinstance(sid, str) and sid.strip():
                        session_id = sid.strip()

                    if not cwd_title:
                        cwd = rec.get("cwd")
                        if isinstance(cwd, str) and cwd.strip():
                            cwd_title = pathlib.Path(cwd.strip()).name

                    rec_type = str(rec.get("type") or "")
                    if rec_type == "summary" and not summary_title:
                        summary_title = _clean_title(rec.get("summary"))
                        continue

                    if rec_type != "assistant":
                        continue

                    msg = rec.get("message")
                    if not isinstance(msg, dict):
                        continue
                    usage = msg.get("usage")
                    if not isinstance(usage, dict):
                        continue

                    in_tok = _safe_int(usage.get("input_tokens"))
                    cache_read = _safe_int(usage.get("cache_read_input_tokens"))
                    cache_write = _safe_int(usage.get("cache_creation_input_tokens"))
                    out_tok = _safe_int(usage.get("output_tokens"))
                    ctx_tok = in_tok + cache_read + cache_write
                    if ctx_tok == 0 and out_tok == 0:
                        continue

                    msg_id = str(msg.get("id") or "").strip()
                    model_raw = msg.get("model")
                    model = model_raw.strip() if isinstance(model_raw, str) and model_raw.strip() else "unknown"
                    ts_val = _parse_iso_ts(rec.get("timestamp") or rec.get("ts") or "")
                    is_sidechain = rec.get("isSidechain") is True
                    tool_name = _extract_tool_name(msg)
                    row_session_id = sid.strip() if isinstance(sid, str) and sid.strip() else session_id

                    if msg_id and msg_id in msg_id_to_idx:
                        idx = msg_id_to_idx[msg_id]
                        turn = events[idx].turn
                        dedupe_key = f"{self.name}:{row_session_id}:{msg_id}"
                        events[idx] = UsageEvent(
                            schema=SCHEMA,
                            source=self.name,
                            host=self.host_name,
                            session_id=row_session_id,
                            parent_session_id="",
                            is_subagent=is_sidechain,
                            title="",
                            ts=ts_val if ts_val > 0 else float(st.st_mtime),
                            turn=turn,
                            model=model,
                            input_tokens=in_tok,
                            cached_input_tokens=cache_read,
                            cache_write_tokens=cache_write,
                            output_tokens=out_tok,
                            reasoning_tokens=0,
                            context_tokens=ctx_tok,
                            context_limit=None,
                            tool_name=tool_name or events[idx].tool_name,
                            prompt_snippet="",
                            dedupe_key=dedupe_key,
                        )
                    else:
                        turn = len(events) + 1
                        dedupe_key = (
                            f"{self.name}:{row_session_id}:{msg_id}"
                            if msg_id
                            else f"{self.name}:{row_session_id}:line:{line_num}"
                        )
                        if msg_id:
                            msg_id_to_idx[msg_id] = len(events)
                        events.append(
                            UsageEvent(
                                schema=SCHEMA,
                                source=self.name,
                                host=self.host_name,
                                session_id=row_session_id,
                                parent_session_id="",
                                is_subagent=is_sidechain,
                                title="",
                                ts=ts_val if ts_val > 0 else float(st.st_mtime),
                                turn=turn,
                                model=model,
                                input_tokens=in_tok,
                                cached_input_tokens=cache_read,
                                cache_write_tokens=cache_write,
                                output_tokens=out_tok,
                                reasoning_tokens=0,
                                context_tokens=ctx_tok,
                                context_limit=None,
                                tool_name=tool_name,
                                prompt_snippet="",
                                dedupe_key=dedupe_key,
                            )
                        )
        except OSError:
            return [], skipped

        final_title = summary_title or cwd_title
        if final_title:
            events = [dataclasses.replace(ev, title=final_title) for ev in events]
        return events, skipped
