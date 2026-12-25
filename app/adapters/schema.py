"""Shared normalized telemetry event schema for Project Kestrel adapters."""

from __future__ import annotations

import dataclasses
import math
from typing import Any

SCHEMA = "kestrel.event/1"

VALID_SOURCES = frozenset({
    "antigravity",
    "claude_code",
    "codex",
    "gemini_cli",
    "proxy",
})

_INT_FIELDS = (
    "turn",
    "input_tokens",
    "cached_input_tokens",
    "cache_write_tokens",
    "output_tokens",
    "reasoning_tokens",
    "context_tokens",
)

_STR_FIELDS = (
    "schema",
    "source",
    "host",
    "session_id",
    "parent_session_id",
    "title",
    "model",
    "tool_name",
    "prompt_snippet",
    "dedupe_key",
)


def _is_strict_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


@dataclasses.dataclass(frozen=True)
class UsageEvent:
    """Normalized per-turn usage event emitted by every Kestrel adapter."""

    schema: str = SCHEMA
    source: str = ""
    host: str = ""
    session_id: str = ""
    parent_session_id: str = ""
    is_subagent: bool = False
    title: str = ""
    ts: float = 0.0
    turn: int = 0
    model: str = "unknown"
    input_tokens: int = 0
    cached_input_tokens: int = 0
    cache_write_tokens: int = 0
    output_tokens: int = 0
    reasoning_tokens: int = 0
    context_tokens: int = 0
    context_limit: int | None = None
    tool_name: str = ""
    prompt_snippet: str = ""
    dedupe_key: str = ""

    def validate(self) -> None:
        """Validate schema invariants; raise ValueError on invalid fields."""
        if self.schema != SCHEMA:
            raise ValueError(f"unsupported schema: {self.schema!r} (expected {SCHEMA!r})")
        if self.source not in VALID_SOURCES:
            raise ValueError(f"invalid source: {self.source!r}")
        for name in _STR_FIELDS:
            val = getattr(self, name)
            if not isinstance(val, str):
                raise ValueError(f"{name} must be str, got {type(val).__name__}")
        if not isinstance(self.is_subagent, bool):
            raise ValueError(f"is_subagent must be bool, got {type(self.is_subagent).__name__}")
        if isinstance(self.ts, bool) or not isinstance(self.ts, (int, float)) or not math.isfinite(float(self.ts)) or float(self.ts) < 0.0:
            raise ValueError(f"ts must be non-negative finite number, got {self.ts!r}")
        for name in _INT_FIELDS:
            val = getattr(self, name)
            if not _is_strict_int(val):
                raise ValueError(f"{name} must be int, got {type(val).__name__}")
            if val < 0:
                raise ValueError(f"{name} must be non-negative, got {val}")
        if self.context_limit is not None:
            if not _is_strict_int(self.context_limit):
                raise ValueError(f"context_limit must be int or None, got {type(self.context_limit).__name__}")
            if self.context_limit < 0:
                raise ValueError(f"context_limit must be non-negative, got {self.context_limit}")

    def to_dict(self) -> dict[str, Any]:
        """Serialize event to a JSON-compatible dict."""
        return dataclasses.asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> UsageEvent:
        """Deserialize and validate a UsageEvent from a JSON-compatible dict."""
        if not isinstance(data, dict):
            raise ValueError(f"UsageEvent data must be dict, got {type(data).__name__}")
        ts_raw = data.get("ts", 0.0)
        if isinstance(ts_raw, bool) or not isinstance(ts_raw, (int, float)):
            raise ValueError(f"ts must be non-negative finite number, got {ts_raw!r}")
        ev = cls(
            schema=data.get("schema", SCHEMA),
            source=data.get("source", ""),
            host=data.get("host", ""),
            session_id=data.get("session_id", ""),
            parent_session_id=data.get("parent_session_id", ""),
            is_subagent=data.get("is_subagent", False),
            title=data.get("title", ""),
            ts=float(ts_raw),
            turn=data.get("turn", 0),
            model=data.get("model", "unknown"),
            input_tokens=data.get("input_tokens", 0),
            cached_input_tokens=data.get("cached_input_tokens", 0),
            cache_write_tokens=data.get("cache_write_tokens", 0),
            output_tokens=data.get("output_tokens", 0),
            reasoning_tokens=data.get("reasoning_tokens", 0),
            context_tokens=data.get("context_tokens", 0),
            context_limit=data.get("context_limit", None),
            tool_name=data.get("tool_name", ""),
            prompt_snippet=data.get("prompt_snippet", ""),
            dedupe_key=data.get("dedupe_key", ""),
        )
        ev.validate()
        return ev
