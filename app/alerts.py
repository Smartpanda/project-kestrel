#!/usr/bin/env python3
"""Edge-triggered ntfy alert dispatcher (stdlib-only)."""

from __future__ import annotations

import os
import queue
import sys
import threading
import time
import urllib.error
import urllib.request
from typing import Any, Mapping

DEFAULT_MAX_QUEUE = 64
DEFAULT_TIMEOUT_S = 5.0
_ENV_URL = "KESTREL_NTFY_URL"
_ENV_TOKEN = "KESTREL_NTFY_TOKEN"
_ENV_TITLES = "KESTREL_ALERT_TITLES"


def _clean_line(value: Any, limit: int = 120) -> str:
    text = " ".join(str(value or "").replace("\r", " ").replace("\n", " ").split())
    return text[:limit]


def _ascii_header(value: str, limit: int = 120) -> str:
    cleaned = _clean_line(value, limit)
    return cleaned.encode("ascii", "replace").decode("ascii")


def alert_config_summary(env: Mapping[str, str] | None = None) -> dict[str, Any]:
    """Return a secret-safe summary of ntfy alert configuration."""
    src = os.environ if env is None else env
    url = str(src.get(_ENV_URL, "") or "").strip()
    token = str(src.get(_ENV_TOKEN, "") or "").strip()
    include_titles = str(src.get(_ENV_TITLES, "") or "").strip() == "1"
    return {
        "configured": bool(url),
        "backend": "ntfy" if url else "none",
        "has_token": bool(token),
        "include_titles": include_titles,
    }


def _sanitize_alert(alert: Mapping[str, Any], *, include_titles: bool) -> dict[str, Any]:
    """Keep only approved telemetry metadata; never carry prompt/task/tool text."""
    kind = str(alert.get("kind") or "gate").strip()
    ts = int(alert.get("ts") or 0)
    family = _clean_line(alert.get("family") or "OTHER", 32)
    ctx_val = int(alert.get("context_tokens", alert.get("final_ctx", 0)) or 0)
    lock_limit = int(alert.get("lock_limit") or 0)

    out: dict[str, Any] = {
        "kind": kind,
        "family": family,
        "context_tokens": ctx_val,
        "lock_limit": lock_limit,
        "ts": ts,
    }
    if kind == "gate":
        out["gate"] = _clean_line(alert.get("gate") or "approach", 24)
    elif kind == "subagent_finish":
        out["parent_id"] = _clean_line(alert.get("parent_id") or "", 120)
        out["duration_ms"] = max(0, int(alert.get("duration_ms") or 0))

    if include_titles:
        title = _clean_line(alert.get("title") or "", 140)
        if title:
            out["title"] = title
    return out


def _format_ntfy_message(payload: Mapping[str, Any]) -> tuple[str, str, str, bytes]:
    """Build (title_header, priority, tags, body_bytes) for an ntfy POST."""
    kind = str(payload.get("kind") or "gate")
    if kind == "subagent_finish":
        heading = "Kestrel: Subagent finished"
        priority = "low"
        tags = "white_check_mark,kestrel"
        lines = [
            "kind=subagent_finish",
            f"family={payload.get('family', 'OTHER')}",
            f"parent_id={payload.get('parent_id', '')}",
            f"duration_ms={payload.get('duration_ms', 0)}",
            f"context_tokens={payload.get('context_tokens', 0)}",
            f"lock_limit={payload.get('lock_limit', 0)}",
            f"ts={payload.get('ts', 0)}",
        ]
    else:
        gate = str(payload.get("gate") or "approach")
        if gate == "lock":
            heading = "Kestrel: Lock gate crossed"
            priority = "high"
            tags = "warning,kestrel"
        else:
            heading = "Kestrel: Approach gate crossed"
            priority = "default"
            tags = "info,kestrel"
        lines = [
            "kind=gate",
            f"gate={gate}",
            f"family={payload.get('family', 'OTHER')}",
            f"context_tokens={payload.get('context_tokens', 0)}",
            f"lock_limit={payload.get('lock_limit', 0)}",
            f"ts={payload.get('ts', 0)}",
        ]

    if "title" in payload and payload["title"]:
        lines.append(f"title={payload['title']}")

    return heading, priority, tags, ("\n".join(lines) + "\n").encode("utf-8")


class AlertDispatcher:
    """Bounded async ntfy HTTP POST dispatcher.

    When ntfy_url is empty, enabled is False and no background thread is started.
    """

    def __init__(
        self,
        ntfy_url: str = "",
        token: str = "",
        include_titles: bool = False,
        *,
        max_queue: int = DEFAULT_MAX_QUEUE,
        timeout_s: float = DEFAULT_TIMEOUT_S,
    ) -> None:
        self._url = str(ntfy_url or "").strip()
        self._token = str(token or "").strip()
        self.include_titles = bool(include_titles)
        self.enabled = bool(self._url)
        self._max_queue = max(1, int(max_queue))
        self._timeout_s = max(0.1, float(timeout_s))

        self._lock = threading.Lock()
        self._idle_cond = threading.Condition(self._lock)
        self._closed = False
        self._stop_event = threading.Event()
        self._sent = 0
        self._failed = 0
        self._dropped = 0
        self._inflight = 0
        self._last_ts: int | None = None
        self._last_error: str | None = None

        self._queue: queue.Queue[dict[str, Any]] | None = None
        self._thread: threading.Thread | None = None
        if self.enabled:
            self._queue = queue.Queue(maxsize=self._max_queue)
            self._thread = threading.Thread(
                target=self._worker_loop,
                name="kestrel-alerts",
                daemon=True,
            )
            self._thread.start()

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> AlertDispatcher:
        src = os.environ if env is None else env
        return cls(
            ntfy_url=str(src.get(_ENV_URL, "") or "").strip(),
            token=str(src.get(_ENV_TOKEN, "") or "").strip(),
            include_titles=str(src.get(_ENV_TITLES, "") or "").strip() == "1",
        )

    def sanitize_public(self, alert: Mapping[str, Any]) -> dict[str, Any]:
        """Return the privacy-filtered alert dict safe for SSE emission."""
        return _sanitize_alert(alert, include_titles=self.include_titles)

    def enqueue(self, alert: Mapping[str, Any]) -> bool:
        """Non-blockingly enqueue a sanitized alert, dropping oldest when full."""
        if not self.enabled or self._queue is None:
            return False
        item = self.sanitize_public(alert)
        with self._lock:
            if self._closed:
                return False
            try:
                self._queue.put_nowait(item)
            except queue.Full:
                try:
                    self._queue.get_nowait()
                    self._dropped += 1
                except queue.Empty:
                    pass
                try:
                    self._queue.put_nowait(item)
                except queue.Full:
                    self._dropped += 1
                    return False
        return True

    def stats(self) -> dict[str, Any]:
        with self._lock:
            return {
                "enabled": self.enabled,
                "sent": self._sent,
                "failed": self._failed,
                "dropped": self._dropped,
                "last_ts": self._last_ts,
                "last_error": self._last_error,
            }

    def flush(self, timeout: float = 2.0) -> bool:
        """Wait until queued and in-flight alerts complete or timeout expires."""
        if not self.enabled or self._queue is None:
            return True
        end = time.monotonic() + max(0.0, float(timeout))
        with self._idle_cond:
            while self._inflight > 0 or not self._queue.empty():
                remaining = end - time.monotonic()
                if remaining <= 0:
                    return False
                self._idle_cond.wait(timeout=min(remaining, 0.05))
        return True

    def close(self, timeout: float = 2.0) -> None:
        with self._lock:
            self._closed = True
            self._stop_event.set()
            thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=max(0.0, float(timeout)))

    def _post_alert(self, payload: Mapping[str, Any]) -> None:
        heading, priority, tags, body = _format_ntfy_message(payload)
        headers = {
            "Title": _ascii_header(heading, 120),
            "Priority": priority,
            "Tags": _ascii_header(tags, 80),
            "Content-Type": "text/plain; charset=utf-8",
        }
        if self._token:
            headers["Authorization"] = f"Bearer {self._token}"
        req = urllib.request.Request(
            self._url,
            data=body,
            headers=headers,
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=self._timeout_s) as resp:
            resp.read()

    def _worker_loop(self) -> None:
        assert self._queue is not None
        while True:
            if self._stop_event.is_set() and self._queue.empty():
                return
            try:
                item = self._queue.get(timeout=0.05)
            except queue.Empty:
                continue

            with self._lock:
                self._inflight += 1

            ts = int(item.get("ts") or 0)
            try:
                self._post_alert(item)
            except Exception as exc:
                err_msg = f"{type(exc).__name__}: {exc}"[:240]
                sys.stderr.write(f"[kestrel-alerts] ntfy send failed: {err_msg}\n")
                sys.stderr.flush()
                with self._idle_cond:
                    self._failed += 1
                    self._last_ts = ts
                    self._last_error = err_msg
                    self._inflight -= 1
                    if self._inflight == 0 and self._queue.empty():
                        self._idle_cond.notify_all()
            else:
                with self._idle_cond:
                    self._sent += 1
                    self._last_ts = ts
                    self._inflight -= 1
                    if self._inflight == 0 and self._queue.empty():
                        self._idle_cond.notify_all()
