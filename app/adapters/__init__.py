"""Adapter registry for Project Kestrel telemetry sources."""

from __future__ import annotations

import os
import pathlib

from .antigravity import ANTIGRAVITY_ROOTS, AntigravityAdapter
from .base import Adapter
from .claude_code import ClaudeCodeAdapter
from .codex import CodexAdapter
from .gemini_cli import GeminiCliAdapter
from .proxy_log import ProxyLogAdapter
from .schema import SCHEMA, UsageEvent

REGISTRY: dict[str, type[Adapter]] = {
    "antigravity": AntigravityAdapter,
    "claude_code": ClaudeCodeAdapter,
    "codex": CodexAdapter,
    "gemini_cli": GeminiCliAdapter,
    "proxy": ProxyLogAdapter,
}


def enabled_adapters(
    *,
    host_name: str = "",
    roots_overrides: dict[str, list[pathlib.Path]] | None = None,
) -> list[Adapter]:
    """Instantiate enabled adapters from $KESTREL_ADAPTERS (default: all)."""
    raw = os.environ.get("KESTREL_ADAPTERS", "").strip()
    if raw:
        names = [part.strip().lower() for part in raw.split(",") if part.strip()]
    else:
        names = list(REGISTRY.keys())

    out: list[Adapter] = []
    seen: set[str] = set()
    for name in names:
        cls = REGISTRY.get(name)
        if cls is None or name in seen:
            continue
        seen.add(name)
        override = roots_overrides.get(name) if roots_overrides else None
        out.append(cls(host_name=host_name, roots_override=override))
    return out


__all__ = [
    "ANTIGRAVITY_ROOTS",
    "REGISTRY",
    "SCHEMA",
    "Adapter",
    "AntigravityAdapter",
    "ClaudeCodeAdapter",
    "CodexAdapter",
    "GeminiCliAdapter",
    "ProxyLogAdapter",
    "UsageEvent",
    "enabled_adapters",
]
