"""Base adapter contract with mtime/size caching and doctor probing."""

from __future__ import annotations

import abc
import pathlib
from typing import Any

from .schema import UsageEvent


class Adapter(abc.ABC):
    """Base class for local/log telemetry adapters emitting UsageEvents."""

    name: str = ""

    def __init__(
        self,
        *,
        host_name: str = "",
        roots_override: list[pathlib.Path] | None = None,
    ) -> None:
        self.host_name = host_name
        self._roots_override = (
            [pathlib.Path(p).expanduser() for p in roots_override]
            if roots_override is not None
            else None
        )
        self._file_cache: dict[str, tuple[int, int, list[UsageEvent], int]] = {}
        self._skipped_by_file: dict[str, int] = {}

    @property
    def skipped_lines(self) -> int:
        return sum(self._skipped_by_file.values())

    @abc.abstractmethod
    def roots(self) -> list[pathlib.Path]:
        """Return candidate root directories for this adapter (honouring env overrides)."""

    @abc.abstractmethod
    def iter_session_files(self) -> list[pathlib.Path]:
        """Return discovered session log files across existing roots."""

    @abc.abstractmethod
    def _parse_file_uncached(self, path: pathlib.Path) -> tuple[list[UsageEvent], int]:
        """Parse one session file and return (events, skipped_line_count)."""

    def parse_file(self, path: pathlib.Path) -> list[UsageEvent]:
        """Parse a session file with (mtime_ns, size) caching."""
        key = str(path)
        try:
            st = path.stat()
        except OSError:
            self._file_cache.pop(key, None)
            self._skipped_by_file.pop(key, None)
            return []

        cached = self._file_cache.get(key)
        if cached is not None and cached[0] == st.st_mtime_ns and cached[1] == st.st_size:
            self._skipped_by_file[key] = cached[3]
            return list(cached[2])

        events, skipped = self._parse_file_uncached(path)
        self._file_cache[key] = (st.st_mtime_ns, st.st_size, events, skipped)
        self._skipped_by_file[key] = skipped
        return list(events)

    def probe(self) -> dict[str, Any]:
        """Return diagnostic health summary for `kestrel.py adapters doctor`."""
        roots_found = [str(r) for r in self.roots() if r.is_dir()]
        if not roots_found:
            return {
                "name": self.name,
                "roots_found": [],
                "files": 0,
                "sample_keys": [],
                "schema_ok": None,
                "skipped_lines": 0,
                "notes": "no roots",
            }

        files = self.iter_session_files()
        sample_keys: list[str] = []
        schema_ok: bool | None = None
        notes_parts: list[str] = []
        skipped_total = 0

        for path in files[:3]:
            try:
                events = self.parse_file(path)
            except Exception as exc:  # pragma: no cover - surfaced in doctor report
                schema_ok = False
                notes_parts.append(f"parse error in {path.name}: {exc}")
                continue
            skipped_total += self._skipped_by_file.get(str(path), 0)
            if events:
                try:
                    for ev in events:
                        ev.validate()
                    if schema_ok is not False:
                        schema_ok = True
                    if not sample_keys:
                        sample_keys = sorted(events[0].to_dict().keys())
                except ValueError as exc:
                    schema_ok = False
                    notes_parts.append(f"schema error in {path.name}: {exc}")
                break

        if not files:
            notes_parts.append("no session files")
        elif schema_ok is None and not notes_parts:
            notes_parts.append("no usage events in sampled files")
        if skipped_total:
            notes_parts.append(f"skipped_lines={skipped_total}")

        return {
            "name": self.name,
            "roots_found": roots_found,
            "files": len(files),
            "sample_keys": sample_keys,
            "schema_ok": schema_ok,
            "skipped_lines": skipped_total,
            "notes": "; ".join(notes_parts) if notes_parts else "ok",
        }
