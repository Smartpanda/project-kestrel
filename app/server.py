#!/usr/bin/env python3
"""Project Kestrel — stdlib-only HTTP + SSE telemetry & Token Lab server."""

from __future__ import annotations

import argparse
import collections
import contextlib
import datetime
import glob
import html
import http.server
import inspect
import json
import math
import os
import pathlib
import queue
import re
import signal
import sqlite3
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
from typing import Any, Iterable

_SERVER_DIR = pathlib.Path(__file__).resolve().parent
if str(_SERVER_DIR) not in sys.path:
    sys.path.insert(0, str(_SERVER_DIR))

from adapters.antigravity import ANTIGRAVITY_ROOTS  # noqa: E402
import dyad  # noqa: E402
from security import (  # noqa: E402
    SNIPPETS_COOKIE,
    PAIRING_COOKIE,
    REMOTE_HEADERS,
    PairRateLimiter,
    build_session_cookie,
    build_snippets_cookie,
    check_session_cookie,
    check_token,
    client_ip,
    extract_bearer_token,
    is_allowed_host,
    is_https_request,
    is_loopback_host,
    is_loopback_ip,
    is_public_path,
    is_remote_request,
    is_same_origin,
    load_or_create_token,
    normalize_allowed_hosts,
    parse_cookies,
    read_existing_token,
    redact_payload,
)
from alerts import AlertDispatcher  # noqa: E402
from hook_bridge import (  # noqa: E402
    BG_TASK_TTL_S,
    CODE_EXEC_TOOLS,
    _is_code_exec_tool,
    _latest_bg_code_meta,
    _scan_bg_code_tasks,
)
import model_catalog  # noqa: E402
from token_lab_engine import MODEL_CATALOG, TokenLabEngine  # noqa: E402
import updater  # noqa: E402

VALID_STATES = ("IDLE", "THINKING", "EXECUTING", "RUNNING", "SUBAGENT", "COMPLETE")
VALID_MODEL_TIERS = model_catalog.FAMILY_IDS
MAX_PUSH_BODY_BYTES = 16 * 1024 * 1024
ALLOWED_TOY_MIME = {
    ".html": "text/html; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".json": "application/json; charset=utf-8",
}
ALLOWED_SFX_MIME = {
    ".wav": "audio/wav",
    ".json": "application/json; charset=utf-8",
}
PENDING_SPAWN_TTL_S = 25.0
SUBAGENT_PARENT_TTL_MS = 2 * 60 * 1000
SUBAGENT_TTL_S = 150.0
MAIN_ACTIVE_TTL_MS = 150_000
MAIN_SUBAGENT_ORPHAN_TTL_MS = 45_000
COMPLETE_HOLD_S = 10.0
MAX_AGENT_UNITS = 12
MAX_BODY_BYTES = 65_536
HISTORY_LIMIT = 24
QUEUE_MAXSIZE = 64
HEARTBEAT_SECONDS = 15.0
MAX_TRACKED_CHATS = 32
MAX_CHATS_RESPONSE = 24
DISCOVERY_LIMIT = 18
DISCOVERY_TTL_S = 3.0
DB_ACTIVE_MAX_STALE_S = 900.0
CHATS_EMIT_INTERVAL_S = 1.0
HEAD_READ_BYTES = 8 * 1024
TAIL_READ_BYTES = 256 * 1024

FAVICON_SVG_BYTES = (
    b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32">'
    b'<rect width="32" height="32" fill="#09090b"/>'
    b'<rect x="1.5" y="1.5" width="29" height="29" fill="none" stroke="#f08724" stroke-width="2"/>'
    b'<polygon points="16,6 26,16 16,26 6,16" fill="none" stroke="#f08724" stroke-width="2"/>'
    b'<rect x="14" y="14" width="4" height="4" fill="#5ee39b"/>'
    b"</svg>"
)

BASE_DIR = pathlib.Path(__file__).resolve().parent
INDEX_PATH = BASE_DIR / "index.html"
TOKEN_LAB_CSS_PATH = BASE_DIR / "token-lab-ui.css"
TOKEN_LAB_JS_PATH = BASE_DIR / "token-lab-ui.js"
MANIFEST_PATH = BASE_DIR / "manifest.webmanifest"
SW_PATH = BASE_DIR / "sw.js"
ICONS_DIR = BASE_DIR / "icons"
SFX_DIR = BASE_DIR / "sfx"
TOYS_DIR = BASE_DIR / "toys"
def _default_run_dir() -> pathlib.Path:
    env_dir = os.environ.get("KESTREL_RUN_DIR", "").strip()
    if env_dir:
        return pathlib.Path(env_dir).expanduser()
    if getattr(sys, "frozen", False):
        exe_dir = pathlib.Path(sys.executable).resolve().parent
        pf_roots = [
            p
            for p in (os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)"))
            if p
        ]
        under_pf = False
        exe_norm = os.path.normcase(str(exe_dir))
        for pf in pf_roots:
            pf_norm = os.path.normcase(str(pathlib.Path(pf).resolve()))
            if exe_norm == pf_norm or exe_norm.startswith(pf_norm + os.sep):
                under_pf = True
                break
        if not under_pf:
            candidate = exe_dir / ".run"
            try:
                candidate.mkdir(parents=True, exist_ok=True)
                fd, probe = tempfile.mkstemp(prefix=".writecheck.", dir=str(candidate))
                os.close(fd)
                os.unlink(probe)
                return candidate
            except OSError:
                pass
        local_base = os.environ.get("LOCALAPPDATA") or str(pathlib.Path.home())
        return pathlib.Path(local_base) / "ProjectKestrel" / ".run"
    return BASE_DIR / ".run"


def _write_pid_file(run_dir: pathlib.Path, host: str, port: int) -> pathlib.Path:
    run_path = pathlib.Path(run_dir)
    run_path.mkdir(parents=True, exist_ok=True)
    pid_path = run_path / "server.pid"
    payload = json.dumps({"pid": os.getpid(), "host": host, "port": int(port)})
    fd, tmp_name = tempfile.mkstemp(prefix=".server.pid.", dir=str(run_path))
    tmp_path = pathlib.Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(payload)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, pid_path)
    except Exception:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    return pid_path


def _quarantine_corrupt_file(path: pathlib.Path) -> None:
    try:
        corrupt_path = path.with_name(path.name + ".corrupt")
        os.replace(str(path), str(corrupt_path))
    except OSError:
        pass


def _remove_pid_file(pid_path: pathlib.Path | None, expected_pid: int | None) -> None:
    if pid_path is None or not pid_path.is_file():
        return
    try:
        if expected_pid is not None:
            raw = pid_path.read_text(encoding="utf-8")
            data = json.loads(raw)
            if not isinstance(data, dict):
                _quarantine_corrupt_file(pid_path)
                return
            raw_pid = data.get("pid")
            if not isinstance(raw_pid, int) or isinstance(raw_pid, bool):
                _quarantine_corrupt_file(pid_path)
                return
            if raw_pid != expected_pid:
                return
        pid_path.unlink(missing_ok=True)
    except (json.JSONDecodeError, ValueError):
        _quarantine_corrupt_file(pid_path)
        return
    except OSError:
        return


RUN_DIR = _default_run_dir()

TRANSCRIPT_GLOB = os.path.expanduser(
    "~/.gemini/antigravity*/brain/*/.system_generated/logs/transcript.jsonl"
)

_SWARM_WORKER_TAG_RE = re.compile(
    r"<swarm_worker>\s*[\s\S]*?</swarm_worker>", re.IGNORECASE
)
_FORKED_SWARM_MSG_RE = re.compile(
    r"sender=coordinator\b[\s\S]{0,240}\b(?:task|shard|worker|assignment)\b",
    re.IGNORECASE,
)
_USER_REQUEST_RE = re.compile(
    r"<USER_REQUEST>(.*?)</USER_REQUEST>", re.IGNORECASE | re.DOTALL
)
_TAG_STRIP_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")


def _clean_single_line(text: Any, max_len: int) -> str:
    if not isinstance(text, str) or not text:
        return ""
    m = _USER_REQUEST_RE.search(text)
    if m and m.group(1).strip():
        text = m.group(1)
    cleaned = _TAG_STRIP_RE.sub(" ", text)
    cleaned = _WS_RE.sub(" ", cleaned).strip()
    if len(cleaned) > max_len:
        return cleaned[: max_len - 1].rstrip() + "…"
    return cleaned


def _tail_has_forked_swarm(tail: str) -> bool:
    if not tail:
        return False
    for raw_line in tail.splitlines():
        s = raw_line.strip()
        if not s:
            continue
        try:
            entry = json.loads(s)
        except json.JSONDecodeError:
            continue
        if (
            isinstance(entry, dict)
            and entry.get("type") == "SYSTEM_MESSAGE"
            and isinstance(entry.get("content"), str)
        ):
            content = entry["content"]
            if (
                ("<swarm_worker>" in content and _SWARM_WORKER_TAG_RE.search(content))
                or (
                    "[Message]" in content
                    and "sender=coordinator" in content
                    and _FORKED_SWARM_MSG_RE.search(content)
                )
            ):
                return True
    return False


def _parse_iso_timestamp_s(raw: Any) -> float:
    if not isinstance(raw, str):
        return 0.0
    s = raw.strip()
    if not s:
        return 0.0
    try:
        normalized = s.replace("Z", "+00:00")
        dt = datetime.datetime.fromisoformat(normalized)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=datetime.timezone.utc)
        return float(dt.timestamp())
    except ValueError:
        # Handle fractional seconds with non-3/6 digit lengths on older Python runtimes.
        m = re.match(
            r"^(\d{4}-\d{2}-\d{2})[ T](\d{2}:\d{2}:\d{2})(?:\.(\d+))?(.*)$",
            s,
        )
        if not m:
            return 0.0
        date_part, time_part, frac, tz_part = m.groups()
        frac_fixed = f".{frac[:6].ljust(6, '0')}" if frac else ""
        tz_fixed = "+00:00" if tz_part in ("", "Z") else tz_part
        try:
            dt = datetime.datetime.fromisoformat(f"{date_part}T{time_part}{frac_fixed}{tz_fixed}")
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=datetime.timezone.utc)
            return float(dt.timestamp())
        except ValueError:
            return 0.0


def _resolve_root_main_id(
    cid: str, parent_map: dict[str, str], subagent_ids: set[str]
) -> str:
    cur = cid
    visited: set[str] = {cid}
    for _ in range(6):
        parent = parent_map.get(cur, "")
        if not parent or parent in visited:
            break
        visited.add(parent)
        cur = parent
        if cur not in subagent_ids:
            return cur
    return cur if cur != cid else parent_map.get(cid, "")


def _load_live_summary_rows() -> tuple[
    dict[str, str], set[str], dict[str, str], dict[str, dict[str, Any]]
]:
    titles: dict[str, str] = {}
    subagent_ids: set[str] = set()
    parent_map: dict[str, str] = {}
    row_meta: dict[str, dict[str, Any]] = {}
    for root in ANTIGRAVITY_ROOTS:
        db_path = os.path.join(root, "conversation_summaries.db")
        if not os.path.isfile(db_path):
            continue
        conn: sqlite3.Connection | None = None
        try:
            conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=0.5)
            extended = True
            try:
                rows = conn.execute(
                    "SELECT conversation_id, title, parent_conversation_id, nesting_depth, "
                    "status, not_fully_idle, killed, agent_name, last_modified_time "
                    "FROM conversation_summaries"
                ).fetchall()
            except sqlite3.OperationalError:
                extended = False
                rows = conn.execute(
                    "SELECT conversation_id, title, parent_conversation_id, nesting_depth "
                    "FROM conversation_summaries"
                ).fetchall()
            for row in rows:
                cid, title, parent_id, depth = row[0], row[1], row[2], row[3]
                if not isinstance(cid, str) or not cid:
                    continue
                if isinstance(title, str) and title.strip() and cid not in titles:
                    cleaned = _clean_single_line(title, 140)
                    if cleaned:
                        titles[cid] = cleaned
                clean_parent = (
                    parent_id.strip()
                    if isinstance(parent_id, str) and parent_id.strip()
                    else ""
                )
                if clean_parent and cid not in parent_map:
                    parent_map[cid] = clean_parent
                depth_num = int(depth) if isinstance(depth, (int, float)) else 0
                if clean_parent or depth_num > 0:
                    subagent_ids.add(cid)
                if extended:
                    raw_status, raw_nfi, raw_killed, raw_agent_name, raw_lmt = (
                        row[4],
                        row[5],
                        row[6],
                        row[7],
                        row[8],
                    )
                    last_modified_s = _parse_iso_timestamp_s(raw_lmt)
                    prev = row_meta.get(cid)
                    if prev is None or last_modified_s >= float(
                        prev.get("last_modified_s", 0.0)
                    ):
                        row_meta[cid] = {
                            "status": str(raw_status or "").strip(),
                            "not_fully_idle": bool(raw_nfi),
                            "killed": bool(raw_killed),
                            "agent_name": _clean_single_line(raw_agent_name or "", 64),
                            "parent_id": clean_parent,
                            "nesting_depth": depth_num,
                            "last_modified_s": last_modified_s,
                        }
        except (OSError, sqlite3.Error):
            continue
        finally:
            if conn is not None:
                with contextlib.suppress(sqlite3.Error):
                    conn.close()
    return titles, subagent_ids, parent_map, row_meta


def _load_summary_metadata() -> tuple[dict[str, str], set[str], dict[str, str]]:
    titles, subagent_ids, parent_map, _ = _load_live_summary_rows()
    return titles, subagent_ids, parent_map


def _extract_last_tool_name(tool_calls: Any) -> str:
    if not isinstance(tool_calls, list) or not tool_calls:
        return ""
    last = tool_calls[-1]
    if isinstance(last, str):
        return last.strip()[:120]
    if isinstance(last, dict):
        name = last.get("name")
        if isinstance(name, str) and name.strip():
            return name.strip()[:120]
        fn = last.get("function")
        if isinstance(fn, dict):
            fn_name = fn.get("name")
            if isinstance(fn_name, str) and fn_name.strip():
                return fn_name.strip()[:120]
    return ""


def _inspect_local_transcript_details(
    tp_str: str, now_s: float | None = None
) -> dict[str, Any]:
    """Inspect a main transcript head/tail for subagent markers, tokens, model, tool, and bg code tasks."""
    empty: dict[str, Any] = {
        "is_subagent": False,
        "first_prompt": "",
        "context_tokens": 0,
        "latest_model": "",
        "latest_tool": "",
        "active_bg_code_tasks": {},
        "bg_code_tool": "",
        "bg_code_summary": "",
    }
    try:
        with open(tp_str, "rb") as fh:
            head_text = fh.read(HEAD_READ_BYTES).decode("utf-8", errors="replace")
            first_is_user: bool | None = None
            first_prompt = ""
            for raw_line in head_text.splitlines():
                line = raw_line.strip()
                if not line:
                    continue
                entry = json.loads(line)
                if not isinstance(entry, dict):
                    continue
                if first_is_user is None:
                    first_is_user = entry.get("type") == "USER_INPUT"
                    if not first_is_user:
                        return {**empty, "is_subagent": True}
                if entry.get("type") == "USER_INPUT" and not first_prompt:
                    first_prompt = _clean_single_line(entry.get("content") or "", 64)
                    break

            if first_is_user is None:
                return empty

            fh.seek(0, os.SEEK_END)
            size = fh.tell()
            offset = max(0, size - TAIL_READ_BYTES)
            fh.seek(offset, os.SEEK_SET)
            raw_tail = fh.read()

        if offset > 0:
            raw_tail = raw_tail.split(b"\n", 1)[1] if b"\n" in raw_tail else b""
        tail_text = raw_tail.decode("utf-8", errors="replace")

        if _tail_has_forked_swarm(tail_text):
            return {**empty, "is_subagent": True}

        latest_ctx = 0
        latest_model = ""
        latest_tool = ""
        for raw_line in tail_text.splitlines():
            s = raw_line.strip()
            if not s:
                continue
            try:
                entry = json.loads(s)
            except json.JSONDecodeError:
                continue
            if not isinstance(entry, dict):
                continue
            etype = entry.get("type")
            if etype == "CHECKPOINT":
                latest_ctx = 0
            elif etype == "PLANNER_RESPONSE":
                in_tok = entry.get("input_tokens") or 0
                cache_tok = entry.get("cache_read_tokens") or 0
                if isinstance(in_tok, (int, float)) and isinstance(cache_tok, (int, float)):
                    total = int(in_tok) + int(cache_tok)
                    if total > 0:
                        latest_ctx = total
                raw_model = entry.get("model")
                if isinstance(raw_model, str) and raw_model.strip():
                    latest_model = raw_model.strip()[:64]
                latest_tool = _extract_last_tool_name(entry.get("tool_calls"))
        active_bg = _scan_bg_code_tasks(tail_text, now_s=now_s)
        bg_tool, bg_summary = _latest_bg_code_meta(active_bg)
        return {
            "is_subagent": False,
            "first_prompt": first_prompt,
            "context_tokens": max(0, latest_ctx),
            "latest_model": latest_model,
            "latest_tool": latest_tool,
            "active_bg_code_tasks": active_bg,
            "bg_code_tool": bg_tool,
            "bg_code_summary": bg_summary,
        }
    except (OSError, json.JSONDecodeError, ValueError):
        return empty


def _inspect_local_transcript(tp_str: str) -> tuple[bool, str, int]:
    """Return (is_subagent, first_user_snippet, latest_context_tokens)."""
    details = _inspect_local_transcript_details(tp_str)
    return (
        bool(details["is_subagent"]),
        str(details["first_prompt"]),
        int(details["context_tokens"]),
    )


def _inspect_subagent_transcript(tp_str: str) -> tuple[str, str, str]:
    """Return (latest_model, latest_tool, inferred_state) from the tail 64 KiB."""
    latest_model = ""
    latest_tool = ""
    inferred_state = "THINKING"
    try:
        with open(tp_str, "rb") as fh:
            fh.seek(0, os.SEEK_END)
            size = fh.tell()
            offset = max(0, size - (64 * 1024))
            fh.seek(offset, os.SEEK_SET)
            raw_tail = fh.read()
        if offset > 0:
            raw_tail = raw_tail.split(b"\n", 1)[1] if b"\n" in raw_tail else b""
        tail_text = raw_tail.decode("utf-8", errors="replace")
        for raw_line in tail_text.splitlines():
            s = raw_line.strip()
            if not s:
                continue
            try:
                entry = json.loads(s)
            except json.JSONDecodeError:
                continue
            if not isinstance(entry, dict) or entry.get("type") != "PLANNER_RESPONSE":
                continue
            raw_model = entry.get("model")
            if isinstance(raw_model, str) and raw_model.strip():
                latest_model = raw_model.strip()[:64]
            tool_name = _extract_last_tool_name(entry.get("tool_calls"))
            latest_tool = tool_name
            if tool_name and _is_code_exec_tool(tool_name):
                inferred_state = "RUNNING"
            elif tool_name:
                inferred_state = "EXECUTING"
            else:
                inferred_state = "THINKING"
    except (OSError, ValueError):
        pass
    return latest_model, latest_tool, inferred_state


def discover_local_chats(limit: int = DISCOVERY_LIMIT) -> list[dict[str, Any]]:
    """Scan local Antigravity transcripts and live DB rows, grouping active subagents under their root Main."""
    titles, subagent_ids, parent_map, row_meta = _load_live_summary_rows()
    now_wall_s = time.time()

    transcript_by_id: dict[str, tuple[float, str]] = {}
    for tp_str in glob.glob(TRANSCRIPT_GLOB):
        try:
            mtime = os.path.getmtime(tp_str)
            conv_id = pathlib.Path(tp_str).parents[2].name
        except (OSError, IndexError):
            continue
        if not conv_id:
            continue
        prev = transcript_by_id.get(conv_id)
        if prev is None or mtime > prev[0]:
            transcript_by_id[conv_id] = (mtime, tp_str)

    active_subs_by_root: dict[str, list[dict[str, Any]]] = {}
    for sid in subagent_ids:
        tr = transcript_by_id.get(sid)
        if tr is None:
            continue
        meta = row_meta.get(sid)
        if not meta or meta["killed"]:
            continue
        is_active = (meta["status"] == "CASCADE_RUN_STATUS_RUNNING") or bool(
            meta["not_fully_idle"]
        )
        if not is_active:
            continue
        sub_mtime, sub_tp_str = tr
        fresh_s = max(sub_mtime, float(meta["last_modified_s"]))
        if (now_wall_s - fresh_s) > DB_ACTIVE_MAX_STALE_S:
            continue
        root_main_id = _resolve_root_main_id(sid, parent_map, subagent_ids)
        if not root_main_id or root_main_id in subagent_ids:
            continue
        sub_model, sub_tool, sub_state = _inspect_subagent_transcript(sub_tp_str)
        label = titles.get(sid) or meta["agent_name"] or sid[:8]
        if sub_model:
            tier = classify_model_tier(sub_model, "HELIUM")
        else:
            tier = "NEON" if "neon" in label.lower() else "HELIUM"
        active_subs_by_root.setdefault(root_main_id, []).append(
            {
                "id": sid[:120],
                "parent_id": root_main_id[:120],
                "label": label[:140],
                "model": sub_model,
                "tier": tier,
                "state": sub_state,
                "tool": sub_tool,
                "updated_ms": int(fresh_s * 1000),
            }
        )

    candidates: list[tuple[int, float, float, str, str, list[dict[str, Any]], dict[str, Any] | None, bool]] = []
    for conv_id, (mtime, tp_str) in transcript_by_id.items():
        if conv_id in subagent_ids:
            continue
        meta = row_meta.get(conv_id)
        child_subs = active_subs_by_root.get(conv_id, [])
        raw_db_active = bool(
            meta
            and not meta["killed"]
            and (
                meta["status"] == "CASCADE_RUN_STATUS_RUNNING"
                or meta["not_fully_idle"]
            )
        ) or bool(child_subs)
        latest_activity_s = max(
            [mtime, float(meta["last_modified_s"]) if meta else 0.0]
            + [c["updated_ms"] / 1000.0 for c in child_subs]
        )
        db_running = raw_db_active and (
            (now_wall_s - latest_activity_s) <= DB_ACTIVE_MAX_STALE_S
        )
        candidates.append(
            (
                1 if db_running else 0,
                latest_activity_s,
                mtime,
                conv_id,
                tp_str,
                child_subs,
                meta,
                db_running,
            )
        )

    candidates.sort(key=lambda item: (item[0], item[1]), reverse=True)
    results: list[dict[str, Any]] = []
    for (
        _active_rank,
        latest_activity_s,
        mtime,
        conv_id,
        tp_str,
        child_subs,
        meta,
        db_running,
    ) in candidates:
        details = _inspect_local_transcript_details(tp_str, now_s=now_wall_s)
        if details["is_subagent"]:
            continue
        active_bg = details.get("active_bg_code_tasks") or {}
        eff_db_running = bool(db_running) or bool(active_bg)
        eff_activity_s = latest_activity_s
        if active_bg:
            bg_max_ts = max(float(v.get("ts") or 0.0) for v in active_bg.values())
            eff_activity_s = max(eff_activity_s, bg_max_ts)
        ctx_tokens = int(details["context_tokens"])
        title = titles.get(conv_id) or str(details["first_prompt"]) or conv_id[:8]
        quota_pct = round(
            min(
                100.0,
                (ctx_tokens / float(model_catalog.lock_for("CARBON", False))) * 100.0,
            ),
            1,
        )
        results.append(
            {
                "id": conv_id[:120],
                "title": title[:140],
                "updated_ts": int((eff_activity_s if eff_db_running else mtime) * 1000),
                "context_tokens": ctx_tokens,
                "quota_pct": quota_pct,
                "db_running": eff_db_running,
                "db_status": str(meta["status"]) if meta else "",
                "db_nfi": bool(meta["not_fully_idle"]) if meta else False,
                "model": str(details["latest_model"]),
                "last_tool": str(details["latest_tool"]),
                "active_subagents": child_subs,
                "active_bg_code_tasks": active_bg,
                "bg_code_tool": str(details.get("bg_code_tool") or ""),
                "bg_code_summary": str(details.get("bg_code_summary") or ""),
            }
        )
        if len(results) >= limit:
            break
    return results


def _make_idle_event(
    *,
    seq: int,
    conversation_id: str = "",
    chat_title: str = "",
    tool: str = "standby",
    task: str = "Awaiting Antigravity telemetry",
    quota_pct: float = 0.0,
    context_tokens: int = 0,
    ts: int | None = None,
) -> dict[str, Any]:
    return {
        "state": "IDLE",
        "tool": tool[:120],
        "task": task[:280],
        "tokens": 0,
        "quota_pct": round(max(0.0, min(100.0, float(quota_pct))), 2),
        "ts": int(time.time() * 1000) if ts is None else int(ts),
        "seq": seq,
        "conversation_id": conversation_id[:120],
        "chat_title": chat_title[:140],
        "context_tokens": max(0, int(context_tokens)),
    }


def classify_model_tier(model_str: str, default_tier: str = "CARBON") -> str:
    """Map model string case-insensitively to the Project Kestrel model catalog."""
    return model_catalog.classify(model_str, fallback=default_tier)


def _ui_version() -> str:
    try:
        st = INDEX_PATH.stat()
        return f"{st.st_mtime_ns}:{st.st_size}"
    except OSError:
        return ""


class EventHub:
    """Thread-safe telemetry state store, chat roster, and SSE fan-out hub."""

    def __init__(
        self,
        *,
        discover_on_init: bool = True,
        chats_emit_interval_s: float = CHATS_EMIT_INTERVAL_S,
        complete_hold_s: float = COMPLETE_HOLD_S,
        alerts: AlertDispatcher | None = None,
    ) -> None:
        self._lock = threading.Lock()
        self._alerts: AlertDispatcher = (
            alerts if alerts is not None else AlertDispatcher.from_env()
        )
        self._alert_state: dict[str, dict[str, bool]] = {}
        self._last_subagent_finish_ts: int | None = None
        self._started_at = time.monotonic()
        self._seq = 0
        self._events_received = 0
        self._last_event_wall_ms: int | None = None
        self._last_event_mono: float | None = None
        self._closed = False
        self._subscribers: set[queue.Queue[tuple[str, dict[str, Any]] | None]] = set()
        self._pin_mode = "auto"
        self._pinned_id: str | None = None
        self._active_id: str | None = None
        self._chats: dict[str, dict[str, Any]] = {}
        self._parent_subagents: dict[str, dict[str, Any]] = {}
        self._subagents: dict[str, dict[str, Any]] = {}
        self._db_subagent_ids: set[str] = set()
        self._pending_sub_spawns: dict[str, list[dict[str, Any]]] = {}
        self._parent_map_cache: dict[str, str] = {}
        self._parent_map_ts: float = 0.0
        self._last_discovery_at = 0.0
        self._chats_emit_interval_s = max(0.0, float(chats_emit_interval_s))
        self._last_chats_emit_at = 0.0
        self._chats_dirty = False
        self._pending_chats_timer: threading.Timer | None = None
        self._complete_hold_s = max(0.0, float(complete_hold_s))
        self._complete_idle_timer: threading.Timer | None = None
        self._complete_idle_gen: int = 0
        self._current: dict[str, Any] = _make_idle_event(seq=0)
        self._history: collections.deque[dict[str, Any]] = collections.deque(
            [self._current], maxlen=HISTORY_LIMIT
        )
        if discover_on_init:
            self.refresh_local_chats(force=True)

    def _cancel_chats_timer_locked(self) -> None:
        if self._pending_chats_timer is not None:
            self._pending_chats_timer.cancel()
            self._pending_chats_timer = None

    def _cancel_complete_idle_timer_locked(self) -> None:
        self._complete_idle_gen += 1
        if self._complete_idle_timer is not None:
            self._complete_idle_timer.cancel()
            self._complete_idle_timer = None

    def _sync_complete_idle_timer_locked(
        self, agents_summary: dict[str, Any], *, reset: bool = False
    ) -> None:
        cur_state = str(self._current.get("state") or "IDLE").upper()
        running_total = int(agents_summary.get("running_total") or 0)
        if (
            self._closed
            or cur_state != "COMPLETE"
            or running_total > 0
            or self._complete_hold_s <= 0
        ):
            self._cancel_complete_idle_timer_locked()
            return
        if reset or self._complete_idle_timer is None:
            self._cancel_complete_idle_timer_locked()
            gen = self._complete_idle_gen
            timer = threading.Timer(
                self._complete_hold_s, self._on_complete_hold_expired, args=(gen,)
            )
            timer.daemon = True
            self._complete_idle_timer = timer
            timer.start()

    def _on_complete_hold_expired(self, gen: int) -> None:
        with self._lock:
            if self._closed or gen != self._complete_idle_gen:
                return
            self._complete_idle_timer = None
            now_s = time.monotonic()
            now_ms = int(time.time() * 1000)
            agents_summary = self._agents_summary_locked(now_s, now_ms)
            if (
                str(self._current.get("state") or "").upper() != "COMPLETE"
                or int(agents_summary.get("running_total") or 0) != 0
            ):
                return
            self._seq += 1
            idle_ev = _make_idle_event(
                seq=self._seq,
                conversation_id=str(self._current.get("conversation_id") or ""),
                chat_title=str(self._current.get("chat_title") or ""),
                tool="standby",
                task="Awaiting Antigravity telemetry",
                quota_pct=float(self._current.get("quota_pct") or 0.0),
                context_tokens=int(self._current.get("context_tokens") or 0),
                ts=now_ms,
            )
            idle_ev["auto_idle"] = True
            idle_ev["agents"] = agents_summary
            for chat in self._chats.values():
                if str(chat.get("state") or "").upper() == "COMPLETE":
                    chat["state"] = "IDLE"
                    chat["tool"] = "standby"
                    chat["task"] = "Awaiting Antigravity telemetry"
                    chat["history"].append(dict(idle_ev))
            self._current = idle_ev
            self._history.append(idle_ev)
            self._cancel_chats_timer_locked()
            self._chats_dirty = False
            self._last_chats_emit_at = now_s
            chats_payload = {
                "pin": self._pin_obj_locked(),
                "chats": self._chats_list_locked(),
                "agents": agents_summary,
            }
            subscribers = list(self._subscribers)
        for q in subscribers:
            self._enqueue_latest(q, ("telemetry", idle_ev))
            self._enqueue_latest(q, ("chats", chats_payload))

    def _flush_throttled_chats(self) -> None:
        with self._lock:
            self._pending_chats_timer = None
            if self._closed or not self._chats_dirty or not self._subscribers:
                self._chats_dirty = False
                return
            self._chats_dirty = False
            self._last_chats_emit_at = time.monotonic()
            chats_payload = self._chats_sse_payload_locked()
            self._sync_complete_idle_timer_locked(chats_payload["agents"], reset=False)
            subscribers = list(self._subscribers)
        for q in subscribers:
            self._enqueue_latest(q, ("chats", chats_payload))

    def _merge_discovered_locked(self, discovered: list[dict[str, Any]]) -> bool:
        changed = False
        now_s = time.monotonic()
        now_ms = int(time.time() * 1000)
        has_db_schema = any("db_running" in d for d in discovered)
        seen_db_sids: set[str] = set()

        for item in discovered:
            cid = item["id"]
            chat = self._chats.get(cid)
            if chat is None:
                chat = {
                    "id": cid,
                    "title": item["title"],
                    "state": "IDLE",
                    "tool": "standby",
                    "task": "Ready — awaiting live hook event",
                    "model": "",
                    "tier": "CARBON",
                    "updated_ts": item["updated_ts"],
                    "context_tokens": item["context_tokens"],
                    "quota_pct": item["quota_pct"],
                    "events": 0,
                    "history": collections.deque(maxlen=HISTORY_LIMIT),
                }
                self._chats[cid] = chat
                changed = True
            elif chat["events"] == 0:
                if (
                    chat["title"] != item["title"]
                    or chat["updated_ts"] != item["updated_ts"]
                    or chat["context_tokens"] != item["context_tokens"]
                ):
                    chat["title"] = item["title"]
                    chat["updated_ts"] = max(chat["updated_ts"], item["updated_ts"])
                    chat["context_tokens"] = item["context_tokens"]
                    chat["quota_pct"] = item["quota_pct"]
                    changed = True

            if item.get("model") and not chat.get("model"):
                chat["model"] = str(item["model"])
                chat["tier"] = classify_model_tier(str(item["model"]), "CARBON")
                changed = True

            active_subs = item.get("active_subagents") or []
            active_bg = item.get("active_bg_code_tasks") or {}
            if item.get("db_running") is True:
                if chat.get("db_running") is not True:
                    chat["db_running"] = True
                    changed = True
                chat["updated_ts"] = max(int(chat.get("updated_ts", 0)), int(item["updated_ts"]))
                last_hook_ts = int(chat.get("last_hook_ts", 0))
                db_status = str(item.get("db_status") or "")
                db_nfi = bool(item.get("db_nfi"))
                in_complete_hold = (
                    chat.get("state") == "COMPLETE"
                    and last_hook_ts > 0
                    and (now_ms - last_hook_ts) < (self._complete_hold_s * 1000.0)
                    and not active_subs
                    and not active_bg
                    and db_status != "CASCADE_RUN_STATUS_RUNNING"
                )
                if not in_complete_hold:
                    cur_state = str(chat.get("state") or "")
                    target_state = cur_state
                    if active_bg:
                        target_state = "RUNNING"
                    elif active_subs or (db_status != "CASCADE_RUN_STATUS_RUNNING" and db_nfi):
                        if cur_state in ("", "IDLE", "COMPLETE"):
                            target_state = "SUBAGENT"
                        elif (
                            cur_state in ("THINKING", "EXECUTING", "RUNNING")
                            and active_subs
                            and db_status != "CASCADE_RUN_STATUS_RUNNING"
                        ):
                            target_state = "SUBAGENT"
                    elif cur_state in ("", "IDLE", "COMPLETE"):
                        last_tool = str(item.get("last_tool") or "")
                        if last_tool and _is_code_exec_tool(last_tool):
                            target_state = "RUNNING"
                        elif last_tool:
                            target_state = "EXECUTING"
                        else:
                            target_state = "THINKING"
                    if target_state != cur_state:
                        chat["state"] = target_state
                        changed = True
                    if target_state == "RUNNING" and active_bg:
                        bg_tool = str(item.get("bg_code_tool") or "run_command")
                        bg_summary = str(item.get("bg_code_summary") or "Background command running")
                        if chat.get("tool") in ("", "standby", "turn_complete") or cur_state != "RUNNING":
                            chat["tool"] = bg_tool
                            chat["task"] = bg_summary
                            changed = True
                    elif (
                        target_state in ("EXECUTING", "RUNNING")
                        and item.get("last_tool")
                        and chat.get("tool") in ("", "standby")
                    ):
                        chat["tool"] = str(item["last_tool"])
                        changed = True
            elif "db_running" in item and item.get("db_running") is False:
                if chat.get("db_running") is True:
                    chat["db_running"] = False
                    changed = True
                    if (
                        chat.get("state") in ("THINKING", "EXECUTING", "RUNNING", "SUBAGENT")
                        and (now_ms - int(chat.get("last_hook_ts", 0))) > 5_000
                    ):
                        chat["state"] = "IDLE"
                        changed = True

            for sub_item in active_subs:
                sid = str(sub_item.get("id") or "")
                pid = str(sub_item.get("parent_id") or cid)
                if not sid or not pid:
                    continue
                seen_db_sids.add(sid)
                pstate = self._parent_subagents.setdefault(
                    pid,
                    {
                        "active_children": set(),
                        "pending_spawns": 0,
                        "turn_delegated": False,
                        "last_sub_ts": 0.0,
                        "last_sub_label": "",
                        "tools_since_invoke": 0,
                    },
                )
                existing_sub = self._subagents.get(sid)
                if existing_sub is None:
                    if self._pending_sub_spawns.get(pid):
                        self._pending_sub_spawns[pid].pop(0)
                        if not self._pending_sub_spawns[pid]:
                            del self._pending_sub_spawns[pid]
                        pstate["pending_spawns"] = len(
                            self._pending_sub_spawns.get(pid, [])
                        )
                    self._subagents[sid] = {
                        "id": sid,
                        "kind": "SUB",
                        "parent_id": pid,
                        "tier": str(sub_item.get("tier") or "HELIUM"),
                        "model": str(sub_item.get("model") or ""),
                        "label": str(sub_item.get("label") or sid[:8]),
                        "state": str(sub_item.get("state") or "THINKING"),
                        "tool": str(sub_item.get("tool") or ""),
                        "spawn_ts_ms": int(sub_item.get("updated_ms") or now_ms),
                        "updated_ms": int(sub_item.get("updated_ms") or now_ms),
                        "updated_mono": now_s,
                    }
                    changed = True
                else:
                    recent_hook = (
                        now_s - float(existing_sub.get("last_hook_mono", 0.0))
                    ) <= 10.0 and float(existing_sub.get("last_hook_mono", 0.0)) > 0.0
                    existing_sub["updated_mono"] = now_s
                    new_updated_ms = max(
                        int(sub_item.get("updated_ms") or 0),
                        int(existing_sub.get("updated_ms") or 0),
                    )
                    if new_updated_ms != existing_sub.get("updated_ms"):
                        existing_sub["updated_ms"] = new_updated_ms
                    if not recent_hook:
                        updates = {
                            "parent_id": pid,
                            "label": str(sub_item.get("label") or existing_sub.get("label") or sid[:8]),
                            "model": str(sub_item.get("model") or existing_sub.get("model") or ""),
                            "tier": str(sub_item.get("tier") or existing_sub.get("tier") or "HELIUM"),
                            "state": str(sub_item.get("state") or existing_sub.get("state") or "THINKING"),
                            "tool": str(sub_item.get("tool") or ""),
                        }
                        for key, val in updates.items():
                            if existing_sub.get(key) != val:
                                existing_sub[key] = val
                                changed = True
                self._db_subagent_ids.add(sid)
                pstate["active_children"].add(sid)

        if not discovered or has_db_schema:
            for stale_sid in list(self._db_subagent_ids - seen_db_sids):
                self._db_subagent_ids.discard(stale_sid)
                sub = self._subagents.get(stale_sid)
                if sub is not None and (
                    now_s - float(sub.get("last_hook_mono", 0.0))
                ) > 10.0:
                    pid = str(sub.get("parent_id") or "")
                    del self._subagents[stale_sid]
                    pstate = self._parent_subagents.get(pid)
                    if pstate is not None:
                        pstate["active_children"].discard(stale_sid)
                    changed = True

        if changed:
            self._prune_chats_locked()
        return changed

    def _prune_chats_locked(self) -> None:
        if len(self._chats) <= MAX_TRACKED_CHATS:
            return
        keep_ids = {cid for cid in (self._pinned_id, self._active_id) if cid}
        ordered = sorted(
            self._chats.values(),
            key=lambda c: (
                1 if c["id"] in keep_ids else 0,
                1 if c["events"] > 0 else 0,
                c["updated_ts"],
            ),
            reverse=True,
        )
        allowed = {c["id"] for c in ordered[:MAX_TRACKED_CHATS]}
        for cid in list(self._chats.keys()):
            if cid not in allowed:
                del self._chats[cid]

    def refresh_local_chats(self, force: bool = False) -> None:
        now = time.monotonic()
        with self._lock:
            if not force and (now - self._last_discovery_at) < DISCOVERY_TTL_S:
                return
            self._last_discovery_at = now
        discovered = discover_local_chats(limit=DISCOVERY_LIMIT)
        chats_payload: dict[str, Any] | None = None
        subscribers: list[queue.Queue[tuple[str, dict[str, Any]] | None]] = []
        with self._lock:
            changed = self._merge_discovered_locked(discovered)
            if changed and self._subscribers and not self._closed:
                now_mono = time.monotonic()
                elapsed = now_mono - self._last_chats_emit_at
                if elapsed >= self._chats_emit_interval_s:
                    self._cancel_chats_timer_locked()
                    self._chats_dirty = False
                    self._last_chats_emit_at = now_mono
                    chats_payload = self._chats_sse_payload_locked()
                    self._sync_complete_idle_timer_locked(
                        chats_payload["agents"], reset=False
                    )
                    subscribers = list(self._subscribers)
                else:
                    self._chats_dirty = True
                    if self._pending_chats_timer is None:
                        delay = max(0.01, self._chats_emit_interval_s - elapsed)
                        timer = threading.Timer(delay, self._flush_throttled_chats)
                        timer.daemon = True
                        self._pending_chats_timer = timer
                        timer.start()
        if chats_payload is not None:
            for q in subscribers:
                self._enqueue_latest(q, ("chats", chats_payload))

    def _chat_summary_locked(self, chat: dict[str, Any]) -> dict[str, Any]:
        return {
            "id": chat["id"],
            "title": chat["title"],
            "state": chat["state"],
            "tool": chat["tool"],
            "task": chat["task"],
            "updated_ts": chat["updated_ts"],
            "context_tokens": chat["context_tokens"],
            "quota_pct": chat["quota_pct"],
            "events": chat["events"],
        }

    def _chats_list_locked(self) -> list[dict[str, Any]]:
        ordered = sorted(
            self._chats.values(), key=lambda c: c["updated_ts"], reverse=True
        )
        return [self._chat_summary_locked(c) for c in ordered[:MAX_CHATS_RESPONSE]]

    def _pin_obj_locked(self) -> dict[str, Any]:
        if self._pin_mode == "pinned" and self._pinned_id:
            active_id: str | None = self._pinned_id
            pinned_id: str | None = self._pinned_id
        else:
            active_id = self._active_id
            pinned_id = None
        active_title = ""
        if active_id and active_id in self._chats:
            active_title = self._chats[active_id]["title"]
        elif active_id:
            active_title = active_id[:8]
        return {
            "mode": self._pin_mode,
            "pinned_id": pinned_id,
            "active_id": active_id,
            "active_title": active_title,
        }

    def _last_event_age_locked(self) -> tuple[float | None, bool]:
        if self._last_event_mono is None:
            return None, False
        age_s = round(max(0.0, time.monotonic() - self._last_event_mono), 2)
        cur_state = self._current["state"]
        stalled = bool(
            (cur_state in ("THINKING", "EXECUTING", "RUNNING") and age_s >= 90.0)
            or (
                cur_state == "SUBAGENT"
                and age_s >= SUBAGENT_TTL_S
                and len(self._subagents) == 0
            )
        )
        return age_s, stalled

    def _decay_stale_state_locked(
        self, now_s: float, now_ms: int
    ) -> bool:
        cur_state = str(self._current.get("state") or "")
        if cur_state not in ("THINKING", "EXECUTING", "RUNNING", "SUBAGENT"):
            return False
        if self._subagents:
            return False
        if any(
            c.get("db_running") is True
            or self._is_main_running_locked(c, now_ms)
            for c in self._chats.values()
        ):
            return False
        if self._last_event_mono is not None:
            elapsed_ms = max(0.0, (now_s - self._last_event_mono) * 1000.0)
        elif self._last_event_wall_ms is not None:
            elapsed_ms = max(0.0, float(now_ms - self._last_event_wall_ms))
        else:
            return False
        if elapsed_ms < SUBAGENT_TTL_S * 1000.0:
            return False
        self._current["state"] = "IDLE"
        target_cid = str(self._current.get("conversation_id") or "")
        active_cid = (
            self._pinned_id
            if (self._pin_mode == "pinned" and self._pinned_id)
            else self._active_id
        )
        for cid in (target_cid, active_cid or ""):
            if cid and cid in self._chats:
                chat = self._chats[cid]
                if (
                    chat.get("db_running") is not True
                    and str(chat.get("state") or "") in ("THINKING", "EXECUTING", "RUNNING", "SUBAGENT")
                ):
                    chat["state"] = "IDLE"
        return True

    def _prune_stale_agents_locked(
        self, now_s: float | None = None, now_ms: int | None = None
    ) -> bool:
        if now_s is None:
            now_s = time.monotonic()
        if now_ms is None:
            now_ms = int(time.time() * 1000)
        changed = False
        for pid in list(self._pending_sub_spawns.keys()):
            kept = [
                entry
                for entry in self._pending_sub_spawns[pid]
                if now_s < float(entry.get("expires_mono", 0.0))
            ]
            if len(kept) != len(self._pending_sub_spawns[pid]):
                changed = True
            if kept:
                self._pending_sub_spawns[pid] = kept
            else:
                del self._pending_sub_spawns[pid]
            pstate = self._parent_subagents.get(pid)
            if pstate is not None:
                pstate["pending_spawns"] = len(kept)

        for sid in list(self._subagents.keys()):
            sub = self._subagents[sid]
            if (now_s - float(sub.get("updated_mono", 0.0))) > SUBAGENT_TTL_S:
                pid = str(sub.get("parent_id") or "")
                del self._subagents[sid]
                pstate = self._parent_subagents.get(pid)
                if pstate is not None:
                    pstate["active_children"].discard(sid)
                changed = True
        if self._decay_stale_state_locked(now_s, now_ms):
            changed = True
        return changed

    def _is_main_running_locked(self, chat: dict[str, Any], now_ms: int) -> bool:
        state = str(chat.get("state") or "")
        if state not in ("THINKING", "EXECUTING", "RUNNING", "SUBAGENT"):
            return False
        if chat.get("db_running") is True:
            return True
        age_ms = max(0, now_ms - int(chat.get("updated_ts", 0)))
        if age_ms > MAIN_ACTIVE_TTL_MS:
            return False
        if state == "SUBAGENT":
            cid = str(chat.get("id") or "")
            has_children = bool(self._pending_sub_spawns.get(cid)) or any(
                s.get("parent_id") == cid for s in self._subagents.values()
            )
            if not has_children and age_ms > MAIN_SUBAGENT_ORPHAN_TTL_MS:
                return False
        return True

    def _agents_summary_locked(
        self, now_s: float | None = None, now_ms: int | None = None
    ) -> dict[str, Any]:
        if now_s is None:
            now_s = time.monotonic()
        if now_ms is None:
            now_ms = int(time.time() * 1000)
        self._prune_stale_agents_locked(now_s, now_ms)

        pinned_target = (
            self._pinned_id
            if (self._pin_mode == "pinned" and self._pinned_id)
            else self._active_id
        )
        tier_counts = {t: 0 for t in VALID_MODEL_TIERS}
        sortable_units: list[tuple[tuple[bool, int, int], dict[str, Any]]] = []
        running_mains = 0
        pinned_subagents = 0

        for cid, chat in self._chats.items():
            if not self._is_main_running_locked(chat, now_ms):
                continue
            running_mains += 1
            model = str(chat.get("model") or "")
            raw_tier = str(chat.get("tier") or "")
            tier = raw_tier if raw_tier in VALID_MODEL_TIERS else classify_model_tier(model, "CARBON")
            tier_counts[tier] += 1
            updated_ms = int(chat.get("updated_ts", now_ms))
            is_pinned = bool(pinned_target and cid == pinned_target)
            unit = {
                "id": cid,
                "kind": "MAIN",
                "parent_id": "",
                "tier": tier,
                "model": model,
                "label": str(chat.get("title") or cid[:8]),
                "state": str(chat.get("state") or "IDLE"),
                "tool": str(chat.get("tool") or ""),
                "pinned": is_pinned,
                "age_s": round(max(0.0, (now_ms - updated_ms) / 1000.0), 1),
            }
            sortable_units.append(((not is_pinned, 0, -updated_ms), unit))

        for sub in self._subagents.values():
            parent_id = str(sub.get("parent_id") or "")
            model = str(sub.get("model") or "")
            raw_tier = str(sub.get("tier") or "")
            tier = raw_tier if raw_tier in VALID_MODEL_TIERS else classify_model_tier(model, "HELIUM")
            tier_counts[tier] += 1
            updated_ms = int(sub.get("updated_ms", now_ms))
            is_pinned = bool(pinned_target and parent_id == pinned_target)
            if is_pinned:
                pinned_subagents += 1
            unit = {
                "id": str(sub["id"]),
                "kind": "SUB",
                "parent_id": parent_id,
                "tier": tier,
                "model": model,
                "label": str(sub.get("label") or str(sub["id"])[:8]),
                "state": str(sub.get("state") or "THINKING"),
                "tool": str(sub.get("tool") or ""),
                "pinned": is_pinned,
                "age_s": round(max(0.0, (now_ms - updated_ms) / 1000.0), 1),
            }
            sortable_units.append(((not is_pinned, 1, -updated_ms), unit))

        pending_spawns = 0
        for pend_list in self._pending_sub_spawns.values():
            for pend in pend_list:
                pending_spawns += 1
                parent_id = str(pend.get("parent_id") or "")
                model = str(pend.get("model") or "")
                raw_tier = str(pend.get("tier") or "")
                tier = raw_tier if raw_tier in VALID_MODEL_TIERS else classify_model_tier(model, "HELIUM")
                tier_counts[tier] += 1
                updated_ms = int(pend.get("updated_ms", now_ms))
                is_pinned = bool(pinned_target and parent_id == pinned_target)
                if is_pinned:
                    pinned_subagents += 1
                unit = {
                    "id": str(pend["id"]),
                    "kind": "SUB",
                    "parent_id": parent_id,
                    "tier": tier,
                    "model": model,
                    "label": str(pend.get("label") or "Subagent"),
                    "state": "THINKING",
                    "tool": "spawning",
                    "pinned": is_pinned,
                    "age_s": round(max(0.0, (now_ms - updated_ms) / 1000.0), 1),
                }
                sortable_units.append(((not is_pinned, 1, -updated_ms), unit))

        sortable_units.sort(key=lambda item: item[0])
        running_subagents = len(self._subagents) + pending_spawns
        return {
            "running_total": running_mains + running_subagents,
            "running_mains": running_mains,
            "running_subagents": running_subagents,
            "pinned_subagents": pinned_subagents,
            "pending_spawns": pending_spawns,
            "tier_counts": tier_counts,
            "units": [item[1] for item in sortable_units[:MAX_AGENT_UNITS]],
        }

    def _chats_sse_payload_locked(self) -> dict[str, Any]:
        return {
            "pin": self._pin_obj_locked(),
            "chats": self._chats_list_locked(),
            "agents": self._agents_summary_locked(),
        }

    def _snapshot_locked(self) -> dict[str, Any]:
        return {
            "current": dict(self._current),
            "history": [dict(item) for item in self._history],
            "pin": self._pin_obj_locked(),
            "chats": self._chats_list_locked(),
            "agents": self._agents_summary_locked(),
            "ui_version": _ui_version(),
            "server_ts": int(time.time() * 1000),
            "last_event_ts": self._last_event_wall_ms,
        }

    def get_chats_payload(self, refresh: bool = True) -> dict[str, Any]:
        if refresh:
            self.refresh_local_chats()
        with self._lock:
            agents_summary = self._agents_summary_locked()
            self._sync_complete_idle_timer_locked(agents_summary, reset=False)
            return {
                "ok": True,
                "pin": self._pin_obj_locked(),
                "chats": self._chats_list_locked(),
                "agents": agents_summary,
                "server_ts": int(time.time() * 1000),
                "last_event_ts": self._last_event_wall_ms,
            }

    def set_pin(self, payload: Any) -> dict[str, Any]:
        if not isinstance(payload, dict):
            raise ValueError("JSON body must be an object.")
        raw_mode = payload.get("mode")
        if not isinstance(raw_mode, str) or raw_mode.strip() not in ("auto", "pinned"):
            raise ValueError("Field 'mode' must be 'auto' or 'pinned'.")
        mode = raw_mode.strip()

        target_id: str | None = None
        if mode == "pinned":
            raw_id = payload.get("conversation_id")
            if not isinstance(raw_id, str) or not raw_id.strip():
                raise ValueError(
                    "Field 'conversation_id' is required when mode is 'pinned'."
                )
            target_id = raw_id.strip()[:120]

        with self._lock:
            if mode == "auto":
                self._pin_mode = "auto"
                self._pinned_id = None
                live_chats = [c for c in self._chats.values() if c["events"] > 0]
                if live_chats:
                    chosen = max(live_chats, key=lambda c: c["updated_ts"])
                    self._active_id = chosen["id"]
                elif self._chats:
                    chosen = max(self._chats.values(), key=lambda c: c["updated_ts"])
                    self._active_id = chosen["id"]
                else:
                    chosen = None
                    self._active_id = None
            else:
                self._pin_mode = "pinned"
                self._pinned_id = target_id
                self._active_id = target_id
                chosen = self._chats.get(target_id) if target_id else None
                if chosen is None and target_id:
                    chosen = {
                        "id": target_id,
                        "title": target_id[:8],
                        "state": "IDLE",
                        "tool": "standby",
                        "task": "Pinned — awaiting live hook event",
                        "model": "",
                        "tier": "CARBON",
                        "updated_ts": int(time.time() * 1000),
                        "context_tokens": 0,
                        "quota_pct": 0.0,
                        "events": 0,
                        "history": collections.deque(maxlen=HISTORY_LIMIT),
                    }
                    self._chats[target_id] = chosen
                    self._prune_chats_locked()

            if chosen is not None and chosen["history"]:
                self._history = collections.deque(
                    (dict(item) for item in chosen["history"]), maxlen=HISTORY_LIMIT
                )
                self._current = dict(chosen["history"][-1])
            elif chosen is not None:
                idle_ev = _make_idle_event(
                    seq=self._seq,
                    conversation_id=chosen["id"],
                    chat_title=chosen["title"],
                    tool=chosen["tool"] or "standby",
                    task=chosen["task"] or f"Linked to {chosen['title']}",
                    quota_pct=chosen["quota_pct"],
                    context_tokens=chosen["context_tokens"],
                    ts=chosen["updated_ts"],
                )
                self._current = idle_ev
                self._history = collections.deque([idle_ev], maxlen=HISTORY_LIMIT)
            else:
                idle_ev = _make_idle_event(seq=self._seq)
                self._current = idle_ev
                self._history = collections.deque([idle_ev], maxlen=HISTORY_LIMIT)

            self._cancel_chats_timer_locked()
            self._chats_dirty = False
            self._last_chats_emit_at = time.monotonic()
            snapshot = self._snapshot_locked()
            self._sync_complete_idle_timer_locked(snapshot["agents"], reset=False)
            chats_payload = {
                "pin": snapshot["pin"],
                "chats": snapshot["chats"],
                "agents": snapshot["agents"],
            }
            subscribers = list(self._subscribers)

        for q in subscribers:
            self._enqueue_latest(q, ("snapshot", snapshot))
            self._enqueue_latest(q, ("chats", chats_payload))

        return {
            "ok": True,
            "pin": snapshot["pin"],
            "chats": snapshot["chats"],
            "snapshot": snapshot,
        }

    def validate_and_publish(self, payload: Any) -> tuple[dict[str, Any], int]:
        if not isinstance(payload, dict):
            raise ValueError("JSON body must be an object.")

        raw_state = payload.get("state")
        if not isinstance(raw_state, str) or not raw_state.strip():
            raise ValueError("Missing required string field: 'state'.")
        state = raw_state.strip().upper()
        if state not in VALID_STATES:
            allowed = ", ".join(sorted(VALID_STATES))
            raise ValueError(f"Invalid state '{raw_state}'. Expected one of: {allowed}.")

        raw_tool = payload.get("tool", "")
        if raw_tool is None:
            tool = ""
        elif isinstance(raw_tool, str):
            tool = raw_tool.strip()[:120]
        else:
            raise ValueError("Field 'tool' must be a string.")

        raw_task = payload.get("task", "")
        if raw_task is None:
            task = ""
        elif isinstance(raw_task, str):
            task = raw_task.strip()[:280]
        else:
            raise ValueError("Field 'task' must be a string.")

        raw_tokens = payload.get("tokens", 0)
        if raw_tokens is None:
            tokens = 0
        elif isinstance(raw_tokens, bool) or not isinstance(raw_tokens, (int, float)):
            raise ValueError("Field 'tokens' must be a non-negative number.")
        elif not math.isfinite(raw_tokens) or raw_tokens < 0:
            raise ValueError("Field 'tokens' must be a finite non-negative number.")
        else:
            tokens = int(round(raw_tokens))

        has_quota = "quota_pct" in payload and payload["quota_pct"] is not None
        parsed_quota: float | None = None
        if has_quota:
            raw_quota = payload["quota_pct"]
            if isinstance(raw_quota, bool) or not isinstance(raw_quota, (int, float)):
                raise ValueError("Field 'quota_pct' must be a number between 0 and 100.")
            if not math.isfinite(raw_quota):
                raise ValueError("Field 'quota_pct' must be finite.")
            parsed_quota = round(max(0.0, min(100.0, float(raw_quota))), 2)

        raw_conv_id = payload.get("conversation_id", "")
        if raw_conv_id is None:
            conversation_id = ""
        elif isinstance(raw_conv_id, str):
            conversation_id = raw_conv_id.strip()[:120]
        else:
            raise ValueError("Field 'conversation_id' must be a string.")

        raw_chat_title = payload.get("chat_title", "")
        if raw_chat_title is None:
            chat_title = ""
        elif isinstance(raw_chat_title, str):
            chat_title = _clean_single_line(raw_chat_title, 140)
        else:
            raise ValueError("Field 'chat_title' must be a string.")

        raw_is_subagent = payload.get("is_subagent", False)
        if raw_is_subagent is None:
            is_subagent = False
        elif isinstance(raw_is_subagent, bool):
            is_subagent = raw_is_subagent
        else:
            raise ValueError("Field 'is_subagent' must be a boolean.")

        raw_ctx = payload.get("context_tokens", 0)
        if raw_ctx is None:
            context_tokens = 0
        elif isinstance(raw_ctx, bool) or not isinstance(raw_ctx, (int, float)):
            raise ValueError("Field 'context_tokens' must be a non-negative number.")
        elif not math.isfinite(raw_ctx) or raw_ctx < 0:
            raise ValueError("Field 'context_tokens' must be a finite non-negative number.")
        else:
            context_tokens = int(round(raw_ctx))

        hook_event = str(payload.get("hook_event") or "").strip()[:48]
        raw_parent_cid = payload.get("parent_conversation_id", "")
        parent_cid_in = raw_parent_cid.strip()[:120] if isinstance(raw_parent_cid, str) else ""
        raw_model = payload.get("model", "")
        incoming_model = raw_model.strip()[:64] if isinstance(raw_model, str) else ""
        raw_tier = payload.get("tier", "")
        incoming_tier = raw_tier.strip().upper() if isinstance(raw_tier, str) else ""
        if incoming_tier not in VALID_MODEL_TIERS:
            incoming_tier = ""
        raw_sub_spawn = payload.get("sub_spawn")
        sub_spawn = raw_sub_spawn if isinstance(raw_sub_spawn, dict) else None

        now_ms = int(time.time() * 1000)
        now_s = time.monotonic()
        chats_payload: dict[str, Any] | None = None
        emit_telemetry = False
        pending_alerts: list[dict[str, Any]] = []

        if is_subagent:
            sub_result: dict[str, Any]
            sub_subscribers: list[queue.Queue[tuple[str, dict[str, Any]] | None]] = []
            sub_forwarded: dict[str, Any] | None = None
            with self._lock:
                self._seq += 1
                self._events_received += 1
                # Resolve parent chat without ever polluting self._chats with the subagent.
                resolved_parent = parent_cid_in
                if not resolved_parent and conversation_id:
                    if (now_s - self._parent_map_ts) > 15.0:
                        _, _, pmap = _load_summary_metadata()
                        self._parent_map_cache = pmap
                        self._parent_map_ts = now_s
                    resolved_parent = self._parent_map_cache.get(conversation_id, "")
                if not resolved_parent:
                    recent_sub_parent = ""
                    recent_sub_ts = -1
                    for pid, pchat in self._chats.items():
                        if pchat.get("state") == "SUBAGENT" and (now_ms - int(pchat.get("updated_ts", 0))) <= SUBAGENT_PARENT_TTL_MS:
                            uts = int(pchat.get("updated_ts", 0))
                            if uts > recent_sub_ts:
                                recent_sub_ts = uts
                                recent_sub_parent = pid
                    resolved_parent = recent_sub_parent

                parent_chat = self._chats.get(resolved_parent) if resolved_parent else None
                child_event: dict[str, Any] = {
                    "state": state,
                    "tool": tool,
                    "task": task,
                    "tokens": tokens,
                    "quota_pct": parsed_quota if parsed_quota is not None else 0.0,
                    "ts": now_ms,
                    "seq": self._seq,
                    "conversation_id": conversation_id,
                    "chat_title": chat_title or (conversation_id[:8] if conversation_id else ""),
                    "context_tokens": context_tokens,
                }
                if parent_chat is None:
                    child_event["agents"] = self._agents_summary_locked(now_s, now_ms)
                    return child_event, 0

                pstate = self._parent_subagents.setdefault(
                    resolved_parent,
                    {
                        "active_children": set(),
                        "pending_spawns": 0,
                        "turn_delegated": False,
                        "last_sub_ts": 0.0,
                        "last_sub_label": "",
                        "tools_since_invoke": 0,
                    },
                )
                if hook_event == "Stop" or (state in ("COMPLETE", "IDLE") and hook_event != "SessionStart"):
                    popped_sub: dict[str, Any] | None = None
                    if conversation_id:
                        popped_sub = self._subagents.pop(conversation_id, None)
                        self._db_subagent_ids.discard(conversation_id)
                        pstate["active_children"].discard(conversation_id)
                    pstate["pending_spawns"] = max(0, int(pstate["pending_spawns"]) - 1)
                    pstate["last_sub_ts"] = now_s
                    self._last_subagent_finish_ts = now_ms
                    spawn_ms = (
                        int(popped_sub.get("spawn_ts_ms") or now_ms)
                        if popped_sub
                        else now_ms
                    )
                    duration_ms = max(0, now_ms - spawn_ms)
                    sub_family = (
                        str(popped_sub.get("tier") or "")
                        if popped_sub and popped_sub.get("tier")
                        else (incoming_tier or model_catalog.classify(incoming_model, "HELIUM"))
                    )
                    pending_alerts.append(
                        {
                            "kind": "subagent_finish",
                            "cid": conversation_id,
                            "parent_id": resolved_parent,
                            "duration_ms": duration_ms,
                            "final_ctx": context_tokens,
                            "context_tokens": context_tokens,
                            "lock_limit": int(model_catalog.lock_for(sub_family, True)),
                            "family": sub_family,
                            "title": chat_title
                            or (str(popped_sub.get("label") or "") if popped_sub else ""),
                            "ts": now_ms,
                        }
                    )
                    chats_payload = self._chats_sse_payload_locked()
                    child_event["agents"] = chats_payload["agents"]
                    self._cancel_chats_timer_locked()
                    self._chats_dirty = False
                    self._last_chats_emit_at = now_s
                    sub_subscribers = list(self._subscribers)
                    sub_result = child_event
                elif state in ("THINKING", "EXECUTING", "RUNNING", "SUBAGENT") or hook_event in (
                    "SessionStart",
                    "PreInvocation",
                    "PreToolUse",
                    "PostToolUse",
                ):
                    inherited_label = ""
                    inherited_model = ""
                    inherited_tier = ""
                    existing_sub = self._subagents.get(conversation_id) if conversation_id else None
                    if existing_sub is None and self._pending_sub_spawns.get(resolved_parent):
                        pend = self._pending_sub_spawns[resolved_parent].pop(0)
                        if not self._pending_sub_spawns[resolved_parent]:
                            del self._pending_sub_spawns[resolved_parent]
                        pstate["pending_spawns"] = max(0, int(pstate["pending_spawns"]) - 1)
                        inherited_label = str(pend.get("label") or "")
                        inherited_model = str(pend.get("model") or "")
                        inherited_tier = str(pend.get("tier") or "")

                    child_model = (
                        incoming_model
                        or (str(existing_sub.get("model") or "") if existing_sub else "")
                        or inherited_model
                    )
                    child_tier = (
                        incoming_tier
                        or (classify_model_tier(child_model, "") if child_model else "")
                        or (str(existing_sub.get("tier") or "") if existing_sub else "")
                        or inherited_tier
                        or "HELIUM"
                    )
                    child_label = (
                        chat_title
                        or (str(existing_sub.get("label") or "") if existing_sub else "")
                        or inherited_label
                        or (f"Subagent {conversation_id[:6]}" if conversation_id else "Subagent")
                    )
                    child_state = state if state in ("EXECUTING", "RUNNING") else "THINKING"
                    child_structural = False
                    if conversation_id:
                        new_sub = {
                            "id": conversation_id,
                            "kind": "SUB",
                            "parent_id": resolved_parent,
                            "tier": child_tier,
                            "model": child_model,
                            "label": child_label,
                            "state": child_state,
                            "tool": tool,
                            "spawn_ts_ms": (
                                int(existing_sub.get("spawn_ts_ms", now_ms))
                                if existing_sub
                                else now_ms
                            ),
                            "updated_ms": now_ms,
                            "updated_mono": now_s,
                            "last_hook_mono": now_s,
                        }
                        if existing_sub is None or (
                            existing_sub.get("state") != child_state
                            or existing_sub.get("tool") != tool
                            or existing_sub.get("label") != child_label
                            or existing_sub.get("tier") != child_tier
                        ):
                            child_structural = True
                        self._subagents[conversation_id] = new_sub
                        pstate["active_children"].add(conversation_id)
                    pstate["last_sub_ts"] = now_s
                    sub_tool = tool if tool.startswith("SUB // ") else f"SUB // {tool or 'worker'}"
                    sub_tool = sub_tool[:120]
                    pstate["last_sub_label"] = sub_tool
                    agents_summary = self._agents_summary_locked(now_s, now_ms)
                    forwarded_event: dict[str, Any] = {
                        "state": "SUBAGENT",
                        "tool": sub_tool,
                        "task": task or f"{child_label or 'subagent'} active",
                        "tokens": tokens,
                        "quota_pct": float(parent_chat.get("quota_pct", 0.0)),
                        "ts": now_ms,
                        "seq": self._seq,
                        "conversation_id": resolved_parent,
                        "chat_title": str(parent_chat.get("title") or resolved_parent[:8]),
                        "context_tokens": int(parent_chat.get("context_tokens", 0)),
                        "agents": agents_summary,
                    }
                    self._last_event_wall_ms = now_ms
                    self._last_event_mono = now_s
                    structural_change = child_structural or parent_chat.get("state") != "SUBAGENT"
                    parent_chat["state"] = "SUBAGENT"
                    parent_chat["tool"] = forwarded_event["tool"]
                    parent_chat["task"] = forwarded_event["task"]
                    parent_chat["updated_ts"] = now_ms
                    parent_chat["events"] = int(parent_chat.get("events", 0)) + 1
                    parent_chat["history"].append(forwarded_event)
                    if self._pin_mode == "auto":
                        emit_telemetry = True
                        if self._active_id != resolved_parent:
                            self._active_id = resolved_parent
                            structural_change = True
                        self._current = forwarded_event
                        self._history.append(forwarded_event)
                    elif self._pinned_id == resolved_parent:
                        emit_telemetry = True
                        self._current = forwarded_event
                        self._history.append(forwarded_event)
                    if structural_change:
                        self._cancel_chats_timer_locked()
                        self._chats_dirty = False
                        self._last_chats_emit_at = now_s
                        chats_payload = {
                            "pin": self._pin_obj_locked(),
                            "chats": self._chats_list_locked(),
                            "agents": agents_summary,
                        }
                    self._sync_complete_idle_timer_locked(agents_summary, reset=False)
                    sub_subscribers = list(self._subscribers)
                    sub_forwarded = forwarded_event
                    sub_result = forwarded_event
                else:
                    child_event["agents"] = self._agents_summary_locked(now_s, now_ms)
                    self._sync_complete_idle_timer_locked(child_event["agents"], reset=False)
                    return child_event, 0

            for q in sub_subscribers:
                if emit_telemetry and sub_forwarded is not None:
                    self._enqueue_latest(q, ("telemetry", sub_forwarded))
                if chats_payload is not None:
                    self._enqueue_latest(q, ("chats", chats_payload))
            for alert in pending_alerts:
                self._alerts.enqueue(alert)
                public_alert = self._alerts.sanitize_public(alert)
                for q in sub_subscribers:
                    self._enqueue_latest(q, ("alert", public_alert))
            return sub_result, len(sub_subscribers) if emit_telemetry else 0

        with self._lock:
            self._seq += 1
            self._events_received += 1

            existing_chat = (
                self._chats.get(conversation_id) if conversation_id else None
            )
            structural_chats_change = False
            if conversation_id:
                pstate = self._parent_subagents.setdefault(
                    conversation_id,
                    {
                        "active_children": set(),
                        "pending_spawns": 0,
                        "turn_delegated": False,
                        "last_sub_ts": 0.0,
                        "last_sub_label": "",
                        "tools_since_invoke": 0,
                    },
                )
                if hook_event in ("SessionStart", "PreInvocation"):
                    pstate["turn_delegated"] = False
                    pstate["tools_since_invoke"] = 0
                if hook_event == "PreToolUse":
                    pstate["tools_since_invoke"] = int(pstate["tools_since_invoke"]) + 1
                is_spawn_tool = hook_event == "PreToolUse" and (
                    sub_spawn is not None
                    or tool in ("invoke_subagent", "run_workflow")
                )
                if state == "SUBAGENT" or tool == "invoke_subagent" or is_spawn_tool:
                    pstate["turn_delegated"] = True
                    pstate["last_sub_ts"] = now_s
                    if is_spawn_tool:
                        raw_count = sub_spawn.get("count", 1) if sub_spawn else 1
                        if (
                            not isinstance(raw_count, bool)
                            and isinstance(raw_count, (int, float))
                            and math.isfinite(raw_count)
                        ):
                            spawn_count = max(1, min(8, int(raw_count)))
                        else:
                            spawn_count = 1
                        spawn_role = (
                            str(sub_spawn.get("role") or sub_spawn.get("type") or "").strip()[:48]
                            if sub_spawn
                            else ""
                        )
                        spawn_model = (
                            str(sub_spawn.get("model") or "").strip()[:48]
                            if sub_spawn
                            else ""
                        )
                        raw_st = (
                            str(sub_spawn.get("tier") or "").strip().upper()
                            if sub_spawn
                            else ""
                        )
                        spawn_tier = (
                            raw_st
                            if raw_st in VALID_MODEL_TIERS
                            else classify_model_tier(spawn_model, "HELIUM")
                        )
                        pend_list = self._pending_sub_spawns.setdefault(conversation_id, [])
                        for i in range(spawn_count):
                            pend_list.append(
                                {
                                    "id": f"pending:{conversation_id}:{self._seq}:{i}",
                                    "parent_id": conversation_id,
                                    "label": spawn_role or "Subagent",
                                    "model": spawn_model,
                                    "tier": spawn_tier,
                                    "state": "THINKING",
                                    "tool": "spawning",
                                    "updated_ms": now_ms,
                                    "expires_mono": now_s + PENDING_SPAWN_TTL_S,
                                }
                            )
                        pstate["pending_spawns"] = len(pend_list)
                        structural_chats_change = True
                if tool in ("manage_subagents", "swarm") and "kill" in task.lower():
                    had_subs = bool(self._pending_sub_spawns.pop(conversation_id, None))
                    for sid in list(self._subagents.keys()):
                        if self._subagents[sid].get("parent_id") == conversation_id:
                            del self._subagents[sid]
                            had_subs = True
                    pstate["active_children"].clear()
                    pstate["pending_spawns"] = 0
                    pstate["turn_delegated"] = False
                    if had_subs:
                        structural_chats_change = True
                if (hook_event == "Stop" and state != "RUNNING") or state == "COMPLETE":
                    has_live = (
                        (len(pstate["active_children"]) > 0 or int(pstate["pending_spawns"]) > 0)
                        and (now_s - float(pstate["last_sub_ts"])) < 90.0
                        and int(pstate["tools_since_invoke"]) == 0
                    )
                    if pstate["turn_delegated"] or has_live:
                        state = "SUBAGENT"
                        if not tool or tool == "turn_complete":
                            tool = str(pstate.get("last_sub_label") or "invoke_subagent")
                        if not task or task == "Turn complete":
                            task = "Subagent active — awaiting report"
                    else:
                        had_subs = bool(self._pending_sub_spawns.pop(conversation_id, None))
                        for sid in list(self._subagents.keys()):
                            if self._subagents[sid].get("parent_id") == conversation_id:
                                del self._subagents[sid]
                                had_subs = True
                        pstate["active_children"].clear()
                        pstate["pending_spawns"] = 0
                        if had_subs:
                            structural_chats_change = True

            fallback_quota = (
                float(existing_chat["quota_pct"])
                if existing_chat is not None
                else float(self._current.get("quota_pct", 0.0))
            )
            quota_pct = parsed_quota if parsed_quota is not None else fallback_quota
            effective_title = (
                chat_title
                or (existing_chat["title"] if existing_chat is not None else "")
                or (conversation_id[:8] if conversation_id else "")
            )
            effective_ctx = (
                context_tokens
                if context_tokens > 0
                else (int(existing_chat["context_tokens"]) if existing_chat is not None else 0)
            )
            effective_model = incoming_model or (
                str(existing_chat.get("model") or "") if existing_chat is not None else ""
            )
            if incoming_tier:
                effective_tier = incoming_tier
            elif incoming_model:
                effective_tier = classify_model_tier(incoming_model, "CARBON")
            elif existing_chat is not None and existing_chat.get("tier") in VALID_MODEL_TIERS:
                effective_tier = str(existing_chat["tier"])
            else:
                effective_tier = "CARBON"

            event: dict[str, Any] = {
                "state": state,
                "tool": tool,
                "task": task,
                "tokens": tokens,
                "quota_pct": quota_pct,
                "ts": now_ms,
                "seq": self._seq,
                "conversation_id": conversation_id,
                "chat_title": effective_title,
                "context_tokens": effective_ctx,
            }

            self._last_event_wall_ms = now_ms
            self._last_event_mono = now_s

            if conversation_id:
                prev_ctx = (
                    int(existing_chat.get("context_tokens", 0) or 0)
                    if existing_chat is not None
                    else 0
                )
                approach_gate = int(model_catalog.GATES["approach"])
                lock_gate = int(model_catalog.lock_for(effective_tier, False))
                gates = (("approach", approach_gate), ("lock", lock_gate))
                armed = self._alert_state.setdefault(conversation_id, {})
                for gate_key, gate_val in gates:
                    if effective_ctx < gate_val * 0.92:
                        armed[gate_key] = True
                crossed = [
                    (gate_key, gate_val)
                    for gate_key, gate_val in gates
                    if armed.get(gate_key, True) and prev_ctx < gate_val <= effective_ctx
                ]
                if crossed:
                    for gate_key, _ in crossed:
                        armed[gate_key] = False
                    top_key, top_val = max(crossed, key=lambda kv: kv[1])
                    pending_alerts.append(
                        {
                            "kind": "gate",
                            "gate": top_key,
                            "cid": conversation_id,
                            "family": effective_tier,
                            "context_tokens": effective_ctx,
                            "lock_limit": lock_gate,
                            "gate_tokens": top_val,
                            "title": effective_title,
                            "ts": now_ms,
                        }
                    )

                if existing_chat is None:
                    existing_chat = {
                        "id": conversation_id,
                        "title": effective_title,
                        "state": state,
                        "tool": tool,
                        "task": task,
                        "model": effective_model,
                        "tier": effective_tier,
                        "updated_ts": now_ms,
                        "last_hook_ts": now_ms,
                        "context_tokens": effective_ctx,
                        "quota_pct": quota_pct,
                        "events": 1,
                        "history": collections.deque([event], maxlen=HISTORY_LIMIT),
                    }
                    self._chats[conversation_id] = existing_chat
                    self._prune_chats_locked()
                    structural_chats_change = True
                else:
                    if (
                        existing_chat["title"] != effective_title
                        or existing_chat["state"] != state
                        or existing_chat.get("tier") != effective_tier
                        or existing_chat["events"] == 0
                    ):
                        structural_chats_change = True
                    existing_chat["title"] = effective_title
                    existing_chat["state"] = state
                    existing_chat["tool"] = tool
                    existing_chat["task"] = task
                    existing_chat["model"] = effective_model
                    existing_chat["tier"] = effective_tier
                    existing_chat["updated_ts"] = now_ms
                    existing_chat["last_hook_ts"] = now_ms
                    existing_chat["context_tokens"] = effective_ctx
                    existing_chat["quota_pct"] = quota_pct
                    existing_chat["events"] += 1
                    existing_chat["history"].append(event)

            agents_summary = self._agents_summary_locked(now_s, now_ms)
            event["agents"] = agents_summary

            if self._pin_mode == "auto":
                emit_telemetry = True
                if conversation_id and self._active_id != conversation_id:
                    self._active_id = conversation_id
                    structural_chats_change = True
                self._current = event
                self._history.append(event)
            else:
                if conversation_id and conversation_id == self._pinned_id:
                    emit_telemetry = True
                    self._current = event
                    self._history.append(event)

            same_state_chats_update = bool(conversation_id) and not structural_chats_change
            now_mono = time.monotonic()
            if structural_chats_change:
                self._cancel_chats_timer_locked()
                self._chats_dirty = False
                self._last_chats_emit_at = now_mono
                chats_payload = {
                    "pin": self._pin_obj_locked(),
                    "chats": self._chats_list_locked(),
                    "agents": agents_summary,
                }
            elif same_state_chats_update:
                elapsed = now_mono - self._last_chats_emit_at
                if elapsed >= self._chats_emit_interval_s:
                    self._cancel_chats_timer_locked()
                    self._chats_dirty = False
                    self._last_chats_emit_at = now_mono
                    chats_payload = {
                        "pin": self._pin_obj_locked(),
                        "chats": self._chats_list_locked(),
                        "agents": agents_summary,
                    }
                else:
                    self._chats_dirty = True
                    if self._subscribers and not self._closed and self._pending_chats_timer is None:
                        delay = max(0.01, self._chats_emit_interval_s - elapsed)
                        timer = threading.Timer(delay, self._flush_throttled_chats)
                        timer.daemon = True
                        self._pending_chats_timer = timer
                        timer.start()

            self._sync_complete_idle_timer_locked(
                agents_summary, reset=bool(emit_telemetry and state == "COMPLETE")
            )
            subscribers = list(self._subscribers)

        for q in subscribers:
            if emit_telemetry:
                self._enqueue_latest(q, ("telemetry", event))
            if chats_payload is not None:
                self._enqueue_latest(q, ("chats", chats_payload))
        for alert in pending_alerts:
            self._alerts.enqueue(alert)
            public_alert = self._alerts.sanitize_public(alert)
            for q in subscribers:
                self._enqueue_latest(q, ("alert", public_alert))

        return event, len(subscribers) if emit_telemetry else 0

    @staticmethod
    def _enqueue_latest(
        q: queue.Queue[tuple[str, dict[str, Any]] | None],
        item: tuple[str, dict[str, Any]] | None,
    ) -> None:
        try:
            q.put_nowait(item)
        except queue.Full:
            try:
                q.get_nowait()
            except queue.Empty:
                pass
            try:
                q.put_nowait(item)
            except queue.Full:
                pass

    def broadcast_dyad(self, dyad_payload: dict[str, Any]) -> int:
        with self._lock:
            subscribers = list(self._subscribers)
        payload_copy = dict(dyad_payload)
        for q in subscribers:
            self._enqueue_latest(q, ("dyad", payload_copy))
        return len(subscribers)

    def subscribe(
        self,
    ) -> tuple[queue.Queue[tuple[str, dict[str, Any]] | None], dict[str, Any]]:
        q: queue.Queue[tuple[str, dict[str, Any]] | None] = queue.Queue(
            maxsize=QUEUE_MAXSIZE
        )
        with self._lock:
            snapshot = self._snapshot_locked()
            if self._closed:
                q.put_nowait(None)
            else:
                self._subscribers.add(q)
        return q, snapshot

    def unsubscribe(
        self, q: queue.Queue[tuple[str, dict[str, Any]] | None]
    ) -> None:
        with self._lock:
            self._subscribers.discard(q)

    def health(self) -> dict[str, Any]:
        with self._lock:
            pin = self._pin_obj_locked()
            agents_summary = self._agents_summary_locked()
            age_s, stalled = self._last_event_age_locked()
            return {
                "ok": True,
                "app": "project-kestrel",
                "version": updater.APP_VERSION,
                "sse_stream": True,
                "token_lab": True,
                "toys": True,
                "state": self._current["state"],
                "seq": self._seq,
                "clients": len(self._subscribers),
                "events_received": self._events_received,
                "uptime_s": round(time.monotonic() - self._started_at, 2),
                "pin_mode": pin["mode"],
                "pinned_id": pin["pinned_id"],
                "active_id": pin["active_id"],
                "tracked_chats": len(self._chats),
                "agents": agents_summary,
                "ui_version": _ui_version(),
                "last_event_ts": self._last_event_wall_ms,
                "last_event_age_s": age_s,
                "stalled": stalled,
            }

    def alert_stats(self) -> dict[str, Any]:
        return self._alerts.stats()

    def glance_snapshot(self) -> dict[str, Any]:
        with self._lock:
            now_s = time.monotonic()
            now_ms = int(time.time() * 1000)
            agents_summary = self._agents_summary_locked(now_s, now_ms)
            pin = self._pin_obj_locked()
            active_id = (
                pin.get("pinned_id")
                if (pin.get("mode") == "pinned" and pin.get("pinned_id"))
                else pin.get("active_id")
            )
            chat = self._chats.get(active_id) if active_id else None
            cur = dict(self._current)
            cid = _clean_single_line(active_id or cur.get("conversation_id") or "", 64)
            raw_title = (
                (chat.get("title") if chat is not None else None)
                or cur.get("chat_title")
                or pin.get("active_title")
                or ""
            )
            title = _clean_single_line(raw_title, 80)
            raw_model = str((chat.get("model") if chat is not None else "") or cur.get("model") or "")
            raw_tier = str((chat.get("tier") if chat is not None else "") or cur.get("tier") or "")
            if raw_model:
                family = model_catalog.classify(raw_model, fallback=raw_tier or "OTHER")
            else:
                family = raw_tier if raw_tier in model_catalog.FAMILY_IDS else "OTHER"
            chat_ctx = int(chat.get("context_tokens") or 0) if chat is not None else 0
            cur_ctx = int(cur.get("context_tokens") or 0)
            ctx = chat_ctx if chat_ctx > 0 else cur_ctx
            lock = int(model_catalog.lock_for(family))
            window = model_catalog.window_for(family)
            pct = round((ctx / lock) * 100.0, 1) if lock > 0 else 0.0
            approach = int(model_catalog.GATES["approach"])
            hard = max(lock, int(model_catalog.GATES["subagent_cap"]))
            if hard <= lock:
                hard = int(round(lock * 1.15))
            if ctx >= hard:
                gate = "hard"
            elif ctx >= lock:
                gate = "lock"
            elif ctx >= approach:
                gate = "approach"
            else:
                gate = "ok"
            active_subs = int(agents_summary.get("running_subagents", 0))
            last_finish_ts = self._last_subagent_finish_ts
        raw_alerts = self.alert_stats()
        alerts = {
            "sent": int(raw_alerts.get("sent", 0)),
            "failed": int(raw_alerts.get("failed", 0)),
            "last_ts": raw_alerts.get("last_ts"),
        }
        return {
            "v": 1,
            "ts": now_ms,
            "main": {
                "cid": cid,
                "title": title,
                "family": family,
                "ctx": ctx,
                "lock": lock,
                "window": window,
                "pct": pct,
                "gate": gate,
            },
            "subagents": {
                "active": active_subs,
                "last_finish_ts": last_finish_ts,
            },
            "alerts": alerts,
        }

    def close(self) -> None:
        with self._lock:
            self._closed = True
            self._cancel_chats_timer_locked()
            self._cancel_complete_idle_timer_locked()
            self._chats_dirty = False
            subscribers = list(self._subscribers)
        for q in subscribers:
            self._enqueue_latest(q, None)
        self._alerts.close()


class KestrelHTTPServer(http.server.ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(
        self,
        server_address: tuple[str, int],
        handler_cls: type[http.server.BaseHTTPRequestHandler],
        hub: EventHub,
        engine: TokenLabEngine | None = None,
        *,
        remote_mode: bool = False,
        allowed_hosts: Iterable[str] = (),
        pairing_token: str | None = None,
        run_dir: pathlib.Path | None = None,
    ) -> None:
        self.hub = hub
        self.run_dir = pathlib.Path(run_dir) if run_dir is not None else _default_run_dir()
        self.engine = engine if engine is not None else TokenLabEngine(run_dir=self.run_dir, toys_dir=TOYS_DIR)
        self.bind_host = str(server_address[0])
        self.remote_mode = bool(remote_mode) or not is_loopback_host(self.bind_host)
        self.allowed_hosts = normalize_allowed_hosts(allowed_hosts)
        if pairing_token is not None:
            self.pairing_token = str(pairing_token).strip()
        elif self.remote_mode:
            self.pairing_token = load_or_create_token(self.run_dir)
        else:
            self.pairing_token = read_existing_token(self.run_dir)
        self.pair_limiter = PairRateLimiter()
        self._pid_file_path: pathlib.Path | None = None
        self._pid_file_owner: int | None = None
        self._usage_sig_fn: Any = None
        self._usage_accepts_window: bool = False
        self._cache_usage_signature()
        super().__init__(server_address, handler_cls)

    def _cache_usage_signature(self) -> bool:
        fn = getattr(self.engine, "get_usage", None)
        if fn is None:
            self._usage_sig_fn = None
            self._usage_accepts_window = False
            return False
        if inspect.ismethod(fn):
            sig_key: Any = (fn.__self__, fn.__func__)
            if (
                isinstance(self._usage_sig_fn, tuple)
                and self._usage_sig_fn[0] is sig_key[0]
                and self._usage_sig_fn[1] is sig_key[1]
            ):
                return self._usage_accepts_window
        else:
            sig_key = fn
            if fn is self._usage_sig_fn:
                return self._usage_accepts_window
        try:
            sig = inspect.signature(fn)
            accepts = "window" in sig.parameters or any(
                p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
            )
        except (TypeError, ValueError):
            accepts = False
        self._usage_sig_fn = sig_key
        self._usage_accepts_window = accepts
        return accepts

    def write_pid_file(self) -> pathlib.Path:
        port = int(self.server_address[1])
        self._pid_file_path = _write_pid_file(self.run_dir, self.bind_host, port)
        self._pid_file_owner = os.getpid()
        return self._pid_file_path

    def server_close(self) -> None:
        _remove_pid_file(self._pid_file_path, self._pid_file_owner)
        self._pid_file_path = None
        self._pid_file_owner = None
        super().server_close()


class TelemetryHandler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server: KestrelHTTPServer

    def log_message(self, format: str, *args: Any) -> None:
        # Suppress noisy per-request access logs; explicit lifecycle logs go to stderr.
        return

    def _send_json(
        self,
        status: int,
        data: dict[str, Any],
        extra_headers: dict[str, str] | list[tuple[str, str]] | None = None,
    ) -> None:
        body = json.dumps(data, separators=(",", ":"), allow_nan=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        header_items = extra_headers.items() if isinstance(extra_headers, dict) else (extra_headers or ())
        for key, val in header_items:
            self.send_header(key, val)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _send_html(
        self,
        status: int,
        html_body: str,
        extra_headers: list[tuple[str, str]] | None = None,
    ) -> None:
        body = html_body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        for key, val in extra_headers or ():
            self.send_header(key, val)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _is_authenticated(self, path: str) -> tuple[bool, bool]:
        """Return (is_authenticated, used_bearer)."""
        bearer = extract_bearer_token(self.headers)
        if bearer:
            if check_token(self.server.pairing_token, bearer):
                return True, True
            if path == "/api/push":
                push_tok = os.environ.get("KESTREL_PUSH_TOKEN", "").strip()
                if check_token(push_tok, bearer):
                    return True, True
        cookies = parse_cookies(self.headers.get("Cookie", ""))
        sess = cookies.get(PAIRING_COOKIE, "")
        if sess and check_session_cookie(self.server.pairing_token, sess):
            return True, False
        return False, False

    def _redaction_flags(self) -> tuple[bool, bool]:
        remote = is_remote_request(self)
        cookies = parse_cookies(self.headers.get("Cookie", ""))
        show_snippets = cookies.get(SNIPPETS_COOKIE) == "1"
        return remote, show_snippets

    def _is_strict_loopback_request(self) -> bool:
        addr = getattr(self, "client_address", None)
        peer_ip = str(addr[0]).strip() if isinstance(addr, tuple) and addr else ""
        if not is_loopback_ip(peer_ip):
            return False
        header_keys = {k.lower() for k in self.headers.keys()}
        return not any(h.lower() in header_keys for h in REMOTE_HEADERS)

    def _drain_request_body(self, max_bytes: int = 65536) -> None:
        """Drain small unread request bodies before early error responses to avoid resets."""
        te = str(self.headers.get("Transfer-Encoding") or "").strip().lower()
        if te:
            self.close_connection = True
            return
        raw_length = self.headers.get("Content-Length")
        if raw_length is None:
            return
        try:
            length = int(raw_length)
        except ValueError:
            self.close_connection = True
            return
        if length == 0:
            return
        if length < 0 or length > max_bytes:
            self.close_connection = True
            return
        remaining = length
        try:
            while remaining > 0:
                chunk = self.rfile.read(min(8192, remaining))
                if not chunk:
                    self.close_connection = True
                    return
                remaining -= len(chunk)
        except OSError:
            self.close_connection = True

    def _reject_early_json(
        self,
        status: int,
        data: dict[str, Any],
        extra_headers: dict[str, str] | list[tuple[str, str]] | None = None,
    ) -> None:
        self._drain_request_body()
        self._send_json(status, data, extra_headers=extra_headers)

    def _guard_strict_loopback_post(self, path: str) -> bool:
        host_hdr = str(self.headers.get("Host") or "").strip()
        bind_port = int(self.server.server_address[1])
        if not is_allowed_host(host_hdr, self.server.bind_host, bind_port, self.server.allowed_hosts):
            self._reject_early_json(421, {"ok": False, "error": "Invalid Host header."})
            return False

        sec_fetch = str(self.headers.get("Sec-Fetch-Site") or "").strip().lower()
        if sec_fetch == "cross-site":
            self._reject_early_json(403, {"ok": False, "error": "Cross-site requests forbidden."})
            return False

        origin = self.headers.get("Origin")
        is_https = is_https_request(self.headers)
        if origin is not None and not is_same_origin(origin, host_hdr, is_https=is_https):
            self._reject_early_json(403, {"ok": False, "error": "Cross-origin requests forbidden."})
            return False

        if not self._is_strict_loopback_request():
            self._reject_early_json(403, {"ok": False, "error": "Endpoint restricted to direct loopback requests."})
            return False

        authed, used_bearer = self._is_authenticated(path)
        has_bearer = bool(extract_bearer_token(self.headers))
        if has_bearer and not used_bearer:
            self._reject_early_json(
                401,
                {"ok": False, "error": "Unauthorized. Invalid pairing token."},
                extra_headers=[("WWW-Authenticate", 'Bearer realm="kestrel"')],
            )
            return False

        if self.server.remote_mode and not authed:
            self._reject_early_json(
                401,
                {"ok": False, "error": "Unauthorized. Pair this device via kestrel.py pair."},
                extra_headers=[("WWW-Authenticate", 'Bearer realm="kestrel"')],
            )
            return False

        if origin is None and not used_bearer:
            self._reject_early_json(403, {"ok": False, "error": "POST requires same-origin Origin or Bearer token."})
            return False

        return True

    def _guard(self, method: str, path: str) -> bool:
        """Enforce Host allowlist, same-origin CSRF checks, and remote auth."""
        host_hdr = str(self.headers.get("Host") or "").strip()
        bind_port = int(self.server.server_address[1])
        if not is_allowed_host(host_hdr, self.server.bind_host, bind_port, self.server.allowed_hosts):
            self._reject_early_json(421, {"ok": False, "error": "Invalid Host header."})
            return False

        sec_fetch = str(self.headers.get("Sec-Fetch-Site") or "").strip().lower()
        if sec_fetch == "cross-site":
            self._reject_early_json(403, {"ok": False, "error": "Cross-site requests forbidden."})
            return False

        origin = self.headers.get("Origin")
        is_https = is_https_request(self.headers)
        if origin is not None and not is_same_origin(origin, host_hdr, is_https=is_https):
            self._reject_early_json(403, {"ok": False, "error": "Cross-origin requests forbidden."})
            return False

        if not self.server.remote_mode:
            return True

        authed, used_bearer = self._is_authenticated(path)
        if is_public_path(path):
            return True

        if not authed:
            self._reject_early_json(
                401,
                {"ok": False, "error": "Unauthorized. Pair this device via kestrel.py pair."},
                extra_headers=[("WWW-Authenticate", 'Bearer realm="kestrel"')],
            )
            return False

        if method == "POST" and origin is None and not used_bearer:
            self._reject_early_json(403, {"ok": False, "error": "POST requires same-origin Origin or Bearer token."})
            return False

        return True

    def _serve_pair(self, qs: dict[str, list[str]]) -> None:
        ip = client_ip(self)
        wait_s = self.server.pair_limiter.remaining_backoff(ip)
        if wait_s > 0:
            retry_after = str(max(1, math.ceil(wait_s)))
            self._send_html(
                429,
                "<!doctype html><meta charset=utf-8><title>Kestrel Pairing</title>"
                "<body style='background:#09090b;color:#f6efe9;font-family:monospace;padding:2rem'>"
                "<h1>Too Many Attempts</h1>"
                f"<p>Pairing rate-limited. Wait {html.escape(retry_after)}s and try again.</p>"
                "</body>",
                extra_headers=[("Retry-After", retry_after)],
            )
            return

        supplied = (qs.get("token") or [""])[0].strip()
        if not check_token(self.server.pairing_token, supplied):
            backoff = self.server.pair_limiter.record_failure(ip)
            extra = [("Retry-After", str(max(1, math.ceil(backoff))))] if backoff > 0 else None
            self._send_html(
                401,
                "<!doctype html><meta charset=utf-8><title>Kestrel Pairing Failed</title>"
                "<body style='background:#09090b;color:#f6efe9;font-family:monospace;padding:2rem'>"
                "<h1>401 — Pairing Rejected</h1>"
                "<p>Invalid or missing pairing token. Generate a valid link with "
                "<code>python3 app/kestrel.py pair</code>.</p>"
                "</body>",
                extra_headers=extra,
            )
            return

        self.server.pair_limiter.reset(ip)
        cookie = build_session_cookie(self.server.pairing_token, secure=is_https_request(self.headers))
        self.send_response(302)
        self.send_header("Location", "/")
        self.send_header("Set-Cookie", cookie)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _read_json_body(self, max_bytes: int = MAX_BODY_BYTES) -> dict[str, Any] | None:
        raw_length = self.headers.get("Content-Length")
        if raw_length is None:
            self._drain_request_body()
            self._send_json(400, {"ok": False, "error": "Missing Content-Length header."})
            return None
        try:
            length = int(raw_length)
        except ValueError:
            self.close_connection = True
            self._send_json(400, {"ok": False, "error": "Invalid Content-Length header."})
            return None

        if length <= 0:
            if length < 0:
                self.close_connection = True
            self._send_json(400, {"ok": False, "error": "Empty request body."})
            return None
        if length > max_bytes:
            self._drain_request_body()
            self._send_json(
                413,
                {"ok": False, "error": f"Payload exceeds {max_bytes} byte limit."},
            )
            return None

        raw_body = self.rfile.read(length)
        try:
            payload = json.loads(raw_body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            self._send_json(400, {"ok": False, "error": f"Malformed JSON: {exc}"})
            return None
        return payload

    def do_OPTIONS(self) -> None:
        path = urllib.parse.urlsplit(self.path).path
        if not self._guard("OPTIONS", path):
            return
        self.send_response(204)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_HEAD(self) -> None:
        parsed = urllib.parse.urlsplit(self.path)
        path = parsed.path or "/"
        if not self._guard("HEAD", path):
            return

        if path in ("/", "/index.html"):
            self._serve_index()
            return
        if path == "/token-lab-ui.css":
            self._serve_static_file(TOKEN_LAB_CSS_PATH, "text/css; charset=utf-8")
            return
        if path == "/token-lab-ui.js":
            self._serve_static_file(TOKEN_LAB_JS_PATH, "application/javascript; charset=utf-8")
            return
        if path == "/manifest.webmanifest":
            self._serve_static_file(MANIFEST_PATH, "application/manifest+json; charset=utf-8")
            return
        if path == "/sw.js":
            self._serve_sw()
            return
        if path.startswith("/icons/"):
            self._serve_icon_file(path[len("/icons/") :])
            return
        if path.startswith("/sfx/"):
            self._serve_sfx_file(path[len("/sfx/") :])
            return
        if path == "/toys" or path.startswith("/toys/"):
            rel = "index.html" if path in ("/toys", "/toys/") else path[len("/toys/") :]
            self._serve_toy_file(rel)
            return
        if path in ("/favicon.ico", "/favicon.svg"):
            self._serve_favicon()
            return
        if path == "/health":
            if self.server.remote_mode:
                authed, _ = self._is_authenticated(path)
                if not authed:
                    self._send_json(200, {"ok": True})
                    return
            self.server.hub.refresh_local_chats()
            self._send_json(200, self.server.hub.health())
            return
        if path in ("/pair", "/stream", "/chats") or path.startswith("/api/"):
            self._send_json(
                405,
                {"ok": False, "error": "Method not allowed."},
                extra_headers=[("Allow", "GET")],
            )
            return

        self._send_json(404, {"ok": False, "error": "Not found."})

    def do_GET(self) -> None:
        parsed = urllib.parse.urlsplit(self.path)
        path = parsed.path
        qs = urllib.parse.parse_qs(parsed.query)
        if not self._guard("GET", path):
            return

        if path == "/pair":
            self._serve_pair(qs)
            return
        if path in ("/", "/index.html", "/lab"):
            self._serve_index()
            return
        if path == "/token-lab-ui.css":
            self._serve_static_file(TOKEN_LAB_CSS_PATH, "text/css; charset=utf-8")
            return
        if path == "/token-lab-ui.js":
            self._serve_static_file(TOKEN_LAB_JS_PATH, "application/javascript; charset=utf-8")
            return
        if path == "/manifest.webmanifest":
            self._serve_static_file(MANIFEST_PATH, "application/manifest+json; charset=utf-8")
            return
        if path == "/sw.js":
            self._serve_sw()
            return
        if path.startswith("/icons/"):
            self._serve_icon_file(path[len("/icons/") :])
            return
        if path.startswith("/sfx/"):
            self._serve_sfx_file(path[len("/sfx/") :])
            return
        if path == "/toys" or path.startswith("/toys/"):
            rel = "index.html" if path in ("/toys", "/toys/") else path[len("/toys/") :]
            self._serve_toy_file(rel)
            return
        if path in ("/favicon.ico", "/favicon.svg"):
            self._serve_favicon()
            return
        if path == "/health":
            if self.server.remote_mode:
                authed, _ = self._is_authenticated(path)
                if not authed:
                    self._send_json(200, {"ok": True})
                    return
            self.server.hub.refresh_local_chats()
            self._send_json(200, self.server.hub.health())
            return
        if path == "/chats":
            remote, show_snippets = self._redaction_flags()
            data = redact_payload(self.server.hub.get_chats_payload(refresh=True), remote, show_snippets)
            self._send_json(200, data)
            return
        if path == "/stream":
            self._serve_sse()
            return
        if path == "/api/usage":
            conv_id = (qs.get("conversation") or [None])[0]
            window = (qs.get("window") or ["7d"])[0] or "7d"
            if self.server._cache_usage_signature():
                data = self.server.engine.get_usage(conversation_id=conv_id, window=window)
            else:
                data = self.server.engine.get_usage(conversation_id=conv_id)
            if conv_id and not data.get("ok", True):
                self._send_json(404, data)
                return
            remote, show_snippets = self._redaction_flags()
            self._send_json(200, redact_payload(data, remote, show_snippets))
            return
        if path == "/api/update":
            force_flag = (qs.get("force") or ["0"])[0].strip().lower() in ("1", "true", "yes")
            self._send_json(200, updater.check_for_update(self.server.run_dir, force=force_flag))
            return
        if path == "/api/models":
            self._send_json(200, model_catalog.as_public_dict())
            return
        if path == "/api/glance":
            data = self.server.hub.glance_snapshot()
            remote, show_snippets = self._redaction_flags()
            if (self.server.remote_mode or remote) and not show_snippets:
                data["main"]["title"] = ""
            self._send_json(200, data)
            return
        if path == "/api/quota":
            snap = self.server.hub.health()
            with self.server.hub._lock:
                live_state = dict(self.server.hub._current)
            live_state.setdefault("state", snap.get("state"))
            self._send_json(200, self.server.engine.get_quota(live_state=live_state))
            return
        if path == "/api/toys":
            refresh_flag = (qs.get("refresh") or ["0"])[0] in ("1", "true", "yes")
            self._send_json(200, self.server.engine.get_toys(refresh=refresh_flag))
            return
        if path == "/api/dyad":
            dyad_state = dyad.get_public_dyad_state(self.server.run_dir)
            glance = self.server.hub.glance_snapshot()
            remote, show_snippets = self._redaction_flags()
            if (self.server.remote_mode or remote) and not show_snippets:
                glance["main"]["title"] = ""
            snap = self.server.hub.health()
            with self.server.hub._lock:
                live_state = dict(self.server.hub._current)
            live_state.setdefault("state", snap.get("state"))
            quota = self.server.engine.get_quota(live_state=live_state)
            pulse = dyad.kestrel_pulse(
                self.server.run_dir,
                live_glance=glance,
                live_quota=quota,
                prefer_live=False,
            )
            try:
                diagnostics = dyad.get_dyad_diagnostics(self.server.run_dir)
            except Exception as exc:
                diagnostics = {
                    "ok": False,
                    "lock_status": "io_error",
                    "warnings": [f"diagnostics_error:{type(exc).__name__}"],
                    "recovery_hint": "diagnostics unavailable; check run_dir permissions",
                }
            self._send_json(
                200,
                {"ok": True, "dyad": dyad_state, "pulse": pulse, "diagnostics": diagnostics},
            )
            return

        self._send_json(404, {"ok": False, "error": "Not found."})

    def do_POST(self) -> None:
        path = urllib.parse.urlsplit(self.path).path
        if path == "/api/shutdown":
            if not self._guard_strict_loopback_post(path):
                return
            self._drain_request_body()
            self._send_json(200, {"ok": True, "stopping": True})
            threading.Thread(target=self.server.shutdown, daemon=True).start()
            return

        if path == "/api/update":
            if not self._guard_strict_loopback_post(path):
                return
            payload = self._read_json_body()
            if payload is None:
                return
            if not isinstance(payload, dict):
                self._send_json(400, {"ok": False, "error": "Expected JSON object."})
                return
            action = str(payload.get("action") or "").strip().lower()
            if action == "check":
                res = updater.check_for_update(
                    self.server.run_dir,
                    force=bool(payload.get("force", True)),
                )
                self._send_json(200, res)
                return
            if action == "apply":
                raw_tag = payload.get("tag_name")
                if raw_tag is None:
                    raw_tag = payload.get("target_tag")
                target_tag = str(raw_tag) if raw_tag is not None else None
                res = updater.apply_update(
                    self.server.run_dir,
                    target_tag=target_tag,
                    allow_self_swap_helper=bool(payload.get("allow_self_swap_helper", False)),
                )
                if res.get("ok"):
                    status_code = 200
                elif res.get("status") in ("blocked_dirty_git", "busy"):
                    status_code = 409
                elif res.get("status") in (
                    "checksum_mismatch",
                    "invalid_archive",
                    "invalid_tag",
                    "missing_checksums",
                    "missing_asset",
                    "disallowed_url",
                    "disabled",
                ):
                    status_code = 422
                else:
                    status_code = 502
                self._send_json(status_code, res)
                return
            self._send_json(400, {"ok": False, "error": "Expected action 'check' or 'apply'."})
            return

        if not self._guard("POST", path):
            return

        if path == "/api/prefs":
            payload = self._read_json_body()
            if payload is None:
                return
            if not isinstance(payload, dict) or not isinstance(payload.get("show_snippets"), bool):
                self._send_json(400, {"ok": False, "error": "Expected JSON object with boolean show_snippets."})
                return
            show = bool(payload["show_snippets"])
            cookie = build_snippets_cookie(show, secure=is_https_request(self.headers))
            self._send_json(
                200,
                {"ok": True, "show_snippets": show},
                extra_headers=[("Set-Cookie", cookie)],
            )
            return

        if path == "/api/push":
            required_token = os.environ.get("KESTREL_PUSH_TOKEN", "").strip()
            if required_token:
                supplied = extract_bearer_token(self.headers)
                push_ok = check_token(required_token, supplied)
                pair_ok = self.server.remote_mode and check_token(self.server.pairing_token, supplied)
                if not (push_ok or pair_ok):
                    self._send_json(401, {"ok": False, "error": "Unauthorized."})
                    return
            payload = self._read_json_body(max_bytes=MAX_PUSH_BODY_BYTES)
            if payload is None:
                return
            try:
                res = self.server.engine.ingest_push(payload)
            except ValueError as exc:
                self._send_json(400, {"ok": False, "error": str(exc)})
                return
            self._send_json(200, res)
            return

        if path == "/event":
            payload = self._read_json_body()
            if payload is None:
                return
            try:
                event, clients = self.server.hub.validate_and_publish(payload)
            except ValueError as exc:
                self._send_json(400, {"ok": False, "error": str(exc)})
                return
            dyad_delta: dict[str, Any] = {"ok": False, "triggered": False, "inject_text": ""}
            try:
                raw_tier = str(payload.get("tier") or "")
                raw_model = str(payload.get("model") or "")
                eff_tier = raw_tier or (model_catalog.classify(raw_model) if raw_model else "OTHER")
                dyad_delta = dyad.evaluate_hook_dyad(
                    self.server.run_dir,
                    conversation_id=str(event.get("conversation_id") or payload.get("conversation_id") or ""),
                    hook_event=str(payload.get("hook_event") or ""),
                    context_tokens=int(event.get("context_tokens") or 0),
                    tier=eff_tier,
                    is_subagent=bool(payload.get("is_subagent", False)),
                )
                if dyad_delta.get("whisper_acked"):
                    self.server.hub.broadcast_dyad(dyad.get_public_dyad_state(self.server.run_dir))
            except Exception as exc:
                dyad_delta = {
                    "ok": False,
                    "triggered": False,
                    "inject_text": "",
                    "error_code": type(exc).__name__,
                }
            self._send_json(200, {"ok": True, "event": event, "clients": clients, "dyad": dyad_delta})
            return

        if path == "/api/dyad/trim":
            payload = self._read_json_body()
            if payload is None:
                return
            try:
                dyad_state, changed = dyad.update_trim(self.server.run_dir, payload)
            except dyad.DyadLockError:
                self._send_json(
                    503,
                    {
                        "ok": False,
                        "error": "dyad state busy — retry",
                        "code": "dyad_lock_busy",
                        "retry_after_s": 1,
                    },
                    extra_headers={"Retry-After": "1"},
                )
                return
            except OSError:
                self._send_json(
                    503,
                    {
                        "ok": False,
                        "error": "dyad state I/O unavailable — check run_dir",
                        "code": "dyad_io_error",
                        "retry_after_s": 1,
                    },
                    extra_headers={"Retry-After": "1"},
                )
                return
            except ValueError as exc:
                self._send_json(400, {"ok": False, "error": str(exc)})
                return
            clients = self.server.hub.broadcast_dyad(dyad_state) if changed else 0
            self._send_json(
                200,
                {"ok": True, "changed": changed, "clients": clients, "dyad": dyad_state},
            )
            return

        if path == "/pin":
            payload = self._read_json_body()
            if payload is None:
                return
            try:
                res = self.server.hub.set_pin(payload)
            except ValueError as exc:
                self._send_json(400, {"ok": False, "error": str(exc)})
                return
            self._send_json(200, res)
            return

        self._send_json(404, {"ok": False, "error": "Not found."})

    def _serve_favicon(self) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "image/svg+xml; charset=utf-8")
        self.send_header("Cache-Control", "public, max-age=86400")
        self.send_header("Content-Length", str(len(FAVICON_SVG_BYTES)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(FAVICON_SVG_BYTES)

    def _serve_static_file(self, file_path: pathlib.Path, content_type: str) -> None:
        if not file_path.is_file():
            self._send_json(404, {"ok": False, "error": "Not found."})
            return
        try:
            content = file_path.read_bytes()
        except OSError as exc:
            self._send_json(500, {"ok": False, "error": f"Cannot read asset: {exc}"})
            return
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(content)

    def _serve_sw(self) -> None:
        if not SW_PATH.is_file():
            self._send_json(404, {"ok": False, "error": "Not found."})
            return
        try:
            text = SW_PATH.read_text(encoding="utf-8")
        except OSError as exc:
            self._send_json(500, {"ok": False, "error": f"Cannot read sw.js: {exc}"})
            return
        body = text.replace("__UI_VERSION__", _ui_version() or "0").encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/javascript; charset=utf-8")
        self.send_header("Service-Worker-Allowed", "/")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _serve_icon_file(self, raw_rel: str) -> None:
        decoded = urllib.parse.unquote(raw_rel or "").replace("\\", "/")
        if (
            not decoded
            or decoded.startswith("/")
            or "\x00" in decoded
            or "/" in decoded
            or ".." in decoded
            or not decoded.lower().endswith(".png")
        ):
            self._send_json(404, {"ok": False, "error": "Not found."})
            return
        root = ICONS_DIR.resolve()
        candidate = (root / decoded).resolve()
        try:
            candidate.relative_to(root)
        except ValueError:
            self._send_json(404, {"ok": False, "error": "Not found."})
            return
        if candidate.suffix.lower() != ".png" or not candidate.is_file():
            self._send_json(404, {"ok": False, "error": "Not found."})
            return
        self._serve_static_file(candidate, "image/png")

    def _serve_toy_file(self, raw_rel: str) -> None:
        decoded = urllib.parse.unquote(raw_rel or "").replace("\\", "/")
        if not decoded or decoded.startswith("/") or "\x00" in decoded:
            self._send_json(403, {"ok": False, "error": "Forbidden path."})
            return
        root = TOYS_DIR.resolve()
        candidate = (root / decoded).resolve()
        try:
            candidate.relative_to(root)
        except ValueError:
            self._send_json(403, {"ok": False, "error": "Forbidden path."})
            return
        if candidate.is_dir():
            candidate = (candidate / "index.html").resolve()
        suffix = candidate.suffix.lower()
        mime = ALLOWED_TOY_MIME.get(suffix)
        if not mime:
            self._send_json(403, {"ok": False, "error": "File type not permitted."})
            return
        if not candidate.is_file():
            self._send_json(404, {"ok": False, "error": "Not found."})
            return
        self._serve_static_file(candidate, mime)

    @staticmethod
    def _parse_byte_range(range_header: str, total: int) -> tuple[str, int, int]:
        if not range_header:
            return ("full", 0, max(0, total - 1))
        stripped = range_header.strip()
        if not stripped.lower().startswith("bytes="):
            return ("full", 0, max(0, total - 1))
        spec = stripped[6:]
        if "," in spec:
            return ("full", 0, max(0, total - 1))
        if total <= 0 or "-" not in spec:
            return ("unsatisfiable", 0, 0)
        start_s, end_s = spec.strip().split("-", 1)
        if not start_s and not end_s:
            return ("unsatisfiable", 0, 0)
        if start_s == "":
            if not (end_s.isascii() and end_s.isdigit()):
                return ("unsatisfiable", 0, 0)
            suffix_len = int(end_s)
            if suffix_len <= 0:
                return ("unsatisfiable", 0, 0)
            start = max(0, total - suffix_len)
            return ("partial", start, total - 1)
        if not (start_s.isascii() and start_s.isdigit()):
            return ("unsatisfiable", 0, 0)
        start = int(start_s)
        if start >= total:
            return ("unsatisfiable", 0, 0)
        if end_s == "":
            end = total - 1
        else:
            if not (end_s.isascii() and end_s.isdigit()):
                return ("unsatisfiable", 0, 0)
            end_raw = int(end_s)
            if end_raw < start:
                return ("unsatisfiable", 0, 0)
            end = min(end_raw, total - 1)
        return ("partial", start, end)

    def _serve_sfx_file(self, raw_rel: str) -> None:
        decoded = urllib.parse.unquote(raw_rel or "").replace("\\", "/")
        if not decoded or decoded.startswith("/") or "\x00" in decoded:
            self._send_json(403, {"ok": False, "error": "Forbidden path."})
            return
        parts = [p for p in decoded.split("/") if p]
        if not parts or any(p.startswith(".") for p in parts):
            self._send_json(403, {"ok": False, "error": "Forbidden path."})
            return
        root = SFX_DIR.resolve()
        candidate = (root / decoded).resolve()
        try:
            candidate.relative_to(root)
        except ValueError:
            self._send_json(403, {"ok": False, "error": "Forbidden path."})
            return
        if candidate.name.startswith("."):
            self._send_json(403, {"ok": False, "error": "Forbidden path."})
            return
        mime = ALLOWED_SFX_MIME.get(candidate.suffix.lower())
        if not mime:
            self._send_json(403, {"ok": False, "error": "File type not permitted."})
            return
        if not candidate.is_file():
            self._send_json(404, {"ok": False, "error": "Not found."})
            return
        try:
            content = candidate.read_bytes()
        except OSError as exc:
            self._send_json(500, {"ok": False, "error": f"Cannot read sfx asset: {exc}"})
            return
        total = len(content)
        range_hdr = self.headers.get("Range") or ""
        mode, start, end = self._parse_byte_range(range_hdr, total)
        if mode == "unsatisfiable":
            self.send_response(416)
            self.send_header("Content-Range", f"bytes */{total}")
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if mode == "partial":
            chunk = content[start : end + 1]
            self.send_response(206)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Range", f"bytes {start}-{end}/{total}")
            self.send_header("Content-Length", str(len(chunk)))
            self.send_header("Cache-Control", "public, max-age=3600")
            self.send_header("Accept-Ranges", "bytes")
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(chunk)
            return
        self.send_response(200)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(total))
        self.send_header("Cache-Control", "public, max-age=3600")
        self.send_header("Accept-Ranges", "bytes")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(content)

    def _serve_index(self) -> None:
        try:
            content = INDEX_PATH.read_bytes()
        except OSError as exc:
            self._send_json(500, {"ok": False, "error": f"Cannot read index.html: {exc}"})
            return

        catalog_json = json.dumps(model_catalog.as_public_dict(), separators=(",", ":")).encode("utf-8")
        content = content.replace(b"/*__KESTREL_MODELS__*/null", catalog_json, 1)

        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(content)

    def _serve_sse(self) -> None:
        remote, show_snippets = self._redaction_flags()
        q, snapshot = self.server.hub.subscribe()
        try:
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "keep-alive")
            self.send_header("X-Accel-Buffering", "no")
            self.end_headers()

            safe_snapshot = redact_payload(snapshot, remote, show_snippets)
            init_frame = (
                "retry: 1500\n"
                "event: snapshot\n"
                f"data: {json.dumps(safe_snapshot, separators=(',', ':'))}\n\n"
            ).encode("utf-8")
            self.wfile.write(init_frame)
            self.wfile.flush()

            last_write_mono = time.monotonic()
            poll_timeout = min(DISCOVERY_TTL_S, HEARTBEAT_SECONDS)
            while True:
                try:
                    msg = q.get(timeout=poll_timeout)
                except queue.Empty:
                    self.server.hub.refresh_local_chats()
                    now_mono = time.monotonic()
                    if (now_mono - last_write_mono) >= HEARTBEAT_SECONDS:
                        self.wfile.write(b": heartbeat\n\n")
                        self.wfile.flush()
                        last_write_mono = now_mono
                    continue

                if msg is None:
                    break

                event_name, data = msg
                safe_data = redact_payload(data, remote, show_snippets)
                encoded = json.dumps(safe_data, separators=(",", ":"))
                if event_name == "telemetry":
                    frame = f"id: {safe_data['seq']}\nevent: telemetry\ndata: {encoded}\n\n"
                else:
                    frame = f"event: {event_name}\ndata: {encoded}\n\n"
                self.wfile.write(frame.encode("utf-8"))
                self.wfile.flush()
                last_write_mono = time.monotonic()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
            pass
        finally:
            self.server.hub.unsubscribe(q)
            self.close_connection = True


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Project Kestrel local HTTP + SSE telemetry & Token Lab server."
    )
    parser.add_argument(
        "--host",
        default=os.environ.get("KESTREL_HYPE_HOST", "127.0.0.1"),
        help="Bind host (default: 127.0.0.1 or $KESTREL_HYPE_HOST)",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=int(os.environ.get("KESTREL_HYPE_PORT", "4242")),
        help="Bind port (default: 4242 or $KESTREL_HYPE_PORT)",
    )
    parser.add_argument(
        "--remote",
        action="store_true",
        default=os.environ.get("KESTREL_REMOTE", "").strip().lower() in ("1", "true", "yes"),
        help="Enable remote access auth mode (env: KESTREL_REMOTE=1; auto-on for non-loopback --host).",
    )
    parser.add_argument(
        "--allowed-host",
        action="append",
        default=[],
        help="Additional allowed Host header value (repeatable; env: KESTREL_ALLOWED_HOSTS comma list).",
    )
    parser.add_argument(
        "--token-lab-upstream",
        default=os.environ.get("KESTREL_TOKEN_LAB_URL", ""),
        help="Optional upstream Token Lab server URL (default: $KESTREL_TOKEN_LAB_URL)",
    )
    parser.add_argument(
        "--self-test",
        action="store_true",
        help="Run built-in telemetry, Token Lab, rubric_v2, and toy-feed self-tests.",
    )
    return parser.parse_args(argv)


def _run_self_test() -> int:
    import urllib.request

    global discover_local_chats
    orig_discover = discover_local_chats
    discover_local_chats = lambda limit=DISCOVERY_LIMIT: []  # noqa: E731
    hub = EventHub(discover_on_init=False, chats_emit_interval_s=0.08)
    init_health = hub.health()
    assert init_health["last_event_ts"] is None, f"expected None last_event_ts, got {init_health['last_event_ts']}"
    assert init_health["last_event_age_s"] is None, f"expected None last_event_age_s, got {init_health['last_event_age_s']}"
    assert init_health["stalled"] is False, f"expected stalled=False, got {init_health['stalled']}"
    server = KestrelHTTPServer(("127.0.0.1", 0), TelemetryHandler, hub)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    thread.start()
    q = None
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/favicon.ico", timeout=2.0) as resp:
            assert resp.status == 200, f"favicon status {resp.status} != 200"
            ctype = resp.headers.get("Content-Type", "")
            assert "image/svg+xml" in ctype, f"favicon content-type {ctype!r}"
            body = resp.read()
            assert body.startswith(b"<svg"), "favicon body missing <svg prefix"

        q, _ = hub.subscribe()
        hub.set_pin({"mode": "pinned", "conversation_id": "chat-a"})
        while True:
            try:
                q.get_nowait()
            except queue.Empty:
                break

        _, clients = hub.validate_and_publish(
            {
                "state": "EXECUTING",
                "tool": "run_command",
                "task": "step-0",
                "conversation_id": "chat-b",
                "chat_title": "BG Chat",
                "context_tokens": 5_000,
            }
        )
        assert clients == 0, f"unpinned chat-b should emit 0 telemetry clients, got {clients}"
        first_msg = q.get(timeout=0.5)
        assert first_msg is not None and first_msg[0] == "chats", f"expected immediate chats, got {first_msg}"

        for idx, (ctx, task) in enumerate(((10_000, "step-1"), (20_000, "step-2"), (35_000, "step-3"))):
            _, c = hub.validate_and_publish(
                {
                    "state": "EXECUTING",
                    "tool": "run_command",
                    "task": task,
                    "conversation_id": "chat-b",
                    "chat_title": "BG Chat",
                    "context_tokens": ctx,
                }
            )
            assert c == 0, f"unpinned burst {idx} should emit 0 telemetry clients"

        mid_chats = []
        while True:
            try:
                item = q.get_nowait()
            except queue.Empty:
                break
            if item is not None and item[0] == "chats":
                mid_chats.append(item[1])
        assert len(mid_chats) == 0, f"expected same-state burst to throttle immediately, got {len(mid_chats)}"

        flushed = q.get(timeout=0.35)
        assert flushed is not None and flushed[0] == "chats", f"expected trailing chats flush, got {flushed}"
        assert flushed[1]["pin"]["pinned_id"] == "chat-a", "pin should stay on chat-a"
        chat_b = next((c for c in flushed[1]["chats"] if c["id"] == "chat-b"), None)
        assert chat_b is not None, "chat-b missing from flushed chats"
        assert chat_b["context_tokens"] == 35_000, f"expected 35000 ctx, got {chat_b['context_tokens']}"
        assert chat_b["task"] == "step-3", f"expected step-3 task, got {chat_b['task']!r}"

        _, sub_clients = hub.validate_and_publish(
            {
                "state": "EXECUTING",
                "tool": "read_file",
                "task": "subtask",
                "conversation_id": "sub-1",
                "chat_title": "Subagent",
                "is_subagent": True,
                "context_tokens": 9_999,
            }
        )
        assert sub_clients == 0, f"subagent should emit 0 telemetry clients, got {sub_clients}"
        roster = hub.get_chats_payload(refresh=False)["chats"]
        assert all(c["id"] != "sub-1" for c in roster), "subagent leaked into chats roster"

        live_health = hub.health()
        assert isinstance(live_health["last_event_ts"], int), f"expected int last_event_ts, got {live_health['last_event_ts']!r}"
        assert isinstance(live_health["last_event_age_s"], (int, float)) and live_health["last_event_age_s"] >= 0, (
            f"unexpected last_event_age_s: {live_health['last_event_age_s']!r}"
        )
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/chats", timeout=2.0) as resp:
            chats_http = json.loads(resp.read().decode("utf-8"))
        assert isinstance(chats_http.get("server_ts"), int), f"missing int server_ts in /chats: {chats_http.get('server_ts')!r}"

        # Parent-child SUBAGENT attribution & Stop coercion test
        hub.set_pin({"mode": "auto"})
        while True:
            try:
                q.get_nowait()
            except queue.Empty:
                break
        parent_ev, p_clients = hub.validate_and_publish(
            {
                "state": "SUBAGENT",
                "tool": "invoke_subagent",
                "task": "[runner] Verify",
                "hook_event": "PreToolUse",
                "conversation_id": "parent-1",
                "chat_title": "Parent Chat",
                "context_tokens": 42_000,
                "quota_pct": 49.4,
            }
        )
        assert parent_ev["state"] == "SUBAGENT" and p_clients == 1
        child_ev, c_clients = hub.validate_and_publish(
            {
                "state": "EXECUTING",
                "tool": "run_command",
                "task": "child cmd",
                "conversation_id": "child-1",
                "parent_conversation_id": "parent-1",
                "is_subagent": True,
                "context_tokens": 7_777,
                "tokens": 500,
            }
        )
        assert c_clients == 1, f"child attributed to parent should broadcast, got {c_clients}"
        assert child_ev["conversation_id"] == "parent-1", f"expected parent attribution, got {child_ev}"
        assert child_ev["state"] == "SUBAGENT", f"expected SUBAGENT, got {child_ev}"
        assert child_ev["context_tokens"] == 42_000, f"expected parent ctx 42000 preserved, got {child_ev['context_tokens']}"
        assert child_ev["tool"].startswith("SUB // "), f"expected SUB // prefix, got {child_ev['tool']!r}"
        roster = hub.get_chats_payload(refresh=False)["chats"]
        assert all(c["id"] != "child-1" for c in roster), "child-1 leaked into chats roster"

        _, cd_clients = hub.validate_and_publish(
            {
                "state": "COMPLETE",
                "tool": "turn_complete",
                "hook_event": "Stop",
                "conversation_id": "child-1",
                "parent_conversation_id": "parent-1",
                "is_subagent": True,
            }
        )
        assert cd_clients == 0, f"child COMPLETE should emit 0 broadcasts, got {cd_clients}"

        coerced_stop, _ = hub.validate_and_publish(
            {
                "state": "COMPLETE",
                "tool": "turn_complete",
                "hook_event": "Stop",
                "conversation_id": "parent-1",
            }
        )
        assert coerced_stop["state"] == "SUBAGENT", f"delegated parent Stop should coerce to SUBAGENT, got {coerced_stop}"

        hub.validate_and_publish(
            {
                "state": "THINKING",
                "tool": "gemini",
                "hook_event": "PreInvocation",
                "conversation_id": "parent-1",
            }
        )
        true_done, _ = hub.validate_and_publish(
            {
                "state": "COMPLETE",
                "tool": "turn_complete",
                "hook_event": "Stop",
                "conversation_id": "parent-1",
            }
        )
        assert true_done["state"] == "COMPLETE", f"expected true COMPLETE after PreInvocation, got {true_done}"

        # Tier classifier + agents contract + pending->child binding + parallel + Stop decrement + kill
        for m_in, m_exp in (
            ("Gemini Carbon (High)", "CARBON"),
            ("Neon", "NEON"),
            ("Helium", "HELIUM"),
            ("Hydrogen", "HYDROGEN"),
            ("Argon", "ARGON"),
            ("opus-4", "CLAUDE"),
            ("sonnet-4", "CLAUDE"),
            ("claude-haiku", "CLAUDE"),
            ("Flash", "FLASH"),
            ("ollama/qwen2.5-coder", "LOCAL"),
            ("unknown-x", "OTHER"),
        ):
            assert classify_model_tier(m_in) == m_exp, f"server tier {m_in!r} != {m_exp!r}"
        assert classify_model_tier("", "CARBON") == "CARBON"

        hub.set_pin({"mode": "pinned", "conversation_id": "par-1"})
        ev_m, _ = hub.validate_and_publish(
            {
                "state": "EXECUTING",
                "tool": "read_file",
                "task": "plan",
                "hook_event": "PreToolUse",
                "conversation_id": "par-1",
                "chat_title": "Parallel Parent",
                "model": "Gemini Carbon (High)",
            }
        )
        assert ev_m["agents"]["running_mains"] >= 1 and ev_m["agents"]["tier_counts"]["CARBON"] >= 1
        assert "agents" in hub.health() and isinstance(hub.health()["ui_version"], str)

        # Clear any background active chat state before exact count checks
        hub.validate_and_publish({"state": "COMPLETE", "tool": "turn_complete", "hook_event": "Stop", "conversation_id": "chat-b"})
        hub.validate_and_publish(
            {
                "state": "SUBAGENT",
                "tool": "invoke_subagent",
                "task": "spawn A",
                "hook_event": "PreToolUse",
                "conversation_id": "par-1",
                "sub_spawn": {"role": "Worker A", "type": "runner", "model": "helium", "tier": "HELIUM", "count": 1},
            }
        )
        ev_sp2, _ = hub.validate_and_publish(
            {
                "state": "SUBAGENT",
                "tool": "invoke_subagent",
                "task": "spawn B",
                "hook_event": "PreToolUse",
                "conversation_id": "par-1",
                "sub_spawn": {"role": "Worker B", "type": "runner", "model": "flash", "tier": "FLASH", "count": 1},
            }
        )
        ag_pend = ev_sp2["agents"]
        assert ag_pend["running_mains"] == 1 and ag_pend["running_subagents"] == 2 and ag_pend["running_total"] == 3, ag_pend
        assert ag_pend["pending_spawns"] == 2, ag_pend

        # Bind child A -> pending drops 2->1, total stays 3 (no double-counting!)
        ev_a, _ = hub.validate_and_publish(
            {
                "state": "EXECUTING",
                "tool": "read_file",
                "task": "child A read",
                "hook_event": "PreToolUse",
                "conversation_id": "sub-a",
                "parent_conversation_id": "par-1",
                "is_subagent": True,
            }
        )
        assert ev_a["agents"]["pending_spawns"] == 1 and ev_a["agents"]["running_subagents"] == 2 and ev_a["agents"]["running_total"] == 3
        # Bind child B -> pending drops 1->0, total stays 3
        ev_b, _ = hub.validate_and_publish(
            {
                "state": "EXECUTING",
                "tool": "run_command",
                "task": "child B run",
                "hook_event": "PreToolUse",
                "conversation_id": "sub-b",
                "parent_conversation_id": "par-1",
                "is_subagent": True,
            }
        )
        ag_live = ev_b["agents"]
        assert ag_live["pending_spawns"] == 0 and ag_live["running_subagents"] == 2 and ag_live["running_total"] == 3, ag_live
        assert ag_live["pinned_subagents"] == 2
        assert ag_live["tier_counts"]["HELIUM"] == 1 and ag_live["tier_counts"]["FLASH"] == 1, ag_live
        assert len(ag_live["units"]) == 3 and ag_live["units"][0]["kind"] == "MAIN", ag_live["units"]

        # Child A Stop -> immediate decrement 3->2, emits chats SSE
        while True:
            try:
                q.get_nowait()
            except queue.Empty:
                break
        stop_a, _ = hub.validate_and_publish(
            {
                "state": "COMPLETE",
                "tool": "turn_complete",
                "hook_event": "Stop",
                "conversation_id": "sub-a",
                "parent_conversation_id": "par-1",
                "is_subagent": True,
            }
        )
        assert stop_a["agents"]["running_total"] == 2 and stop_a["agents"]["running_subagents"] == 1
        chats_after_a = q.get(timeout=0.3)
        assert chats_after_a is not None and chats_after_a[0] == "chats"
        assert chats_after_a[1]["agents"]["running_total"] == 2

        # Child B Stop -> 2->1
        stop_b, _ = hub.validate_and_publish(
            {
                "state": "COMPLETE",
                "tool": "turn_complete",
                "hook_event": "Stop",
                "conversation_id": "sub-b",
                "parent_conversation_id": "par-1",
                "is_subagent": True,
            }
        )
        assert stop_b["agents"]["running_total"] == 1 and stop_b["agents"]["running_subagents"] == 0

        # manage_subagents kill cleanup
        hub.validate_and_publish(
            {
                "state": "SUBAGENT",
                "tool": "invoke_subagent",
                "task": "spawn C",
                "hook_event": "PreToolUse",
                "conversation_id": "par-1",
                "sub_spawn": {"role": "Worker C", "model": "neon", "count": 2},
            }
        )
        assert hub.health()["agents"]["pending_spawns"] == 2
        ev_kill, _ = hub.validate_and_publish(
            {
                "state": "EXECUTING",
                "tool": "manage_subagents",
                "task": "kill all workers",
                "hook_event": "PreToolUse",
                "conversation_id": "par-1",
            }
        )
        assert ev_kill["agents"]["pending_spawns"] == 0 and ev_kill["agents"]["running_subagents"] == 0

        # Contract presence across /health, /chats, snapshot, pin
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=2.0) as resp:
            h_http = json.loads(resp.read().decode("utf-8"))
        assert "agents" in h_http and "ui_version" in h_http
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/chats", timeout=2.0) as resp:
            c_http = json.loads(resp.read().decode("utf-8"))
        assert "agents" in c_http
        _, snap = hub.subscribe()
        assert "agents" in snap and "ui_version" in snap
        pin_res = hub.set_pin({"mode": "auto"})
        assert "agents" in pin_res["snapshot"] and "ui_version" in pin_res["snapshot"]

        # COMPLETE -> IDLE auto-hold timer & cancellation
        hub2 = EventHub(
            discover_on_init=False, complete_hold_s=0.06, chats_emit_interval_s=0.0
        )
        q2 = None
        try:
            q2, _ = hub2.subscribe()
            hub2.validate_and_publish(
                {
                    "state": "EXECUTING",
                    "tool": "run_command",
                    "task": "build",
                    "conversation_id": "hold-1",
                }
            )
            hub2.validate_and_publish(
                {
                    "state": "COMPLETE",
                    "tool": "turn_complete",
                    "task": "done",
                    "conversation_id": "hold-1",
                }
            )
            while True:
                try:
                    q2.get_nowait()
                except queue.Empty:
                    break
            auto_idle_ev = None
            deadline = time.monotonic() + 0.5
            while time.monotonic() < deadline:
                rem = max(0.01, deadline - time.monotonic())
                item = q2.get(timeout=rem)
                if item and item[0] == "telemetry" and item[1].get("state") == "IDLE":
                    auto_idle_ev = item[1]
                    break
            assert auto_idle_ev is not None and auto_idle_ev.get("auto_idle") is True
            _, snap2 = hub2.subscribe()
            assert snap2["current"]["state"] == "IDLE"
            chats2 = {c["id"]: c for c in snap2["chats"]}
            assert chats2["hold-1"]["state"] == "IDLE"

            # Cancel hold when new active work arrives
            hub2.validate_and_publish(
                {
                    "state": "COMPLETE",
                    "tool": "turn_complete",
                    "task": "done 2",
                    "conversation_id": "hold-1",
                }
            )
            hub2.validate_and_publish(
                {
                    "state": "THINKING",
                    "tool": "plan",
                    "task": "next",
                    "conversation_id": "hold-1",
                }
            )
            saw_thinking = False
            while True:
                try:
                    item = q2.get_nowait()
                    if item and item[0] == "telemetry" and item[1].get("state") == "THINKING":
                        saw_thinking = True
                except queue.Empty:
                    break
            assert saw_thinking
            try:
                unexpected = q2.get(timeout=0.12)
            except queue.Empty:
                unexpected = None
            assert unexpected is None, f"Unexpected event after cancelled hold: {unexpected}"
            assert hub2.health()["state"] == "THINKING"
            # Verify stale SUBAGENT -> IDLE decay when no subagents/mains remain active
            hub2.validate_and_publish(
                {
                    "state": "SUBAGENT",
                    "tool": "subagent",
                    "task": "stale-check",
                    "conversation_id": "hold-1",
                }
            )
            with hub2._lock:
                hub2._subagents.clear()
                hub2._pending_sub_spawns.clear()
                hub2._last_event_mono = time.monotonic() - (SUBAGENT_TTL_S + 5.0)
                if "hold-1" in hub2._chats:
                    hub2._chats["hold-1"]["updated_ts"] = int(time.time() * 1000) - int((MAIN_ACTIVE_TTL_MS + 5000))
            assert hub2.health()["state"] == "IDLE", "stale SUBAGENT did not decay to IDLE"
            assert hub2._chats["hold-1"]["state"] == "IDLE", "stale chat state did not decay to IDLE"
        finally:
            if q2 is not None:
                hub2.unsubscribe(q2)
            hub2.close()

        # Token Lab engine self-test (isolated tempdir, zero network, zero port 4242)
        with tempfile.TemporaryDirectory() as tl_td:
            tl_root = pathlib.Path(tl_td)
            conv_log = tl_root / "brain" / "conv-test-1" / ".system_generated" / "logs" / "transcript.jsonl"
            conv_log.parent.mkdir(parents=True, exist_ok=True)
            conv_log.write_text(
                "\n".join(
                    [
                        json.dumps({"step_index": 0, "type": "USER_INPUT", "source": "USER_EXPLICIT", "content": "<USER_REQUEST>Check glide path</USER_REQUEST>", "created_at": "2026-12-25T01:00:00Z"}),
                        json.dumps({"step_index": 1, "type": "PLANNER_RESPONSE", "source": "MODEL", "model": "gemini-4-carbon-high", "input_tokens": 12000, "output_tokens": 450, "cache_read_tokens": 10000, "created_at": "2026-12-25T01:00:05Z"}),
                        json.dumps({"step_index": 2, "type": "PLANNER_RESPONSE", "source": "MODEL", "model": "claude-sonnet-4", "input_tokens": 2500, "output_tokens": 300, "cache_read_tokens": 90000, "created_at": "2026-12-25T01:00:10Z"}),
                        "{malformed-line",
                    ]
                ) + "\n",
                encoding="utf-8",
            )
            tl_engine = TokenLabEngine(
                gemini_dir=tl_root,
                run_dir=tl_root / "run",
                toys_dir=TOYS_DIR,
                toy_feed_urls=("http://127.0.0.1:9/unreachable-manifest.json",),
                host_name="selftest-node",
            )
            tl_usage = tl_engine.get_usage()
            assert tl_usage["total_conversations"] == 1
            assert tl_usage["total_calls"] == 2
            assert tl_usage["model_catalog"] == list(MODEL_CATALOG)
            assert tl_usage["rubric_v2"]["version"] == "2.0"
            assert tl_usage["rubric_v2"]["lock_breaches_total"] >= 1
            tl_detail = tl_engine.get_usage("conv-test-1")
            assert tl_detail["ok"] is True and len(tl_detail["conversation"]["calls"]) == 2
            assert tl_engine.get_usage("missing-id")["ok"] is False
            push_res = tl_engine.ingest_push(
                {
                    "machine_name": "remote-test",
                    "timestamp": "2026-12-25T01:01:00Z",
                    "usage": {"total_conversations": 1, "total_calls": 1, "total_tokens": 5000, "conversations": [{"id": "remote-1", "title": "Remote Run", "model": "qwen2.5-coder:7b", "call_count": 1, "total_tokens": 5000, "peak_context": 5000, "last_context": 5000, "updated_at": "2026-12-25T01:01:00Z", "spark": [5000]}]},
                    "quota": {},
                    "context_health": {},
                    "orchestrator_efficiency": {},
                }
            )
            assert push_res == {"status": "ok", "machine_name": "remote-test"}
            tl_merged = tl_engine.get_usage()
            assert tl_merged["total_conversations"] == 2
            assert tl_merged["family_totals"]["LOCAL"] == 5000
            tl_quota = tl_engine.get_quota()
            assert tl_quota["ok"] is True and tl_quota["pools"]
            tl_toys = tl_engine.get_toys(refresh=True)
            assert tl_toys["ok"] is True and tl_toys["source"] == "local_fallback"
            assert any(t["id"] == "merkaba-chladni" for t in tl_toys["toys"])

            # Verify HTTP /api/*, /health metadata, and /toys traversal defense on ephemeral server
            server.engine = tl_engine
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=2.0) as resp:
                h_json = json.loads(resp.read().decode("utf-8"))
                assert h_json["app"] == "project-kestrel" and h_json["token_lab"] is True and h_json["toys"] is True
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/usage", timeout=2.0) as resp:
                u_json = json.loads(resp.read().decode("utf-8"))
                assert u_json["total_conversations"] == 2
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{port}/toys/../server.py", timeout=2.0)
                raise AssertionError("expected 403/404 for toy path traversal")
            except urllib.error.HTTPError as exc:
                assert exc.code in (403, 404), f"unexpected traversal code {exc.code}"

            # Dyad API self-test (isolated run_dir)
            with tempfile.TemporaryDirectory() as dy_td:
                orig_run_dir = server.run_dir
                server.run_dir = pathlib.Path(dy_td)
                try:
                    with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/dyad", timeout=2.0) as resp:
                        dy_init = json.loads(resp.read().decode("utf-8"))
                        assert dy_init["ok"] is True and dy_init["dyad"]["glide_override"] == "AUTO"
                        assert "pulse" in dy_init and dy_init["pulse"]["ok"] is True
                    trim_req = urllib.request.Request(
                        f"http://127.0.0.1:{port}/api/dyad/trim",
                        data=json.dumps({"glide_override": "STUDIO_16GB", "whisper": "hold lean"}).encode("utf-8"),
                        headers={"Content-Type": "application/json"},
                        method="POST",
                    )
                    with urllib.request.urlopen(trim_req, timeout=2.0) as resp:
                        tr_json = json.loads(resp.read().decode("utf-8"))
                        assert tr_json["ok"] is True and tr_json["changed"] is True
                        assert tr_json["dyad"]["trim_rev"] == 1
                        assert tr_json["dyad"]["whisper"]["status"] == "queued"
                    ev_req = urllib.request.Request(
                        f"http://127.0.0.1:{port}/event",
                        data=json.dumps({
                            "state": "EXECUTING",
                            "tool": "run_command",
                            "task": "dyad-check",
                            "conversation_id": "dyad-c1",
                            "hook_event": "PreInvocation",
                            "context_tokens": 12000,
                        }).encode("utf-8"),
                        headers={"Content-Type": "application/json"},
                        method="POST",
                    )
                    with urllib.request.urlopen(ev_req, timeout=2.0) as resp:
                        ev_json = json.loads(resp.read().decode("utf-8"))
                        assert ev_json["dyad"]["triggered"] is True
                        assert ev_json["dyad"]["whisper_acked"] is True
                        assert "hold lean" in ev_json["dyad"]["inject_text"]
                finally:
                    server.run_dir = orig_run_dir

        print("[server] self-test ok (favicon, throttled chats, agents contract, subagent lifecycle, freshness, complete hold, token_lab, toys, dyad)")
        return 0
    finally:
        discover_local_chats = orig_discover
        if q is not None:
            hub.unsubscribe(q)
        hub.close()
        server.shutdown()
        server.server_close()
        thread.join(timeout=1.0)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if args.self_test:
        return _run_self_test()
    hub = EventHub()
    engine = TokenLabEngine(
        run_dir=RUN_DIR,
        toys_dir=TOYS_DIR,
        upstream_url=args.token_lab_upstream or None,
    )
    env_allowed = os.environ.get("KESTREL_ALLOWED_HOSTS", "")
    allowed_hosts = normalize_allowed_hosts([env_allowed, *args.allowed_host])
    remote_mode = bool(args.remote) or not is_loopback_host(args.host)
    server = KestrelHTTPServer(
        (args.host, args.port),
        TelemetryHandler,
        hub,
        engine=engine,
        remote_mode=remote_mode,
        allowed_hosts=allowed_hosts,
        run_dir=RUN_DIR,
    )
    shutdown_started = threading.Event()

    def request_shutdown(signum: int, _frame: Any) -> None:
        if shutdown_started.is_set():
            return
        shutdown_started.set()
        hub.close()
        threading.Thread(target=server.shutdown, daemon=True).start()

    signal.signal(signal.SIGINT, request_shutdown)
    signal.signal(signal.SIGTERM, request_shutdown)

    server.write_pid_file()
    url = f"http://{args.host}:{args.port}"
    mode_tag = "remote=on" if server.remote_mode else "remote=off"
    print(
        f"[project-kestrel] listening on {url} ({mode_tag}, SSE: /stream, POST: /event, /pin, /api/push, /api/prefs, GET: /pair, /chats, /health, /api/glance, /api/models, /api/usage, /api/quota, /api/toys, /api/dyad)",
        flush=True,
    )

    try:
        server.serve_forever(poll_interval=0.25)
    except KeyboardInterrupt:
        hub.close()
    finally:
        hub.close()
        server.server_close()
        print("[project-kestrel] server stopped cleanly", flush=True)

    return 0


if __name__ == "__main__":
    sys.exit(main())
