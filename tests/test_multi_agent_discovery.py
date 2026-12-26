"""Regression tests for live multi-agent discovery from conversation_summaries.db."""

from __future__ import annotations

import datetime
import json
import os
import pathlib
import sqlite3
import sys
import tempfile
import time
import unittest
from unittest import mock

APP_DIR = pathlib.Path(__file__).resolve().parents[1] / "app"
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

import hook_bridge as hb  # noqa: E402
import server as srv  # noqa: E402


SCHEMA_SQL = """
CREATE TABLE conversation_summaries (
    conversation_id TEXT PRIMARY KEY,
    title TEXT,
    parent_conversation_id TEXT,
    nesting_depth INTEGER,
    status TEXT,
    not_fully_idle INTEGER,
    killed INTEGER,
    agent_name TEXT,
    last_modified_time TEXT
)
"""


def _iso_utc(ts_s: float) -> str:
    return (
        datetime.datetime.fromtimestamp(ts_s, tz=datetime.timezone.utc)
        .strftime("%Y-%m-%d %H:%M:%S.%f+00:00")
    )


def _write_transcript(
    root: pathlib.Path,
    cid: str,
    entries: list[dict],
    mtime_s: float,
) -> pathlib.Path:
    tp = root / "brain" / cid / ".system_generated" / "logs" / "transcript.jsonl"
    tp.parent.mkdir(parents=True, exist_ok=True)
    tp.write_text(
        "\n".join(json.dumps(e) for e in entries) + "\n",
        encoding="utf-8",
    )
    os.utime(tp, (mtime_s, mtime_s))
    return tp


class TestMultiAgentDiscovery(unittest.TestCase):
    def _build_fixture(self, root: pathlib.Path) -> pathlib.Path:
        now = time.time()
        db_path = root / "conversation_summaries.db"
        conn = sqlite3.connect(str(db_path))
        try:
            conn.execute(SCHEMA_SQL)
            rows = [
                # Main 1: idle status, nfi=1, waiting >60s on unhooked subagents
                (
                    "main-1",
                    "Coordinator Main",
                    "",
                    0,
                    "CASCADE_RUN_STATUS_IDLE",
                    1,
                    0,
                    "",
                    _iso_utc(now - 75),
                ),
                # Sub 1 & Sub 2: depth-1 unhooked task-runners under main-1
                (
                    "sub-1",
                    "",
                    "main-1",
                    1,
                    "CASCADE_RUN_STATUS_RUNNING",
                    1,
                    0,
                    "task-runner",
                    _iso_utc(now - 5),
                ),
                (
                    "sub-2",
                    "",
                    "main-1",
                    1,
                    "CASCADE_RUN_STATUS_RUNNING",
                    1,
                    0,
                    "task-runner",
                    _iso_utc(now - 4),
                ),
                # Intermediate depth-1 neon-lead (idle), parent of depth-2 sub-3
                (
                    "neon-lead-1",
                    "",
                    "main-1",
                    1,
                    "CASCADE_RUN_STATUS_IDLE",
                    0,
                    0,
                    "neon-lead",
                    _iso_utc(now - 20),
                ),
                # Depth-2 running subagent under neon-lead-1 -> resolves to main-1
                (
                    "sub-3",
                    "",
                    "neon-lead-1",
                    2,
                    "CASCADE_RUN_STATUS_RUNNING",
                    1,
                    0,
                    "task-runner",
                    _iso_utc(now - 2),
                ),
                # Main 2 & Main 3: actively running
                (
                    "main-2",
                    "Backend Main",
                    "",
                    0,
                    "CASCADE_RUN_STATUS_RUNNING",
                    1,
                    0,
                    "",
                    _iso_utc(now - 3),
                ),
                (
                    "main-3",
                    "UI Main",
                    "",
                    0,
                    "CASCADE_RUN_STATUS_RUNNING",
                    1,
                    0,
                    "",
                    _iso_utc(now - 1),
                ),
                # Idle main (must be excluded from running counts)
                (
                    "main-idle",
                    "Idle Main",
                    "",
                    0,
                    "CASCADE_RUN_STATUS_IDLE",
                    0,
                    0,
                    "",
                    _iso_utc(now - 10),
                ),
                # Remote row without local transcript (must be excluded)
                (
                    "remote-main",
                    "Remote Host Chat",
                    "",
                    0,
                    "CASCADE_RUN_STATUS_RUNNING",
                    1,
                    0,
                    "",
                    _iso_utc(now - 1),
                ),
                # Stale crashed nfi=1 row from 2h ago (must be excluded)
                (
                    "stale-main",
                    "Crashed Main",
                    "",
                    0,
                    "CASCADE_RUN_STATUS_IDLE",
                    1,
                    0,
                    "",
                    _iso_utc(now - 7200),
                ),
            ]
            conn.executemany(
                "INSERT INTO conversation_summaries VALUES (?,?,?,?,?,?,?,?,?)",
                rows,
            )
            conn.commit()
        finally:
            conn.close()

        # Local transcripts
        _write_transcript(
            root,
            "main-1",
            [
                {"type": "USER_INPUT", "content": "Coordinate subagents"},
                {
                    "type": "PLANNER_RESPONSE",
                    "model": "gemini-carbon-high",
                    "input_tokens": 1200,
                    "cache_read_tokens": 800,
                    "tool_calls": [{"name": "invoke_subagent"}],
                },
            ],
            now - 75,
        )
        _write_transcript(
            root,
            "main-2",
            [
                {"type": "USER_INPUT", "content": "Fix backend"},
                {
                    "type": "PLANNER_RESPONSE",
                    "model": "gemini-carbon-high",
                    "input_tokens": 2000,
                    "cache_read_tokens": 1000,
                    "tool_calls": [{"name": "run_command"}],
                },
            ],
            now - 3,
        )
        _write_transcript(
            root,
            "main-3",
            [
                {"type": "USER_INPUT", "content": "Review UI"},
                {
                    "type": "PLANNER_RESPONSE",
                    "model": "claude-sonnet-4-5",
                    "input_tokens": 1500,
                    "cache_read_tokens": 500,
                    "tool_calls": [],
                },
            ],
            now - 1,
        )
        _write_transcript(
            root,
            "main-idle",
            [
                {"type": "USER_INPUT", "content": "Done chat"},
                {
                    "type": "PLANNER_RESPONSE",
                    "model": "gemini-carbon-high",
                    "input_tokens": 500,
                    "cache_read_tokens": 0,
                    "tool_calls": [],
                },
            ],
            now - 10,
        )
        _write_transcript(
            root,
            "stale-main",
            [
                {"type": "USER_INPUT", "content": "Crashed chat"},
                {
                    "type": "PLANNER_RESPONSE",
                    "model": "gemini-carbon-high",
                    "input_tokens": 500,
                    "cache_read_tokens": 0,
                    "tool_calls": [],
                },
            ],
            now - 7200,
        )
        _write_transcript(
            root,
            "sub-1",
            [
                {"type": "SYSTEM_MESSAGE", "content": "Subagent 1"},
                {
                    "type": "PLANNER_RESPONSE",
                    "model": "gemini-helium-high",
                    "tool_calls": [{"name": "run_command"}],
                },
            ],
            now - 5,
        )
        _write_transcript(
            root,
            "sub-2",
            [
                {"type": "SYSTEM_MESSAGE", "content": "Subagent 2"},
                {
                    "type": "PLANNER_RESPONSE",
                    "model": "gemini-helium-low",
                    "tool_calls": [],
                },
            ],
            now - 4,
        )
        _write_transcript(
            root,
            "neon-lead-1",
            [
                {"type": "SYSTEM_MESSAGE", "content": "Neon lead"},
                {"type": "PLANNER_RESPONSE", "model": "gemini-neon-high", "tool_calls": []},
            ],
            now - 20,
        )
        _write_transcript(
            root,
            "sub-3",
            [
                {"type": "SYSTEM_MESSAGE", "content": "Depth-2 child"},
                {
                    "type": "PLANNER_RESPONSE",
                    "model": "gemini-neon-high",
                    "tool_calls": [{"name": "edit_file"}],
                },
            ],
            now - 2,
        )
        return db_path

    def test_multi_main_unhooked_subagents_and_pending_dedupe(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            self._build_fixture(root)
            glob_pat = str(root / "brain" / "*" / ".system_generated" / "logs" / "transcript.jsonl")
            with (
                mock.patch.object(srv, "ANTIGRAVITY_ROOTS", (str(root),)),
                mock.patch.object(srv, "TRANSCRIPT_GLOB", glob_pat),
            ):
                # Preserve 3-tuple signatures.
                titles, sub_ids, pmap = srv._load_summary_metadata()
                self.assertEqual(titles["main-1"], "Coordinator Main")
                self.assertIn("sub-3", sub_ids)
                self.assertEqual(pmap["sub-3"], "neon-lead-1")

                main_tp = str(root / "brain" / "main-1" / ".system_generated" / "logs" / "transcript.jsonl")
                is_sub, snippet, ctx = srv._inspect_local_transcript(main_tp)
                self.assertFalse(is_sub)
                self.assertEqual(snippet, "Coordinate subagents")
                self.assertEqual(ctx, 2000)

                hub = srv.EventHub(discover_on_init=False)
                try:
                    # Seed a pre-existing pending:* spawn on main-1 and verify deduplication.
                    hub.validate_and_publish(
                        {
                            "state": "EXECUTING",
                            "tool": "invoke_subagent",
                            "task": "dispatch worker",
                            "conversation_id": "main-1",
                            "chat_title": "Coordinator Main",
                            "hook_event": "PreToolUse",
                        }
                    )
                    # Also seed a hook-only synthetic chat/subagent that must survive DB refresh.
                    hub.validate_and_publish(
                        {
                            "state": "EXECUTING",
                            "tool": "run_command",
                            "task": "hook only main",
                            "conversation_id": "hook-only-main",
                            "chat_title": "Hook Only",
                            "hook_event": "PreToolUse",
                        }
                    )
                    with hub._lock:
                        self.assertIn("main-1", hub._pending_sub_spawns)

                    hub.refresh_local_chats(force=True)
                    agents = hub.health()["agents"]
                    self.assertEqual(agents["running_mains"], 4)  # 3 DB + 1 hook-only
                    self.assertEqual(agents["running_subagents"], 3)
                    self.assertEqual(agents["running_total"], 7)

                    units_by_id = {u["id"]: u for u in agents["units"]}
                    self.assertIn("main-1", units_by_id)
                    self.assertIn("main-2", units_by_id)
                    self.assertIn("main-3", units_by_id)
                    self.assertIn("hook-only-main", units_by_id)
                    self.assertNotIn("main-idle", units_by_id)
                    self.assertNotIn("remote-main", units_by_id)
                    self.assertNotIn("stale-main", units_by_id)
                    self.assertNotIn("neon-lead-1", units_by_id)

                    self.assertEqual(units_by_id["main-1"]["state"], "SUBAGENT")
                    self.assertEqual(units_by_id["sub-1"]["label"], "task-runner")
                    self.assertEqual(units_by_id["sub-1"]["tier"], "HELIUM")
                    self.assertEqual(units_by_id["sub-1"]["state"], "RUNNING")
                    self.assertEqual(units_by_id["sub-1"]["parent_id"], "main-1")
                    self.assertEqual(units_by_id["sub-2"]["state"], "THINKING")
                    self.assertEqual(units_by_id["sub-3"]["parent_id"], "main-1")
                    self.assertEqual(units_by_id["sub-3"]["tier"], "NEON")
                    self.assertEqual(units_by_id["sub-3"]["tool"], "edit_file")
                    with hub._lock:
                        self.assertNotIn("main-1", hub._pending_sub_spawns)
                finally:
                    hub.close()

    def test_prompt_completion_cleanup_and_cold_restart(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            db_path = self._build_fixture(root)
            glob_pat = str(root / "brain" / "*" / ".system_generated" / "logs" / "transcript.jsonl")
            with (
                mock.patch.object(srv, "ANTIGRAVITY_ROOTS", (str(root),)),
                mock.patch.object(srv, "TRANSCRIPT_GLOB", glob_pat),
            ):
                # Cold server restart: zero hooks fired.
                hub = srv.EventHub()
                try:
                    agents = hub.health()["agents"]
                    self.assertEqual(agents["running_mains"], 3)
                    self.assertEqual(agents["running_subagents"], 3)
                    self.assertEqual(agents["running_total"], 6)

                    # Flip 1 subagent and 1 Main to IDLE/nfi=0.
                    conn = sqlite3.connect(str(db_path))
                    try:
                        conn.execute(
                            "UPDATE conversation_summaries SET status='CASCADE_RUN_STATUS_IDLE', not_fully_idle=0 "
                            "WHERE conversation_id IN ('sub-2', 'main-3')"
                        )
                        conn.commit()
                    finally:
                        conn.close()

                    hub.refresh_local_chats(force=True)
                    after = hub.health()["agents"]
                    self.assertEqual(after["running_mains"], 2)
                    self.assertEqual(after["running_subagents"], 2)
                    self.assertEqual(after["running_total"], 4)
                    unit_ids = {u["id"] for u in after["units"]}
                    self.assertNotIn("sub-2", unit_ids)
                    self.assertNotIn("main-3", unit_ids)
                finally:
                    hub.close()

    def test_running_code_state_repro_schedule_exclusion_and_ttl(self) -> None:
        now = time.time()
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            db_path = root / "conversation_summaries.db"
            conn = sqlite3.connect(str(db_path))
            try:
                conn.execute(SCHEMA_SQL)
                conn.executemany(
                    "INSERT INTO conversation_summaries VALUES (?,?,?,?,?,?,?,?,?)",
                    [
                        ("repro-1", "Repro Main", "", 0, "CASCADE_RUN_STATUS_IDLE", 0, 0, "", _iso_utc(now - 2)),
                        ("sched-1", "Sched Only", "", 0, "CASCADE_RUN_STATUS_IDLE", 0, 0, "", _iso_utc(now - 2)),
                        ("stale-bg", "Stale BG", "", 0, "CASCADE_RUN_STATUS_IDLE", 0, 0, "", _iso_utc(now - 2)),
                    ],
                )
                conn.commit()
            finally:
                conn.close()

            # 1) Repro 11:47:40: run_command -> GENERIC RUNNING task-7 -> 2 read_file -> PLANNER DONE
            repro_entries = [
                {"step_index": 0, "type": "USER_INPUT", "content": "Run release tests", "created_at": _iso_utc(now - 20)},
                {
                    "step_index": 1, "type": "PLANNER_RESPONSE", "status": "DONE", "model": "gemini-carbon-high",
                    "created_at": _iso_utc(now - 18),
                    "tool_calls": [{"name": "run_command", "args": {"CommandLine": '"python3 -m unittest"', "toolSummary": '"Run unit tests"'}}],
                },
                {
                    "step_index": 2, "type": "GENERIC", "status": "RUNNING", "created_at": _iso_utc(now - 10),
                    "content": "Tool is running as a background task with task id: repro-1/task-7\nTask Description: python3 -m unittest",
                },
                {"step_index": 3, "type": "PLANNER_RESPONSE", "status": "DONE", "model": "gemini-carbon-high", "created_at": _iso_utc(now - 8), "tool_calls": [{"name": "read_file"}, {"name": "read_file"}]},
                {"step_index": 4, "type": "GENERIC", "status": "DONE", "created_at": _iso_utc(now - 7), "content": "ok1"},
                {"step_index": 5, "type": "GENERIC", "status": "DONE", "created_at": _iso_utc(now - 6), "content": "ok2"},
                {"step_index": 6, "type": "PLANNER_RESPONSE", "status": "DONE", "model": "gemini-carbon-high", "created_at": _iso_utc(now - 5), "tool_calls": []},
            ]
            repro_tp = _write_transcript(root, "repro-1", repro_entries, now - 5)

            # 2) Standalone schedule timer task-20 (must NOT latch RUNNING)
            sched_entries = [
                {"step_index": 0, "type": "USER_INPUT", "content": "Wait later", "created_at": _iso_utc(now - 15)},
                {
                    "step_index": 1, "type": "PLANNER_RESPONSE", "status": "DONE", "model": "gemini-helium-high",
                    "created_at": _iso_utc(now - 12),
                    "tool_calls": [{"name": "schedule", "args": {"DurationSeconds": "600", "Prompt": '"watchdog"'}}],
                },
                {
                    "step_index": 2, "type": "GENERIC", "status": "RUNNING", "created_at": _iso_utc(now - 10),
                    "content": "Tool is running as a background task with task id: sched-1/task-20\nTask Description: Timer: 10m, Prompt: watchdog",
                },
                {"step_index": 3, "type": "PLANNER_RESPONSE", "status": "DONE", "model": "gemini-helium-high", "created_at": _iso_utc(now - 8), "tool_calls": []},
            ]
            sched_tp = _write_transcript(root, "sched-1", sched_entries, now - 8)

            # 3) Orphaned bg task-7 past BG_TASK_TTL_S (must decay / exclude)
            stale_entries = [
                {"step_index": 0, "type": "USER_INPUT", "content": "Old cmd", "created_at": _iso_utc(now - 300)},
                {
                    "step_index": 1, "type": "PLANNER_RESPONSE", "status": "DONE", "model": "gemini-carbon-high",
                    "created_at": _iso_utc(now - 260),
                    "tool_calls": [{"name": "run_command", "args": {"CommandLine": '"sleep 999"'}}],
                },
                {
                    "step_index": 2, "type": "GENERIC", "status": "RUNNING", "created_at": _iso_utc(now - 250),
                    "content": "Tool is running as a background task with task id: stale-bg/task-7\nTask Description: sleep 999",
                },
            ]
            stale_tp = _write_transcript(root, "stale-bg", stale_entries, now - 250)

            # Hook transcript inspection + Stop precedence
            _, _, bg_repro = hb._inspect_transcript_full(str(repro_tp), now_s=now)
            self.assertIn("repro-1/task-7", bg_repro or {})
            ev_stop_run = hb.build_event_payload(
                {"hookEventName": "Stop", "conversationId": "repro-1", "terminationReason": "COMPLETE"},
                is_subagent=False, chat_title="Repro", context_tokens=1000, token_delta=0,
                turn_latch={"turn_running_code": True, "turn_delegated": True, "last_code_tool": "run_command", "last_code_task": "Run unit tests"},
            )
            self.assertEqual(ev_stop_run["state"], "RUNNING")

            # After task-7 completion wakeup + final PLANNER DONE -> COMPLETE
            repro_entries.extend([
                {"step_index": 7, "type": "SYSTEM_MESSAGE", "status": "DONE", "created_at": _iso_utc(now - 3), "content": 'sender=repro-1/task-7 Task id "repro-1/task-7" finished with result: ok'},
                {"step_index": 8, "type": "PLANNER_RESPONSE", "status": "DONE", "model": "gemini-carbon-high", "created_at": _iso_utc(now - 1), "tool_calls": []},
            ])
            _, _, bg_after = hb._inspect_transcript_full(str(repro_tp), now_s=now)
            self.assertEqual(len(bg_repro or {}), 1)
            _write_transcript(root, "repro-1", repro_entries, now - 1)
            _, _, bg_done = hb._inspect_transcript_full(str(repro_tp), now_s=now)
            self.assertEqual(bg_done, {})
            ev_stop_done = hb.build_event_payload(
                {"hookEventName": "Stop", "conversationId": "repro-1", "terminationReason": "COMPLETE"},
                is_subagent=False, chat_title="Repro", context_tokens=1200, token_delta=0,
                turn_latch={"turn_running_code": False, "turn_delegated": False},
            )
            self.assertEqual(ev_stop_done["state"], "COMPLETE")

            # schedule exclusion: standalone -> COMPLETE; with delegation -> SUBAGENT
            _, _, bg_sched = hb._inspect_transcript_full(str(sched_tp), now_s=now)
            self.assertEqual(bg_sched, {})
            ev_sched_alone = hb.build_event_payload(
                {"hookEventName": "Stop", "conversationId": "sched-1", "terminationReason": "COMPLETE"},
                is_subagent=False, chat_title="Sched", context_tokens=500, token_delta=0,
                turn_latch={"turn_running_code": False, "turn_delegated": False},
            )
            self.assertEqual(ev_sched_alone["state"], "COMPLETE")
            ev_sched_del = hb.build_event_payload(
                {"hookEventName": "Stop", "conversationId": "sched-1", "terminationReason": "COMPLETE"},
                is_subagent=False, chat_title="Sched", context_tokens=500, token_delta=0,
                turn_latch={"turn_running_code": False, "turn_delegated": True, "last_subagent_tool": "invoke_subagent", "last_subagent_task": "Worker"},
            )
            self.assertEqual(ev_sched_del["state"], "SUBAGENT")

            # Sync PreToolUse mapping
            for tool_name, args, exp in (
                ("run_command", {"CommandLine": "ls", "toolSummary": "List files"}, "RUNNING"),
                ("Bash", {"command": "pytest"}, "RUNNING"),
                ("manage_task", {"Action": "send_input", "TaskId": "t1"}, "RUNNING"),
                ("read_file", {"Path": "/tmp/a.py"}, "EXECUTING"),
                ("edit_file", {"Path": "/tmp/a.py"}, "EXECUTING"),
                ("manage_task", {"Action": "status", "TaskId": "t1"}, "EXECUTING"),
            ):
                ev = hb.build_event_payload(
                    {"hookEventName": "PreToolUse", "conversationId": "sync-1", "toolCall": {"name": tool_name, "args": args}},
                    is_subagent=False, chat_title="Sync", context_tokens=500, token_delta=0,
                )
                self.assertEqual(ev["state"], exp, f"{tool_name} ({args}) -> {ev['state']} != {exp}")

            # Stale TTL decay in transcript scanner + server discovery
            _, _, bg_stale = hb._inspect_transcript_full(str(stale_tp), now_s=now)
            self.assertEqual(bg_stale, {})
            # Rewrite repro-1 with task-7 active for server discovery check + break COMPLETE hold
            _write_transcript(root, "repro-1", repro_entries[:-2], now - 2)
            glob_pat = str(root / "brain" / "*" / ".system_generated" / "logs" / "transcript.jsonl")
            with (
                mock.patch.object(srv, "ANTIGRAVITY_ROOTS", (str(root),)),
                mock.patch.object(srv, "TRANSCRIPT_GLOB", glob_pat),
            ):
                hub = srv.EventHub(discover_on_init=False)
                try:
                    hub.validate_and_publish({"state": "COMPLETE", "tool": "turn_complete", "task": "done", "conversation_id": "repro-1", "hook_event": "Stop"})
                    hub.refresh_local_chats(force=True)
                    agents = hub.health()["agents"]
                    by_id = {u["id"]: u for u in agents["units"]}
                    self.assertIn("repro-1", by_id)
                    self.assertEqual(by_id["repro-1"]["state"], "RUNNING")
                    self.assertNotIn("sched-1", by_id)
                    self.assertNotIn("stale-bg", by_id)
                finally:
                    hub.close()


if __name__ == "__main__":
    unittest.main()
