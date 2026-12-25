"""Adapter reading Project Kestrel logging proxy JSONL event logs."""

from __future__ import annotations

import json
import os
import pathlib
from typing import Any

from .base import Adapter
from .schema import UsageEvent

DEFAULT_LOG_FILENAME = "proxy_events.jsonl"


def _default_log_path() -> pathlib.Path:
    env_log = os.environ.get("KESTREL_PROXY_LOG", "").strip()
    if env_log:
        return pathlib.Path(env_log).expanduser()
    env_run = os.environ.get("KESTREL_RUN_DIR", "").strip()
    if env_run:
        return pathlib.Path(env_run).expanduser() / DEFAULT_LOG_FILENAME
    return pathlib.Path(__file__).resolve().parent.parent / ".run" / DEFAULT_LOG_FILENAME


class ProxyLogAdapter(Adapter):
    """Reads `proxy_events.jsonl` (and optional `.1` rotated file) via UsageEvent.from_dict."""

    name = "proxy"

    def _target_log_name(self) -> str:
        env_log = os.environ.get("KESTREL_PROXY_LOG", "").strip()
        if env_log:
            return pathlib.Path(env_log).name
        return DEFAULT_LOG_FILENAME

    def roots(self) -> list[pathlib.Path]:
        if self._roots_override is not None:
            return list(self._roots_override)
        return [_default_log_path().parent]

    def iter_session_files(self) -> list[pathlib.Path]:
        out: list[pathlib.Path] = []
        seen: set[str] = set()
        target_name = self._target_log_name()
        for root in self.roots():
            if root.is_file():
                candidates = [root]
            elif root.is_dir():
                base = root / target_name
                rotated = root / f"{target_name}.1"
                candidates = [rotated, base]
            else:
                continue
            for path in candidates:
                if not path.is_file():
                    continue
                key = str(path)
                if key not in seen:
                    seen.add(key)
                    out.append(path)
        return out

    def _parse_file_uncached(self, path: pathlib.Path) -> tuple[list[UsageEvent], int]:
        events: list[UsageEvent] = []
        skipped = 0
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
                    try:
                        ev = UsageEvent.from_dict(rec)
                    except ValueError:
                        skipped += 1
                        continue
                    events.append(ev)
        except OSError:
            return [], skipped
        return events, skipped

    def probe(self) -> dict[str, Any]:
        roots_found = [str(r) for r in self.roots() if r.is_dir() or r.is_file()]
        files = self.iter_session_files()
        if not files:
            return {
                "name": self.name,
                "roots_found": roots_found,
                "files": 0,
                "sample_keys": [],
                "schema_ok": None,
                "skipped_lines": 0,
                "notes": "no logs",
            }
        return super().probe()
