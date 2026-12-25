#!/usr/bin/env python3
"""Hermetic tests for audit_context_efficiency.py v2 rubric & 3-tier telemetry."""

import contextlib
import importlib.util
import io
import json
import os
import sqlite3
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

_BUNDLED_SCRIPT_PATH = Path(__file__).resolve().parents[3] / "scripts" / "audit_context_efficiency.py"
SCRIPT_PATH = str(
    _BUNDLED_SCRIPT_PATH
    if _BUNDLED_SCRIPT_PATH.is_file()
    else Path.home() / ".gemini/config/scripts/audit_context_efficiency.py"
)
_SPEC = importlib.util.spec_from_file_location("audit_context_efficiency", SCRIPT_PATH)
audit = importlib.util.module_from_spec(_SPEC)
assert _SPEC and _SPEC.loader
_SPEC.loader.exec_module(audit)

LEGACY_KEYS = {
    "days",
    "rubric_version",
    "rubric_weights",
    "grade",
    "score",
    "s1_rate_pct",
    "median_t_task",
    "glide_path",
    "anti_cobra_flags",
    "total_sessions",
    "total_calls",
    "total_tokens",
    "total_tokens_fmt",
    "lean_calls",
    "lean_pct",
    "lean_call_rate_footnote_pct",
    "bloat_calls",
    "bloat_pct",
    "tokens_wasted_over_80k",
    "tokens_wasted_over_80k_fmt",
    "tokens_wasted_over_120k",
    "tokens_wasted_over_120k_fmt",
    "compactions",
    "high_cost_models_bloated",
    "buckets",
    "top_bloated",
    "recommendations",
}


def _enc_varint(v: int) -> bytes:
    out = bytearray()
    while True:
        b = v & 0x7F
        v >>= 7
        if v:
            out.append(b | 0x80)
        else:
            out.append(b)
            return bytes(out)


def _enc_field_varint(field_num: int, val: int) -> bytes:
    return _enc_varint((field_num << 3) | 0) + _enc_varint(val)


def _enc_field_bytes(field_num: int, data: bytes) -> bytes:
    return _enc_varint((field_num << 3) | 2) + _enc_varint(len(data)) + data


def encode_gen_metadata(model: str, inp: int, out: int = 500, cache: int = 0) -> bytes:
    usage = (
        _enc_field_varint(2, inp)
        + _enc_field_varint(3, out)
        + _enc_field_varint(5, cache)
    )
    inner = _enc_field_bytes(4, usage) + _enc_field_bytes(19, model.encode("utf-8"))
    return _enc_field_bytes(1, inner)


def write_conv_db(root: str, cid: str, rows: list[tuple[str, int, int, int]]) -> str:
    conv_dir = os.path.join(root, "conversations")
    os.makedirs(conv_dir, exist_ok=True)
    db_path = os.path.join(conv_dir, f"{cid}.db")
    conn = sqlite3.connect(db_path)
    conn.execute("CREATE TABLE gen_metadata (idx INTEGER PRIMARY KEY, data BLOB)")
    for idx, (model, inp, out, cache) in enumerate(rows):
        conn.execute(
            "INSERT INTO gen_metadata (idx, data) VALUES (?, ?)",
            (idx, encode_gen_metadata(model, inp, out, cache)),
        )
    conn.commit()
    conn.close()
    return db_path


def write_transcript(root: str, cid: str, entries: list[dict]) -> str:
    log_dir = os.path.join(root, "brain", cid, ".system_generated", "logs")
    os.makedirs(log_dir, exist_ok=True)
    tp = os.path.join(log_dir, "transcript.jsonl")
    with open(tp, "w", encoding="utf-8") as fh:
        for e in entries:
            fh.write(json.dumps(e) + "\n")
    return tp


def write_ledger(path: str, records: list[dict]) -> str:
    with open(path, "w", encoding="utf-8") as fh:
        for r in records:
            fh.write(json.dumps(r) + "\n")
    return path


def _iso_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _spawn_entries(role: str, model: str, type_name: str, child_cid: str) -> list[dict]:
    args = {"Role": json.dumps(role), "TypeName": json.dumps(type_name)}
    if model is not None:
        args["Model"] = json.dumps(model)
    return [
        {
            "type": "PLANNER_RESPONSE",
            "model": "placeholder",
            "input_tokens": 1000,
            "cache_read_tokens": 0,
            "tool_calls": [{"name": "invoke_subagent", "args": args}],
        },
        {
            "type": "GENERIC",
            "content": (
                "Created the following subagent:\n"
                + json.dumps({"conversationId": child_cid})
            ),
        },
    ]


class TestAuditContextEfficiency(unittest.TestCase):
    def test_v2_rubric_sanity_and_legacy_keys(self):
        clean = audit.score_task_flight_v2(
            call_peaks=[98_000],
            tier=2,
            verified=True,
            first_pass_clean=True,
        )
        sliced = audit.score_task_flight_v2(
            call_peaks=[55_000, 55_000, 55_000],
            tier=2,
            verified=True,
            first_pass_clean=False,
            same_file_repeat_calls=2,
            window_minutes=10.0,
            strike1_retries=1,
        )
        self.assertGreater(clean["score"], sliced["score"])
        self.assertIn("SALAMI_SLICE", sliced["flags"])
        self.assertIn("STARVATION_LOOP", sliced["flags"])

        with tempfile.TemporaryDirectory() as td:
            write_conv_db(td, "main-legacy", [("gemini-4-carbon-high", 45_000, 800, 0)])
            res = audit.analyze_efficiency(days=7, roots=[td], ledger_path=os.path.join(td, "none.jsonl"))
            self.assertTrue(LEGACY_KEYS.issubset(res.keys()))
            self.assertIn("three_tier", res)
            self.assertEqual(res["rubric_version"], "v2")

    def test_classify_model_tier_and_distribution(self):
        self.assertEqual(audit.classify_model_tier("gemini-4-carbon-high"), "carbon")
        self.assertEqual(audit.classify_model_tier("Gemini Neon (High)"), "neon")
        self.assertEqual(audit.classify_model_tier("gemini-helium-high"), "helium")
        self.assertEqual(audit.classify_model_tier("gemini-hydrogen-pro"), "hydrogen")
        self.assertEqual(audit.classify_model_tier("gemini-2.5-flash"), "flash")
        self.assertEqual(audit.classify_model_tier("claude-opus-4"), "claude")
        self.assertEqual(audit.classify_model_tier("claude-sonnet-4"), "claude")
        self.assertEqual(audit.classify_model_tier("claude-haiku-4"), "claude")
        self.assertEqual(audit.classify_model_tier("unknown-model-x"), "other")

        with tempfile.TemporaryDirectory() as td:
            write_conv_db(td, "c1", [("gemini-4-carbon-high", 30_000, 1000, 5_000)])
            write_conv_db(td, "c2", [("gemini-neon-high", 40_000, 1000, 0)])
            write_conv_db(td, "c3", [("gemini-helium-high", 20_000, 500, 10_000)])
            write_conv_db(td, "c4", [("gemini-hydrogen-high", 90_000, 2000, 0)])
            write_conv_db(td, "c5", [("gemini-2.5-flash", 10_000, 200, 0)])
            res = audit.analyze_efficiency(days=7, roots=[td], ledger_path=os.path.join(td, "missing.jsonl"))
            dist = res["three_tier"]["tier_distribution"]
            for tier_name in ("carbon", "neon", "helium", "hydrogen", "flash"):
                self.assertEqual(dist[tier_name]["calls"], 1)
                self.assertEqual(dist[tier_name]["sessions"], 1)
            self.assertEqual(dist["carbon"]["peak_ctx_max"], 35_000)
            self.assertEqual(dist["hydrogen"]["peak_ctx_max"], 90_000)

    def test_shard_exemption_clarity(self):
        self.assertTrue(audit.is_intentional_neon_squadron(4, 3))
        self.assertFalse(audit.is_intentional_neon_squadron(4, 4))
        self.assertFalse(audit.is_intentional_neon_squadron(4, 1))

        with tempfile.TemporaryDirectory() as td:
            now = _iso_now()
            ledger = os.path.join(td, "ledger.jsonl")
            write_ledger(
                ledger,
                [
                    {
                        "flight_id": "m-exempt:0",
                        "conv_id": "m-exempt",
                        "epoch_idx": 0,
                        "ts": now,
                        "is_subagent": False,
                        "model": "gemini-4-carbon-high",
                        "peak_ctx": 50_000,
                        "subagent_calls": 4,
                        "neon_subagent_calls": 3,
                        "swarm_add_calls": 0,
                    },
                    {
                        "flight_id": "m-all-neon:0",
                        "conv_id": "m-all-neon",
                        "epoch_idx": 0,
                        "ts": now,
                        "is_subagent": False,
                        "model": "gemini-4-carbon-high",
                        "peak_ctx": 50_000,
                        "subagent_calls": 4,
                        "neon_subagent_calls": 4,
                        "swarm_add_calls": 0,
                    },
                    {
                        "flight_id": "m-mostly-leaf:0",
                        "conv_id": "m-mostly-leaf",
                        "epoch_idx": 0,
                        "ts": now,
                        "is_subagent": False,
                        "model": "gemini-4-carbon-high",
                        "peak_ctx": 50_000,
                        "subagent_calls": 4,
                        "neon_subagent_calls": 1,
                        "swarm_add_calls": 0,
                    },
                ],
            )
            res = audit.analyze_efficiency(days=7, roots=[td], ledger_path=ledger)
            se = res["three_tier"]["shard_exemption"]
            self.assertEqual(se["intentional_neon_squadrons"], 1)
            self.assertEqual(se["exempt_from_missed_swarm"], 1)
            self.assertEqual(se["unexempt_missed_swarm_flights"], 2)
            self.assertTrue(
                any(r["target"] == "execution-director" for r in res["recommendations"])
            )

    def test_depth2_integrity_pass_carbon_neon_helium(self):
        with tempfile.TemporaryDirectory() as td:
            write_conv_db(td, "d0-carbon", [("gemini-4-carbon-high", 42_000, 1200, 0)])
            write_conv_db(td, "d1-neon", [("gemini-neon-high", 55_000, 900, 0)])
            write_conv_db(td, "d2-helium", [("gemini-helium-high", 38_000, 600, 0)])

            d0_entries = [{"type": "USER_INPUT", "content": "Run 3-tier build"}] + _spawn_entries(
                "Neon Lead", "Gemini Neon (High)", "neon-lead", "d1-neon"
            )
            d0_entries[1]["model"] = "gemini-4-carbon-high"

            d1_entries = [{"type": "SYSTEM_MESSAGE", "content": "Lead brief"}] + _spawn_entries(
                "Helium Worker", "Gemini Helium (High)", "task-runner", "d2-helium"
            )
            d1_entries[1]["model"] = "gemini-neon-high"

            d2_entries = [
                {"type": "SYSTEM_MESSAGE", "content": "Leaf brief"},
                {
                    "type": "PLANNER_RESPONSE",
                    "model": "gemini-helium-high",
                    "input_tokens": 38_000,
                    "cache_read_tokens": 0,
                    "tool_calls": [],
                },
            ]

            write_transcript(td, "d0-carbon", d0_entries)
            write_transcript(td, "d1-neon", d1_entries)
            write_transcript(td, "d2-helium", d2_entries)

            res = audit.analyze_efficiency(days=7, roots=[td], ledger_path=os.path.join(td, "none.jsonl"))
            d2 = res["three_tier"]["depth2_integrity"]
            self.assertEqual(d2["max_observed_depth"], 2)
            self.assertEqual(d2["verified_3tier_chains"], 1)
            self.assertEqual(d2["carbon_rooted_3tier_chains"], 1)
            self.assertEqual(d2["depth_gt2_violations"], 0)
            self.assertEqual(d2["helium_nested_subagent_violations"], 0)
            self.assertEqual(d2["neon_to_neon_or_carbon_violations"], 0)
            self.assertEqual(d2["subagent_over_110k_violations"], 0)
            self.assertTrue(d2["compliant"])

    def test_depth2_integrity_violations(self):
        with tempfile.TemporaryDirectory() as td:
            write_conv_db(td, "m0", [("gemini-4-carbon-high", 40_000, 1000, 0)])
            write_conv_db(td, "n1", [("gemini-neon-high", 60_000, 1000, 0)])
            write_conv_db(td, "h2", [("gemini-helium-high", 115_000, 1000, 0)])
            write_conv_db(td, "h3", [("gemini-helium-high", 20_000, 500, 0)])
            write_conv_db(td, "n2-bad", [("gemini-neon-high", 30_000, 500, 0)])

            m0_entries = [{"type": "USER_INPUT", "content": "Go"}] + _spawn_entries(
                "Neon Lead", "Gemini Neon (High)", "neon-lead", "n1"
            )
            m0_entries[1]["model"] = "gemini-4-carbon-high"

            n1_entries = (
                [{"type": "SYSTEM_MESSAGE", "content": "Lead"}]
                + _spawn_entries("Helium Leaf", "Gemini Helium (High)", "task-runner", "h2")
                + _spawn_entries("Bad Inherit", "inherit", "neon-lead", "n2-bad")
            )
            n1_entries[1]["model"] = "gemini-neon-high"
            n1_entries[3]["model"] = "gemini-neon-high"

            h2_entries = [{"type": "SYSTEM_MESSAGE", "content": "Helium"}] + _spawn_entries(
                "Illegal Nested", "Gemini Helium (High)", "task-runner", "h3"
            )
            h2_entries[1]["model"] = "gemini-helium-high"

            h3_entries = [
                {"type": "SYSTEM_MESSAGE", "content": "Too deep"},
                {"type": "PLANNER_RESPONSE", "model": "gemini-helium-high", "input_tokens": 20_000, "cache_read_tokens": 0},
            ]
            n2_entries = [
                {"type": "SYSTEM_MESSAGE", "content": "Bad neon child"},
                {"type": "PLANNER_RESPONSE", "model": "gemini-neon-high", "input_tokens": 30_000, "cache_read_tokens": 0},
            ]

            write_transcript(td, "m0", m0_entries)
            write_transcript(td, "n1", n1_entries)
            write_transcript(td, "h2", h2_entries)
            write_transcript(td, "h3", h3_entries)
            write_transcript(td, "n2-bad", n2_entries)

            res = audit.analyze_efficiency(days=7, roots=[td], ledger_path=os.path.join(td, "none.jsonl"))
            d2 = res["three_tier"]["depth2_integrity"]
            self.assertGreaterEqual(d2["max_observed_depth"], 3)
            self.assertGreaterEqual(d2["depth_gt2_violations"], 1)
            self.assertGreaterEqual(d2["helium_nested_subagent_violations"], 1)
            self.assertGreaterEqual(d2["neon_to_neon_or_carbon_violations"], 1)
            self.assertGreaterEqual(d2["subagent_over_110k_violations"], 1)
            self.assertFalse(d2["compliant"])
            self.assertTrue(
                any(r["target"] == "execution-director" for r in res["recommendations"])
            )

    def test_terminal_110k_overshoot_vs_runaway(self):
        # 1. Breaker-halted 2-turn overshoot ending in text-only PLANNER_RESPONSE -> terminal overshoot
        with tempfile.TemporaryDirectory() as td:
            entries = [
                {"type": "SYSTEM_MESSAGE", "content": "Subagent"},
                {"type": "PLANNER_RESPONSE", "model": "gemini-helium-high", "input_tokens": 105_000, "cache_read_tokens": 0, "tool_calls": [{"name": "read_file", "args": {"Path": "/tmp/a.py"}}]},
                {"type": "PLANNER_RESPONSE", "model": "gemini-helium-high", "input_tokens": 112_500, "cache_read_tokens": 0, "tool_calls": [{"name": "run_command", "args": {"CommandLine": "ls"}}]},
                {"type": "GENERIC", "status": "ERROR", "error": "tool call denied by pre-tool hook: 🛑 Subagent 110k Hard Cap: Context reached 112,500 tokens (>= 110,000)."},
                {"type": "PLANNER_RESPONSE", "model": "gemini-helium-high", "input_tokens": 112_800, "cache_read_tokens": 0, "tool_calls": []},
            ]
            write_transcript(td, "sub-halted", entries)
            res = audit.analyze_efficiency(days=7, roots=[td], ledger_path=os.path.join(td, "none.jsonl"))
            d2 = res["three_tier"]["depth2_integrity"]
            self.assertEqual(d2["subagent_terminal_110k_overshoots"], 1)
            self.assertEqual(d2["subagent_over_110k_violations"], 0)
            self.assertTrue(d2["compliant"])

        # 2. Single final text-only PLANNER_RESPONSE >110k -> terminal overshoot
        with tempfile.TemporaryDirectory() as td:
            entries = [
                {"type": "SYSTEM_MESSAGE", "content": "Subagent"},
                {"type": "PLANNER_RESPONSE", "model": "gemini-helium-high", "input_tokens": 104_000, "cache_read_tokens": 0, "tool_calls": [{"name": "run_command", "args": {"CommandLine": "echo hi"}}]},
                {"type": "PLANNER_RESPONSE", "model": "gemini-helium-high", "input_tokens": 111_200, "cache_read_tokens": 0, "tool_calls": []},
            ]
            write_transcript(td, "sub-single-term", entries)
            res = audit.analyze_efficiency(days=7, roots=[td], ledger_path=os.path.join(td, "none.jsonl"))
            d2 = res["three_tier"]["depth2_integrity"]
            self.assertEqual(d2["subagent_terminal_110k_overshoots"], 1)
            self.assertEqual(d2["subagent_over_110k_violations"], 0)
            self.assertTrue(d2["compliant"])

        # 3. Multi-turn unhalted runaway >110k -> violation
        with tempfile.TemporaryDirectory() as td:
            entries = [
                {"type": "SYSTEM_MESSAGE", "content": "Subagent"},
                {"type": "PLANNER_RESPONSE", "model": "gemini-helium-high", "input_tokens": 60_000, "cache_read_tokens": 0, "tool_calls": [{"name": "read_file", "args": {"Path": "/tmp/a.py"}}]},
                {"type": "PLANNER_RESPONSE", "model": "gemini-helium-high", "input_tokens": 114_000, "cache_read_tokens": 0, "tool_calls": [{"name": "run_command", "args": {"CommandLine": "ls"}}]},
                {"type": "PLANNER_RESPONSE", "model": "gemini-helium-high", "input_tokens": 121_000, "cache_read_tokens": 0, "tool_calls": [{"name": "edit_file", "args": {"Path": "/tmp/a.py"}}]},
            ]
            write_transcript(td, "sub-runaway", entries)
            res = audit.analyze_efficiency(days=7, roots=[td], ledger_path=os.path.join(td, "none.jsonl"))
            d2 = res["three_tier"]["depth2_integrity"]
            self.assertEqual(d2["subagent_over_110k_violations"], 1)
            self.assertEqual(d2["subagent_terminal_110k_overshoots"], 0)
            self.assertFalse(d2["compliant"])

    def test_v2_anti_cobra_window_and_clean_two_epoch_gates(self):
        # window_minutes=None does NOT flag SALAMI_SLICE when same_file_repeat_calls < 2
        no_window = audit.score_task_flight_v2(
            call_peaks=[55_000, 55_000, 55_000],
            tier=2,
            verified=True,
            first_pass_clean=False,
            same_file_repeat_calls=1,
            window_minutes=None,
            strike1_retries=0,
        )
        self.assertNotIn("SALAMI_SLICE", no_window["flags"])

        # same_file_repeat_calls >= 2 flags SALAMI_SLICE even with window_minutes=None
        repeat_sliced = audit.score_task_flight_v2(
            call_peaks=[55_000, 55_000, 55_000],
            tier=2,
            verified=True,
            first_pass_clean=False,
            same_file_repeat_calls=2,
            window_minutes=None,
            strike1_retries=0,
        )
        self.assertIn("SALAMI_SLICE", repeat_sliced["flags"])

        # Clean 2-epoch flight does NOT flag STARVATION_LOOP
        clean_two = audit.score_task_flight_v2(
            call_peaks=[65_000, 60_000],
            tier=2,
            verified=True,
            first_pass_clean=True,
            strike1_retries=0,
        )
        self.assertNotIn("STARVATION_LOOP", clean_two["flags"])

    def test_extract_epoch_peaks_and_warm_cache_grade_a(self):
        self.assertEqual(
            audit.extract_epoch_peaks([42_000, 55_000, 68_000, 76_000]),
            [76_000],
        )
        self.assertEqual(
            audit.extract_epoch_peaks([42_000, 82_000, 30_000, 64_000]),
            [82_000, 64_000],
        )
        with tempfile.TemporaryDirectory() as td:
            write_conv_db(
                td,
                "warm-climb",
                [
                    ("gemini-4-carbon-high", 42_000, 500, 0),
                    ("gemini-4-carbon-high", 55_000, 500, 0),
                    ("gemini-4-carbon-high", 68_000, 500, 0),
                    ("gemini-4-carbon-high", 76_000, 500, 0),
                ],
            )
            res = audit.analyze_efficiency(
                days=7, roots=[td], ledger_path=os.path.join(td, "none.jsonl")
            )
            self.assertEqual(res["grade"], "A")
            self.assertEqual(res["median_t_task"], 76_000)

    def test_same_step_vs_sequential_missed_swarm(self):
        with tempfile.TemporaryDirectory() as td:
            seq_entries = [
                {"type": "USER_INPUT", "content": "Run 3 sequential helpers"},
                {"type": "PLANNER_RESPONSE", "model": "gemini-4-carbon-high", "input_tokens": 35_000, "cache_read_tokens": 0, "tool_calls": [{"name": "invoke_subagent", "args": {"Name": "task-runner", "Model": "helium"}}]},
                {"type": "PLANNER_RESPONSE", "model": "gemini-4-carbon-high", "input_tokens": 42_000, "cache_read_tokens": 0, "tool_calls": [{"name": "invoke_subagent", "args": {"Name": "task-runner", "Model": "helium"}}]},
                {"type": "PLANNER_RESPONSE", "model": "gemini-4-carbon-high", "input_tokens": 48_000, "cache_read_tokens": 0, "tool_calls": [{"name": "invoke_subagent", "args": {"Name": "task-runner", "Model": "helium"}}]},
            ]
            write_transcript(td, "main-seq", seq_entries)
            res_seq = audit.analyze_efficiency(
                days=7, roots=[td], ledger_path=os.path.join(td, "none.jsonl")
            )
            se_seq = res_seq["three_tier"]["shard_exemption"]
            self.assertEqual(se_seq["unexempt_missed_swarm_flights"], 0)
            self.assertEqual(se_seq["sequential_multi_sub_flights"], 1)

        with tempfile.TemporaryDirectory() as td:
            fanout_entries = [
                {"type": "USER_INPUT", "content": "Run 3 parallel helpers"},
                {
                    "type": "PLANNER_RESPONSE",
                    "model": "gemini-4-carbon-high",
                    "input_tokens": 35_000,
                    "cache_read_tokens": 0,
                    "tool_calls": [
                        {"name": "invoke_subagent", "args": {"Name": "task-runner", "Model": "helium"}},
                        {"name": "invoke_subagent", "args": {"Name": "task-runner", "Model": "helium"}},
                        {"name": "invoke_subagent", "args": {"Name": "task-runner", "Model": "helium"}},
                    ],
                },
            ]
            write_transcript(td, "main-fanout", fanout_entries)
            res_par = audit.analyze_efficiency(
                days=7, roots=[td], ledger_path=os.path.join(td, "none.jsonl")
            )
            se_par = res_par["three_tier"]["shard_exemption"]
            self.assertEqual(se_par["unexempt_missed_swarm_flights"], 1)
            self.assertEqual(se_par["sequential_multi_sub_flights"], 0)

    def test_breaker_halted_110k_with_three_plus_denials_vs_executed(self):
        denial_msg = (
            "tool call denied by pre-tool hook: "
            "🛑 Subagent 110k Hard Cap: Context reached 112,500 tokens (>= 110,000)."
        )
        with tempfile.TemporaryDirectory() as td:
            entries = [
                {"type": "SYSTEM_MESSAGE", "content": "Subagent"},
                {"type": "PLANNER_RESPONSE", "model": "gemini-helium-high", "input_tokens": 98_000, "cache_read_tokens": 0, "tool_calls": [{"name": "read_file", "args": {"Path": "/tmp/a.py"}}]},
                {"type": "PLANNER_RESPONSE", "model": "gemini-helium-high", "input_tokens": 112_500, "cache_read_tokens": 0, "tool_calls": [{"name": "read_file", "args": {"Path": "/tmp/b.py"}}]},
                {"type": "GENERIC", "status": "ERROR", "error": denial_msg},
                {"type": "PLANNER_RESPONSE", "model": "gemini-helium-high", "input_tokens": 113_000, "cache_read_tokens": 0, "tool_calls": [{"name": "run_command", "args": {"CommandLine": "ls"}}]},
                {"type": "GENERIC", "status": "ERROR", "error": denial_msg},
                {"type": "PLANNER_RESPONSE", "model": "gemini-helium-high", "input_tokens": 113_400, "cache_read_tokens": 0, "tool_calls": [{"name": "edit_file", "args": {"Path": "/tmp/c.py"}}]},
                {"type": "GENERIC", "status": "ERROR", "error": denial_msg},
                {"type": "PLANNER_RESPONSE", "model": "gemini-helium-high", "input_tokens": 113_800, "cache_read_tokens": 0, "tool_calls": []},
            ]
            write_transcript(td, "sub-3-denials", entries)
            res = audit.analyze_efficiency(
                days=7, roots=[td], ledger_path=os.path.join(td, "none.jsonl")
            )
            d2 = res["three_tier"]["depth2_integrity"]
            self.assertEqual(d2["subagent_terminal_110k_overshoots"], 1)
            self.assertEqual(d2["subagent_over_110k_violations"], 0)
            self.assertTrue(d2["compliant"])

        with tempfile.TemporaryDirectory() as td:
            entries = [
                {"type": "SYSTEM_MESSAGE", "content": "Subagent"},
                {"type": "PLANNER_RESPONSE", "model": "gemini-helium-high", "input_tokens": 98_000, "cache_read_tokens": 0, "tool_calls": [{"name": "read_file", "args": {"Path": "/tmp/a.py"}}]},
                {"type": "PLANNER_RESPONSE", "model": "gemini-helium-high", "input_tokens": 112_500, "cache_read_tokens": 0, "tool_calls": [{"name": "read_file", "args": {"Path": "/tmp/b.py"}}]},
                {"type": "PLANNER_RESPONSE", "model": "gemini-helium-high", "input_tokens": 115_000, "cache_read_tokens": 0, "tool_calls": [{"name": "run_command", "args": {"CommandLine": "ls"}}]},
                {"type": "PLANNER_RESPONSE", "model": "gemini-helium-high", "input_tokens": 118_000, "cache_read_tokens": 0, "tool_calls": [{"name": "edit_file", "args": {"Path": "/tmp/c.py"}}]},
            ]
            write_transcript(td, "sub-3-exec", entries)
            res = audit.analyze_efficiency(
                days=7, roots=[td], ledger_path=os.path.join(td, "none.jsonl")
            )
            d2 = res["three_tier"]["depth2_integrity"]
            self.assertEqual(d2["subagent_over_110k_violations"], 1)
            self.assertEqual(d2["subagent_terminal_110k_overshoots"], 0)
            self.assertFalse(d2["compliant"])

    def test_top_bloated_models_and_ties_are_deterministic(self):
        with tempfile.TemporaryDirectory() as td:
            # 12 bloated sessions (>120k), including tied peak_ctx with distinct total_tokens and id
            specs = [
                ("z-tie-low-tok", [("zeta-model", 150_000, 100, 0), ("alpha-model", 10_000, 100, 0), ("mid-model", 10_000, 100, 0), ("alpha-model", 10_000, 100, 0)]),
                ("b-tie-hi-tok", [("gemini-4-carbon-high", 150_000, 5_000, 0), ("gemini-neon-high", 110_000, 2_000, 0)]),
                ("a-tie-hi-tok", [("gemini-4-carbon-high", 150_000, 5_000, 0), ("gemini-neon-high", 110_000, 2_000, 0)]),
                ("p-180k", [("gemini-hydrogen-high", 180_000, 500, 0)]),
            ]
            for i in range(8):
                specs.append((f"s-{i:02d}", [("gemini-neon-high", 125_000 + i * 1_000, 500, 0)]))
            for cid, rows in specs:
                write_conv_db(td, cid, rows)

            ledger = os.path.join(td, "none.jsonl")
            res_default = audit.analyze_efficiency(days=7, roots=[td], ledger_path=ledger)
            self.assertEqual(len(res_default["top_bloated"]), 10)

            res = audit.analyze_efficiency(days=7, roots=[td], ledger_path=ledger, top_n=15)
            top = res["top_bloated"]
            self.assertEqual(len(top), 12)
            expected_order = sorted(
                top, key=lambda x: (-x["peak_ctx"], -x["total_tokens"], x["id"])
            )
            self.assertEqual([x["id"] for x in top], [x["id"] for x in expected_order])
            self.assertEqual(
                [x["id"] for x in top[:4]],
                ["p-180k", "a-tie-hi-tok", "b-tie-hi-tok", "z-tie-low-tok"],
            )
            for item in top:
                self.assertEqual(item["models"], sorted(item["models"]))
            by_id = {x["id"]: x for x in top}
            self.assertEqual(
                by_id["z-tie-low-tok"]["models"],
                ["alpha-model", "mid-model", "zeta-model"],
            )

    def test_audit_diagnostics_recovers_from_corrupt_db_pb_and_ledger(self):
        with tempfile.TemporaryDirectory() as td:
            conv_dir = os.path.join(td, "conversations")
            os.makedirs(conv_dir, exist_ok=True)
            # 1 corrupt .db file
            with open(os.path.join(conv_dir, "corrupt.db"), "wb") as fh:
                fh.write(b"not a valid sqlite database")

            # 1 valid .db file containing 1 corrupt protobuf row + 1 valid row
            valid_db = os.path.join(conv_dir, "mixed.db")
            conn = sqlite3.connect(valid_db)
            conn.execute("CREATE TABLE gen_metadata (idx INTEGER PRIMARY KEY, data BLOB)")
            conn.execute("INSERT INTO gen_metadata (idx, data) VALUES (?, ?)", (0, b"\x0a\x05\x01"))
            conn.execute(
                "INSERT INTO gen_metadata (idx, data) VALUES (?, ?)",
                (1, encode_gen_metadata("gemini-4-carbon-high", 45_000, 500, 0)),
            )
            conn.commit()
            conn.close()

            # Ledger with 1 valid line + 1 truncated JSONL line
            ledger = os.path.join(td, "ledger.jsonl")
            with open(ledger, "w", encoding="utf-8") as fh:
                fh.write(json.dumps({
                    "flight_id": "ok-1:0",
                    "conv_id": "ok-1",
                    "ts": _iso_now(),
                    "model": "gemini-4-carbon-high",
                    "peak_ctx": 40_000,
                }) + "\n")
                fh.write('{"flight_id": "truncated\n')

            res = audit.analyze_efficiency(days=7, roots=[td], ledger_path=ledger)
            self.assertEqual(res["total_sessions"], 1)
            self.assertEqual(res["total_calls"], 1)
            self.assertEqual(
                res["diagnostics"],
                {
                    "skipped_corrupt_dbs": 1,
                    "skipped_corrupt_pb_rows": 1,
                    "ledger_corrupt_lines": 1,
                },
            )
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                audit.print_report(res)
            self.assertIn("Diagnostics:", buf.getvalue())

            # Clean workspace omits Diagnostics line
            with tempfile.TemporaryDirectory() as clean_td:
                write_conv_db(clean_td, "clean", [("gemini-4-carbon-high", 30_000, 300, 0)])
                clean_res = audit.analyze_efficiency(
                    days=7, roots=[clean_td], ledger_path=os.path.join(clean_td, "none.jsonl")
                )
                self.assertEqual(
                    clean_res["diagnostics"],
                    {
                        "skipped_corrupt_dbs": 0,
                        "skipped_corrupt_pb_rows": 0,
                        "ledger_corrupt_lines": 0,
                    },
                )
                clean_buf = io.StringIO()
                with contextlib.redirect_stdout(clean_buf):
                    audit.print_report(clean_res)
                self.assertNotIn("Diagnostics:", clean_buf.getvalue())

    def test_glide_path_params_and_diagnostics_report_output(self):
        with tempfile.TemporaryDirectory() as td:
            write_conv_db(
                td,
                "glide-sess",
                [
                    ("gemini-4-carbon-high", 130_000, 500, 0),
                    ("gemini-4-carbon-high", 40_000, 400, 0),
                ],
            )
            ledger = os.path.join(td, "ledger.jsonl")
            with open(ledger, "w", encoding="utf-8") as fh:
                fh.write(json.dumps({
                    "flight_id": "g1:0",
                    "conv_id": "g1",
                    "ts": _iso_now(),
                    "model": "gemini-4-carbon-high",
                    "peak_ctx": 45_000,
                }) + "\n")

            cases = [
                ({"quota_used_pct": 0.85, "hours_since_reset": 48.0}, "CONSERVE"),
                ({"quota_used_pct": 0.50, "hours_since_reset": 150.0}, "AFTERBURNER"),
                ({"quota_remaining_pct": 0.45, "hours_since_reset": 150.0}, "AFTERBURNER"),
                ({"quota_remaining_pct": 0.50, "hours_since_reset": 84.0}, "CRUISE"),
            ]
            for kwargs, expected_state in cases:
                res = audit.analyze_efficiency(
                    days=7, roots=[td], ledger_path=ledger, **kwargs
                )
                self.assertEqual(res["glide_path"]["state"], expected_state)
                buf = io.StringIO()
                with contextlib.redirect_stdout(buf):
                    audit.print_report(res, show_diagnostics=True, ledger_path=ledger)
                out = buf.getvalue()
                self.assertIn(f"Glide Path: {expected_state}", out)
                self.assertIn("[glide-se]", out)
                self.assertIn("[comp:1]", out)
                self.assertIn("Diagnostics:", out)
                self.assertIn("Ledger Health:", out)
                self.assertIn("records_total=1", out)
                self.assertIn("shard_months=none", out)
                self.assertIn("read_errors=0", out)
                self.assertIn("orphan_tmp_files=0", out)

    def test_top_bloated_projection_strips_call_ctxs_while_preserving_epochs(self):
        canonical_keys = {
            "id",
            "title",
            "mtime",
            "calls",
            "peak_ctx",
            "avg_ctx",
            "final_ctx",
            "total_tokens",
            "tokens_over_80k",
            "tokens_over_120k",
            "compactions",
            "health",
            "models",
        }
        with tempfile.TemporaryDirectory() as td:
            write_conv_db(
                td,
                "bloat-comp",
                [
                    ("gemini-4-carbon-high", 130_000, 500, 0),
                    ("gemini-4-carbon-high", 40_000, 400, 0),
                    ("gemini-4-carbon-high", 70_000, 400, 0),
                ],
            )
            res = audit.analyze_efficiency(
                days=7, roots=[td], ledger_path=os.path.join(td, "none.jsonl")
            )
            self.assertEqual(len(res["top_bloated"]), 1)
            top = res["top_bloated"][0]
            self.assertNotIn("call_ctxs", top)
            self.assertEqual(set(top.keys()), canonical_keys)
            self.assertEqual(top["compactions"], 1)
            self.assertEqual(top["peak_ctx"], 130_000)
            self.assertEqual(res["compactions"], 1)
            self.assertEqual(res["s1_rate_pct"], 0.0)

    def test_depth2_cyclic_and_diamond_dag_terminates_fast_and_flags_cycles(self):
        import time

        def _run_graph(pairs: list[tuple[str, list[str]]]):
            with tempfile.TemporaryDirectory() as td:
                for cid, children in pairs:
                    entries = [{"type": "USER_INPUT"}] if cid.startswith("root") else []
                    for ch in children:
                        entries.extend(_spawn_entries("w", "gemini-3-neon", "neon-lead", ch))
                    entries.append(
                        {"type": "PLANNER_RESPONSE", "model": "gemini-3-neon", "input_tokens": 5000}
                    )
                    write_transcript(td, cid, entries)
                t0 = time.perf_counter()
                out = audit.collect_three_tier_telemetry(
                    db_calls_by_cid={},
                    roots=[td],
                    ledger_path=None,
                    cutoff=0,
                    days=0,
                )
                return out["depth2_integrity"], (time.perf_counter() - t0) * 1000.0

        # Self-loop A->A, 2-cycle A->B->A, orphan cycle X<->Y
        cycle_graph = [
            ("root-self", ["self-a"]),
            ("self-a", ["self-a"]),
            ("root-2cyc", ["cyc-a"]),
            ("cyc-a", ["cyc-b"]),
            ("cyc-b", ["cyc-a"]),
            ("orph-x", ["orph-y"]),
            ("orph-y", ["orph-x"]),
        ]
        d2_fwd, ms_fwd = _run_graph(cycle_graph)
        d2_rev, ms_rev = _run_graph(list(reversed(cycle_graph)))
        self.assertLess(ms_fwd, 250.0)
        self.assertLess(ms_rev, 250.0)
        self.assertGreater(d2_fwd["depth_gt2_violations"], 0)
        self.assertFalse(d2_fwd["compliant"])
        self.assertEqual(d2_fwd, d2_rev)

        # 24-node diamond DAG lattice (terminates fast without exponential blowup)
        diamond_entries = {}
        with tempfile.TemporaryDirectory() as td:
            # root -> layer 0 (2 nodes) -> ... -> layer 11 (2 nodes)
            root_e = [{"type": "USER_INPUT"}]
            root_e.extend(_spawn_entries("d0", "gemini-3-neon", "neon-lead", "d-0-0"))
            root_e.extend(_spawn_entries("d1", "gemini-3-neon", "neon-lead", "d-0-1"))
            write_transcript(td, "root-dag", root_e)
            for layer in range(12):
                for j in (0, 1):
                    cid = f"d-{layer}-{j}"
                    ents = []
                    if layer < 11:
                        ents.extend(_spawn_entries("n0", "gemini-4-helium", "task-runner", f"d-{layer+1}-0"))
                        ents.extend(_spawn_entries("n1", "gemini-4-helium", "task-runner", f"d-{layer+1}-1"))
                    ents.append({"type": "PLANNER_RESPONSE", "model": "gemini-4-helium", "input_tokens": 2000})
                    write_transcript(td, cid, ents)
            # Time just the telemetry walk / DAG call
            t0 = time.perf_counter()
            out = audit.collect_three_tier_telemetry(
                db_calls_by_cid={}, roots=[td], ledger_path=None, cutoff=0, days=0
            )
            dt_ms = (time.perf_counter() - t0) * 1000.0
            self.assertLess(dt_ms, 500.0)
            self.assertGreater(out["depth2_integrity"]["depth_gt2_violations"], 0)
            self.assertFalse(out["depth2_integrity"]["compliant"])

    def test_110k_denial_spoofing_and_read_file_conversation_id_immunity(self):
        with tempfile.TemporaryDirectory() as td:
            # Parent invokes a child, reads a file quoting conversationId (must NOT wire fake edge)
            parent_entries = [
                {"type": "USER_INPUT"},
                {
                    "type": "PLANNER_RESPONSE",
                    "model": "gemini-4-carbon-high",
                    "input_tokens": 10_000,
                    "tool_calls": [
                        {"name": "read_file", "args": {"Path": "/tmp/notes.md"}},
                        {
                            "name": "invoke_subagent",
                            "args": {"Role": "w", "Model": "gemini-4-helium", "TypeName": "task-runner"},
                        },
                    ],
                },
                {
                    "type": "GENERIC",
                    "tool_name": "read_file",
                    "status": "DONE",
                    "content": json.dumps({"conversationId": "fake-child-spoof"}),
                },
                {
                    "type": "GENERIC",
                    "tool_name": "invoke_subagent",
                    "status": "DONE",
                    "content": "Created the following subagent:\n"
                    + json.dumps({"conversationId": "real-child"}),
                },
            ]
            # Real child >110k quotes denial text inside GENERIC status=DONE (must NOT count as denial)
            child_entries = [
                {"type": "PLANNER_RESPONSE", "model": "gemini-4-helium", "input_tokens": 50_000},
                {
                    "type": "PLANNER_RESPONSE",
                    "model": "gemini-4-helium",
                    "input_tokens": 115_000,
                    "tool_calls": [{"name": "run_command", "args": {"CommandLine": "echo hi"}}],
                },
                {
                    "type": "GENERIC",
                    "tool_name": "read_file",
                    "status": "DONE",
                    "content": "Subagent 110k Hard Cap: tool call denied by pre-tool hook",
                },
            ]
            write_transcript(td, "parent-1", parent_entries)
            write_transcript(td, "real-child", child_entries)
            write_transcript(
                td,
                "fake-child-spoof",
                [
                    {"type": "USER_INPUT"},
                    {"type": "PLANNER_RESPONSE", "model": "gemini-4-helium", "input_tokens": 120_000},
                ],
            )
            conv_map = {}
            out = audit.collect_three_tier_telemetry(
                db_calls_by_cid={},
                roots=[td],
                ledger_path=None,
                cutoff=0,
                days=0,
                conv_info_out=conv_map,
            )
            self.assertEqual(
                [d["child_cid"] for d in conv_map["parent-1"]["dispatches"]],
                ["real-child"],
            )
            self.assertFalse(conv_map["real-child"]["breaker_halted_110k"])
            self.assertEqual(out["depth2_integrity"]["subagent_over_110k_violations"], 1)

    def test_corrupt_negative_tokens_and_empty_rubric_boundaries(self):
        with tempfile.TemporaryDirectory() as td:
            tp = os.path.join(td, "bad.jsonl")
            with open(tp, "w", encoding="utf-8") as fh:
                fh.write('{"type": "PLANNER_RESPONSE", "input_tokens": "oops", "cache_read_tokens": -9000}\n')
                fh.write("[1, 2, 3]\n")
                fh.write('{"type": "truncated\n')
                fh.write(json.dumps({"type": "PLANNER_RESPONSE", "input_tokens": 5000, "cache_read_tokens": -9000}) + "\n")
            parsed = audit.parse_transcript_for_three_tier(tp, include_epochs=True)
            self.assertEqual(parsed["peak_ctx"], 5000)
            self.assertEqual(parsed["calls_over_110k"], 0)
            self.assertEqual(parsed["calls_le_110k"], 1)

        self.assertEqual(
            audit.extract_epoch_peaks(["bad", None, -50, 40_000, 10_000, 30_000]),
            [40_000, 30_000],
        )
        empty = audit.score_task_flight_v2([])
        self.assertEqual(empty["calls"], 0)
        self.assertFalse(empty["first_pass_clean"])
        self.assertLess(empty["score"], 100.0)

    def test_ledger_corrupt_lines_matches_inspect_ledger_health_across_shards(self):
        with tempfile.TemporaryDirectory() as td:
            shard = os.path.join(td, "ledger.2026-11.jsonl")
            active = os.path.join(td, "ledger.jsonl")
            with open(shard, "w", encoding="utf-8") as fh:
                fh.write(json.dumps({"flight_id": "a:0", "conv_id": "a", "ts": "2026-11-10T00:00:00Z", "peak_ctx": 1000}) + "\n")
                fh.write('{"corrupt_shard\n')
                fh.write("[1, 2]\n")
            with open(active, "w", encoding="utf-8") as fh:
                fh.write(json.dumps({"flight_id": "b:0", "conv_id": "b", "ts": _iso_now(), "peak_ctx": 2000}) + "\n")
                fh.write("{bad active json\n")
                fh.write('"string_row"\n')
            from pathlib import Path
            health = audit.inspect_ledger_health(Path(active))
            expected = int(health["corrupt_json_lines"]) + int(health["invalid_record_lines"])
            self.assertEqual(expected, 4)
            self.assertEqual(audit._count_ledger_corrupt_lines(active), expected)

    def test_analyze_efficiency_latency_budget_under_2s(self):
        import time

        with tempfile.TemporaryDirectory() as td:
            for i in range(15):
                cid = f"sess-{i}"
                write_conv_db(
                    td,
                    cid,
                    [
                        ("gemini-4-carbon-high", 25_000 + i * 500, 300, 0),
                        ("gemini-4-carbon-high", 45_000 + i * 500, 300, 0),
                    ],
                )
                write_transcript(
                    td,
                    cid,
                    [
                        {"type": "USER_INPUT"},
                        {"type": "PLANNER_RESPONSE", "model": "gemini-4-carbon-high", "input_tokens": 25_000},
                        {"type": "GENERIC", "status": "DONE", "content": "ok " * 200},
                        {"type": "PLANNER_RESPONSE", "model": "gemini-4-carbon-high", "input_tokens": 45_000},
                    ],
                )
            t0 = time.perf_counter()
            res = audit.analyze_efficiency(
                days=7, roots=[td], ledger_path=os.path.join(td, "none.jsonl")
            )
            dt = time.perf_counter() - t0
            self.assertEqual(res["total_sessions"], 15)
            self.assertLess(dt, 2.0)

            t1 = time.perf_counter()
            for _ in range(100):
                audit.score_task_flight_v2([40_000, 35_000], tier=2, verified=True, first_pass_clean=False)
                audit.extract_epoch_peaks([40_000, 10_000, 30_000])
            self.assertLess((time.perf_counter() - t1) * 1000.0, 50.0)


if __name__ == "__main__":
    unittest.main()
