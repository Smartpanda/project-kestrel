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
                    self.assertEqual(units_by_id["sub-1"]["state"], "EXECUTING")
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


if __name__ == "__main__":
    unittest.main()
