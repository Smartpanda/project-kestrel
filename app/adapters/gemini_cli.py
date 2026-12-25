"""Gemini CLI session adapter (.json and event-sourced .jsonl formats)."""

from __future__ import annotations

import json
import pathlib
from typing import Any

from .antigravity import _clean_title, _parse_iso_ts, _safe_int
from .base import Adapter
from .schema import SCHEMA, UsageEvent


def _extract_tool_name(msg: dict[str, Any]) -> str:
    tcs = msg.get("toolCalls")
    if isinstance(tcs, list):
        for tc in tcs:
            if isinstance(tc, dict):
                name = tc.get("name")
                if isinstance(name, str) and name.strip():
                    return name.strip()
    return ""


def _discover_chat_roots(candidates: list[pathlib.Path]) -> list[pathlib.Path]:
    """Return only directories that are or contain a `chats/` subdir.

    Collision guard: ignores siblings like ~/.gemini/tmp/scratch (no chats/)
    and never touches ~/.gemini/antigravity.
    """
    out: list[pathlib.Path] = []
    seen: set[str] = set()
    for base in candidates:
        if not base.is_dir():
            continue
        if base.name == "chats":
            p_str = str(base)
            if p_str not in seen:
                seen.add(p_str)
                out.append(base)
            continue
        direct_chats = base / "chats"
        if direct_chats.is_dir():
            p_str = str(direct_chats)
            if p_str not in seen:
                seen.add(p_str)
                out.append(direct_chats)
            continue
        try:
            children = sorted(base.iterdir())
        except OSError:
            continue
        for child in children:
            if not child.is_dir():
                continue
            chats_dir = child / "chats"
            if chats_dir.is_dir():
                p_str = str(chats_dir)
                if p_str not in seen:
                    seen.add(p_str)
                    out.append(chats_dir)
    return out


class GeminiCliAdapter(Adapter):
    """Reads Gemini CLI ~/.gemini/tmp/*/chats/session-*.{json,jsonl} logs."""

    name = "gemini_cli"

    def roots(self) -> list[pathlib.Path]:
        if self._roots_override is not None:
            return _discover_chat_roots(self._roots_override)
        return _discover_chat_roots([pathlib.Path.home() / ".gemini" / "tmp"])

    def iter_session_files(self) -> list[pathlib.Path]:
        seen: set[str] = set()
        out: list[pathlib.Path] = []
        for chats_dir in self.roots():
            if not chats_dir.is_dir() or chats_dir.name != "chats":
                continue
            for pattern in ("session-*.json", "session-*.jsonl"):
                for path in sorted(chats_dir.glob(pattern)):
                    if not path.is_file():
                        continue
                    p_str = str(path)
                    if p_str not in seen:
                        seen.add(p_str)
                        out.append(path)
        return out

    def _build_events(
        self,
        *,
        session_id: str,
        title: str,
        messages: list[dict[str, Any]],
        fallback_ts: float,
    ) -> list[UsageEvent]:
        resolved_title = _clean_title(title)
        if not resolved_title:
            for msg in messages:
                if msg.get("type") == "user":
                    content = msg.get("content")
                    if isinstance(content, str) and content.strip():
                        resolved_title = _clean_title(content)
                        break

        events: list[UsageEvent] = []
        for msg in messages:
            if msg.get("type") != "gemini":
                continue
            tokens = msg.get("tokens")
            if not isinstance(tokens, dict):
                continue

            in_tok = _safe_int(tokens.get("input"))
            cached_tok = _safe_int(tokens.get("cached"))
            out_tok = _safe_int(tokens.get("output"))
            reasoning_tok = _safe_int(tokens.get("thoughts"))
            if in_tok == 0 and cached_tok == 0 and out_tok == 0 and reasoning_tok == 0:
                continue

            # In Gemini CLI, cached is a subset of input.
            ctx_tok = in_tok
            model_raw = msg.get("model")
            model = model_raw.strip() if isinstance(model_raw, str) and model_raw.strip() else "unknown"
            ts_val = _parse_iso_ts(msg.get("timestamp") or msg.get("ts") or "")
            msg_id = str(msg.get("id") or "").strip()
            turn = len(events) + 1
            dedupe_key = f"{self.name}:{session_id}:{msg_id or turn}"

            events.append(
                UsageEvent(
                    schema=SCHEMA,
                    source=self.name,
                    host=self.host_name,
                    session_id=session_id,
                    parent_session_id="",
                    is_subagent=False,
                    title=resolved_title,
                    ts=ts_val if ts_val > 0 else fallback_ts,
                    turn=turn,
                    model=model,
                    input_tokens=in_tok,
                    cached_input_tokens=cached_tok,
                    cache_write_tokens=0,
                    output_tokens=out_tok,
                    reasoning_tokens=reasoning_tok,
                    context_tokens=ctx_tok,
                    context_limit=None,
                    tool_name=_extract_tool_name(msg),
                    prompt_snippet="",
                    dedupe_key=dedupe_key,
                )
            )
        return events

    def _parse_json(self, path: pathlib.Path, fallback_ts: float) -> tuple[list[UsageEvent], int]:
        try:
            data = json.loads(path.read_text(encoding="utf-8", errors="replace"))
        except (OSError, json.JSONDecodeError):
            return [], 1
        if not isinstance(data, dict):
            return [], 1
        session_id = str(data.get("sessionId") or path.stem).strip() or path.stem
        title = str(data.get("summary") or data.get("title") or "")
        raw_messages = data.get("messages")
        messages = [m for m in raw_messages if isinstance(m, dict)] if isinstance(raw_messages, list) else []
        return (
            self._build_events(
                session_id=session_id,
                title=title,
                messages=messages,
                fallback_ts=fallback_ts,
            ),
            0,
        )

    def _apply_rewind(self, messages: list[dict[str, Any]], target: Any) -> list[dict[str, Any]]:
        if isinstance(target, dict):
            target = target.get("id") or target.get("messageId")
        if isinstance(target, str) and target.strip():
            target_id = target.strip()
            for idx, msg in enumerate(messages):
                if str(msg.get("id") or "").strip() == target_id:
                    return messages[: idx + 1]
            return messages
        if isinstance(target, int) and not isinstance(target, bool):
            if target < 0:
                return []
            return messages[: target + 1]
        return messages

    def _parse_jsonl(self, path: pathlib.Path, fallback_ts: float) -> tuple[list[UsageEvent], int]:
        session_id = path.stem
        title = ""
        messages: list[dict[str, Any]] = []
        skipped = 0
        first_record = True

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
                        first_record = False
                        continue
                    if not isinstance(rec, dict):
                        skipped += 1
                        first_record = False
                        continue

                    if first_record:
                        first_record = False
                        if "sessionId" in rec and "type" not in rec:
                            sid = rec.get("sessionId")
                            if isinstance(sid, str) and sid.strip():
                                session_id = sid.strip()
                            title = str(rec.get("summary") or rec.get("title") or title)
                            raw_msgs = rec.get("messages")
                            if isinstance(raw_msgs, list):
                                messages = [m for m in raw_msgs if isinstance(m, dict)]
                            continue

                    if "$rewindTo" in rec:
                        messages = self._apply_rewind(messages, rec.get("$rewindTo"))
                        continue

                    if "$set" in rec:
                        updates = rec.get("$set")
                        if isinstance(updates, dict):
                            sid = updates.get("sessionId")
                            if isinstance(sid, str) and sid.strip():
                                session_id = sid.strip()
                            if isinstance(updates.get("summary"), str):
                                title = updates["summary"]
                            elif isinstance(updates.get("title"), str):
                                title = updates["title"]
                            raw_msgs = updates.get("messages")
                            if isinstance(raw_msgs, list):
                                messages = [m for m in raw_msgs if isinstance(m, dict)]
                        continue

                    msg_id = str(rec.get("id") or "").strip()
                    if msg_id:
                        replaced = False
                        for idx, existing in enumerate(messages):
                            if str(existing.get("id") or "").strip() == msg_id:
                                messages[idx] = rec
                                replaced = True
                                break
                        if not replaced:
                            messages.append(rec)
                    else:
                        messages.append(rec)
        except OSError:
            return [], skipped

        return (
            self._build_events(
                session_id=session_id,
                title=title,
                messages=messages,
                fallback_ts=fallback_ts,
            ),
            skipped,
        )

    def _parse_file_uncached(self, path: pathlib.Path) -> tuple[list[UsageEvent], int]:
        try:
            st = path.stat()
        except OSError:
            return [], 0
        fallback_ts = float(st.st_mtime)
        if path.suffix.lower() == ".jsonl":
            return self._parse_jsonl(path, fallback_ts)
        return self._parse_json(path, fallback_ts)
