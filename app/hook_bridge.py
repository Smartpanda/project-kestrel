#!/usr/bin/env python3
"""Antigravity hook bridge -> Project Kestrel local HTTP telemetry server.

Reads a hook event JSON object from stdin, pushes a compact normalized event to
$KESTREL_HYPE_URL/event (default http://127.0.0.1:4242/event) with a 150ms
timeout, and ALWAYS exits 0 printing exact valid protojson for the hook event.
Stdlib-only; never raises or writes tracebacks to stdout.
"""

from __future__ import annotations

import contextlib
import datetime
import errno
try:
    import fcntl as _fcntl
except ImportError:
    _fcntl = None

try:
    import msvcrt as _msvcrt
except ImportError:
    _msvcrt = None
import json
import math
import os
import pathlib
import re
import sqlite3
import sys
import tempfile
import time
import urllib.error
import urllib.request
from typing import Any

SCRIPT_DIR = pathlib.Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from adapters.antigravity import ANTIGRAVITY_ROOTS  # noqa: E402
from security import read_existing_token  # noqa: E402

_CATALOG_ERR: Exception | None = None
try:
    import model_catalog as _mc  # noqa: E402
except Exception as _exc:
    _mc = None  # type: ignore[assignment]
    _CATALOG_ERR = _exc
    sys.stderr.write(f"[hook_bridge] model catalog unavailable: {_exc}\n")

RUN_DIR = pathlib.Path(os.environ.get("KESTREL_RUN_DIR", "").strip() or (SCRIPT_DIR / ".run")).expanduser()
HOOK_TOKENS_PATH = RUN_DIR / "hook_tokens.json"
HOOK_TOKENS_LOCK = RUN_DIR / "hook_tokens.lock"
TITLE_CACHE_PATH = RUN_DIR / "title_cache.json"

_BOOT_MONO = time.monotonic()

DEFAULT_URL = "http://127.0.0.1:4242"
HOOK_WALL_BUDGET_S = 0.125
HTTP_TIMEOUT_S = 0.055
HEAD_READ_BYTES = 8 * 1024
TAIL_READ_BYTES = 256 * 1024
TITLE_CACHE_TTL_S = 30.0
MAX_TRACKED_TOKEN_CONVS = 64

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
_ANSI_OSC_RE = re.compile(r"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)")
_ANSI_CSI_RE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
_ANSI_FE_RE = re.compile(r"\x1b[@-Z\\^_]")
_CTRL_NON_WS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]|\x1b")
_WS_RE = re.compile(r"\s+")


def _remaining_budget_s(floor_s: float = 0.005) -> float:
    return max(floor_s, HOOK_WALL_BUDGET_S - (time.monotonic() - _BOOT_MONO))


def _protojson_allow(event_name: str) -> dict[str, Any]:
    """Exact no-op allow protojson verified against Antigravity hook contract."""
    if event_name in ("PreToolUse", "Stop"):
        return {"decision": "allow"}
    return {}


try:
    import dyad as _dyad
except Exception:
    _dyad = None


def _build_hook_output(event_name: str, inject_text: str = "") -> dict[str, Any]:
    if inject_text and event_name in ("SessionStart", "PreInvocation"):
        return {"injectSteps": [{"systemMessage": {"systemMessage": inject_text}}]}
    return _protojson_allow(event_name)


def _clean_single_line(text: Any, max_len: int) -> str:
    if not isinstance(text, str) or not text or max_len <= 0:
        return ""
    sanitized = _ANSI_OSC_RE.sub("", text)
    sanitized = _ANSI_CSI_RE.sub("", sanitized)
    sanitized = _ANSI_FE_RE.sub("", sanitized)
    sanitized = _CTRL_NON_WS_RE.sub("", sanitized)
    m = _USER_REQUEST_RE.search(sanitized)
    if m and m.group(1).strip():
        sanitized = m.group(1)
    cleaned = _TAG_STRIP_RE.sub(" ", sanitized)
    cleaned = _WS_RE.sub(" ", cleaned).strip()
    if len(cleaned) <= max_len:
        return cleaned
    if max_len == 1:
        return cleaned[:1]
    return cleaned[: max_len - 1].rstrip() + "…"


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


def _inspect_transcript_full(
    transcript_path: str, now_s: float | None = None
) -> tuple[bool, int | None, dict[str, dict[str, Any]] | None]:
    """Fast head+tail peek returning (is_subagent, latest_context_tokens, active_bg_code_tasks)."""
    if not transcript_path:
        return False, None, None
    tp = pathlib.Path(transcript_path)
    if not tp.is_file():
        return False, None, None

    is_subagent = False
    latest_ctx: int | None = None
    active_bg: dict[str, dict[str, Any]] | None = None
    try:
        with tp.open("rb") as fh:
            head = fh.read(HEAD_READ_BYTES).decode("utf-8", errors="replace")
            first_is_user: bool | None = None
            for raw_line in head.splitlines():
                line = raw_line.strip()
                if not line:
                    continue
                first = json.loads(line)
                if isinstance(first, dict):
                    first_is_user = first.get("type") == "USER_INPUT"
                break
            if first_is_user is False:
                is_subagent = True

            fh.seek(0, os.SEEK_END)
            size = fh.tell()
            offset = max(0, size - TAIL_READ_BYTES)
            fh.seek(offset, os.SEEK_SET)
            raw_tail = fh.read()

        if offset > 0:
            raw_tail = raw_tail.split(b"\n", 1)[1] if b"\n" in raw_tail else b""
        tail_text = raw_tail.decode("utf-8", errors="replace")

        if not is_subagent and first_is_user is True and _tail_has_forked_swarm(tail_text):
            is_subagent = True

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
        active_bg = _scan_bg_code_tasks(tail_text, now_s=now_s)
    except (OSError, json.JSONDecodeError, ValueError):
        return is_subagent, latest_ctx, active_bg
    return is_subagent, latest_ctx, active_bg


def _inspect_transcript(transcript_path: str) -> tuple[bool, int | None]:
    """Fast head+tail peek returning (is_subagent, latest_context_tokens)."""
    is_subagent, latest_ctx, _ = _inspect_transcript_full(transcript_path)
    return is_subagent, latest_ctx


def _atomic_write_json(path: pathlib.Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, separators=(",", ":"))
        os.replace(tmp_name, path)
    except OSError:
        with contextlib.suppress(OSError):
            os.unlink(tmp_name)


BG_TASK_TTL_S = 150.0
CODE_EXEC_TOOLS = frozenset(
    {
        "run_command",
        "run_workflow",
        "bash",
        "shell",
        "run_shell_command",
        "exec_command",
        "execute_command",
        "write_stdin",
        "container.exec",
    }
)
_BG_TASK_START_RE = re.compile(
    r"Tool is running as a background task with task id:\s*([^\s\"'<>]+)"
)
_BG_TASK_DESC_RE = re.compile(r"Task Description:\s*([^\n\r]+)")
_BG_TASK_DONE_RE = re.compile(
    r"Task id\s+\"([^\s\"']+)\"\s+(?:finished|failed|completed|was killed|terminated|canceled|cancelled)",
    re.IGNORECASE,
)
_BG_TASK_SENDER_RE = re.compile(r"sender=([^\s\"'<>]+/task-\d+)")
_BG_TASK_FINISH_HINT_RE = re.compile(
    r"\b(?:finished|exited|completed|failed|killed|terminated|canceled|cancelled)\b",
    re.IGNORECASE,
)
_DELEGATION_TOOLS = frozenset({"invoke_subagent", "run_workflow"})
_DELEGATION_SETUP_TOOLS = frozenset({"schedule", "update_focus", "update_steps"})
_PLAN_HANDOFF_TOOLS = frozenset({"exit_plan_mode", "enter_plan_mode"})


def _parse_iso_ts_s(raw_ts: Any) -> float:
    if not isinstance(raw_ts, str):
        return 0.0
    s = raw_ts.strip()
    if not s:
        return 0.0
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.datetime.fromisoformat(s)
    except ValueError:
        return 0.0
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=datetime.timezone.utc)
    return dt.timestamp()


def _unquote_arg_value(val: Any) -> Any:
    if isinstance(val, str):
        s = val.strip()
        if len(s) >= 2 and s[0] == '"' and s[-1] == '"':
            with contextlib.suppress(json.JSONDecodeError, ValueError):
                return json.loads(s)
        return s
    return val


def _normalize_tool_args(args: Any) -> dict[str, Any]:
    parsed = _parse_tool_args(args)
    if not parsed:
        return {}
    return {str(k): _unquote_arg_value(v) for k, v in parsed.items()}


def _is_code_exec_tool(tool_name: str, args: dict[str, Any] | None = None) -> bool:
    norm = str(tool_name or "").strip().lower()
    if norm in CODE_EXEC_TOOLS:
        return True
    if norm == "manage_task" and isinstance(args, dict):
        action = str(args.get("Action") or args.get("action") or "").strip().lower()
        return action == "send_input"
    return False


def _format_code_exec_task(tool_name: str, args: dict[str, Any]) -> str:
    for key in ("toolSummary", "summary"):
        val = args.get(key)
        if isinstance(val, str) and val.strip():
            return _clean_single_line(val, 140)
    for key in ("CommandLine", "command", "chars", "input"):
        val = args.get(key)
        if isinstance(val, str) and val.strip():
            return _clean_single_line(val, 140)
    return _clean_single_line(tool_name, 140)


def _remove_bg_task_id(active_bg: dict[str, dict[str, Any]], task_id: str) -> None:
    tid = str(task_id or "").strip()
    if not tid:
        return
    if tid in active_bg:
        del active_bg[tid]
        return
    suffix = tid if tid.startswith("/") else f"/{tid}"
    for key in list(active_bg.keys()):
        if key.endswith(suffix):
            del active_bg[key]


def _scan_bg_code_tasks(
    tail_text: str, now_s: float | None = None
) -> dict[str, dict[str, Any]]:
    """Scan JSONL transcript tail for active background CODE_EXEC_TOOLS tasks.

    Excludes non-code background tasks such as `schedule` timers by matching each
    GENERIC status=RUNNING task line to its originating PLANNER_RESPONSE tool call.
    """
    eff_now = float(now_s if now_s is not None else time.time())
    active_bg: dict[str, dict[str, Any]] = {}
    last_planner_step: int | None = None
    last_planner_calls: list[tuple[str, dict[str, Any], str]] = []
    planner_call_cursor = 0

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

        etype = str(entry.get("type") or "")
        content = entry.get("content") if isinstance(entry.get("content"), str) else ""
        entry_ts_s = _parse_iso_ts_s(entry.get("created_at"))
        step_idx_raw = entry.get("step_index")
        step_idx = (
            int(step_idx_raw)
            if isinstance(step_idx_raw, int) and not isinstance(step_idx_raw, bool)
            else None
        )

        if etype == "PLANNER_RESPONSE":
            last_planner_step = step_idx
            last_planner_calls = []
            planner_call_cursor = 0
            raw_calls = entry.get("tool_calls")
            if isinstance(raw_calls, list):
                for tc in raw_calls:
                    if not isinstance(tc, dict):
                        continue
                    tc_name = str(tc.get("name") or "").strip()
                    if not tc_name and isinstance(tc.get("function"), dict):
                        tc_name = str(tc["function"].get("name") or "").strip()
                    tc_args_raw = tc.get("args")
                    if tc_args_raw is None:
                        tc_args_raw = tc.get("arguments")
                    if tc_args_raw is None and isinstance(tc.get("function"), dict):
                        tc_args_raw = tc["function"].get("arguments")
                    tc_args = _normalize_tool_args(tc_args_raw)
                    tc_norm = tc_name.lower()
                    if tc_norm == "manage_task":
                        action = str(tc_args.get("Action") or tc_args.get("action") or "").strip().lower()
                        if action == "kill":
                            kill_tid = str(tc_args.get("TaskId") or tc_args.get("task_id") or "").strip()
                            _remove_bg_task_id(active_bg, kill_tid)
                    tc_summary = _format_code_exec_task(tc_name, tc_args) if _is_code_exec_tool(tc_norm, tc_args) else ""
                    last_planner_calls.append((tc_norm, tc_args, tc_summary))
        elif etype == "GENERIC":
            status = str(entry.get("status") or "").strip().upper()
            orig_call: tuple[str, dict[str, Any], str] | None = None
            if last_planner_calls:
                if step_idx is not None and last_planner_step is not None:
                    offset = step_idx - last_planner_step - 1
                    if 0 <= offset < len(last_planner_calls):
                        orig_call = last_planner_calls[offset]
                elif 0 <= planner_call_cursor < len(last_planner_calls):
                    orig_call = last_planner_calls[planner_call_cursor]
            planner_call_cursor += 1

            if status == "RUNNING" and content:
                m_start = _BG_TASK_START_RE.search(content)
                if m_start:
                    task_id = m_start.group(1).strip()
                    if orig_call is not None and _is_code_exec_tool(orig_call[0], orig_call[1]):
                        summary = orig_call[2]
                        if not summary or summary.lower() == orig_call[0]:
                            m_desc = _BG_TASK_DESC_RE.search(content)
                            if m_desc:
                                summary = _clean_single_line(m_desc.group(1), 140)
                        active_bg[task_id] = {
                            "tool": orig_call[0][:120],
                            "summary": (summary or orig_call[0])[:280],
                            "ts": entry_ts_s if entry_ts_s > 0 else eff_now,
                        }
            elif content and active_bg:
                low = content.lower()
                if "still running" not in low and (
                    "command exited with code" in low
                    or "killed task" in low
                    or "finished with result" in low
                    or "terminated" in low
                ):
                    for tid in list(active_bg.keys()):
                        short_tid = tid.rsplit("/", 1)[-1]
                        if tid in content or short_tid in content:
                            del active_bg[tid]
        elif etype == "SYSTEM_MESSAGE" and content and active_bg:
            for tid in _BG_TASK_DONE_RE.findall(content):
                _remove_bg_task_id(active_bg, tid)
            low = content.lower()
            is_still_running_only = (
                "still running" in low and not _BG_TASK_FINISH_HINT_RE.search(content)
            )
            if not is_still_running_only:
                for tid in _BG_TASK_SENDER_RE.findall(content):
                    _remove_bg_task_id(active_bg, tid)

    # Prune stale background tasks matching turn_delegated stale-latch TTL.
    fresh: dict[str, dict[str, Any]] = {}
    for tid, meta in active_bg.items():
        ts_val = float(meta.get("ts") or 0.0)
        if ts_val > 0.0 and (eff_now - ts_val) > BG_TASK_TTL_S:
            continue
        fresh[tid] = meta
    if len(fresh) > 16:
        ordered = sorted(fresh.items(), key=lambda kv: float(kv[1].get("ts") or 0.0))
        fresh = dict(ordered[-16:])
    return fresh


def _sanitize_bg_code_tasks(
    raw: Any, now_s: float | None = None
) -> dict[str, dict[str, Any]]:
    if not isinstance(raw, dict):
        return {}
    eff_now = float(now_s if now_s is not None else time.time())
    clean: dict[str, dict[str, Any]] = {}
    for tid, meta in raw.items():
        if not isinstance(tid, str) or not tid.strip() or not isinstance(meta, dict):
            continue
        ts_raw = meta.get("ts", 0.0)
        ts_val = float(ts_raw) if _is_valid_number(ts_raw) and ts_raw >= 0 else 0.0
        if ts_val > 0.0 and (eff_now - ts_val) > BG_TASK_TTL_S:
            continue
        tool = str(meta.get("tool") or "run_command")[:120]
        summary = str(meta.get("summary") or "")[:280]
        clean[tid.strip()[:160]] = {"tool": tool, "summary": summary, "ts": ts_val}
    if len(clean) > 16:
        ordered = sorted(clean.items(), key=lambda kv: float(kv[1].get("ts") or 0.0))
        clean = dict(ordered[-16:])
    return clean


def _latest_bg_code_meta(
    active_bg: dict[str, dict[str, Any]]
) -> tuple[str, str]:
    if not active_bg:
        return "", ""
    _, latest = max(active_bg.items(), key=lambda kv: float(kv[1].get("ts") or 0.0))
    return (
        str(latest.get("tool") or "run_command")[:120],
        str(latest.get("summary") or "Background command running")[:280],
    )


def _lookup_db_meta(conv_id: str, transcript_path: str = "") -> tuple[str, str, int]:
    """Return (title, parent_conversation_id, nesting_depth) from conversation_summaries.db."""
    if not conv_id:
        return "", "", 0
    roots: list[str] = []
    if transcript_path:
        with contextlib.suppress(IndexError):
            tp = pathlib.Path(transcript_path)
            if len(tp.parents) >= 5:
                roots.append(str(tp.parents[4]))
    for r in ANTIGRAVITY_ROOTS:
        if r not in roots:
            roots.append(r)

    for root in roots:
        db_path = os.path.join(root, "conversation_summaries.db")
        if not os.path.isfile(db_path):
            continue
        conn: sqlite3.Connection | None = None
        try:
            conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=0.2)
            cols = {
                str(r[1])
                for r in conn.execute("PRAGMA table_info(conversation_summaries)").fetchall()
                if len(r) >= 2
            }
            has_parent = "parent_conversation_id" in cols
            has_depth = "nesting_depth" in cols
            sel_cols = ["title"]
            if has_parent:
                sel_cols.append("parent_conversation_id")
            if has_depth:
                sel_cols.append("nesting_depth")
            row = conn.execute(
                f"SELECT {', '.join(sel_cols)} FROM conversation_summaries "
                "WHERE conversation_id = ? LIMIT 1",
                (conv_id,),
            ).fetchone()
            if row:
                title = row[0].strip()[:140] if isinstance(row[0], str) and row[0].strip() else ""
                idx = 1
                parent_id = ""
                if has_parent:
                    raw_p = row[idx]
                    parent_id = raw_p.strip()[:120] if isinstance(raw_p, str) and raw_p.strip() else ""
                    idx += 1
                nesting_depth = 0
                if has_depth:
                    raw_d = row[idx]
                    if not isinstance(raw_d, bool) and isinstance(raw_d, (int, float)) and math.isfinite(raw_d):
                        nesting_depth = max(0, int(raw_d))
                if title or parent_id or nesting_depth > 0:
                    return title, parent_id, nesting_depth
        except (OSError, sqlite3.Error):
            continue
        finally:
            if conn is not None:
                with contextlib.suppress(sqlite3.Error):
                    conn.close()
    return "", "", 0


def _lookup_db_title(conv_id: str, transcript_path: str = "") -> str:
    title, _, _ = _lookup_db_meta(conv_id, transcript_path)
    return title


def _is_valid_number(val: Any) -> bool:
    return (
        not isinstance(val, bool)
        and isinstance(val, (int, float))
        and math.isfinite(val)
    )


def _sanitize_title_cache(loaded: Any) -> tuple[dict[str, dict[str, Any]], bool]:
    if not isinstance(loaded, dict):
        return {}, True
    clean: dict[str, dict[str, Any]] = {}
    corrupted = False
    for k, v in loaded.items():
        if not isinstance(k, str) or not k or not isinstance(v, dict):
            corrupted = True
            continue
        title = v.get("title")
        ts = v.get("ts")
        if (
            isinstance(title, str)
            and title.strip()
            and _is_valid_number(ts)
            and ts >= 0
        ):
            clean[k] = {"title": title.strip()[:140], "ts": float(ts)}
        else:
            corrupted = True
    return clean, corrupted


def _sanitize_token_store(loaded: Any) -> tuple[dict[str, dict[str, Any]], bool]:
    if not isinstance(loaded, dict):
        return {}, True
    clean: dict[str, dict[str, Any]] = {}
    corrupted = False
    for k, v in loaded.items():
        if not isinstance(k, str) or not k:
            corrupted = True
            continue
        if isinstance(v, dict):
            last_tok = v.get("last_tokens")
            ts = v.get("ts", 0)
            if (
                _is_valid_number(last_tok)
                and last_tok >= 0
                and _is_valid_number(ts)
                and ts >= 0
            ):
                entry: dict[str, Any] = {"last_tokens": int(last_tok), "ts": int(ts)}
                if isinstance(v.get("turn_delegated"), bool):
                    entry["turn_delegated"] = v["turn_delegated"]
                if isinstance(v.get("turn_running_code"), bool):
                    entry["turn_running_code"] = v["turn_running_code"]
                if isinstance(v.get("active_bg_code_tasks"), dict):
                    entry["active_bg_code_tasks"] = _sanitize_bg_code_tasks(v["active_bg_code_tasks"])
                if isinstance(v.get("last_code_tool"), str):
                    entry["last_code_tool"] = v["last_code_tool"][:120]
                if isinstance(v.get("last_code_task"), str):
                    entry["last_code_task"] = v["last_code_task"][:280]
                if isinstance(v.get("turn_plan_handoff"), bool):
                    entry["turn_plan_handoff"] = v["turn_plan_handoff"]
                if isinstance(v.get("last_subagent_tool"), str):
                    entry["last_subagent_tool"] = v["last_subagent_tool"][:120]
                if isinstance(v.get("last_subagent_task"), str):
                    entry["last_subagent_task"] = v["last_subagent_task"][:280]
                if isinstance(v.get("model_name"), str) and v["model_name"].strip():
                    entry["model_name"] = v["model_name"].strip()[:64]
                if isinstance(v.get("is_subagent"), bool):
                    entry["is_subagent"] = v["is_subagent"]
                clean[k] = entry
            else:
                corrupted = True
        elif _is_valid_number(v) and v >= 0:
            clean[k] = {"last_tokens": int(v), "ts": 0}
        else:
            corrupted = True
    return clean, corrupted


def _resolve_chat_title(
    conv_id: str, transcript_path: str, last_user_input: str, db_title: str = ""
) -> str:
    now = time.time()
    cache: dict[str, dict[str, Any]] = {}
    needs_heal = False
    if conv_id:
        if TITLE_CACHE_PATH.exists():
            try:
                raw_text = TITLE_CACHE_PATH.read_text(encoding="utf-8")
                loaded = json.loads(raw_text)
                cache, needs_heal = _sanitize_title_cache(loaded)
            except (OSError, UnicodeError, json.JSONDecodeError, ValueError):
                cache = {}
                needs_heal = not TITLE_CACHE_PATH.is_dir()

        entry = cache.get(conv_id)
        if isinstance(entry, dict):
            cached_title = entry.get("title")
            cached_ts = entry.get("ts", 0)
            if (
                isinstance(cached_title, str)
                and cached_title.strip()
                and _is_valid_number(cached_ts)
                and (now - cached_ts) < TITLE_CACHE_TTL_S
            ):
                if needs_heal:
                    with contextlib.suppress(OSError):
                        _atomic_write_json(TITLE_CACHE_PATH, cache)
                return cached_title.strip()[:140]

        resolved_db_title = db_title or _lookup_db_title(conv_id, transcript_path)
        if resolved_db_title:
            cleaned = _clean_single_line(resolved_db_title, 140)
            if cleaned:
                cache[conv_id] = {"title": cleaned, "ts": now}
                if len(cache) > MAX_TRACKED_TOKEN_CONVS:
                    oldest = sorted(
                        cache.items(),
                        key=lambda kv: float(kv[1]["ts"]),
                    )
                    cache = dict(oldest[-MAX_TRACKED_TOKEN_CONVS:])
                with contextlib.suppress(OSError):
                    _atomic_write_json(TITLE_CACHE_PATH, cache)
                return cleaned

        if needs_heal:
            with contextlib.suppress(OSError):
                _atomic_write_json(TITLE_CACHE_PATH, cache)

    fallback_prompt = _clean_single_line(last_user_input, 64)
    if fallback_prompt:
        return fallback_prompt
    return conv_id[:8] if conv_id else ""


def _read_turn_latch(conv_id: str) -> dict[str, Any]:
    key = conv_id or "default"
    try:
        loaded = json.loads(HOOK_TOKENS_PATH.read_text(encoding="utf-8"))
        store, _ = _sanitize_token_store(loaded)
        entry = store.get(key) or {}
        return _extract_latch(entry)
    except (OSError, UnicodeError, json.JSONDecodeError, ValueError):
        return _extract_latch({})


@contextlib.contextmanager
def _file_lock(fh: Any, timeout_s: float = 0.025):
    """Acquire a deadline-bounded non-blocking advisory lock yielding acquired bool."""
    deadline = time.monotonic() + max(0.0, float(timeout_s))
    backoff = (0.0015, 0.003, 0.005)
    attempt = 0

    if _fcntl is not None:
        acquired = False
        while True:
            try:
                _fcntl.flock(fh.fileno(), _fcntl.LOCK_EX | _fcntl.LOCK_NB)
                acquired = True
                break
            except OSError as exc:
                if exc.errno not in (errno.EACCES, errno.EAGAIN, errno.EWOULDBLOCK):
                    break
                rem = deadline - time.monotonic()
                if rem <= 0.0:
                    break
                step = backoff[min(attempt, len(backoff) - 1)]
                attempt += 1
                time.sleep(min(step, rem))
        try:
            yield acquired
        finally:
            if acquired:
                with contextlib.suppress(OSError):
                    _fcntl.flock(fh.fileno(), _fcntl.LOCK_UN)
    elif _msvcrt is not None:
        acquired = False
        lock_mode = getattr(_msvcrt, "LK_NBLCK", getattr(_msvcrt, "LK_LOCK", 0))
        while True:
            try:
                fh.seek(0)
                _msvcrt.locking(fh.fileno(), lock_mode, 1)
                acquired = True
                break
            except OSError:
                rem = deadline - time.monotonic()
                if rem <= 0.0:
                    break
                step = backoff[min(attempt, len(backoff) - 1)]
                attempt += 1
                time.sleep(min(step, rem))
        try:
            yield acquired
        finally:
            if acquired:
                with contextlib.suppress(OSError):
                    fh.seek(0)
                    _msvcrt.locking(fh.fileno(), _msvcrt.LK_UNLCK, 1)
    else:
        yield True


def _extract_latch(entry: dict[str, Any]) -> dict[str, Any]:
    bg_tasks = _sanitize_bg_code_tasks(entry.get("active_bg_code_tasks"))
    turn_running_code = bool(bg_tasks) if "active_bg_code_tasks" in entry else bool(
        entry.get("turn_running_code", False)
    )
    last_code_tool = str(entry.get("last_code_tool") or "")[:120]
    last_code_task = str(entry.get("last_code_task") or "")[:280]
    if bg_tasks and (not last_code_tool or not last_code_task):
        t_tool, t_task = _latest_bg_code_meta(bg_tasks)
        last_code_tool = last_code_tool or t_tool
        last_code_task = last_code_task or t_task
    return {
        "turn_delegated": bool(entry.get("turn_delegated", False)),
        "turn_running_code": turn_running_code,
        "active_bg_code_tasks": bg_tasks,
        "last_code_tool": last_code_tool,
        "last_code_task": last_code_task,
        "turn_plan_handoff": bool(entry.get("turn_plan_handoff", False)),
        "last_subagent_tool": str(entry.get("last_subagent_tool") or "")[:120],
        "last_subagent_task": str(entry.get("last_subagent_task") or "")[:280],
        "model_name": str(entry.get("model_name") or "")[:64],
    }


def _update_turn_store(
    conv_id: str,
    context_tokens: int | None,
    latch_updates: dict[str, Any] | None = None,
    *,
    lock_timeout_s: float = 0.025,
) -> tuple[int, dict[str, Any]]:
    """Atomically update last_tokens and per-conversation turn latch; return (delta, latch)."""
    key = conv_id or "default"
    lock_fh = None
    default_latch = _extract_latch({})
    try:
        RUN_DIR.mkdir(parents=True, exist_ok=True)
        lock_fh = open(HOOK_TOKENS_LOCK, "a+", encoding="utf-8")
        with _file_lock(lock_fh, timeout_s=lock_timeout_s) as acquired:
            store: dict[str, dict[str, Any]] = {}
            try:
                loaded = json.loads(HOOK_TOKENS_PATH.read_text(encoding="utf-8"))
                store, _ = _sanitize_token_store(loaded)
            except (OSError, UnicodeError, json.JSONDecodeError, ValueError):
                store = {}

            prev_entry = dict(store.get(key) or {})
            prev_tokens = int(prev_entry.get("last_tokens", 0))
            if context_tokens is not None:
                safe_ctx = max(0, int(context_tokens))
                delta = max(0, safe_ctx - prev_tokens)
                prev_entry["last_tokens"] = safe_ctx
            else:
                delta = 0
                prev_entry["last_tokens"] = prev_tokens

            if not acquired:
                return delta, _extract_latch(prev_entry)

            prev_entry["ts"] = int(time.time())

            if latch_updates:
                for lk in ("turn_delegated", "turn_running_code", "turn_plan_handoff", "is_subagent"):
                    if lk in latch_updates:
                        prev_entry[lk] = bool(latch_updates[lk])
                for lk, lim in (
                    ("last_subagent_tool", 120),
                    ("last_subagent_task", 280),
                    ("last_code_tool", 120),
                    ("last_code_task", 280),
                ):
                    if lk in latch_updates:
                        prev_entry[lk] = str(latch_updates[lk] or "")[:lim]
                if "kill_bg_task_id" in latch_updates:
                    cur_bg = _sanitize_bg_code_tasks(prev_entry.get("active_bg_code_tasks"))
                    _remove_bg_task_id(cur_bg, str(latch_updates["kill_bg_task_id"] or ""))
                    prev_entry["active_bg_code_tasks"] = cur_bg
                    prev_entry["turn_running_code"] = bool(cur_bg)
                    if cur_bg:
                        c_tool, c_task = _latest_bg_code_meta(cur_bg)
                        prev_entry["last_code_tool"] = c_tool
                        prev_entry["last_code_task"] = c_task
                    else:
                        prev_entry["last_code_tool"] = ""
                        prev_entry["last_code_task"] = ""
                if "active_bg_code_tasks" in latch_updates:
                    clean_bg = _sanitize_bg_code_tasks(latch_updates["active_bg_code_tasks"])
                    prev_entry["active_bg_code_tasks"] = clean_bg
                    prev_entry["turn_running_code"] = bool(clean_bg)
                    if clean_bg:
                        c_tool, c_task = _latest_bg_code_meta(clean_bg)
                        prev_entry["last_code_tool"] = c_tool
                        prev_entry["last_code_task"] = c_task
                    else:
                        prev_entry["last_code_tool"] = ""
                        prev_entry["last_code_task"] = ""
                if "model_name" in latch_updates:
                    cleaned_model = str(latch_updates["model_name"] or "").strip()[:64]
                    if cleaned_model:
                        prev_entry["model_name"] = cleaned_model

            store[key] = prev_entry

            if len(store) > MAX_TRACKED_TOKEN_CONVS:
                ordered = sorted(
                    store.items(),
                    key=lambda kv: int(kv[1].get("ts", 0)),
                )
                store = dict(ordered[-MAX_TRACKED_TOKEN_CONVS:])

            _atomic_write_json(HOOK_TOKENS_PATH, store)
            return delta, _extract_latch(prev_entry)
    except OSError:
        return 0, default_latch
    finally:
        if lock_fh is not None:
            with contextlib.suppress(OSError):
                lock_fh.close()


def _compute_token_delta(conv_id: str, context_tokens: int) -> int:
    """Persist per-conversation last_tokens atomically; return non-negative delta."""
    delta, _ = _update_turn_store(conv_id, context_tokens, None)
    return delta


def _parse_tool_args(args: Any) -> dict[str, Any]:
    if isinstance(args, str):
        with contextlib.suppress(json.JSONDecodeError, ValueError):
            args = json.loads(args)
    return args if isinstance(args, dict) else {}


def _is_delegation_tool(tool_name: str, args: dict[str, Any]) -> bool:
    if tool_name in _DELEGATION_TOOLS or tool_name == "send_message":
        return True
    if tool_name == "swarm":
        return str(args.get("action") or "").strip().lower() == "add"
    return False


def _format_delegation_task(tool_name: str, args: dict[str, Any]) -> str:
    if tool_name == "invoke_subagent":
        tname = _clean_single_line(args.get("TypeName") or args.get("typeName") or args.get("type") or "", 40)
        role = _clean_single_line(args.get("Role") or args.get("role") or "", 64)
        prompt = _clean_single_line(args.get("Prompt") or args.get("prompt") or "", 140)
        head = f"[{tname}] {role}".strip() if tname else role
        if head and prompt:
            return _clean_single_line(f"{head} — {prompt}", 180)
        return head or prompt or "invoke_subagent"
    if tool_name == "send_message":
        msg = _clean_single_line(args.get("Message") or args.get("message") or "", 150)
        return _clean_single_line(f"Resume subagent -> {msg}" if msg else "Resume subagent", 180)
    if tool_name == "swarm":
        name = _clean_single_line(args.get("name") or args.get("Name") or "worker", 40)
        brief = _clean_single_line(args.get("brief") or args.get("task") or args.get("prompt") or "", 130)
        return _clean_single_line(f"[swarm] {name} — {brief}" if brief else f"[swarm] {name}", 180)
    if tool_name == "run_workflow":
        wf = _clean_single_line(args.get("workflow") or args.get("name") or args.get("description") or "", 140)
        return _clean_single_line(f"[workflow] {wf}" if wf else "[workflow] running", 180)
    return _extract_tool_task(tool_name, args)


def _extract_tool_task(tool_name: str, args: Any) -> str:
    if isinstance(args, str):
        with contextlib.suppress(json.JSONDecodeError, ValueError):
            args = json.loads(args)
    if not isinstance(args, dict):
        return _clean_single_line(tool_name, 140)

    for key in ("toolSummary", "summary"):
        val = args.get(key)
        if isinstance(val, str) and val.strip():
            return _clean_single_line(val, 140)

    for key in ("Path", "path", "TargetFile", "file_path"):
        val = args.get(key)
        if isinstance(val, str) and val.strip():
            base = os.path.basename(val.strip().rstrip("/"))
            if base:
                return _clean_single_line(base, 140)

    for key in ("Role", "role"):
        val = args.get(key)
        if isinstance(val, str) and val.strip():
            return _clean_single_line(val, 140)

    for key in ("CommandLine", "command", "query", "Query", "Message"):
        val = args.get(key)
        if isinstance(val, str) and val.strip():
            return _clean_single_line(val, 140)

    return _clean_single_line(tool_name, 140)


def classify_model_tier(model_name: str, fallback: str = "") -> str:
    """Map model string case-insensitively to the Project Kestrel model catalog."""
    if _mc is None:
        return fallback
    return _mc.classify(model_name, fallback=fallback, preserve_empty_fallback=True)


def build_event_payload(
    hook_payload: dict[str, Any],
    *,
    is_subagent: bool,
    chat_title: str,
    context_tokens: int,
    token_delta: int,
    parent_conversation_id: str = "",
    turn_latch: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """Map an Antigravity hook JSON payload to a Project Kestrel POST /event payload."""
    event_name = str(hook_payload.get("hookEventName") or "").strip()
    conv_id = str(hook_payload.get("conversationId") or "").strip()[:120]
    last_user_input = _clean_single_line(hook_payload.get("lastUserInput") or "", 180)
    term_reason = str(hook_payload.get("terminationReason") or "").strip().upper()
    error = hook_payload.get("error")
    tool_call = hook_payload.get("toolCall")
    if not isinstance(tool_call, dict):
        tool_call = {}
    tool_name = str(tool_call.get("name") or "").strip()[:120]
    tool_args = tool_call.get("args")
    if tool_args is None:
        tool_args = tool_call.get("arguments")
    parsed_args = _parse_tool_args(tool_args)
    latch = turn_latch or {}
    model_name = (
        str(hook_payload.get("modelName") or hook_payload.get("model") or "").strip()
        or str(latch.get("model_name") or "").strip()
    )[:64]
    turn_delegated = bool(latch.get("turn_delegated", False))
    turn_running_code = bool(latch.get("turn_running_code", False))
    turn_plan_handoff = bool(latch.get("turn_plan_handoff", False))
    last_sub_tool = str(latch.get("last_subagent_tool") or "")[:120]
    last_sub_task = str(latch.get("last_subagent_task") or "")[:280]
    last_code_tool = str(latch.get("last_code_tool") or "")[:120]
    last_code_task = str(latch.get("last_code_task") or "")[:280]
    sub_spawn: dict[str, Any] | None = None

    if event_name == "SessionStart":
        state = "IDLE"
        tool = "session_start"
        task = chat_title or "Session initialized"
    elif event_name == "PreInvocation":
        state = "THINKING"
        tool = (model_name or "planner")[:48]
        task = last_user_input or chat_title or "Synthesizing response"
    elif event_name == "PreToolUse":
        tool = tool_name or "tool"
        if _is_delegation_tool(tool, parsed_args):
            state = "SUBAGENT"
            task = _format_delegation_task(tool, parsed_args) or tool
            is_swarm_add = (
                tool == "swarm"
                and str(parsed_args.get("action") or "").strip().lower() == "add"
            )
            if tool == "invoke_subagent" or is_swarm_add:
                spawn_role = _clean_single_line(
                    parsed_args.get("Role")
                    or parsed_args.get("role")
                    or parsed_args.get("name")
                    or parsed_args.get("Name")
                    or "",
                    48,
                )
                spawn_type = _clean_single_line(
                    parsed_args.get("TypeName")
                    or parsed_args.get("typeName")
                    or parsed_args.get("type_name")
                    or parsed_args.get("type")
                    or "",
                    32,
                )
                spawn_model = _clean_single_line(
                    parsed_args.get("Model") or parsed_args.get("model") or "",
                    48,
                )
                spawn_count = 1
                if is_swarm_add:
                    raw_tasks = parsed_args.get("tasks")
                    raw_n = parsed_args.get("n")
                    if isinstance(raw_tasks, list) and raw_tasks:
                        spawn_count = max(1, len(raw_tasks))
                    elif (
                        not isinstance(raw_n, bool)
                        and isinstance(raw_n, (int, float))
                        and math.isfinite(raw_n)
                    ):
                        spawn_count = max(1, int(raw_n))
                sub_spawn = {
                    "role": spawn_role,
                    "type": spawn_type,
                    "model": spawn_model,
                    "tier": classify_model_tier(spawn_model) or "HELIUM",
                    "count": min(8, spawn_count),
                }
        elif tool in _DELEGATION_SETUP_TOOLS and turn_delegated:
            state = "SUBAGENT"
            tool = last_sub_tool or tool
            task = last_sub_task or _extract_tool_task(tool_name, parsed_args) or "Subagent active"
        elif _is_code_exec_tool(tool, parsed_args):
            state = "RUNNING"
            task = _format_code_exec_task(tool, parsed_args) or tool
        else:
            state = "EXECUTING"
            task = _extract_tool_task(tool, parsed_args) or tool
    elif event_name == "Stop":
        if error or term_reason == "ERROR":
            state = "IDLE"
            tool = "turn_complete"
            task = chat_title or last_user_input or "Turn error"
        elif turn_plan_handoff:
            state = "THINKING"
            tool = "plan_handoff"
            task = "Handing off plan phase"
        elif turn_running_code:
            state = "RUNNING"
            tool = last_code_tool or "run_command"
            task = last_code_task or "Background command running"
        elif turn_delegated:
            state = "SUBAGENT"
            tool = last_sub_tool or "invoke_subagent"
            task = last_sub_task or "Subagent active — awaiting report"
        else:
            state = "COMPLETE"
            tool = "turn_complete"
            task = chat_title or last_user_input or "Turn complete"
    elif event_name == "PostToolUse":
        if not error:
            return None
        state = "IDLE"
        tool = (tool_name or "tool_error")[:120]
        err_text = error if isinstance(error, str) else json.dumps(error, default=str)
        task = _clean_single_line(err_text, 180) or "Tool error"
    else:
        return None

    tier = classify_model_tier(model_name)
    lock_limit = _mc.lock_for(tier or "OTHER", is_subagent=False) if _mc is not None else 1
    safe_ctx = max(0, int(context_tokens))
    quota_pct = round(min(100.0, (safe_ctx / lock_limit) * 100.0), 1)

    out: dict[str, Any] = {
        "state": state,
        "tool": tool[:120],
        "task": task[:280],
        "tokens": max(0, int(token_delta)),
        "quota_pct": quota_pct,
        "conversation_id": conv_id,
        "chat_title": (chat_title or "")[:140],
        "is_subagent": bool(is_subagent),
        "context_tokens": safe_ctx,
        "hook_event": event_name,
    }
    if model_name:
        out["model"] = model_name
        out["tier"] = classify_model_tier(model_name)
    if sub_spawn is not None:
        out["sub_spawn"] = sub_spawn
    clean_parent = str(parent_conversation_id or "").strip()[:120]
    if clean_parent:
        out["parent_conversation_id"] = clean_parent
    return out


def _post_event(event_payload: dict[str, Any]) -> dict[str, Any] | None:
    rem = _remaining_budget_s(0.0)
    if rem <= 0.020:
        return None
    req_timeout = min(HTTP_TIMEOUT_S, max(0.010, rem - 0.015))
    base_url = os.environ.get("KESTREL_HYPE_URL", DEFAULT_URL).rstrip("/")
    url = f"{base_url}/event"
    body = json.dumps(event_payload, separators=(",", ":")).encode("utf-8")
    headers = {"Content-Type": "application/json"}
    try:
        token = read_existing_token(RUN_DIR)
        if token:
            headers["Authorization"] = f"Bearer {token}"
    except Exception:
        pass
    req = urllib.request.Request(
        url,
        data=body,
        headers=headers,
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=req_timeout) as resp:
            raw = resp.read(8192)
            parsed = json.loads(raw.decode("utf-8"))
            return parsed if isinstance(parsed, dict) else None
    except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError, ValueError):
        return None


def _run_self_test() -> int:
    required_keys = {
        "state",
        "tool",
        "task",
        "tokens",
        "quota_pct",
        "conversation_id",
        "chat_title",
        "is_subagent",
        "context_tokens",
        "hook_event",
    }
    cases = [
        (
            "SessionStart",
            {"hookEventName": "SessionStart", "conversationId": "abc12345-0000", "modelName": "gemini-2.5"},
            "IDLE",
            {},
        ),
        (
            "PreInvocation",
            {
                "hookEventName": "PreInvocation",
                "conversationId": "abc12345-0000",
                "modelName": "hydrogen-pro",
                "lastUserInput": "<USER_REQUEST>Build live HUD</USER_REQUEST>",
            },
            "THINKING",
            {},
        ),
        (
            "PreToolUse",
            {
                "hookEventName": "PreToolUse",
                "conversationId": "abc12345-0000",
                "modelName": "hydrogen-pro",
                "toolCall": {"name": "read_file", "args": {"Path": "/tmp/server.py"}},
            },
            "EXECUTING",
            {"decision": "allow"},
        ),
        (
            "PostToolUse_ok",
            {"hookEventName": "PostToolUse", "conversationId": "abc12345-0000"},
            None,
            {},
        ),
        (
            "PostToolUse_err",
            {
                "hookEventName": "PostToolUse",
                "conversationId": "abc12345-0000",
                "toolCall": {"name": "run_command"},
                "error": "exit 1",
            },
            "IDLE",
            {},
        ),
        (
            "Stop_ok",
            {
                "hookEventName": "Stop",
                "conversationId": "abc12345-0000",
                "terminationReason": "COMPLETE",
            },
            "COMPLETE",
            {"decision": "allow"},
        ),
        (
            "Stop_err",
            {
                "hookEventName": "Stop",
                "conversationId": "abc12345-0000",
                "terminationReason": "ERROR",
            },
            "IDLE",
            {"decision": "allow"},
        ),
    ]

    for label, raw, expected_state, expected_allow in cases:
        allow_out = _protojson_allow(str(raw.get("hookEventName") or ""))
        assert allow_out == expected_allow, f"{label}: allow {allow_out} != {expected_allow}"
        ev = build_event_payload(
            raw,
            is_subagent=False,
            chat_title="Test Chat",
            context_tokens=60_000,
            token_delta=1_200,
        )
        if expected_state is None:
            assert ev is None, f"{label}: expected None, got {ev}"
            continue
        assert ev is not None, f"{label}: expected event dict"
        assert required_keys.issubset(set(ev.keys())), f"{label}: missing keys {required_keys - set(ev.keys())}"
        assert set(ev.keys()).issubset(required_keys | {"model", "tier", "sub_spawn", "parent_conversation_id"}), (
            f"{label}: unexpected keys {set(ev.keys()) - required_keys}"
        )
        assert ev["state"] == expected_state, f"{label}: state {ev['state']} != {expected_state}"
        assert 0.0 <= ev["quota_pct"] <= 100.0, f"{label}: quota out of bounds"
        if "hydrogen" in str(raw.get("modelName", "")).lower():
            assert ev["quota_pct"] == 50.0, f"{label}: hydrogen quota {ev['quota_pct']} != 50.0"

    assert _clean_single_line("<USER_REQUEST>  a\n\nb  </USER_REQUEST>", 40) == "a b"

    # Tier classification across all 9 Project Kestrel contract tiers + empty fallback
    tier_cases = (
        ("Gemini Carbon (High)", "CARBON"),
        ("Neon Pro", "NEON"),
        ("Gemini Helium", "HELIUM"),
        ("hydrogen-pro", "HYDROGEN"),
        ("gemini-argon-preview", "ARGON"),
        ("claude-opus-4", "CLAUDE"),
        ("claude-sonnet-4", "CLAUDE"),
        ("claude-haiku-4", "CLAUDE"),
        ("gemini-2.5-flash", "FLASH"),
        ("ollama/qwen2.5-coder:7b", "LOCAL"),
        ("mlx-llama-3", "LOCAL"),
        ("mystery-model-x", "OTHER"),
        ("", ""),
    )
    for model_in, expected_tier in tier_cases:
        got = classify_model_tier(model_in)
        assert got == expected_tier, f"tier {model_in!r}: {got!r} != {expected_tier!r}"
    assert classify_model_tier("", "HELIUM") == "HELIUM"

    global RUN_DIR, HOOK_TOKENS_PATH, HOOK_TOKENS_LOCK, TITLE_CACHE_PATH
    orig_paths = (RUN_DIR, HOOK_TOKENS_PATH, HOOK_TOKENS_LOCK, TITLE_CACHE_PATH)
    try:
        with tempfile.TemporaryDirectory() as td:
            tmp_dir = pathlib.Path(td)
            RUN_DIR = tmp_dir
            HOOK_TOKENS_PATH = tmp_dir / "hook_tokens.json"
            HOOK_TOKENS_LOCK = tmp_dir / "hook_tokens.lock"
            TITLE_CACHE_PATH = tmp_dir / "title_cache.json"

            mixed_tokens = {
                f"c-{i}": {"last_tokens": i, "ts": 100 + i}
                for i in range(MAX_TRACKED_TOKEN_CONVS + 4)
            }
            mixed_tokens["bad"] = {"last_tokens": "oops", "ts": None}
            mixed_tokens["bool"] = {"last_tokens": True, "ts": 999}
            mixed_tokens["inf"] = {"last_tokens": 1e999, "ts": "str"}
            mixed_tokens_bytes = json.dumps(mixed_tokens).encode("utf-8")

            for raw_bytes in (
                b"{corrupt",
                b"\xff\xfe\x00",
                b"[1,2,3]",
                mixed_tokens_bytes,
            ):
                HOOK_TOKENS_PATH.write_bytes(raw_bytes)
                delta = _compute_token_delta("self-test-conv", 500)
                assert delta == 500, f"corrupt tokens delta {delta} != 500"
                healed = json.loads(HOOK_TOKENS_PATH.read_text(encoding="utf-8"))
                assert isinstance(healed, dict), "healed hook_tokens must be dict"
                assert len(healed) <= MAX_TRACKED_TOKEN_CONVS, "healed hook_tokens exceeded cap"
                assert healed["self-test-conv"]["last_tokens"] == 500

            mixed_titles = {
                f"t-{i}": {"title": f"Chat {i}", "ts": 100 + i}
                for i in range(MAX_TRACKED_TOKEN_CONVS + 4)
            }
            mixed_titles["bad_ts"] = {"title": "Broken", "ts": "oops"}
            mixed_titles["bad_bool"] = {"title": "Bool", "ts": True}
            mixed_titles["bad_inf"] = {"title": "Inf", "ts": 1e999}
            mixed_titles_bytes = json.dumps(mixed_titles).encode("utf-8")

            for raw_bytes in (
                b"{corrupt",
                b"\xff\xfe\x00",
                b"[1,2,3]",
                mixed_titles_bytes,
            ):
                TITLE_CACHE_PATH.write_bytes(raw_bytes)
                title = _resolve_chat_title(
                    "__selftest_nonexistent_conv__",
                    "",
                    "<USER_REQUEST>Fallback Prompt</USER_REQUEST>",
                )
                assert title == "Fallback Prompt", f"unexpected fallback title: {title!r}"
                healed_t = json.loads(TITLE_CACHE_PATH.read_text(encoding="utf-8"))
                assert isinstance(healed_t, dict), "healed title_cache must be dict"
                assert "bad_ts" not in healed_t and "bad_bool" not in healed_t and "bad_inf" not in healed_t

            # Subagent delegation turn-latch lifecycle + model persistence + sub_spawn
            cid = "latch-test-conv"
            HOOK_TOKENS_PATH.write_text("{}", encoding="utf-8")
            _, latch_model = _update_turn_store(cid, 9_000, {"model_name": "Gemini Carbon (High)"})
            assert latch_model["model_name"] == "Gemini Carbon (High)"
            _, latch = _update_turn_store(
                cid, 10_000,
                {"turn_delegated": True, "last_subagent_tool": "invoke_subagent", "last_subagent_task": "[runner] Check — verify"},
            )
            assert latch["model_name"] == "Gemini Carbon (High)", "model_name must persist across store updates"
            ev_inv = build_event_payload(
                {
                    "hookEventName": "PreToolUse",
                    "conversationId": cid,
                    "toolCall": {
                        "name": "invoke_subagent",
                        "args": {"TypeName": "runner", "Role": "Check", "Model": "helium", "Prompt": "verify"},
                    },
                },
                is_subagent=False, chat_title="Latch", context_tokens=10_000, token_delta=100, turn_latch=latch,
            )
            assert ev_inv is not None and ev_inv["state"] == "SUBAGENT", f"invoke_subagent state: {ev_inv}"
            assert ev_inv.get("model") == "Gemini Carbon (High)" and ev_inv.get("tier") == "CARBON"
            assert ev_inv.get("sub_spawn") == {
                "role": "Check", "type": "runner", "model": "helium", "tier": "HELIUM", "count": 1,
            }, f"unexpected sub_spawn: {ev_inv.get('sub_spawn')}"
            ev_swarm = build_event_payload(
                {
                    "hookEventName": "PreToolUse",
                    "conversationId": cid,
                    "toolCall": {
                        "name": "swarm",
                        "args": {"action": "add", "name": "workers", "model": "flash", "tasks": ["t1", "t2", "t3"]},
                    },
                },
                is_subagent=False, chat_title="Latch", context_tokens=10_100, token_delta=100, turn_latch=latch,
            )
            assert ev_swarm is not None and ev_swarm.get("sub_spawn", {}).get("count") == 3
            assert ev_swarm["sub_spawn"]["tier"] == "FLASH"
            ev_sched = build_event_payload(
                {
                    "hookEventName": "PreToolUse",
                    "conversationId": cid,
                    "toolCall": {"name": "schedule", "args": {"Duration": 10}},
                },
                is_subagent=False, chat_title="Latch", context_tokens=10_200, token_delta=200, turn_latch=latch,
            )
            assert ev_sched is not None and ev_sched["state"] == "SUBAGENT", f"schedule in delegated turn: {ev_sched}"
            ev_stop_sub = build_event_payload(
                {"hookEventName": "Stop", "conversationId": cid, "terminationReason": "COMPLETE"},
                is_subagent=False, chat_title="Latch", context_tokens=10_200, token_delta=0, turn_latch=latch,
            )
            assert ev_stop_sub is not None and ev_stop_sub["state"] == "SUBAGENT", f"stop in delegated turn: {ev_stop_sub}"

            _, latch_reset = _update_turn_store(
                cid, 10_500,
                {"turn_delegated": False, "turn_plan_handoff": False, "last_subagent_tool": "", "last_subagent_task": ""},
            )
            ev_think = build_event_payload(
                {"hookEventName": "PreInvocation", "conversationId": cid, "modelName": "gemini-2.5"},
                is_subagent=False, chat_title="Latch", context_tokens=10_500, token_delta=300, turn_latch=latch_reset,
            )
            assert ev_think is not None and ev_think["state"] == "THINKING", f"pre-inv reset: {ev_think}"
            ev_stop_done = build_event_payload(
                {"hookEventName": "Stop", "conversationId": cid, "terminationReason": "COMPLETE"},
                is_subagent=False, chat_title="Latch", context_tokens=10_800, token_delta=300, turn_latch=latch_reset,
            )
            assert ev_stop_done is not None and ev_stop_done["state"] == "COMPLETE", f"stop after reset: {ev_stop_done}"

            # ANSI/C0 parity assertion on _clean_single_line
            assert _clean_single_line("ok\x00\x1b[31mALERT\x1b[0m now", 80) == "okALERT now"
            assert _clean_single_line("\x1b]0;win\x07\x1b[2J<USER_REQUEST>hi\x07\nthere</USER_REQUEST>", 80) == "hi there"
            assert _clean_single_line("abcdef", 1) == "a"
            assert _clean_single_line("abcdef", 0) == ""
            assert _clean_single_line("abcdef", 4) == "abc…"

            # Dyad quiet vs edge-triggered injectSteps & strict protojson check (isolated tempdir)
            if _dyad is not None:
                with tempfile.TemporaryDirectory() as dy_td:
                    dy_dir = pathlib.Path(dy_td) / "dyad_run"
                    quiet = _dyad.evaluate_hook_dyad(
                        dy_dir,
                        conversation_id="dy-c1",
                        hook_event="PreInvocation",
                        context_tokens=10_000,
                    )
                    assert quiet["triggered"] is False and quiet["inject_text"] == ""
                    assert _build_hook_output("PreInvocation", quiet["inject_text"]) == {}
                    _dyad.update_trim(dy_dir, {"glide_override": "STUDIO_16GB", "whisper": "keep lean"})
                    edge = _dyad.evaluate_hook_dyad(
                        dy_dir,
                        conversation_id="dy-c1",
                        hook_event="PreInvocation",
                        context_tokens=10_000,
                    )
                    assert edge["triggered"] is True and edge["whisper_acked"] is True
                    out_pre = _build_hook_output("PreInvocation", edge["inject_text"])
                    assert "injectSteps" in out_pre and "keep lean" in out_pre["injectSteps"][0]["systemMessage"]["systemMessage"]
                    assert _build_hook_output("PreToolUse", edge["inject_text"]) == {"decision": "allow"}
                    assert _build_hook_output("PostToolUse", edge["inject_text"]) == {}
    finally:
        RUN_DIR, HOOK_TOKENS_PATH, HOOK_TOKENS_LOCK, TITLE_CACHE_PATH = orig_paths

    print(f"[hook_bridge] self-test ok ({len(cases)} cases + tiers + sub_spawn + delegation latch + dyad + corruption recovery verified)")
    return 0


def main() -> int:
    if len(sys.argv) > 1 and sys.argv[1] == "--self-test":
        if _mc is None:
            raise RuntimeError(f"model catalog failed to load: {_CATALOG_ERR}")
        return _run_self_test()

    if _mc is None:
        sys.stderr.write(f"[hook_bridge] exiting fail-open without catalog: {_CATALOG_ERR}\n")
        print("{}")
        return 0

    event_name = ""
    inject_text = ""
    try:
        raw = sys.stdin.read()
        if not raw.strip():
            print("{}")
            return 0
        payload = json.loads(raw)
        if not isinstance(payload, dict):
            print("{}")
            return 0

        event_name = str(payload.get("hookEventName") or "").strip()
        conv_id = str(payload.get("conversationId") or "").strip()
        tp = str(payload.get("transcriptPath") or "").strip()
        last_user_input = str(payload.get("lastUserInput") or "")

        is_subagent, peek_ctx, bg_code_tasks = _inspect_transcript_full(tp)
        db_title, parent_id, nesting_depth = _lookup_db_meta(conv_id, tp)
        if parent_id or nesting_depth > 0:
            is_subagent = True

        tool_call = payload.get("toolCall") if isinstance(payload.get("toolCall"), dict) else {}
        tool_name = str(tool_call.get("name") or "").strip()[:120]
        tool_args = _normalize_tool_args(
            tool_call.get("args") if tool_call.get("args") is not None else tool_call.get("arguments")
        )
        incoming_model = str(payload.get("modelName") or payload.get("model") or "").strip()[:64]
        latch_updates: dict[str, Any] = {}
        if event_name == "SessionStart":
            latch_updates = {
                "turn_delegated": False,
                "turn_plan_handoff": False,
                "last_subagent_tool": "",
                "last_subagent_task": "",
                "active_bg_code_tasks": {},
            }
        elif event_name == "PreInvocation":
            latch_updates = {
                "turn_delegated": False,
                "turn_plan_handoff": False,
                "last_subagent_tool": "",
                "last_subagent_task": "",
            }
            if bg_code_tasks is not None:
                latch_updates["active_bg_code_tasks"] = bg_code_tasks
        elif event_name == "PreToolUse":
            if _is_delegation_tool(tool_name, tool_args):
                latch_updates = {
                    "turn_delegated": True,
                    "last_subagent_tool": tool_name,
                    "last_subagent_task": _format_delegation_task(tool_name, tool_args) or tool_name,
                }
            elif tool_name in _PLAN_HANDOFF_TOOLS:
                latch_updates = {"turn_plan_handoff": True}
            elif tool_name.lower() == "manage_task" and (
                str(tool_args.get("Action") or tool_args.get("action") or "").strip().lower() == "kill"
            ):
                kill_tid = str(tool_args.get("TaskId") or tool_args.get("task_id") or "").strip()
                if kill_tid:
                    latch_updates = {"kill_bg_task_id": kill_tid}
        elif event_name == "Stop":
            if bg_code_tasks is not None:
                latch_updates["active_bg_code_tasks"] = bg_code_tasks
        latch_updates["is_subagent"] = bool(is_subagent)
        if incoming_model:
            latch_updates["model_name"] = incoming_model

        context_tokens = max(0, int(peek_ctx)) if peek_ctx is not None else 0
        token_delta, turn_latch = _update_turn_store(
            conv_id,
            context_tokens if peek_ctx is not None else None,
            latch_updates,
            lock_timeout_s=min(0.025, _remaining_budget_s(0.003)),
        )
        chat_title = _resolve_chat_title(conv_id, tp, last_user_input, db_title=db_title)

        event_payload = build_event_payload(
            payload,
            is_subagent=is_subagent,
            chat_title=chat_title,
            context_tokens=context_tokens,
            token_delta=token_delta,
            parent_conversation_id=parent_id,
            turn_latch=turn_latch,
        )
        resp_data: dict[str, Any] | None = None
        if event_payload is not None:
            resp_data = _post_event(event_payload)
        if event_name in ("SessionStart", "PreInvocation"):
            if (
                isinstance(resp_data, dict)
                and isinstance(resp_data.get("dyad"), dict)
                and "inject_text" in resp_data["dyad"]
            ):
                inject_text = str(resp_data["dyad"]["inject_text"] or "")
            elif _dyad is not None:
                try:
                    eff_tier = str((event_payload or {}).get("tier") or "")
                    if not eff_tier and incoming_model and _mc is not None:
                        eff_tier = _mc.classify(incoming_model)
                    dy_res = _dyad.evaluate_hook_dyad(
                        RUN_DIR,
                        conversation_id=conv_id,
                        hook_event=event_name,
                        context_tokens=context_tokens,
                        tier=eff_tier or "OTHER",
                        is_subagent=is_subagent,
                        consume=True,
                        lock_timeout_s=min(0.025, _remaining_budget_s(0.003)),
                    )
                    inject_text = str(dy_res.get("inject_text") or "")
                except Exception:
                    inject_text = ""
    except Exception:
        pass

    print(json.dumps(_build_hook_output(event_name, inject_text), separators=(",", ":")))
    return 0


if __name__ == "__main__":
    sys.exit(main())
