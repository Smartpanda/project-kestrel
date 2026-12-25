import importlib.util
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HOOK_PATH = Path(__file__).resolve().parents[1] / "hooks" / "expertise_circuit_breaker.py"


def _load_cb():
    spec = importlib.util.spec_from_file_location("expertise_circuit_breaker", HOOK_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


cb = _load_cb()


class CircuitBreakerSoulsTest(unittest.TestCase):
    def test_path_helpers(self) -> None:
        home = os.path.expanduser("~")
        self.assertEqual(
            cb.normalize_tool_path("  ~/.gemini/config/souls/anansi/SOUL.md  "),
            f"{home}/.gemini/config/souls/anansi/SOUL.md",
        )

        positive_soul_docs = [
            "~/.gemini/config/souls/anansi/SOUL.md",
            "~/.gemini/config/souls/flight-tracker/ENTITY.md",
            "~/.gemini/config/souls/anansi/OPS_LOG.md",
            "~/.gemini/config/souls/anansi/OPS_ARCHIVE.md",
            "~/.gemini/config/souls/anansi/AVATAR_SPEC.md",
            str(Path.home() / "Documents/Vault/Machine/Souls/REGISTRY.yaml"),
            f"/var{Path.home()}/Documents/Vault/Machine/Souls/web-dev/skills.json",
        ]
        for p in positive_soul_docs:
            with self.subTest(soul_doc=p):
                self.assertTrue(cb.is_soul_doc_path(p))
                self.assertTrue(cb.is_skill_or_doc_read(p))

        self.assertTrue(cb.is_ops_log_path("~/.gemini/config/souls/anansi/OPS_LOG.md"))
        self.assertTrue(cb.is_scratch_or_state_path("~/.gemini/config/souls/anansi/OPS_LOG.md"))
        self.assertTrue(
            cb.is_scratch_or_state_path(
                str(Path.home() / "Documents/Vault/Machine/Souls/anansi/OPS_LOG.md")
            )
        )
        self.assertFalse(cb.is_ops_log_path("~/.gemini/config/souls/anansi/SOUL.md"))
        self.assertFalse(cb.is_scratch_or_state_path("~/.gemini/config/souls/anansi/SOUL.md"))

        negative_paths = [
            "Machine/Souls/scripts/sync_agents.py",
            str(Path.home() / "Documents/Vault/Machine/Souls/scripts/sync_agents.py"),
            "Machine/Souls/tests/test_souls_tooling.py",
            str(Path.home() / "Documents/Vault/Machine/Souls/tests/test_souls_tooling.py"),
            "Machine/Souls/scripts/README.md",
            "Machine/Souls/tests/README.md",
        ]
        for p in negative_paths:
            with self.subTest(negative=p):
                self.assertFalse(cb.is_soul_doc_path(p))
                self.assertFalse(cb.is_scratch_or_state_path(p))
                self.assertFalse(cb.is_ops_log_path(p))
                self.assertFalse(cb.is_skill_or_doc_read(p))

        self.assertTrue(
            cb.is_skill_or_doc_read(
                "~/.gemini/config/plugins/execution-director/skills/expertise-gate/references/guide.md"
            )
        )
        self.assertFalse(
            cb.is_skill_or_doc_read(
                "~/.gemini/config/plugins/execution-director/hooks/expertise_circuit_breaker.py"
            )
        )

    def test_main_85k_lock_souls_allow_and_denies(self) -> None:
        state = cb.default_state()
        state["is_subagent"] = False
        state["last_context_tokens"] = 90_000

        allowed_reads = [
            "~/.gemini/config/souls/anansi/SOUL.md",
            "~/.gemini/config/souls/anansi/OPS_LOG.md",
            "~/.gemini/config/souls/anansi/AVATAR_SPEC.md",
            str(Path.home() / "Documents/Vault/Machine/Souls/REGISTRY.yaml"),
        ]
        for p in allowed_reads:
            for _ in range(3):
                res = cb.handle_pre_tool_use(
                    {"toolCall": {"name": "read_file", "args": {"Path": p}}},
                    state,
                )
                self.assertEqual(res.get("decision"), "allow", msg=p)

        for tool in ("write_file", "edit_file"):
            for p in (
                "~/.gemini/config/souls/anansi/OPS_LOG.md",
                str(Path.home() / "Documents/Vault/CURRENT_STATE.md"),
            ):
                res = cb.handle_pre_tool_use(
                    {"toolCall": {"name": tool, "args": {"Path": p}}},
                    state,
                )
                self.assertEqual(res.get("decision"), "allow", msg=f"{tool} {p}")

        sync_script = str(Path.home() / "Documents/Vault/Machine/Souls/scripts/sync_agents.py")
        res_edit = cb.handle_pre_tool_use(
            {"toolCall": {"name": "edit_file", "args": {"Path": sync_script}}},
            state,
        )
        self.assertEqual(res_edit.get("decision"), "deny")

        # Simulate prior read of sync_agents.py then repeat sliced read -> deny at 85k
        state["file_read_ranges"][sync_script] = [[1, 50]]
        res_read = cb.handle_pre_tool_use(
            {
                "toolCall": {
                    "name": "read_file",
                    "args": {"Path": sync_script, "StartLine": 1, "EndLine": 50},
                }
            },
            state,
        )
        self.assertEqual(res_read.get("decision"), "deny")

        res_cmd = cb.handle_pre_tool_use(
            {"toolCall": {"name": "run_command", "args": {"CommandLine": "echo hi"}}},
            state,
        )
        self.assertEqual(res_cmd.get("decision"), "deny")

    def test_subagent_110k_cap_souls_and_scratch(self) -> None:
        state = cb.default_state()
        state["is_subagent"] = True
        state["last_context_tokens"] = 115_000

        for p in (
            "~/.gemini/config/souls/anansi/SOUL.md",
            "~/.gemini/config/plugins/execution-director/skills/expertise-gate/SKILL.md",
        ):
            res = cb.handle_pre_tool_use(
                {"toolCall": {"name": "read_file", "args": {"Path": p}}},
                state,
            )
            self.assertEqual(res.get("decision"), "allow", msg=p)

        for tool in ("edit_file", "write_file"):
            for p in (
                "~/.gemini/config/souls/anansi/OPS_LOG.md",
                str(Path.home() / "Documents/Vault/scratch/notes.md"),
            ):
                res = cb.handle_pre_tool_use(
                    {"toolCall": {"name": tool, "args": {"Path": p}}},
                    state,
                )
                self.assertEqual(res.get("decision"), "allow", msg=f"{tool} {p}")

        sync_script = str(Path.home() / "Documents/Vault/Machine/Souls/scripts/sync_agents.py")
        for tool in ("edit_file", "read_file"):
            res = cb.handle_pre_tool_use(
                {"toolCall": {"name": tool, "args": {"Path": sync_script}}},
                state,
            )
            self.assertEqual(res.get("decision"), "deny", msg=tool)

        res_cmd = cb.handle_pre_tool_use(
            {"toolCall": {"name": "run_command", "args": {"CommandLine": "pytest"}}},
            state,
        )
        self.assertEqual(res_cmd.get("decision"), "deny")

    def test_post_tool_use_repeat_read_exemption_and_gate_hygiene(self) -> None:
        state = cb.default_state()
        soul_tilde = "~/.gemini/config/souls/anansi/SOUL.md"
        soul_vault = str(Path.home() / "Documents/Vault/Machine/Souls/anansi/SOUL.md")

        for p in (soul_tilde, soul_tilde, soul_vault, soul_vault):
            cb.handle_post_tool_use(
                {"toolCall": {"name": "read_file", "args": {"Path": p}}},
                state,
            )

        self.assertEqual(state["bloat_drivers"]["repeated_file_reads"], 0)
        self.assertEqual(state["file_read_counts"], {})
        self.assertEqual(state["file_read_ranges"], {})

        sync_script = str(Path.home() / "Documents/Vault/Machine/Souls/scripts/sync_agents.py")
        for _ in range(2):
            cb.handle_post_tool_use(
                {"toolCall": {"name": "read_file", "args": {"Path": sync_script}}},
                state,
            )
        self.assertEqual(state["bloat_drivers"]["repeated_file_reads"], 1)
        self.assertEqual(state["file_read_counts"].get(sync_script), 2)

        # Scratch write at >=65k marks COMPILE_AND_DELEGATE, never SPRINT_FINISH or edit_cycles
        state["last_context_tokens"] = 70_000
        state["warned_gate_epoch"] = state["checkpoint_epoch"]
        state["gate_action"] = ""
        cb.handle_post_tool_use(
            {"toolCall": {"name": "write_file", "args": {"Path": "scratch/notes.md"}}},
            state,
        )
        self.assertEqual(state["gate_action"], "COMPILE_AND_DELEGATE")
        self.assertEqual(state["edit_cycles"], {})
        self.assertEqual(state["raw_edits"], {})

        # OPS_LOG edit at >=65k without prior warned_gate_epoch still marks COMPILE_AND_DELEGATE
        state2 = cb.default_state()
        state2["last_context_tokens"] = 70_000
        cb.handle_post_tool_use(
            {
                "toolCall": {
                    "name": "edit_file",
                    "args": {"Path": "~/.gemini/config/souls/anansi/OPS_LOG.md"},
                }
            },
            state2,
        )
        self.assertEqual(state2["gate_action"], "COMPILE_AND_DELEGATE")
        self.assertEqual(state2["edit_cycles"], {})
        self.assertEqual(state2["raw_edits"], {})

        # expertise-gate/SKILL.md read still resets thrash counters
        state["consecutive_cmd_failures"] = 2
        cb.handle_post_tool_use(
            {
                "toolCall": {
                    "name": "read_file",
                    "args": {
                        "Path": "~/.gemini/config/plugins/execution-director/skills/expertise-gate/SKILL.md"
                    },
                }
            },
            state,
        )
        self.assertEqual(state["consecutive_cmd_failures"], 0)

    def test_parse_flight_epochs_skips_soul_doc_repeat_reads(self) -> None:
        sync_script = str(Path.home() / "Documents/Vault/Machine/Souls/scripts/sync_agents.py")
        steps = [
            {"type": "USER_INPUT"},
            {
                "type": "PLANNER_RESPONSE",
                "input_tokens": 20000,
                "tool_calls": [
                    {"name": "read_file", "args": {"Path": "~/.gemini/config/souls/anansi/SOUL.md"}},
                    {"name": "read_file", "args": {"Path": "~/.gemini/config/souls/anansi/SOUL.md"}},
                    {"name": "read_file", "args": {"Path": sync_script}},
                    {"name": "read_file", "args": {"Path": sync_script}},
                ],
            },
        ]
        with tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False) as tf:
            for st in steps:
                tf.write(json.dumps(st) + "\n")
            tmp_path = tf.name
        try:
            epochs, _, _ = cb._parse_flight_epochs_internal(tmp_path, full_scan=True)
        finally:
            os.unlink(tmp_path)
        self.assertEqual(len(epochs), 1)
        self.assertEqual(epochs[0]["driver_counts"]["repeated_file_reads"], 1)

    def test_strike_2_state_write_safety(self) -> None:
        state = cb.default_state()
        state["consecutive_cmd_failures"] = 2

        res_ops = cb.handle_pre_tool_use(
            {
                "toolCall": {
                    "name": "edit_file",
                    "args": {"Path": "~/.gemini/config/souls/anansi/OPS_LOG.md"},
                }
            },
            state,
        )
        self.assertEqual(res_ops.get("decision"), "allow")

        sync_script = str(Path.home() / "Documents/Vault/Machine/Souls/scripts/sync_agents.py")
        res_code = cb.handle_pre_tool_use(
            {"toolCall": {"name": "edit_file", "args": {"Path": sync_script}}},
            state,
        )
        self.assertEqual(res_code.get("decision"), "ask")

    def test_pre_invocation_inject_steps_nested_system_message_schema(self) -> None:
        def assert_valid_inject_steps(out: dict, min_steps: int = 1) -> None:
            steps = out.get("injectSteps")
            self.assertIsInstance(steps, list)
            assert isinstance(steps, list)
            self.assertGreaterEqual(len(steps), min_steps)
            for step in steps:
                self.assertIsInstance(step, dict)
                sys_msg_obj = step.get("systemMessage")
                self.assertIsInstance(sys_msg_obj, dict)
                self.assertIsInstance(sys_msg_obj.get("systemMessage"), str)
                self.assertTrue(sys_msg_obj["systemMessage"].strip())

        # Strike-2 failure notice + 25k plan handoff
        st_strike = cb.default_state()
        st_strike["consecutive_cmd_failures"] = 2
        st_strike["plan_handoff_over_25k"] = True
        assert_valid_inject_steps(cb.handle_pre_invocation({}, st_strike), min_steps=2)

        # 50k high-burn climb check (requires transcript with >=6k/call slope)
        steps_50k = [
            {"type": "USER_INPUT"},
            {"type": "PLANNER_RESPONSE", "input_tokens": 45_000, "tool_calls": []},
            {"type": "PLANNER_RESPONSE", "input_tokens": 55_000, "tool_calls": []},
        ]
        with tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False) as tf:
            for st in steps_50k:
                tf.write(json.dumps(st) + "\n")
            tmp_50k = tf.name
        try:
            st_50k = cb.default_state()
            assert_valid_inject_steps(
                cb.handle_pre_invocation({"transcriptPath": tmp_50k}, st_50k)
            )
        finally:
            os.unlink(tmp_50k)

        # 65k approach gate, 75k subagent forecast gate, and 85k hard orchestrator lock
        for ctx, is_subagent in ((68_000, False), (78_000, True), (88_000, False)):
            with self.subTest(ctx=ctx, is_subagent=is_subagent):
                st = cb.default_state()
                st["is_subagent"] = is_subagent
                st["last_context_tokens"] = ctx
                assert_valid_inject_steps(cb.handle_pre_invocation({}, st))

        # SPRINT_FINISH runway exhausted
        st_sprint = cb.default_state()
        st_sprint["checkpoint_epoch"] = 0
        st_sprint["warned_gate_epoch"] = 0
        st_sprint["gate_action"] = "SPRINT_FINISH"
        st_sprint["gate_call_idx"] = 0
        st_sprint["gate_safe_runway_calls"] = 0
        steps_sprint = [
            {"type": "USER_INPUT"},
            {"type": "PLANNER_RESPONSE", "input_tokens": 70_000, "tool_calls": []},
        ]
        with tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False) as tf:
            for st in steps_sprint:
                tf.write(json.dumps(st) + "\n")
            tmp_sprint = tf.name
        try:
            assert_valid_inject_steps(
                cb.handle_pre_invocation({"transcriptPath": tmp_sprint}, st_sprint)
            )
        finally:
            os.unlink(tmp_sprint)


    def test_session_start_preloads_anansi_soul_and_ops_log(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            souls_dir = Path(tmpdir)
            anansi_dir = souls_dir / "anansi"
            anansi_dir.mkdir(parents=True, exist_ok=True)
            (anansi_dir / "SOUL.md").write_text(
                "---\nsoul: anansi\n---\n\n# Anansi Soul Body\nKeep things lean.\n",
                encoding="utf-8",
            )
            (anansi_dir / "OPS_LOG.md").write_text(
                "---\nsoul: anansi\nlog_type: user-log\n---\n\n# Anansi Log\n- **2026-11-23:** Calibrated.\n",
                encoding="utf-8",
            )

            with mock.patch.dict(
                os.environ,
                {
                    "AGY_SOULS_DIR": str(souls_dir),
                    "AGY_ACTIVE_SOUL": "",
                    "AGY_HOST_STACK_ENV": str(souls_dir / "missing_host_stack_env.json"),
                },
            ):
                sub_state = cb.default_state()
                sub_state["is_subagent"] = True
                self.assertEqual(cb.handle_session_start({}, sub_state), {})

                main_state = cb.default_state()
                out = cb.handle_session_start({}, main_state)
                steps = out.get("injectSteps")
                self.assertIsInstance(steps, list)
                self.assertEqual(len(steps), 1)
                msg = steps[0]["systemMessage"]["systemMessage"]
                self.assertIn("Active S.O.U.L Preloaded (anansi", msg)
                self.assertIn("# Anansi Soul Body", msg)
                self.assertIn("# Anansi Log", msg)
                self.assertNotIn("log_type: user-log", msg)
                self.assertNotIn("soul: anansi", msg)

                anansi_out = cb.handle_session_start({"agentName": "anansi"}, cb.default_state())
                anansi_msg = anansi_out["injectSteps"][0]["systemMessage"]["systemMessage"]
                self.assertIn("Active S.O.U.L Preloaded (anansi", anansi_msg)
                self.assertIn("# Anansi Log", anansi_msg)
                self.assertNotIn("# Anansi Soul Body", anansi_msg)

                for skip_agent in (
                    "web-dev",
                    "game-modding",
                    "game-dev",
                    "flight-tracker",
                    "edge-ops",
                    "etl-scribe",
                    "mesh-forge",
                    "verify-gate",
                ):
                    self.assertEqual(cb._build_soul_session_preload({"agentName": skip_agent}), "")

    def _setup_dual_souls_fixture(self, tmpdir: str, active_soul: str) -> tuple[Path, Path]:
        souls_dir = Path(tmpdir)
        for name, title, log_title in (
            ("anansi", "# Anansi Soul Body", "# Anansi Log"),
            ("kestrel", "# Kestrel Soul Body", "# Kestrel Log"),
        ):
            sdir = souls_dir / name
            sdir.mkdir(parents=True, exist_ok=True)
            (sdir / "SOUL.md").write_text(
                f"---\nsoul: {name}\n---\n\n{title}\nLean identity.\n",
                encoding="utf-8",
            )
            (sdir / "OPS_LOG.md").write_text(
                f"---\nsoul: {name}\nlog_type: user-log\n---\n\n{log_title}\n- Calibrated.\n",
                encoding="utf-8",
            )
        env_file = souls_dir / "host_stack_env.json"
        env_file.write_text(json.dumps({"active_soul": active_soul}), encoding="utf-8")
        return souls_dir, env_file

    def test_session_start_preloads_active_soul_from_host_stack_env(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            souls_dir, env_file = self._setup_dual_souls_fixture(tmpdir, "kestrel")
            with mock.patch.dict(
                os.environ,
                {
                    "AGY_SOULS_DIR": str(souls_dir),
                    "AGY_ACTIVE_SOUL": "",
                    "AGY_HOST_STACK_ENV": str(env_file),
                },
            ):
                out = cb.handle_session_start({}, cb.default_state())
                msg = out["injectSteps"][0]["systemMessage"]["systemMessage"]
                self.assertIn("Active S.O.U.L Preloaded (kestrel", msg)
                self.assertIn("# Kestrel Soul Body", msg)
                self.assertIn("# Kestrel Log", msg)
                self.assertNotIn("# Anansi Soul Body", msg)

    def test_session_start_active_soul_env_override_takes_precedence(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            souls_dir, env_file = self._setup_dual_souls_fixture(tmpdir, "kestrel")
            with mock.patch.dict(
                os.environ,
                {
                    "AGY_SOULS_DIR": str(souls_dir),
                    "AGY_ACTIVE_SOUL": "anansi",
                    "AGY_HOST_STACK_ENV": str(env_file),
                },
            ):
                out = cb.handle_session_start({}, cb.default_state())
                msg = out["injectSteps"][0]["systemMessage"]["systemMessage"]
                self.assertIn("Active S.O.U.L Preloaded (anansi", msg)
                self.assertIn("# Anansi Soul Body", msg)
                self.assertIn("# Anansi Log", msg)
                self.assertNotIn("# Kestrel Soul Body", msg)

    def test_session_start_explicit_orchestrator_agent_omits_duplicate_soul(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            souls_dir, env_file = self._setup_dual_souls_fixture(tmpdir, "kestrel")
            with mock.patch.dict(
                os.environ,
                {
                    "AGY_SOULS_DIR": str(souls_dir),
                    "AGY_ACTIVE_SOUL": "",
                    "AGY_HOST_STACK_ENV": str(env_file),
                },
            ):
                k_out = cb.handle_session_start({"agentName": "kestrel"}, cb.default_state())
                k_msg = k_out["injectSteps"][0]["systemMessage"]["systemMessage"]
                self.assertIn("Active S.O.U.L Preloaded (kestrel", k_msg)
                self.assertIn("# Kestrel Log", k_msg)
                self.assertNotIn("# Kestrel Soul Body", k_msg)

                a_out = cb.handle_session_start({"agentName": "anansi"}, cb.default_state())
                a_msg = a_out["injectSteps"][0]["systemMessage"]["systemMessage"]
                self.assertIn("Active S.O.U.L Preloaded (anansi", a_msg)
                self.assertIn("# Anansi Log", a_msg)
                self.assertNotIn("# Anansi Soul Body", a_msg)
                self.assertNotIn("# Kestrel", a_msg)

    def test_session_start_missing_or_invalid_active_soul_falls_back_to_anansi(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            souls_dir, env_file = self._setup_dual_souls_fixture(tmpdir, "ghost-soul")
            with mock.patch.dict(
                os.environ,
                {
                    "AGY_SOULS_DIR": str(souls_dir),
                    "AGY_ACTIVE_SOUL": "",
                    "AGY_HOST_STACK_ENV": str(env_file),
                },
            ):
                out = cb.handle_session_start({}, cb.default_state())
                msg = out["injectSteps"][0]["systemMessage"]["systemMessage"]
                self.assertIn("Active S.O.U.L Preloaded (anansi", msg)
                self.assertIn("# Anansi Soul Body", msg)
                self.assertIn("# Anansi Log", msg)

            with mock.patch.dict(
                os.environ,
                {
                    "AGY_SOULS_DIR": str(souls_dir),
                    "AGY_ACTIVE_SOUL": "../kestrel",
                    "AGY_HOST_STACK_ENV": str(env_file),
                },
            ):
                out = cb.handle_session_start({}, cb.default_state())
                msg = out["injectSteps"][0]["systemMessage"]["systemMessage"]
                self.assertIn("Active S.O.U.L Preloaded (anansi", msg)
                self.assertIn("# Anansi Soul Body", msg)

    def test_plan_mode_inline_read_guard_and_transcript_detection(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            big1 = root / "big1.py"
            big2 = root / "big2.py"
            small3 = root / "small3.py"
            big1.write_text("\n".join(f"line {i}" for i in range(300)), encoding="utf-8")
            big2.write_text("\n".join(f"line {i}" for i in range(300)), encoding="utf-8")
            small3.write_text("\n".join(f"line {i}" for i in range(20)), encoding="utf-8")

            # 1. Explicit enter_plan_mode / exit_plan_mode lifecycle
            state = cb.default_state()
            state["last_context_tokens"] = 10_000
            cb.handle_post_tool_use({"toolCall": {"name": "enter_plan_mode", "args": {}}}, state)
            self.assertTrue(state["in_plan_mode"])
            self.assertEqual(state["bloat_drivers"]["plan_spikes"], 0)
            self.assertEqual(state["plan_entry_ctx"], 10_000)

            # Unsliced or >250L read on >250L file is denied
            res_unsliced = cb.handle_pre_tool_use(
                {"toolCall": {"name": "read_file", "args": {"Path": str(big1)}}}, state
            )
            self.assertEqual(res_unsliced.get("decision"), "deny")
            self.assertIn("Plan-Mode Large-Read Guard (plan_spikes prevention)", res_unsliced["reason"])

            res_wide = cb.handle_pre_tool_use(
                {
                    "toolCall": {
                        "name": "read_file",
                        "args": {"Path": str(big1), "StartLine": 1, "EndLine": 260},
                    }
                },
                state,
            )
            self.assertEqual(res_wide.get("decision"), "deny")
            self.assertIn("Plan-Mode Large-Read Guard (plan_spikes prevention)", res_wide["reason"])

            # 2 bounded slices on big1.py allowed; 3rd slice denied
            for start, end in ((1, 100), (101, 200)):
                call = {
                    "toolCall": {
                        "name": "read_file",
                        "args": {"Path": str(big1), "StartLine": start, "EndLine": end},
                    }
                }
                self.assertEqual(cb.handle_pre_tool_use(call, state).get("decision"), "allow")
                cb.handle_post_tool_use(call, state)
            res_slice3 = cb.handle_pre_tool_use(
                {
                    "toolCall": {
                        "name": "read_file",
                        "args": {"Path": str(big1), "StartLine": 201, "EndLine": 250},
                    }
                },
                state,
            )
            self.assertEqual(res_slice3.get("decision"), "deny")
            self.assertIn("Plan-Mode Slice-Paging Guard (plan_spikes prevention)", res_slice3["reason"])

            # 2nd distinct file allowed; 3rd distinct file denied
            call2 = {
                "toolCall": {
                    "name": "read_file",
                    "args": {"Path": str(big2), "StartLine": 1, "EndLine": 50},
                }
            }
            self.assertEqual(cb.handle_pre_tool_use(call2, state).get("decision"), "allow")
            cb.handle_post_tool_use(call2, state)

            res_3rd_file = cb.handle_pre_tool_use(
                {
                    "toolCall": {
                        "name": "read_file",
                        "args": {"Path": str(small3), "StartLine": 1, "EndLine": 10},
                    }
                },
                state,
            )
            self.assertEqual(res_3rd_file.get("decision"), "deny")
            self.assertIn("Plan-Mode Multi-File Read Guard (plan_spikes prevention)", res_3rd_file["reason"])

            # Soul/entity/skill/scratch docs stay allowed even at >=25k
            state["last_context_tokens"] = 25_000
            for exempt in (
                "~/.gemini/config/souls/flight-tracker/ENTITY.md",
                "~/.gemini/config/souls/anansi/SOUL.md",
                "~/.gemini/config/plugins/execution-director/skills/expertise-gate/SKILL.md",
                "scratch/handoff.md",
            ):
                self.assertEqual(
                    cb.handle_pre_tool_use(
                        {"toolCall": {"name": "read_file", "args": {"Path": exempt}}}, state
                    ).get("decision"),
                    "allow",
                    msg=exempt,
                )

            # Workspace file denied at >=25k
            res_25k = cb.handle_pre_tool_use(
                {
                    "toolCall": {
                        "name": "read_file",
                        "args": {"Path": str(big1), "StartLine": 1, "EndLine": 10},
                    }
                },
                state,
            )
            self.assertEqual(res_25k.get("decision"), "deny")
            self.assertIn("Plan-Mode 25k Read Guard (plan_spikes prevention)", res_25k["reason"])

            # Subagent ignores plan-mode read guards
            sub_state = cb.default_state()
            sub_state["is_subagent"] = True
            sub_state["in_plan_mode"] = True
            sub_state["last_context_tokens"] = 30_000
            self.assertEqual(
                cb.handle_pre_tool_use(
                    {"toolCall": {"name": "read_file", "args": {"Path": str(big1)}}}, sub_state
                ).get("decision"),
                "allow",
            )

            # exit_plan_mode unlocks inline reads and records 10k -> 25k spike
            cb.handle_post_tool_use({"toolCall": {"name": "exit_plan_mode", "args": {}}}, state)
            self.assertFalse(state["in_plan_mode"])
            self.assertEqual(state["plan_read_files"], {})
            self.assertEqual(state["bloat_drivers"]["plan_spikes"], 1)
            self.assertTrue(state["plan_handoff_over_25k"])
            self.assertEqual(
                cb.handle_pre_tool_use(
                    {
                        "toolCall": {
                            "name": "read_file",
                            "args": {"Path": str(small3), "StartLine": 1, "EndLine": 10},
                        }
                    },
                    state,
                ).get("decision"),
                "allow",
            )

            # 2. Orchestrator transcript detection & [plan review anchor reset
            tp = root / "transcript.jsonl"
            steps = [
                {"type": "USER_INPUT", "step_index": 0, "content": "/plan test"},
                {
                    "type": "PLANNER_RESPONSE",
                    "step_index": 1,
                    "model": "gemini-pro-orchestrator",
                    "input_tokens": 10_000,
                    "tool_calls": [],
                },
            ]
            tp.write_text("\n".join(json.dumps(s) for s in steps) + "\n", encoding="utf-8")

            tstate = cb.default_state()
            for fpath in (big1, big2):
                call = {
                    "transcriptPath": str(tp),
                    "toolCall": {
                        "name": "read_file",
                        "args": {"Path": str(fpath), "StartLine": 1, "EndLine": 50},
                    },
                }
                self.assertEqual(cb.handle_pre_tool_use(call, tstate).get("decision"), "allow")
                cb.handle_post_tool_use(call, tstate)
            self.assertTrue(tstate["transcript_plan_mode"])
            self.assertEqual(tstate["plan_phase_step_anchor"], 0)
            res_t3 = cb.handle_pre_tool_use(
                {
                    "transcriptPath": str(tp),
                    "toolCall": {"name": "read_file", "args": {"Path": str(small3)}},
                },
                tstate,
            )
            self.assertEqual(res_t3.get("decision"), "deny")

            # Transcript exit clears transcript_plan_mode
            steps.extend(
                [
                    {
                        "type": "PLANNER_RESPONSE",
                        "step_index": 2,
                        "model": "gemini-pro-orchestrator",
                        "input_tokens": 11_000,
                        "tool_calls": [{"name": "exit_plan_mode"}],
                    },
                    {"type": "GENERIC", "step_index": 3, "content": "Plan mode is off."},
                ]
            )
            tp.write_text("\n".join(json.dumps(s) for s in steps) + "\n", encoding="utf-8")
            self.assertEqual(
                cb.handle_pre_tool_use(
                    {
                        "transcriptPath": str(tp),
                        "toolCall": {"name": "read_file", "args": {"Path": str(small3)}},
                    },
                    tstate,
                ).get("decision"),
                "allow",
            )
            self.assertFalse(tstate["transcript_plan_mode"])

            # New [plan review anchor resets plan_read_files and re-engages guard
            steps.extend(
                [
                    {
                        "type": "SYSTEM_MESSAGE",
                        "step_index": 4,
                        "content": "[plan review] Plan mode is on",
                    },
                    {
                        "type": "PLANNER_RESPONSE",
                        "step_index": 5,
                        "model": "gemini-pro-orchestrator",
                        "input_tokens": 12_000,
                        "tool_calls": [],
                    },
                ]
            )
            tp.write_text("\n".join(json.dumps(s) for s in steps) + "\n", encoding="utf-8")
            self.assertEqual(
                cb.handle_pre_tool_use(
                    {
                        "transcriptPath": str(tp),
                        "toolCall": {
                            "name": "read_file",
                            "args": {"Path": str(small3), "StartLine": 1, "EndLine": 10},
                        },
                    },
                    tstate,
                ).get("decision"),
                "allow",
            )
            self.assertTrue(tstate["transcript_plan_mode"])
            self.assertEqual(tstate["plan_phase_step_anchor"], 4)

    def test_ops_archive_telemetry_session_start_and_report(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            souls_dir = root / "souls"
            anansi_dir = souls_dir / "anansi"
            ft_dir = souls_dir / "flight-tracker"
            anansi_dir.mkdir(parents=True)
            ft_dir.mkdir(parents=True)
            (anansi_dir / "SOUL.md").write_text("# Anansi\n", encoding="utf-8")
            (anansi_dir / "OPS_LOG.md").write_text("# Log\n", encoding="utf-8")
            (anansi_dir / "OPS_ARCHIVE.md").write_text(
                "- [evicted:2026-11-23] [graduated:SKILL.md] already promoted\n"
                "- [evicted:2026-11-23] [wont-graduate:one-off] dismissed\n",
                encoding="utf-8",
            )
            ledger = root / "ledger.jsonl"

            with mock.patch.dict(
                os.environ,
                {"AGY_SOULS_DIR": str(souls_dir), "AGY_FLIGHT_LEDGER_PATH": str(ledger)},
            ):
                total0, by0 = cb.scan_ops_archive_ungraduated()
                self.assertEqual((total0, by0), (0, {}))
                out0 = cb.handle_session_start({}, cb.default_state())
                self.assertEqual(len(out0["injectSteps"]), 1)
                self.assertNotIn("OPS Archive Debt", out0["injectSteps"][0]["systemMessage"]["systemMessage"])
                self.assertEqual(cb.handle_session_start({"agentName": "flight-tracker"}, cb.default_state()), {})
                rep0 = cb.format_report(cb.load_calibration_summary())
                self.assertIn("OPS Archive (ungraduated): 0 across all souls/entities", rep0)

                # <=5 recent items are counted by scanner/report but suppressed in SessionStart
                (anansi_dir / "OPS_ARCHIVE.md").write_text(
                    "- [evicted:2026-11-23] [GRADUATED:SKILL.md] promoted\n"
                    "- [evicted:2026-11-23] [WONT-GRADUATE:noise] dismissed\n"
                    "- [evicted:2026-11-23] first ungraduated item\n"
                    "- [evicted:2026-11-24] second ungraduated item\n",
                    encoding="utf-8",
                )
                (ft_dir / "OPS_ARCHIVE.md").write_text(
                    "- [evicted:2026-11-24] tandem ungraduated item\n",
                    encoding="utf-8",
                )
                self.assertEqual(
                    cb.scan_ops_archive_ungraduated(),
                    (3, {"anansi": 2, "flight-tracker": 1}),
                )
                out_recent = cb.handle_session_start({}, cb.default_state())
                self.assertEqual(len(out_recent["injectSteps"]), 1)
                self.assertNotIn("OPS Archive Debt", out_recent["injectSteps"][0]["systemMessage"]["systemMessage"])

                # Entry >7 days old surfaces OPS Archive Debt even when total <= 5
                (anansi_dir / "OPS_ARCHIVE.md").write_text(
                    "- [evicted:2026-11-23] [GRADUATED:SKILL.md] promoted\n"
                    "- [evicted:2026-11-23] **2020-01-01 [old]:** first ungraduated item\n"
                    "- [evicted:2026-11-24] second ungraduated item\n",
                    encoding="utf-8",
                )

                # Without scoreboard, flight-tracker specialist gets {}
                self.assertEqual(
                    cb.handle_session_start({"agentName": "flight-tracker"}, cb.default_state()),
                    {},
                )
                out_main = cb.handle_session_start({}, cb.default_state())
                self.assertEqual(len(out_main["injectSteps"]), 1)
                self.assertIn(
                    "OPS Archive Debt: 3 ungraduated (anansi:2, flight-tracker:1)",
                    out_main["injectSteps"][0]["systemMessage"]["systemMessage"],
                )

                # With >=3 main epochs, scoreboard header includes archive count
                records = [
                    {
                        "flight_id": f"c{i}:0",
                        "is_subagent": False,
                        "touchdown_ctx": 60_000,
                        "peak_ctx": 60_000,
                        "calls": 8,
                        "top_driver": "clean",
                        "slopes": {"climb_0_50k": 2000, "mid_50_80k": 2500, "post_80k": 0, "recent_5": 2000},
                    }
                    for i in range(3)
                ]
                ledger.write_text("\n".join(json.dumps(r) for r in records) + "\n", encoding="utf-8")
                out_sb = cb.handle_session_start({}, cb.default_state())
                self.assertEqual(len(out_sb["injectSteps"]), 1)
                msg_sb = out_sb["injectSteps"][0]["systemMessage"]["systemMessage"]
                self.assertIn("| archive 3 ungrad", msg_sb)
                self.assertIn("OPS Archive Debt: 3 ungraduated (anansi:2, flight-tracker:1)", msg_sb)

                rep3 = cb.format_report(cb.load_calibration_summary())
                self.assertIn("OPS Archive (ungraduated): 3 (anansi=2, flight-tracker=1)", rep3)

    def test_tail_window_256kb_anchor_preserved_and_model_transition_clears_plan_mode(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            f1 = root / "f1.py"
            f2 = root / "f2.py"
            f3 = root / "f3.py"
            f1.write_text("x = 1\n", encoding="utf-8")
            f2.write_text("y = 2\n", encoding="utf-8")
            f3.write_text("z = 3\n", encoding="utf-8")

            # Oversized single-line tail (>256KB with no newline) must skip cleanly without misparsing
            oversized = root / "oversized.jsonl"
            oversized.write_bytes(
                b"x" * (cb.TAIL_READ_BYTES + 4096)
                + b'{"type":"PLANNER_RESPONSE","input_tokens":50000,"model":"gemini-pro-orchestrator"}'
            )
            self.assertEqual(
                cb._peek_live_transcript_state(oversized),
                (False, None, False, -1, -1, False, False),
            )

            # >256KB tail where USER_INPUT scrolled out while orchestrator step remains in tail
            tp = root / "tail_scroll.jsonl"
            head_user = json.dumps({"type": "USER_INPUT", "step_index": 0, "content": "/plan big"})
            filler = json.dumps({"type": "GENERIC", "step_index": 1, "content": "A" * 4000})
            filler_lines = [filler] * ((cb.TAIL_READ_BYTES // len(filler)) + 15)
            orch_step = json.dumps(
                {
                    "type": "PLANNER_RESPONSE",
                    "step_index": 90,
                    "model": "gemini-pro-orchestrator",
                    "input_tokens": 15_000,
                    "tool_calls": [],
                }
            )
            tp.write_text("\n".join([head_user, *filler_lines, orch_step]) + "\n", encoding="utf-8")

            state = cb.default_state()
            state["plan_phase_step_anchor"] = 0
            state["plan_read_files"] = {str(f1): 1}

            res_f2 = cb.handle_pre_tool_use(
                {
                    "transcriptPath": str(tp),
                    "toolCall": {"name": "read_file", "args": {"Path": str(f2)}},
                },
                state,
            )
            self.assertEqual(res_f2.get("decision"), "allow")
            self.assertTrue(state["transcript_plan_mode"])
            self.assertEqual(state["plan_read_files"], {str(f1): 1})
            cb.handle_post_tool_use(
                {
                    "transcriptPath": str(tp),
                    "toolCall": {"name": "read_file", "args": {"Path": str(f2)}},
                },
                state,
            )
            self.assertEqual(state["plan_read_files"], {str(f1): 1, str(f2): 1})

            res_f3 = cb.handle_pre_tool_use(
                {
                    "transcriptPath": str(tp),
                    "toolCall": {"name": "read_file", "args": {"Path": str(f3)}},
                },
                state,
            )
            self.assertEqual(res_f3.get("decision"), "deny")
            self.assertIn("Plan-Mode Multi-File Read Guard", res_f3["reason"])

            # Non-orchestrator PLANNER_RESPONSE after orchestrator under same anchor clears transcript_plan_mode
            exec_step = json.dumps(
                {
                    "type": "PLANNER_RESPONSE",
                    "step_index": 91,
                    "model": "gemini-3-pro",
                    "input_tokens": 16_000,
                    "tool_calls": [],
                }
            )
            with tp.open("a", encoding="utf-8") as fh:
                fh.write(exec_step + "\n")

            res_f3_after = cb.handle_pre_tool_use(
                {
                    "transcriptPath": str(tp),
                    "toolCall": {"name": "read_file", "args": {"Path": str(f3)}},
                },
                state,
            )
            self.assertEqual(res_f3_after.get("decision"), "allow")
            self.assertFalse(state["transcript_plan_mode"])

    def test_true_plan_spikes_calibration_live_and_offline(self) -> None:
        # Live handle_post_tool_use calibration
        cases = [
            (12_000, 18_000, 0, False),
            (12_000, 28_000, 1, True),
            (32_000, 36_000, 0, False),
            (32_000, 45_000, 1, True),
        ]
        for entry_ctx, peak_ctx, expected_spikes, expected_handoff in cases:
            with self.subTest(entry=entry_ctx, peak=peak_ctx):
                st = cb.default_state()
                st["last_context_tokens"] = entry_ctx
                cb.handle_post_tool_use({"toolCall": {"name": "enter_plan_mode", "args": {}}}, st)
                self.assertEqual(st["bloat_drivers"]["plan_spikes"], 0)
                st["last_context_tokens"] = peak_ctx
                cb.handle_post_tool_use(
                    {"toolCall": {"name": "read_file", "args": {"Path": "scratch/plan.md"}}},
                    st,
                )
                cb.handle_post_tool_use({"toolCall": {"name": "exit_plan_mode", "args": {}}}, st)
                self.assertEqual(st["bloat_drivers"]["plan_spikes"], expected_spikes)
                self.assertEqual(st["plan_handoff_over_25k"], expected_handoff)
                self.assertEqual(st["plan_entry_ctx"], 0)
                self.assertEqual(st["plan_peak_ctx"], 0)

        # Offline _parse_flight_epochs_internal calibration across orchestrator + enter_plan_mode
        steps = [
            {"type": "USER_INPUT", "content": "/plan clean"},
            {"type": "PLANNER_RESPONSE", "model": "gemini-pro-orchestrator", "input_tokens": 12_000, "tool_calls": []},
            {"type": "PLANNER_RESPONSE", "model": "gemini-pro-orchestrator", "input_tokens": 18_000, "tool_calls": [{"name": "exit_plan_mode"}]},
            {"type": "SYSTEM_MESSAGE", "content": "[plan review] Plan mode is on"},
            {"type": "PLANNER_RESPONSE", "model": "gemini-pro-orchestrator", "input_tokens": 12_000, "tool_calls": []},
            {"type": "PLANNER_RESPONSE", "model": "gemini-pro-orchestrator", "input_tokens": 28_000, "tool_calls": []},
            {"type": "PLANNER_RESPONSE", "model": "gemini-3-pro", "input_tokens": 30_000, "tool_calls": []},
            {"type": "PLANNER_RESPONSE", "model": "gemini-3-pro", "input_tokens": 32_000, "tool_calls": [{"name": "enter_plan_mode"}]},
            {"type": "PLANNER_RESPONSE", "model": "gemini-3-pro", "input_tokens": 36_000, "tool_calls": [{"name": "exit_plan_mode"}]},
            {"type": "PLANNER_RESPONSE", "model": "gemini-3-pro", "input_tokens": 32_000, "tool_calls": [{"name": "enter_plan_mode"}]},
            {"type": "PLANNER_RESPONSE", "model": "gemini-3-pro", "input_tokens": 45_000, "tool_calls": []},
        ]
        with tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False) as tf:
            for st in steps:
                tf.write(json.dumps(st) + "\n")
            tmp_path = tf.name
        try:
            epochs, _, _ = cb._parse_flight_epochs_internal(tmp_path, full_scan=True)
        finally:
            os.unlink(tmp_path)
        self.assertEqual(len(epochs), 1)
        self.assertEqual(epochs[0]["driver_counts"]["plan_spikes"], 2)

    def test_high_baseline_plan_mode_read_guard_preserves_slice_budget(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            big1 = root / "big1.py"
            big2 = root / "big2.py"
            small3 = root / "small3.py"
            big1.write_text("\n".join(f"line {i}" for i in range(300)), encoding="utf-8")
            big2.write_text("\n".join(f"line {i}" for i in range(300)), encoding="utf-8")
            small3.write_text("\n".join(f"line {i}" for i in range(20)), encoding="utf-8")

            state = cb.default_state()
            state["last_context_tokens"] = 29_500
            cb.handle_post_tool_use({"toolCall": {"name": "enter_plan_mode", "args": {}}}, state)
            self.assertEqual(state["plan_entry_ctx"], 29_500)

            state["last_context_tokens"] = 30_100
            res_wide = cb.handle_pre_tool_use(
                {
                    "toolCall": {
                        "name": "read_file",
                        "args": {"Path": str(big1), "StartLine": 1, "EndLine": 260},
                    }
                },
                state,
            )
            self.assertEqual(res_wide.get("decision"), "deny")
            self.assertIn("Plan-Mode Large-Read Guard", res_wide["reason"])

            for fpath, start, end in ((big1, 1, 100), (big2, 1, 50)):
                call = {
                    "toolCall": {
                        "name": "read_file",
                        "args": {"Path": str(fpath), "StartLine": start, "EndLine": end},
                    }
                }
                self.assertEqual(cb.handle_pre_tool_use(call, state).get("decision"), "allow")
                cb.handle_post_tool_use(call, state)

            res_3rd = cb.handle_pre_tool_use(
                {
                    "toolCall": {
                        "name": "read_file",
                        "args": {"Path": str(small3), "StartLine": 1, "EndLine": 10},
                    }
                },
                state,
            )
            self.assertEqual(res_3rd.get("decision"), "deny")
            self.assertIn("Plan-Mode Multi-File Read Guard", res_3rd["reason"])

            slice2 = {
                "toolCall": {
                    "name": "read_file",
                    "args": {"Path": str(big1), "StartLine": 101, "EndLine": 200},
                }
            }
            self.assertEqual(cb.handle_pre_tool_use(slice2, state).get("decision"), "allow")
            cb.handle_post_tool_use(slice2, state)

            res_slice3 = cb.handle_pre_tool_use(
                {
                    "toolCall": {
                        "name": "read_file",
                        "args": {"Path": str(big1), "StartLine": 201, "EndLine": 250},
                    }
                },
                state,
            )
            self.assertEqual(res_slice3.get("decision"), "deny")
            self.assertIn("Plan-Mode Slice-Paging Guard", res_slice3["reason"])

            state["last_context_tokens"] = 39_500
            res_spike = cb.handle_pre_tool_use(
                {
                    "toolCall": {
                        "name": "read_file",
                        "args": {"Path": str(big1), "StartLine": 1, "EndLine": 10},
                    }
                },
                state,
            )
            self.assertEqual(res_spike.get("decision"), "deny")
            self.assertIn("Plan-Mode 25k Read Guard", res_spike["reason"])
            self.assertIn("39,500", res_spike["reason"])
            self.assertIn("29,500", res_spike["reason"])

            for exempt in (
                "~/.gemini/config/plugins/execution-director/skills/expertise-gate/SKILL.md",
                "~/.gemini/config/souls/flight-tracker/ENTITY.md",
                "~/.gemini/config/souls/flight-tracker/OPS_ARCHIVE.md",
                "scratch/handoff.md",
                str(Path.home() / ".gemini/antigravity/brain/test/scratch/handoff.md"),
            ):
                self.assertEqual(
                    cb.handle_pre_tool_use(
                        {"toolCall": {"name": "read_file", "args": {"Path": exempt}}}, state
                    ).get("decision"),
                    "allow",
                    msg=exempt,
                )

    def test_session_start_ops_archive_debt_mentions_learn_and_flight_tracker(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            souls_dir = root / "souls"
            anansi_dir = souls_dir / "anansi"
            anansi_dir.mkdir(parents=True)
            (anansi_dir / "OPS_ARCHIVE.md").write_text(
                "- [evicted:2026-11-24] **2020-01-01 [sticky]:** ungraduated sticky rule\n",
                encoding="utf-8",
            )
            ledger = root / "ledger.jsonl"

            with mock.patch.dict(
                os.environ,
                {"AGY_SOULS_DIR": str(souls_dir), "AGY_FLIGHT_LEDGER_PATH": str(ledger)},
            ):
                out = cb.handle_session_start({}, cb.default_state())
                msg = out["injectSteps"][0]["systemMessage"]["systemMessage"]
                self.assertIn("OPS Archive Debt: 1 ungraduated (anansi:1)", msg)
                self.assertIn("promote recurring fixes to SKILL.md / FINDINGS.md", msg)
                self.assertIn("/learn", msg)
                self.assertIn("flight-tracker", msg)

    def test_pre_invocation_expertise_gate_mentions_boost_and_learn(self) -> None:
        state = cb.default_state()
        state["consecutive_cmd_failures"] = 2
        out = cb.handle_pre_invocation({}, state)
        msg = out["injectSteps"][0]["systemMessage"]["systemMessage"]
        self.assertIn(
            '🛑 EXPERTISE GATE TRIPPED ("Enthusiasm is a poor substitute for expertise"):',
            msg,
        )
        self.assertIn(str(cb.SKILL_PATH), msg)
        self.assertIn("/boost", msg)
        self.assertIn("/plan", msg)
        self.assertIn("/learn", msg)

    def test_pre_tool_use_85k_lock_denies_swarm_add_allows_swarm_status_and_kill(self) -> None:
        state = cb.default_state()
        state["is_subagent"] = False
        state["last_context_tokens"] = 84_999
        self.assertEqual(
            cb.handle_pre_tool_use(
                {"toolCall": {"name": "swarm", "args": {"action": "add"}}},
                state,
            ).get("decision"),
            "allow",
        )

        state["last_context_tokens"] = 85_000
        for raw_action in ("add", " ADD "):
            res_add = cb.handle_pre_tool_use(
                {"toolCall": {"name": "swarm", "args": {"action": raw_action}}},
                state,
            )
            self.assertEqual(res_add.get("decision"), "deny", msg=raw_action)
            self.assertIn('swarm(action="add")', res_add["reason"])
            self.assertIn("invoke_subagent", res_add["reason"])
            self.assertIn("/compact", res_add["reason"])

        for allowed_action in ("status", "models", "kill", "title", "model"):
            res_ok = cb.handle_pre_tool_use(
                {"toolCall": {"name": "swarm", "args": {"action": allowed_action}}},
                state,
            )
            self.assertEqual(res_ok.get("decision"), "allow", msg=allowed_action)

        steps_85k = [
            {"type": "USER_INPUT"},
            {"type": "PLANNER_RESPONSE", "input_tokens": 86_000, "tool_calls": []},
        ]
        with tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False) as tf:
            for st in steps_85k:
                tf.write(json.dumps(st) + "\n")
            tmp_85k = tf.name
        try:
            st_85k = cb.default_state()
            out_85k = cb.handle_pre_invocation({"transcriptPath": tmp_85k}, st_85k)
            sys_obj = out_85k["injectSteps"][-1]["systemMessage"]
            self.assertIn("85k HARD ORCHESTRATOR LOCK", sys_obj["systemMessage"])
            self.assertIn('swarm(action="add")', sys_obj["systemMessage"])
            self.assertIn("status", sys_obj["systemMessage"])
            self.assertIn("kill", sys_obj["systemMessage"])
            self.assertIn('swarm(action="add")', sys_obj["metadata"]["user_markdown"])
        finally:
            os.unlink(tmp_85k)


    def test_normalize_tool_call_handles_non_dict_and_json_string_args(self) -> None:
        self.assertEqual(
            cb._normalize_tool_call(
                {"toolCall": None, "toolName": "read_file", "toolArgs": '{"Path": "/tmp/a.py"}'}
            ),
            ("read_file", {"Path": "/tmp/a.py"}),
        )
        self.assertEqual(
            cb._normalize_tool_call(
                {"toolCall": ["bad"], "toolName": "swarm", "tool_input": {"action": "add"}}
            ),
            ("swarm", {"action": "add"}),
        )
        self.assertEqual(
            cb._normalize_tool_call({"toolCall": {"name": "run_command", "args": '["bad"]'}}),
            ("run_command", {}),
        )
        self.assertEqual(
            cb._normalize_tool_call({"toolCall": {"name": "run_command", "args": "{bad"}}),
            ("run_command", {}),
        )
        self.assertEqual(
            cb._normalize_tool_call({"toolCall": {"name": "run_command", "args": 42}}),
            ("run_command", {}),
        )

        st = cb.default_state()
        self.assertEqual(
            cb.handle_post_tool_use(
                {"toolCall": "bad", "toolName": "read_file", "toolArgs": '{"Path": "/tmp/x.py"}'},
                st,
            ),
            {},
        )
        self.assertEqual(
            cb.handle_pre_tool_use({"toolCall": {"name": "run_command", "args": ["not-dict"]}}, st).get("decision"),
            "allow",
        )

        sub_state = cb.default_state()
        sub_state["is_subagent"] = True
        sub_state["last_context_tokens"] = 110_000
        res_deny = cb.handle_pre_tool_use(
            {"toolCall": {"name": "swarm", "args": '{"action": " ADD "}'}},
            sub_state,
        )
        self.assertEqual(res_deny.get("decision"), "deny")
        self.assertIn("110k", res_deny["reason"])

        for ok_tool, ok_args in (
            ("swarm", {"action": "status"}),
            ("swarm", {"action": "models"}),
            ("swarm", {"action": "kill"}),
            ("post_message", {"message": "done"}),
            ("read_board", {}),
        ):
            self.assertEqual(
                cb.handle_pre_tool_use(
                    {"toolCall": {"name": ok_tool, "args": ok_args}},
                    sub_state,
                ).get("decision"),
                "allow",
                msg=f"{ok_tool}:{ok_args}",
            )

        main_state = cb.default_state()
        main_state["is_subagent"] = False
        main_state["last_context_tokens"] = 85_000
        self.assertEqual(
            cb.handle_pre_tool_use(
                {"toolCall": {"name": "swarm", "args": '{"action": "add"}'}},
                main_state,
            ).get("decision"),
            "deny",
        )

    def test_detect_is_subagent_isolates_cold_and_forked_swarm_workers_not_coordinator(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)

            cold_tp = root / "cold_worker.jsonl"
            cold_steps = [
                {"type": "SYSTEM_MESSAGE", "content": "<swarm_worker>work item</swarm_worker>"},
                {
                    "type": "PLANNER_RESPONSE",
                    "input_tokens": 12_000,
                    "tool_calls": [{"name": "post_message", "args": {"message": "hi"}}],
                },
            ]
            cold_tp.write_text("\n".join(json.dumps(s) for s in cold_steps) + "\n", encoding="utf-8")
            self.assertTrue(cb.detect_is_subagent(cold_tp))
            cold_ep = cb.parse_flight_epochs(cold_tp, full_scan=True)
            self.assertTrue(cold_ep[0]["is_subagent"])
            self.assertTrue(cold_ep[0]["is_swarm_worker"])

            fork_tp = root / "forked_worker.jsonl"
            pad_step = {"type": "PLANNER_RESPONSE", "input_tokens": 15_000, "content": "x" * 4000, "tool_calls": []}
            fork_steps = (
                [{"type": "USER_INPUT", "content": "parent prompt"}]
                + [pad_step for _ in range(18)]
                + [
                    {
                        "type": "SYSTEM_MESSAGE",
                        "content": "[Message] timestamp=2026-11-25T00:00:00Z sender=coordinator content=own file",
                    },
                    {"type": "PLANNER_RESPONSE", "input_tokens": 22_000, "tool_calls": []},
                ]
            )
            fork_tp.write_text("\n".join(json.dumps(s) for s in fork_steps) + "\n", encoding="utf-8")
            self.assertGreater(fork_tp.stat().st_size, 65_536)
            self.assertTrue(cb.detect_is_subagent(fork_tp))
            fork_ep = cb.parse_flight_epochs(fork_tp, full_scan=True)
            self.assertTrue(fork_ep[0]["is_subagent"])
            self.assertTrue(fork_ep[0]["is_swarm_worker"])

            coord_tp = root / "coordinator.jsonl"
            coord_steps = [
                {"type": "USER_INPUT", "content": "Run a swarm"},
                {
                    "type": "PLANNER_RESPONSE",
                    "input_tokens": 18_000,
                    "tool_calls": [
                        {"name": "swarm", "args": {"action": "add"}},
                        {"name": "post_message", "args": {"message": "go"}},
                        {"name": "read_board", "args": {}},
                    ],
                },
                {
                    "type": "SYSTEM_MESSAGE",
                    "content": "[Message] timestamp=2026-11-25T00:00:01Z sender=worker content=[done]",
                },
                {"type": "PLANNER_RESPONSE", "input_tokens": 25_000, "tool_calls": []},
            ]
            coord_tp.write_text("\n".join(json.dumps(s) for s in coord_steps) + "\n", encoding="utf-8")
            self.assertFalse(cb.detect_is_subagent(coord_tp))
            coord_ep = cb.parse_flight_epochs(coord_tp, full_scan=True)
            self.assertFalse(coord_ep[0]["is_subagent"])
            self.assertFalse(coord_ep[0]["is_swarm_worker"])
            self.assertEqual(coord_ep[0]["swarm_add_calls"], 1)

            sub_tp = root / "normal_sub.jsonl"
            sub_steps = [
                {"type": "SYSTEM_MESSAGE", "content": "Subagent task"},
                {"type": "PLANNER_RESPONSE", "input_tokens": 10_000, "tool_calls": [{"name": "read_file", "args": {"Path": "/tmp/a.py"}}]},
            ]
            sub_tp.write_text("\n".join(json.dumps(s) for s in sub_steps) + "\n", encoding="utf-8")
            self.assertTrue(cb.detect_is_subagent(sub_tp))
            sub_ep = cb.parse_flight_epochs(sub_tp, full_scan=True)
            self.assertTrue(sub_ep[0]["is_subagent"])
            self.assertFalse(sub_ep[0]["is_swarm_worker"])

            ledger = root / "ledger.jsonl"
            souls = root / "souls"
            souls.mkdir()
            rows = [
                {**r, "flight_id": f"sw-{idx}:0"}
                for idx, r in enumerate((cold_ep[0], fork_ep[0], sub_ep[0], coord_ep[0]))
            ]
            ledger.write_text(
                "\n".join(json.dumps(r) for r in rows) + "\n",
                encoding="utf-8",
            )
            with mock.patch.dict(os.environ, {"AGY_FLIGHT_LEDGER_PATH": str(ledger), "AGY_SOULS_DIR": str(souls)}):
                summary = cb.load_calibration_summary()
                self.assertEqual(summary["window_main"], 1)
                self.assertEqual(summary["window_sub"], 3)
                self.assertEqual(summary["swarm_workers_recent"], 2)

    def test_mode_fit_forensics_and_format_report_advisories(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            tp = root / "strikes.jsonl"
            steps = [
                {"type": "USER_INPUT", "content": "debug"},
                {"type": "PLANNER_RESPONSE", "input_tokens": 20_000, "tool_calls": [{"name": "run_command"}]},
                {"type": "GENERIC", "status": "ERROR", "content": "err1"},
                {"type": "PLANNER_RESPONSE", "input_tokens": 22_000, "tool_calls": [{"name": "run_command"}]},
                {"type": "GENERIC", "status": "ERROR", "content": "err2"},
                {"type": "PLANNER_RESPONSE", "input_tokens": 23_000, "tool_calls": [{"name": "run_command"}]},
                {"type": "GENERIC", "status": "DONE", "content": "Command exited with code 0"},
                {"type": "PLANNER_RESPONSE", "input_tokens": 24_000, "tool_calls": [{"name": "run_command"}]},
                {"type": "GENERIC", "status": "DONE", "content": "Command exited with code 1"},
                {"type": "PLANNER_RESPONSE", "input_tokens": 25_000, "tool_calls": [{"name": "run_command"}]},
                {"type": "GENERIC", "status": "ERROR", "content": "err4"},
                {"type": "PLANNER_RESPONSE", "input_tokens": 26_000, "tool_calls": [{"name": "swarm", "args": {"action": "add"}}]},
            ]
            tp.write_text("\n".join(json.dumps(s) for s in steps) + "\n", encoding="utf-8")
            epochs = cb.parse_flight_epochs(tp, full_scan=True)
            self.assertEqual(len(epochs), 1)
            self.assertEqual(epochs[0]["strike_trips"], 2)
            self.assertEqual(epochs[0]["swarm_add_calls"], 1)

            ledger = root / "ledger.jsonl"
            souls = root / "souls"
            souls.mkdir()
            legacy_rows = [
                {
                    "flight_id": f"c{i}:0",
                    "is_subagent": False,
                    "touchdown_ctx": 45_000,
                    "peak_ctx": 45_000,
                    "calls": 5,
                    "top_driver": "clean",
                    "slopes": {"climb_0_50k": 1500, "mid_50_80k": 0, "post_80k": 0, "recent_5": 1500},
                }
                for i in range(3)
            ]
            ledger.write_text("\n".join(json.dumps(r) for r in legacy_rows) + "\n", encoding="utf-8")
            with mock.patch.dict(os.environ, {"AGY_FLIGHT_LEDGER_PATH": str(ledger), "AGY_SOULS_DIR": str(souls)}):
                nom_sum = cb.load_calibration_summary()
                self.assertEqual(
                    nom_sum["mode_fit"],
                    {
                        "plan_candidates": 0,
                        "boost_candidates": 0,
                        "swarm_or_teamwork_candidates": 0,
                        "goal_candidates": 0,
                        "learn_candidates": 0,
                    },
                )
                nom_rep = cb.format_report(nom_sum)
                self.assertIn("Mode-Fit Advisories: nominal (0 missed-mode signatures)", nom_rep)

            anansi = souls / "anansi"
            anansi.mkdir()
            (anansi / "OPS_ARCHIVE.md").write_text(
                "- [evicted:2026-11-24] ungraduated 1\n"
                "- [evicted:2026-11-24] ungraduated 2\n",
                encoding="utf-8",
            )
            adv_rows = [
                {
                    "conv_id": "conv-multi",
                    "flight_id": f"conv-multi:{i}",
                    "is_subagent": False,
                    "peak_ctx": 70_000,
                    "touchdown_ctx": 70_000,
                    "calls": 10,
                    "top_driver": "plan_spikes" if i == 0 else "clean",
                    "driver_counts": {
                        "plan_spikes": 1 if i == 0 else 0,
                        "inline_cmd_loop": 4 if i == 1 else 1,
                    },
                    "strike_trips": 1 if i == 2 else 0,
                    "subagent_calls": 3 if i == 2 else 0,
                    "swarm_add_calls": 0,
                    "slopes": {"climb_0_50k": 2000, "mid_50_80k": 2000, "post_80k": 0, "recent_5": 2000},
                }
                for i in range(3)
            ]
            ledger.write_text("\n".join(json.dumps(r) for r in adv_rows) + "\n", encoding="utf-8")
            with mock.patch.dict(os.environ, {"AGY_FLIGHT_LEDGER_PATH": str(ledger), "AGY_SOULS_DIR": str(souls)}):
                adv_sum = cb.load_calibration_summary()
                self.assertEqual(
                    adv_sum["mode_fit"],
                    {
                        "plan_candidates": 1,
                        "boost_candidates": 2,
                        "swarm_or_teamwork_candidates": 1,
                        "goal_candidates": 1,
                        "learn_candidates": 2,
                    },
                )
                adv_rep = cb.format_report(adv_sum)
                self.assertIn("Mode-Fit Advisories:", adv_rep)
                self.assertIn("- /plan: 1", adv_rep)
                self.assertIn("- /boost: 2", adv_rep)
                self.assertIn("- ask-first /swarm | /teamwork: 1", adv_rep)
                self.assertIn("- /goal: 1", adv_rep)
                self.assertIn("- /learn: 2", adv_rep)

    def test_adversarial_legacy_null_ledger_utf8_tail_and_swarm_whitespace_case(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            ledger = root / "legacy_null_ledger.jsonl"
            souls = root / "souls"
            souls.mkdir()

            null_and_swarm_lines = [
                "{corrupt json line",
                "[]",
                json.dumps(
                    {
                        "conv_id": "conv-null",
                        "flight_id": "conv-null:0",
                        "is_subagent": False,
                        "peak_ctx": None,
                        "touchdown_ctx": None,
                        "calls": None,
                        "top_driver": None,
                        "driver_counts": None,
                        "subagent_calls": None,
                        "swarm_add_calls": None,
                        "strike_trips": None,
                        "delegated_after_gate": None,
                        "waypoints": None,
                        "slopes": None,
                    }
                ),
                json.dumps(
                    {
                        "conv_id": "conv-null",
                        "flight_id": "conv-null:1",
                        "is_subagent": None,
                        "peak_ctx": 90_000,
                        "calls": 6,
                        "top_driver": None,
                        "driver_counts": {"plan_spikes": None, "inline_cmd_loop": 4},
                        "subagent_calls": 3,
                        "swarm_add_calls": None,
                        "strike_trips": None,
                        "waypoints": {"80k": 4},
                        "slopes": {"climb_0_50k": None, "mid_50_80k": None, "post_80k": None},
                    }
                ),
                json.dumps(
                    {
                        "conv_id": "conv-sub",
                        "flight_id": "conv-sub:0",
                        "is_subagent": True,
                        "is_swarm_worker": True,
                        "peak_ctx": 40_000,
                        "calls": 4,
                        "slopes": None,
                    }
                ),
                json.dumps(
                    {
                        "conv_id": "conv-sub2",
                        "flight_id": "conv-sub2:0",
                        "is_subagent": True,
                        "is_swarm_worker": True,
                        "peak_ctx": None,
                        "calls": None,
                    }
                ),
            ]
            ledger.write_text("\n".join(null_and_swarm_lines) + "\n", encoding="utf-8")
            with mock.patch.dict(os.environ, {"AGY_FLIGHT_LEDGER_PATH": str(ledger), "AGY_SOULS_DIR": str(souls)}):
                summary = cb.load_calibration_summary()
                self.assertEqual(summary["window_main"], 2)
                self.assertEqual(summary["window_sub"], 2)
                self.assertEqual(summary["swarm_workers_recent"], 2)
                report = cb.format_report(summary)
                sub_line = next(ln for ln in report.splitlines() if ln.startswith("Subagent (last "))
                self.assertIn(" | swarm_workers 2", sub_line)
                self.assertIn("Mode-Fit Advisories:", report)

            no_swarm_lines = [
                line for line in null_and_swarm_lines if '"is_swarm_worker": true' not in line
            ] + [
                json.dumps(
                    {
                        "conv_id": "conv-plain-sub",
                        "flight_id": "conv-plain-sub:0",
                        "is_subagent": True,
                        "is_swarm_worker": False,
                        "peak_ctx": 30_000,
                        "calls": 3,
                    }
                )
            ]
            ledger.write_text("\n".join(no_swarm_lines) + "\n", encoding="utf-8")
            with mock.patch.dict(os.environ, {"AGY_FLIGHT_LEDGER_PATH": str(ledger), "AGY_SOULS_DIR": str(souls)}):
                summary_zero = cb.load_calibration_summary()
                self.assertEqual(summary_zero["swarm_workers_recent"], 0)
                report_zero = cb.format_report(summary_zero)
                self.assertNotIn("swarm_workers", report_zero)

            utf8_tp = root / "utf8_boundary.jsonl"
            prefix = (json.dumps({"type": "USER_INPUT", "content": "parent root"}) + "\n").encode("utf-8")
            pad_step = (
                json.dumps({"type": "PLANNER_RESPONSE", "input_tokens": 12_000, "content": "a" * 8000, "tool_calls": []})
                + "\n"
            ).encode("utf-8")
            tail_msg = (
                json.dumps(
                    {
                        "type": "SYSTEM_MESSAGE",
                        "content": "[Message] timestamp=2026-11-25T00:00:00Z sender=coordinator content=@worker-1 go",
                    }
                )
                + "\n"
                + json.dumps({"type": "PLANNER_RESPONSE", "input_tokens": 15_000, "tool_calls": []})
                + "\n"
            ).encode("utf-8")
            marker_open = b'{"type":"PLANNER_RESPONSE","input_tokens":14000,"content":"'
            marker_close = b'","tool_calls":[]}\n'
            compass = "🧭".encode()
            filler_len = 65_534 - len(marker_close) - len(tail_msg)
            raw = prefix + pad_step + marker_open + compass + (b"z" * filler_len) + marker_close + tail_msg
            self.assertGreater(len(raw), 70 * 1024)
            self.assertTrue(0x80 <= raw[-65_536] <= 0xBF)
            utf8_tp.write_bytes(raw)
            self.assertTrue(cb.detect_is_subagent(utf8_tp))

            for is_sub, ctx in ((True, 110_000), (False, 85_000)):
                st = cb.default_state()
                st["is_subagent"] = is_sub
                st["last_context_tokens"] = ctx
                for bad_args in ({"action": "  ADD  "}, '{"action":"Add"}'):
                    res = cb.handle_pre_tool_use(
                        {"toolCall": {"name": "swarm", "args": bad_args}},
                        st,
                    )
                    self.assertEqual(res.get("decision"), "deny", msg=f"sub={is_sub} ctx={ctx} args={bad_args}")
                for ok_tool, ok_args in (
                    ("swarm", {"action": "status"}),
                    ("swarm", {"action": "kill"}),
                    ("post_message", {"message": "ready"}),
                    ("read_board", {}),
                ):
                    res = cb.handle_pre_tool_use(
                        {"toolCall": {"name": ok_tool, "args": ok_args}},
                        st,
                    )
                    self.assertEqual(res.get("decision"), "allow", msg=f"sub={is_sub} tool={ok_tool}:{ok_args}")

    def test_hydrogen_main_lock_raises_to_120k_while_non_hydrogen_stays_85k(self) -> None:
        # Non-Hydrogen models remain hard-locked at 85k
        for model in ("", "claude-opus-4-6", "gemini-3-carbon", "gemini-3-argon"):
            st = cb.default_state()
            st["is_subagent"] = False
            st["last_context_tokens"] = 95_000
            st["model_name"] = model
            self.assertEqual(
                cb.handle_pre_tool_use(
                    {"toolCall": {"name": "edit_file", "args": {"Path": "/tmp/work/a.py"}}},
                    st,
                ).get("decision"),
                "deny",
                msg=f"expected 85k deny for {model!r}",
            )

        # Hydrogen single-pass Main allows 95k-110k inline edits, commands, and bounded reads
        h_state = cb.default_state()
        h_state["is_subagent"] = False
        h_state["last_context_tokens"] = 105_000
        h_state["model_name"] = "gemini-4-hydrogen-medium"
        for tool_name, args in (
            ("edit_file", {"Path": "/tmp/work/a.py"}),
            ("run_command", {"CommandLine": "pytest -q"}),
            ("read_file", {"Path": "/tmp/work/a.py", "StartLine": 1, "EndLine": 120}),
        ):
            self.assertEqual(
                cb.handle_pre_tool_use(
                    {"toolCall": {"name": tool_name, "args": args}},
                    h_state,
                ).get("decision"),
                "allow",
                msg=f"expected Hydrogen allow at 105k for {tool_name}",
            )

        # Hydrogen locks at >= 120,000
        h_state["last_context_tokens"] = 120_000
        for tool_name, args in (
            ("edit_file", {"Path": "/tmp/work/a.py"}),
            ("run_command", {"CommandLine": "pytest -q"}),
            ("read_file", {"Path": "/tmp/work/a.py"}),
        ):
            res = cb.handle_pre_tool_use(
                {"toolCall": {"name": tool_name, "args": args}},
                h_state,
            )
            self.assertEqual(res.get("decision"), "deny", msg=f"expected Hydrogen 120k deny for {tool_name}")
            self.assertIn("120k Hard Orchestrator Lock", res["reason"])

        # Transcript-driven PreInvocation also honors Hydrogen 120k lock
        steps_h = [
            {"type": "USER_INPUT"},
            {"type": "PLANNER_RESPONSE", "model": "gemini-4-hydrogen-medium", "input_tokens": 100_000, "tool_calls": []},
        ]
        with tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False) as tf:
            for st in steps_h:
                tf.write(json.dumps(st) + "\n")
            tmp_h = tf.name
        try:
            st_h = cb.default_state()
            out_h = cb.handle_pre_invocation({"transcriptPath": tmp_h}, st_h)
            sys_msg = out_h["injectSteps"][-1]["systemMessage"]["systemMessage"]
            self.assertIn("hard lock 120,000", sys_msg)
            self.assertNotIn("HARD ORCHESTRATOR LOCK", sys_msg)
        finally:
            os.unlink(tmp_h)


class CircuitBreakerUpgradesV21Test(unittest.TestCase):
    def _write_long_lines(self, path: Path, header: list[str], total_lines: int, filler: str = "# pad") -> None:
        lines = list(header)
        while len(lines) < total_lines:
            lines.append(filler)
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    def test_post_tool_queue_dedup_cap_drain_and_bypass(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            state_dir = Path(tmpdir)
            py_file = state_dir / "big_mod.py"
            header = ["def alpha():", "    return 1", "", "class Widget:", "    def render(self):", "        return 2"]
            self._write_long_lines(py_file, header, 410)

            conv_id = "conv/queue:test"
            with mock.patch.object(cb, "STATE_DIR", state_dir):
                # 1. PostToolUse via main() returns {} and persists queued reflex notes
                post_payload = {
                    "hookEventName": "PostToolUse",
                    "conversationId": conv_id,
                    "toolCall": {"name": "edit_file", "args": {"Path": str(py_file)}},
                }
                buf_out = []
                with mock.patch("sys.stdin.read", return_value=json.dumps(post_payload)), mock.patch(
                    "builtins.print", side_effect=buf_out.append
                ):
                    cb.main()
                self.assertEqual(json.loads(buf_out[-1]), {})

                sfile = cb.state_file_for(conv_id)
                self.assertTrue(sfile.is_file())
                saved = json.loads(sfile.read_text(encoding="utf-8"))
                self.assertTrue(saved["pending_post_tool_notes"])
                joined = "\n\n".join(saved["pending_post_tool_notes"])
                self.assertIn("[SYMBOL MAP big_mod.py (410L)]", joined)
                self.assertIn("[AUTO-GATE py: PASS", joined)

                # 2. PreInvocation via main() drains queue once and emits metadata.user_markdown
                pre_payload = {"hookEventName": "PreInvocation", "conversationId": conv_id}
                buf_out.clear()
                with mock.patch("sys.stdin.read", return_value=json.dumps(pre_payload)), mock.patch(
                    "builtins.print", side_effect=buf_out.append
                ):
                    cb.main()
                pre_res = json.loads(buf_out[-1])
                sm = pre_res["injectSteps"][0]["systemMessage"]
                self.assertIn("[SYMBOL MAP big_mod.py", sm["systemMessage"])
                self.assertEqual(sm["metadata"]["user_markdown"], sm["systemMessage"])

                # 3. Second PreInvocation sees drained queue -> {}
                buf_out.clear()
                with mock.patch("sys.stdin.read", return_value=json.dumps(pre_payload)), mock.patch(
                    "builtins.print", side_effect=buf_out.append
                ):
                    cb.main()
                self.assertEqual(json.loads(buf_out[-1]), {})

            # Dedup + 1,500-char cap + append to existing injectSteps
            st = cb.default_state()
            cb._queue_post_tool_note(st, "note-one")
            cb._queue_post_tool_note(st, "note-one")
            self.assertEqual(st["pending_post_tool_notes"], ["note-one"])
            cb._queue_post_tool_note(st, "X" * 2000)
            total_len = len("\n\n".join(st["pending_post_tool_notes"]))
            self.assertLessEqual(total_len, 1500)

            st["last_context_tokens"] = 70_000
            st["model_name"] = "claude-sonnet"
            out_existing = cb.handle_pre_invocation({}, st)
            self.assertEqual(len(out_existing["injectSteps"]), 1)
            self.assertIn("65k APPROACH GATE", out_existing["injectSteps"][0]["systemMessage"]["systemMessage"])
            self.assertIn("note-one", out_existing["injectSteps"][0]["systemMessage"]["systemMessage"])
            self.assertEqual(st["pending_post_tool_notes"], [])

            # Plan mode skips edit/auto-gate reflexes; AGY_DISABLE_POST_REFLEXES=1 bypasses all
            st_plan = cb.default_state()
            res_plan = cb.handle_post_tool_use(
                {"planMode": True, "toolCall": {"name": "edit_file", "args": {"Path": str(py_file)}}},
                st_plan,
            )
            self.assertEqual(res_plan, {})
            self.assertEqual(st_plan["pending_post_tool_notes"], [])

            st_off = cb.default_state()
            with mock.patch.dict(os.environ, {"AGY_DISABLE_POST_REFLEXES": "1"}):
                cb.handle_post_tool_use(
                    {"toolCall": {"name": "edit_file", "args": {"Path": str(py_file)}}},
                    st_off,
                )
                cb.handle_post_tool_use(
                    {
                        "toolCall": {
                            "name": "read_file",
                            "args": {"Path": str(py_file), "StartLine": 1, "EndLine": 10},
                        }
                    },
                    st_off,
                )
            self.assertEqual(st_off["pending_post_tool_notes"], [])

    def test_upgrade1_extract_symbol_map_languages_cache_and_exclusions(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            with mock.patch.object(cb, "STATE_DIR", root):
                py_p = root / "mod.py"
                self._write_long_lines(
                    py_p,
                    [
                        "async def fetch_all():",
                        "    return []",
                        "",
                        "class Engine:",
                        "    def tick(self):",
                        "        pass",
                    ],
                    405,
                )
                sym_py = cb.extract_symbol_map(str(py_p))
                self.assertIsNotNone(sym_py)
                assert sym_py is not None
                self.assertIn("[SYMBOL MAP mod.py (405L)]", sym_py)
                self.assertIn("fetch_all:L1-2", sym_py)
                self.assertIn("Engine:L4-6", sym_py)
                self.assertIn("Engine.tick:L5-6", sym_py)

                # Cache file created and reused on second call
                cache_files = list(root.glob("agy-sym-*.json"))
                self.assertEqual(len(cache_files), 1)
                with mock.patch("ast.parse", side_effect=AssertionError("should hit cache")):
                    cached_sym = cb.extract_symbol_map(str(py_p))
                self.assertEqual(cached_sym, sym_py)

                # Cache invalidates when file grows
                self._write_long_lines(py_p, ["def brand_new():", "    return 9"], 406)
                updated_sym = cb.extract_symbol_map(str(py_p))
                self.assertIsNotNone(updated_sym)
                assert updated_sym is not None
                self.assertIn("brand_new:L1-2", updated_sym)

                # .gd, .ts, .md support
                gd_p = root / "actor.gd"
                self._write_long_lines(
                    gd_p, ["class_name Actor", "signal hit", "static func spawn():", "\tpass"], 402
                )
                sym_gd = cb.extract_symbol_map(str(gd_p))
                self.assertIsNotNone(sym_gd)
                assert sym_gd is not None
                self.assertIn("Actor:L1", sym_gd)
                self.assertIn("hit:L2", sym_gd)
                self.assertIn("spawn:L3", sym_gd)

                ts_p = root / "view.ts"
                self._write_long_lines(
                    ts_p, ["export interface Props {", "export async function mount() {", "class Store {"], 402, "// pad"
                )
                sym_ts = cb.extract_symbol_map(str(ts_p))
                self.assertIsNotNone(sym_ts)
                assert sym_ts is not None
                self.assertIn("Props:L1", sym_ts)
                self.assertIn("mount:L2", sym_ts)
                self.assertIn("Store:L3", sym_ts)

                md_p = root / "guide.md"
                self._write_long_lines(md_p, ["# Overview", "## Setup", "### Edge Cases"], 402)
                sym_md = cb.extract_symbol_map(str(md_p))
                self.assertIsNotNone(sym_md)
                assert sym_md is not None
                self.assertIn("Overview:L1", sym_md)
                self.assertIn("Setup:L2", sym_md)
                self.assertIn("Edge Cases:L3", sym_md)

                # <= 400 lines, non-UTF8, unsupported ext, and excluded paths
                small_p = root / "small.py"
                self._write_long_lines(small_p, ["def x(): pass"], 400)
                self.assertIsNone(cb.extract_symbol_map(str(small_p)))

                bin_p = root / "bad.py"
                bin_p.write_bytes(b"\xff\xfe" + b"\n# x" * 410)
                self.assertIsNone(cb.extract_symbol_map(str(bin_p)))

                txt_p = root / "notes.txt"
                self._write_long_lines(txt_p, ["hello"], 405)
                self.assertIsNone(cb.extract_symbol_map(str(txt_p)))

                for sub in ("Human-Notes/note.md", ".env.py", "my_secret.py", "auth_token.ts", "credentials.js"):
                    p_ex = root / sub
                    p_ex.parent.mkdir(parents=True, exist_ok=True)
                    self._write_long_lines(p_ex, ["# Top", "def s(): pass"], 405)
                    self.assertIsNone(cb.extract_symbol_map(str(p_ex)), msg=sub)

                # Sliced read_file triggers symbol map once per conversation; unsliced does not
                st = cb.default_state()
                cb.handle_post_tool_use(
                    {"toolCall": {"name": "read_file", "args": {"Path": str(gd_p)}}},
                    st,
                )
                self.assertEqual(st["pending_post_tool_notes"], [])
                cb.handle_post_tool_use(
                    {"toolCall": {"name": "read_file", "args": {"Path": str(gd_p), "StartLine": 1, "EndLine": 40}}},
                    st,
                )
                self.assertEqual(len(st["pending_post_tool_notes"]), 1)
                st["pending_post_tool_notes"] = []
                cb.handle_post_tool_use(
                    {"toolCall": {"name": "read_file", "args": {"Path": str(gd_p), "StartLine": 41, "EndLine": 80}}},
                    st,
                )
                self.assertEqual(st["pending_post_tool_notes"], [])

    def test_upgrade5a_post_edit_autogate(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            bad_py = root / "bad.py"
            bad_py.write_text("def broken(:\n    pass\n", encoding="utf-8")
            res_bad_py = cb.run_post_edit_autogate(str(bad_py))
            self.assertIsNotNone(res_bad_py)
            self.assertIn("[AUTO-GATE py: SYNTAX FAIL bad.py:", res_bad_py or "")

            small_py = root / "small.py"
            small_py.write_text("def ok():\n    return 1\n", encoding="utf-8")
            self.assertIsNone(cb.run_post_edit_autogate(str(small_py)))

            big_py = root / "big.py"
            self._write_long_lines(big_py, ["def ok():", "    return 1"], 55)
            res_big_py = cb.run_post_edit_autogate(str(big_py))
            self.assertIn("[AUTO-GATE py: PASS (big.py AST valid", res_big_py or "")

            bad_json = root / "bad.json"
            bad_json.write_text('{"a": }\n', encoding="utf-8")
            res_bad_json = cb.run_post_edit_autogate(str(bad_json))
            self.assertIn("[AUTO-GATE json: SYNTAX FAIL bad.json:", res_bad_json or "")

            big_json = root / "big.json"
            big_json.write_text(json.dumps({f"k{i}": i for i in range(35)}, indent=2), encoding="utf-8")
            res_big_json = cb.run_post_edit_autogate(str(big_json))
            self.assertEqual(res_big_json, "[AUTO-GATE json: PASS (big.json valid JSON)]")

        # Souls/Skills/homelab subprocess gates + TimeoutExpired silent degradation
        with mock.patch("pathlib.Path.is_file", return_value=True), mock.patch(
            "subprocess.run",
            return_value=mock.Mock(returncode=1, stdout="err1\nerr2\nerr3", stderr=""),
        ) as m_run:
            res_souls = cb.run_post_edit_autogate(
                str(Path.home() / "Documents/Vault/Machine/Souls/anansi/OPS_LOG.md")
            )
            self.assertIsNotNone(res_souls)
            assert res_souls is not None
            self.assertIn("FAIL (rc=1)", res_souls)
            self.assertLessEqual(len(res_souls.splitlines()), 2)
            self.assertIn("log_ops.py", m_run.call_args[0][0][1])

        with mock.patch("pathlib.Path.is_file", return_value=True), mock.patch(
            "subprocess.run",
            return_value=mock.Mock(returncode=0, stdout="all contracts green", stderr=""),
        ) as m_run:
            res_hl = cb.run_post_edit_autogate(str(Path.home() / "Documents/homelab/deploy.sh"))
            self.assertIn("[AUTO-GATE verify_deploy_contracts --check: PASS", res_hl or "")
            self.assertIn("verify_deploy_contracts.py", m_run.call_args[0][0][1])

        # .git inside homelab excluded; TimeoutExpired degrades silently
        with mock.patch("pathlib.Path.is_file", return_value=True), mock.patch("subprocess.run") as m_run:
            self.assertIsNone(cb.run_post_edit_autogate(str(Path.home() / "Documents/homelab/.git/HEAD")))
            m_run.assert_not_called()

        with mock.patch("pathlib.Path.is_file", return_value=True), mock.patch(
            "subprocess.run", side_effect=cb.subprocess.TimeoutExpired(cmd="x", timeout=1.8)
        ):
            self.assertIsNone(
                cb.run_post_edit_autogate(str(Path.home() / "Documents/Vault/Machine/Skills/foo.md"))
            )

    def test_post_edit_autogate_ruff_fast_lint_and_fail_open(self) -> None:
        import time

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            undef_py = root / "undef.py"
            undef_py.write_text("def f():\n    return missing_symbol_xyz\n", encoding="utf-8")

            t0 = time.monotonic()
            res_undef = cb.run_post_edit_autogate(str(undef_py))
            elapsed = time.monotonic() - t0
            self.assertIsNotNone(res_undef)
            self.assertIn("[AUTO-GATE ruff: FAIL", res_undef or "")
            self.assertIn("F821", res_undef or "")
            self.assertLess(elapsed, 0.5, f"ruff gate too slow: {elapsed:.3f}s")

            small_clean = root / "small_clean.py"
            small_clean.write_text("def ok():\n    return 1\n", encoding="utf-8")
            self.assertIsNone(cb.run_post_edit_autogate(str(small_clean)))

            big_clean = root / "big_clean.py"
            self._write_long_lines(big_clean, ["def ok():", "    return 1"], 55)
            res_big_clean = cb.run_post_edit_autogate(str(big_clean))
            self.assertIn(
                "AST valid + ruff E9/F63/F7/F82 clean", res_big_clean or ""
            )

            # Fail-open when ruff binary is absent
            with mock.patch.object(cb, "_resolve_ruff_bin", return_value=None):
                res_big_skip = cb.run_post_edit_autogate(str(big_clean))
                self.assertIn(
                    "AST valid — skip standalone syntax-check command", res_big_skip or ""
                )
                self.assertNotIn("ruff", res_big_skip or "")
                self.assertIsNone(cb.run_post_edit_autogate(str(small_clean)))
                self.assertIsNone(cb.run_post_edit_autogate(str(undef_py)))

            # Fail-open on TimeoutExpired and OSError
            for exc in (
                cb.subprocess.TimeoutExpired(cmd="ruff", timeout=0.45),
                OSError("exec failed"),
            ):
                with mock.patch("subprocess.run", side_effect=exc):
                    res_big_err = cb.run_post_edit_autogate(str(big_clean))
                    self.assertIn(
                        "AST valid — skip standalone syntax-check command",
                        res_big_err or "",
                    )
                    self.assertIsNone(cb.run_post_edit_autogate(str(small_clean)))

    def test_post_edit_autogate_adversarial_boundaries(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            sample_py = root / "sample.py"
            sample_py.write_text("x = 1\n", encoding="utf-8")

            # rc=2 (abnormal) fails open as skip; rc=1 fails loudly; flags/encoding/timeout clamp verified
            fake_rc2 = mock.Mock(returncode=2, stdout="", stderr="ruff config error")
            with (
                mock.patch.object(cb, "_resolve_ruff_bin", return_value="/usr/bin/ruff"),
                mock.patch("subprocess.run", return_value=fake_rc2) as run_mock,
            ):
                state, note = cb._run_ruff_fast_lint(str(sample_py), timeout_sec=-1.0)
                self.assertEqual((state, note), ("skip", None))
                args, kwargs = run_mock.call_args
                cmd = args[0]
                self.assertIn("--isolated", cmd)
                self.assertIn("--no-cache", cmd)
                self.assertEqual(kwargs.get("encoding"), "utf-8")
                self.assertEqual(kwargs.get("errors"), "replace")
                self.assertGreaterEqual(kwargs.get("timeout"), 0.05)

            fake_rc1 = mock.Mock(returncode=1, stdout="sample.py:1:5: F821 undef\n", stderr="")
            with (
                mock.patch.object(cb, "_resolve_ruff_bin", return_value="/usr/bin/ruff"),
                mock.patch("subprocess.run", return_value=fake_rc1),
            ):
                state, note = cb._run_ruff_fast_lint(str(sample_py))
                self.assertEqual(state, "fail")
                self.assertIn(
                    "[AUTO-GATE ruff: FAIL (rc=1) sample.py — fix directly; skip standalone lint probe]",
                    note or "",
                )

            # Exhausted timeout_sec budget skips spawning ruff while preserving AST PASS on >=50L Python
            big_budget_py = root / "big_budget.py"
            self._write_long_lines(big_budget_py, ["x = 1", "y = 2"], 52)
            with mock.patch.object(cb, "_run_ruff_fast_lint") as ruff_mock:
                res_exhausted = cb.run_post_edit_autogate(str(big_budget_py), timeout_sec=0.0)
                ruff_mock.assert_not_called()
                self.assertIn(
                    "[AUTO-GATE py: PASS (big_budget.py AST valid — skip standalone syntax-check command)]",
                    res_exhausted or "",
                )

            # Invalid UTF-8 .py and .json emit SYNTAX FAIL instead of None
            bad_utf8_py = root / "bad_utf8.py"
            bad_utf8_py.write_bytes(b"\xff\xfe\x00invalid")
            res_bad_py = cb.run_post_edit_autogate(str(bad_utf8_py))
            self.assertIn("[AUTO-GATE py: SYNTAX FAIL bad_utf8.py:0:0 invalid UTF-8", res_bad_py or "")

            bad_utf8_json = root / "bad_utf8.json"
            bad_utf8_json.write_bytes(b'{"k": "\xff"}')
            res_bad_json = cb.run_post_edit_autogate(str(bad_utf8_json))
            self.assertIn("[AUTO-GATE json: SYNTAX FAIL bad_utf8.json:0:0 invalid UTF-8", res_bad_json or "")

            # Invalid UTF-8 .py under Machine/Souls/ still falls through to downstream log_ops --check
            with (
                mock.patch("pathlib.Path.is_file", return_value=True),
                mock.patch("pathlib.Path.read_bytes", return_value=b"\xff\xfe\x00invalid"),
                mock.patch.object(
                    cb,
                    "_run_autogate_subproc",
                    return_value="[AUTO-GATE log_ops --check: PASS (ok)]",
                ) as subproc_mock,
            ):
                res_fallthrough = cb.run_post_edit_autogate(
                    str(Path.home() / "Documents/Vault/Machine/Souls/bad_utf8.py")
                )
                subproc_mock.assert_called_once()
                self.assertIn("[AUTO-GATE py: SYNTAX FAIL bad_utf8.py:0:0 invalid UTF-8", res_fallthrough or "")
                self.assertIn("[AUTO-GATE log_ops --check: PASS (ok)]", res_fallthrough or "")

            # NUL-byte .py returns SYNTAX FAIL cleanly without raising ValueError
            nul_py = root / "nul_byte.py"
            nul_py.write_bytes(b"a = 1\n\x00b = 2\n")
            res_nul = cb.run_post_edit_autogate(str(nul_py))
            self.assertIn("[AUTO-GATE py: SYNTAX FAIL nul_byte.py:", res_nul or "")

    def test_upgrade5b_hydrate_failure_frames_and_exclusions(self) -> None:
        tests_dir = Path(__file__).resolve().parent
        with tempfile.TemporaryDirectory(dir=tests_dir) as local_dir, tempfile.TemporaryDirectory() as ext_tmp:
            ldir = Path(local_dir)
            py_a = ldir / "alpha.py"
            py_a.write_text("\n".join(f"line_{i} = {i}" for i in range(1, 25)), encoding="utf-8")
            gd_b = ldir / "player.gd"
            gd_b.write_text("\n".join(f"var v{i} = {i}" for i in range(1, 20)), encoding="utf-8")
            ts_c = ldir / "extra.ts"
            ts_c.write_text("\n".join(f"const c{i} = {i};" for i in range(1, 15)), encoding="utf-8")

            # Sensitive / outside / binary files that must NEVER hydrate
            env_f = ldir / ".env"
            env_f.write_text("SECRET=123\n", encoding="utf-8")
            key_f = ldir / "api_key.py"
            key_f.write_text("API='abc'\n", encoding="utf-8")
            human_dir = ldir / "Human-Notes"
            human_dir.mkdir()
            human_f = human_dir / "diary.py"
            human_f.write_text("x = 1\n", encoding="utf-8")
            bin_f = ldir / "blob.py"
            bin_f.write_bytes(b"\xff\xfe\x00\x01")
            outside_f = Path(ext_tmp) / "outside.py"
            outside_f.write_text("x = 1\n", encoding="utf-8")

            err = (
                f'File "{outside_f}", line 1\n'
                f'File "{env_f}", line 1\n'
                f'File "{key_f}", line 1\n'
                f'File "{human_f}", line 1\n'
                f'File "{bin_f}", line 1\n'
                f'File "{py_a}", line 12\n'
                f'SCRIPT ERROR: res://player.gd:5: Invalid get index\n'
                f'{ts_c}:4: error TS2304\n'
            )
            hydrated = cb.hydrate_failure_frames(
                err, command_str=f'godot --headless --path "{ldir}" --quit', max_frames=2, radius=2
            )
            self.assertIsNotNone(hydrated)
            assert hydrated is not None
            self.assertIn("[FAILURE FRAME alpha.py:12 — skip read_file on these lines]", hydrated)
            self.assertIn(">   12 | line_12 = 12", hydrated)
            self.assertIn("[FAILURE FRAME player.gd:5 — skip read_file on these lines]", hydrated)
            self.assertIn(">    5 | var v5 = 5", hydrated)
            self.assertNotIn("extra.ts", hydrated)
            for forbidden in ("SECRET=123", "API='abc'", "outside.py", "diary.py", "blob.py"):
                self.assertNotIn(forbidden, hydrated)

            # Integration in handle_post_tool_use via transcript tail
            tp = Path(ext_tmp) / "transcript.jsonl"
            tp.write_text(
                json.dumps(
                    {
                        "type": "COMMAND_STATUS",
                        "status": "ERROR",
                        "content": f'Command exited with code 1\nFile "{py_a}", line 12\n',
                    }
                )
                + "\n",
                encoding="utf-8",
            )
            st = cb.default_state()
            cb.handle_post_tool_use(
                {
                    "transcriptPath": str(tp),
                    "toolCall": {"name": "run_command", "args": {"CommandLine": "python3 alpha.py"}},
                },
                st,
            )
            self.assertTrue(any("[FAILURE FRAME alpha.py:12" in n for n in st["pending_post_tool_notes"]))

    def test_upgrade2_model_switch_advisory_and_handoff_suppression(self) -> None:
        st = cb.default_state()
        # Initial model + ignored unknown/empty
        self.assertIsNone(cb.check_model_switch_advisory(st, "", 50_000, False))
        self.assertIsNone(cb.check_model_switch_advisory(st, "unknown", 50_000, False))
        self.assertIsNone(cb.check_model_switch_advisory(st, "Gemini-4-Hydrogen", 20_000, False))
        self.assertEqual(st["last_invoked_model"], "gemini-4-hydrogen")

        # Below 40k switch does not fire
        self.assertIsNone(cb.check_model_switch_advisory(st, "claude-sonnet-4-6", 39_999, False))

        # Mode change (execution -> plan) suppresses advisory
        self.assertIsNone(cb.check_model_switch_advisory(st, "gemini-4-pro", 55_000, True))

        # Same mode + >= 40k + no handoff fires advisory
        adv = cb.check_model_switch_advisory(st, "Claude-Opus-4-6", 48_500, True)
        self.assertIsNotNone(adv)
        assert adv is not None
        self.assertIn("KV-CACHE PREFIX RESET", adv)
        self.assertIn("gemini-4-pro -> claude-opus-4-6", adv)
        self.assertIn("48,500 tokens", adv)

        # exit_plan_mode sets phase_handoff_pending; next handle_pre_invocation suppresses switch advisory & clears flag
        st_h = cb.default_state()
        st_h["last_invoked_model"] = "gemini-4-pro"
        st_h["last_invoked_plan_mode"] = False
        st_h["last_context_tokens"] = 45_000
        cb.handle_post_tool_use({"toolCall": {"name": "exit_plan_mode", "args": {}}}, st_h)
        self.assertTrue(st_h["phase_handoff_pending"])

        out1 = cb.handle_pre_invocation({"modelName": "claude-sonnet-4-6"}, st_h)
        self.assertFalse(st_h["phase_handoff_pending"])
        self.assertNotIn("KV-CACHE PREFIX RESET", json.dumps(out1))

        # Subsequent switch without phase handoff DOES fire
        out2 = cb.handle_pre_invocation({"modelName": "gemini-4-hydrogen"}, st_h)
        self.assertIn("KV-CACHE PREFIX RESET", out2["injectSteps"][0]["systemMessage"]["systemMessage"])


class CircuitBreakerThreeTierPhase2Test(unittest.TestCase):
    def test_three_tier_model_predicates_and_carbon_lock_threshold(self) -> None:
        self.assertTrue(cb._is_carbon_model("Gemini Carbon (High)"))
        self.assertTrue(cb._is_carbon_model("Orchestrator (Carbon)"))
        self.assertTrue(cb._is_carbon_model("GEMINI-CARBON-HIGH"))
        self.assertFalse(cb._is_carbon_model("Gemini Neon (High)"))
        self.assertFalse(cb._is_carbon_model(""))
        self.assertFalse(cb._is_carbon_model(None))
        self.assertFalse(cb._is_carbon_model(123))

        self.assertTrue(cb._is_neon_model("Gemini Neon (High)"))
        self.assertTrue(cb._is_neon_model("Orchestrator (Neon)"))
        self.assertTrue(cb._is_neon_model("neon-lead-v2"))
        self.assertFalse(cb._is_neon_model("Gemini Helium (High)"))
        self.assertFalse(cb._is_neon_model(""))
        self.assertFalse(cb._is_neon_model(None))
        self.assertFalse(cb._is_neon_model(123))

        self.assertTrue(cb._is_helium_model("Gemini Helium (High)"))
        self.assertTrue(cb._is_helium_model("HELIUM-FLASH"))
        self.assertFalse(cb._is_helium_model("Gemini Carbon (High)"))
        self.assertFalse(cb._is_helium_model(""))
        self.assertFalse(cb._is_helium_model(None))
        self.assertFalse(cb._is_helium_model(123))

        self.assertTrue(cb._is_hydrogen_model("Gemini Hydrogen (High)"))
        self.assertTrue(cb._is_hydrogen_model("HYDROGEN"))
        self.assertFalse(cb._is_hydrogen_model("Gemini Carbon (High)"))
        self.assertFalse(cb._is_hydrogen_model(""))
        self.assertFalse(cb._is_hydrogen_model(None))

        self.assertEqual(cb._main_lock_threshold("Gemini Carbon (High)"), 85_000)
        self.assertEqual(cb._main_lock_threshold("Gemini Hydrogen (High)"), 120_000)

    def test_swarm_marker_ignores_read_file_generic_user_input_planner_and_failure_frame(self) -> None:
        pad = "x" * 72_000
        false_positive_lines = [
            {
                "type": "USER_INPUT",
                "content": 'Please audit why "<swarm_worker>" triggered on Main sessions.',
            },
            {
                "type": "PLANNER_RESPONSE",
                "model": "Gemini Carbon (High)",
                "input_tokens": 18_000,
                "content": 'Replacing literal "<swarm_worker>" check with anchored regex.',
                "tool_calls": [
                    {
                        "name": "edit_file",
                        "args": {
                            "Path": "/tmp/hook.py",
                            "Target": 'return "<swarm_worker>" in text',
                            "Replacement": "return bool(SWARM_WORKER_TAG_RE.search(text))",
                        },
                    }
                ],
            },
            {
                "type": "GENERIC",
                "content": (
                    f"{pad}\n"
                    "<swarm_worker>work item</swarm_worker>\n"
                    "[Message] timestamp=2026-12-18T00:00:00Z sender=coordinator content=hi"
                ),
            },
            {
                "type": "SYSTEM_MESSAGE",
                "content": '[FAILURE FRAME]\n389: return "<swarm_worker>" in text',
            },
        ]
        with tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False) as tf:
            for row in false_positive_lines:
                tf.write(json.dumps(row) + "\n")
            tp = tf.name
        try:
            self.assertFalse(cb.detect_is_subagent(tp))
            epochs = cb.parse_flight_epochs(tp, full_scan=True)
            self.assertEqual(len(epochs), 1)
            self.assertFalse(epochs[0]["is_subagent"])
            self.assertFalse(epochs[0]["is_swarm_worker"])
        finally:
            os.unlink(tp)

        # Genuine multi-line <swarm_worker> tag in a SYSTEM_MESSAGE must still classify as swarm worker
        true_positive_lines = [
            {"type": "USER_INPUT", "content": "Parent transcript prefix"},
            {
                "type": "SYSTEM_MESSAGE",
                "content": "<swarm_worker>\nassignment\n</swarm_worker>",
            },
            {
                "type": "PLANNER_RESPONSE",
                "model": "Gemini Neon (High)",
                "input_tokens": 12_000,
                "tool_calls": [],
            },
        ]
        with tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False) as tf2:
            for row in true_positive_lines:
                tf2.write(json.dumps(row) + "\n")
            tp2 = tf2.name
        try:
            self.assertTrue(cb.detect_is_subagent(tp2))
            epochs2 = cb.parse_flight_epochs(tp2, full_scan=True)
            self.assertEqual(len(epochs2), 1)
            self.assertTrue(epochs2[0]["is_subagent"])
            self.assertTrue(epochs2[0]["is_swarm_worker"])
        finally:
            os.unlink(tp2)

    def test_3_neon_squadron_exempted_from_swarm_candidates_while_sprawl_flags(self) -> None:
        lines = [
            {"type": "USER_INPUT", "content": "Coordinate 3 Neon shard leads"},
            {
                "type": "PLANNER_RESPONSE",
                "model": "Gemini Carbon (High)",
                "input_tokens": 22_000,
                "tool_calls": [
                    {
                        "name": "invoke_subagent",
                        "args": {"TypeName": "neon-lead", "Prompt": "Shard A"},
                    },
                    {
                        "name": "invoke_subagent",
                        "args": {
                            "TypeName": "web-dev",
                            "Model": "Gemini Neon (High)",
                            "Prompt": "Shard B",
                        },
                    },
                    {
                        "name": "invoke_subagent",
                        "args": json.dumps(
                            {
                                "TypeName": "task-runner",
                                "Model": "Gemini Neon (High)",
                                "Prompt": "Shard C",
                            }
                        ),
                    },
                ],
            },
        ]
        with tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False) as tf:
            for row in lines:
                tf.write(json.dumps(row) + "\n")
            tp = tf.name
        try:
            epochs = cb.parse_flight_epochs(tp, full_scan=True)
            self.assertEqual(len(epochs), 1)
            self.assertEqual(epochs[0]["subagent_calls"], 3)
            self.assertEqual(epochs[0]["neon_subagent_calls"], 3)
            forensics = cb.compute_mode_fit_forensics(epochs, epochs)
            self.assertEqual(forensics["swarm_or_teamwork_candidates"], 0)
        finally:
            os.unlink(tp)

        def _row(sub_calls: int, neon_calls: int | None) -> dict:
            return {
                "is_subagent": False,
                "subagent_calls": sub_calls,
                "neon_subagent_calls": neon_calls,
                "swarm_add_calls": 0,
                "peak_ctx": 45_000,
                "strike_trips": 0,
                "driver_counts": {},
            }

        r_4_3 = _row(4, 3)
        self.assertEqual(
            cb.compute_mode_fit_forensics([r_4_3], [r_4_3])["swarm_or_teamwork_candidates"],
            0,
        )
        for sub_calls, neon_calls in (
            (3, 0),
            (4, 4),
            (4, 1),
            (3, None),
        ):
            with self.subTest(sub_calls=sub_calls, neon_calls=neon_calls):
                r = _row(sub_calls, neon_calls)
                self.assertEqual(
                    cb.compute_mode_fit_forensics([r], [r])[
                        "swarm_or_teamwork_candidates"
                    ],
                    1,
                )

    def test_warming_neon_invoke_subagent_bypass_under_110k_and_depth2_ceilings(self) -> None:
        # Warming Neon lead at 92k and 109,999 (even with consecutive_cmd_failures=2) may dispatch Helium/flash
        for ctx in (92_000, 109_999):
            for child_model in ("Gemini Helium (High)", "flash"):
                st = cb.default_state()
                st["is_subagent"] = True
                st["model_name"] = "Gemini Neon (High)"
                st["last_context_tokens"] = ctx
                st["consecutive_cmd_failures"] = 2
                res = cb.handle_pre_tool_use(
                    {
                        "modelName": "Gemini Neon (High)",
                        "toolCall": {
                            "name": "invoke_subagent",
                            "args": {
                                "TypeName": "verify-gate",
                                "Model": child_model,
                                "Prompt": "Run QA check",
                            },
                        },
                    },
                    st,
                )
                self.assertEqual(res.get("decision"), "allow", msg=f"ctx={ctx} child={child_model}")

        # PreInvocation >=75k message on Neon subagent mentions Neon <110k Gemini Helium (High) leaf verification
        steps_neon = [
            {
                "type": "PLANNER_RESPONSE",
                "model": "Gemini Neon (High)",
                "input_tokens": 92_000,
                "tool_calls": [],
            }
        ]
        with tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False) as tf:
            for row in steps_neon:
                tf.write(json.dumps(row) + "\n")
            tp = tf.name
        try:
            st_pre = cb.default_state()
            out = cb.handle_pre_invocation(
                {"transcriptPath": tp, "modelName": "Gemini Neon (High)"},
                st_pre,
            )
            msgs = [
                step["systemMessage"]["systemMessage"]
                for step in out.get("injectSteps", [])
                if "systemMessage" in step
            ]
            joined = "\n".join(msgs)
            self.assertIn("SUBAGENT 75k FORECAST GATE", joined)
            self.assertIn("<110k", joined)
            self.assertIn("Gemini Helium (High)", joined)
        finally:
            os.unlink(tp)

        # Same Neon lead at 110,000 hits Subagent 110k Hard Cap
        st_cap = cb.default_state()
        st_cap["is_subagent"] = True
        st_cap["model_name"] = "Gemini Neon (High)"
        st_cap["last_context_tokens"] = 110_000
        res_cap = cb.handle_pre_tool_use(
            {
                "modelName": "Gemini Neon (High)",
                "toolCall": {
                    "name": "invoke_subagent",
                    "args": {"TypeName": "verify-gate", "Model": "Gemini Helium (High)"},
                },
            },
            st_cap,
        )
        self.assertEqual(res_cap.get("decision"), "deny")
        self.assertIn("Subagent 110k Hard Cap", res_cap.get("reason", ""))

        # Neon lead at 40k and 92k cannot dispatch Neon, neon-lead, inherit, empty, or Carbon
        forbidden_children = [
            {"TypeName": "task-runner", "Model": "Gemini Neon (High)"},
            {"TypeName": "neon-lead", "Model": "Gemini Helium (High)"},
            {"TypeName": "verify-gate", "Model": "inherit"},
            {"TypeName": "verify-gate", "Model": ""},
            {"TypeName": "task-runner", "Model": "Gemini Carbon (High)"},
        ]
        for ctx in (40_000, 92_000):
            for child_args in forbidden_children:
                st_d2 = cb.default_state()
                st_d2["is_subagent"] = True
                st_d2["model_name"] = "Gemini Neon (High)"
                st_d2["last_context_tokens"] = ctx
                res_d2 = cb.handle_pre_tool_use(
                    {
                        "modelName": "Gemini Neon (High)",
                        "toolCall": {"name": "invoke_subagent", "args": child_args},
                    },
                    st_d2,
                )
                self.assertEqual(res_d2.get("decision"), "deny", msg=f"ctx={ctx} args={child_args}")
                self.assertIn("Hard Depth-2 Ceiling", res_d2.get("reason", ""))

        # Helium leaf at 25k cannot call invoke_subagent at all
        st_he = cb.default_state()
        st_he["is_subagent"] = True
        st_he["model_name"] = "Gemini Helium (High)"
        st_he["last_context_tokens"] = 25_000
        res_he = cb.handle_pre_tool_use(
            {
                "modelName": "Gemini Helium (High)",
                "toolCall": {
                    "name": "invoke_subagent",
                    "args": {"TypeName": "task-runner", "Model": "flash"},
                },
            },
            st_he,
        )
        self.assertEqual(res_he.get("decision"), "deny")
        self.assertIn("Hard Depth-2 Leaf Ceiling", res_he.get("reason", ""))

        # Non-Neon subagent blocked at 80k, allowed at 40k
        for non_neon_model in ("", "Gemini Hydrogen (High)"):
            st_80 = cb.default_state()
            st_80["is_subagent"] = True
            st_80["model_name"] = non_neon_model
            st_80["last_context_tokens"] = 80_000
            res_80 = cb.handle_pre_tool_use(
                {
                    "modelName": non_neon_model,
                    "toolCall": {
                        "name": "invoke_subagent",
                        "args": {"TypeName": "task-runner", "Model": "Gemini Helium (High)"},
                    },
                },
                st_80,
            )
            self.assertEqual(res_80.get("decision"), "deny", msg=f"model={non_neon_model!r}")
            self.assertIn("Subagent 75k Gate", res_80.get("reason", ""))

            st_40 = cb.default_state()
            st_40["is_subagent"] = True
            st_40["model_name"] = non_neon_model
            st_40["last_context_tokens"] = 40_000
            res_40 = cb.handle_pre_tool_use(
                {
                    "modelName": non_neon_model,
                    "toolCall": {
                        "name": "invoke_subagent",
                        "args": {"TypeName": "task-runner", "Model": "Gemini Helium (High)"},
                    },
                },
                st_40,
            )
            self.assertEqual(res_40.get("decision"), "allow", msg=f"model={non_neon_model!r}")

    def test_subagent_image_cap_50k(self) -> None:
        for ctx, expected in ((49_000, "allow"), (50_000, "deny")):
            st = cb.default_state()
            st["is_subagent"] = True
            st["last_context_tokens"] = ctx
            res = cb.handle_pre_tool_use(
                {"toolCall": {"name": "read_file", "args": {"Path": "/tmp/chart.png"}}},
                st,
            )
            self.assertEqual(res.get("decision"), expected, msg=f"ctx={ctx}")
            if expected == "deny":
                self.assertIn("Media read_file Guard", res.get("reason", ""))

    def test_subagent_90k_warming_precap_and_batch(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            big_file = Path(td) / "big_module.py"
            big_file.write_text("\n".join(f"line_{i} = {i}" for i in range(1, 281)), encoding="utf-8")
            skill_file = Path.home() / "Documents/Vault/Machine/Skills/execution-director/SKILL.md"
            scratch_file = Path(td) / "scratch" / "notes.txt"
            scratch_file.parent.mkdir(parents=True, exist_ok=True)
            scratch_file.write_text("x\n" * 200, encoding="utf-8")

            def _sub_state(ctx: int, reads: int = 0, model: str = "Gemini Helium (High)") -> dict:
                st = cb.default_state()
                st["is_subagent"] = True
                st["model_name"] = model
                st["last_context_tokens"] = ctx
                if reads:
                    st["file_read_ranges"][str(big_file)] = [[1, 50]] * reads
                return st

            # Unsliced >150L read denied
            res_unsliced = cb.handle_pre_tool_use(
                {"toolCall": {"name": "read_file", "args": {"Path": str(big_file)}}},
                _sub_state(95_000),
            )
            self.assertEqual(res_unsliced.get("decision"), "deny")
            self.assertIn("Subagent 90k Warming Pre-Cap", res_unsliced.get("reason", ""))

            # >150L bounded read denied
            res_wide = cb.handle_pre_tool_use(
                {"toolCall": {"name": "read_file", "args": {"Path": str(big_file), "StartLine": 1, "EndLine": 180}}},
                _sub_state(95_000),
            )
            self.assertEqual(res_wide.get("decision"), "deny")
            self.assertIn("Subagent 90k Warming Pre-Cap", res_wide.get("reason", ""))

            # First <=150L slice allowed, 2nd parallel call at same ctx denied
            st_batch = _sub_state(95_000)
            res_slice = cb.handle_pre_tool_use(
                {"toolCall": {"name": "read_file", "args": {"Path": str(big_file), "StartLine": 1, "EndLine": 150}}},
                st_batch,
            )
            self.assertEqual(res_slice.get("decision"), "allow")
            res_parallel = cb.handle_pre_tool_use(
                {"toolCall": {"name": "run_command", "args": {"CommandLine": "echo hi"}}},
                st_batch,
            )
            self.assertEqual(res_parallel.get("decision"), "deny")
            self.assertIn("Subagent 90k Warming Batch Pre-Cap", res_parallel.get("reason", ""))

            # Advances ctx -> allowed again
            st_batch["last_context_tokens"] = 101_000
            res_next_turn = cb.handle_pre_tool_use(
                {"toolCall": {"name": "run_command", "args": {"CommandLine": "echo ok"}}},
                st_batch,
            )
            self.assertEqual(res_next_turn.get("decision"), "allow")

            # After handle_stop resets batch counter -> allowed at same ctx
            cb.handle_stop({"fullyIdle": True}, st_batch)
            st_batch["last_context_tokens"] = 101_000
            res_after_stop = cb.handle_pre_tool_use(
                {"toolCall": {"name": "run_command", "args": {"CommandLine": "echo reset"}}},
                st_batch,
            )
            self.assertEqual(res_after_stop.get("decision"), "allow")

            # Repeat read when prev_count >= 2 denied even with <=150L slice
            res_repeat = cb.handle_pre_tool_use(
                {"toolCall": {"name": "read_file", "args": {"Path": str(big_file), "StartLine": 1, "EndLine": 50}}},
                _sub_state(95_000, reads=2),
            )
            self.assertEqual(res_repeat.get("decision"), "deny")
            self.assertIn("already has 2 prior reads", res_repeat.get("reason", ""))

            # SKILL.md and scratch reads preserved at 95k
            res_skill = cb.handle_pre_tool_use(
                {"toolCall": {"name": "read_file", "args": {"Path": str(skill_file)}}},
                _sub_state(95_000),
            )
            self.assertEqual(res_skill.get("decision"), "allow")
            res_scratch = cb.handle_pre_tool_use(
                {"toolCall": {"name": "read_file", "args": {"Path": str(scratch_file)}}},
                _sub_state(95_000),
            )
            self.assertEqual(res_scratch.get("decision"), "allow")

            # Neon lead invoke_subagent preserved at 95k
            res_neon = cb.handle_pre_tool_use(
                {
                    "modelName": "Gemini Neon (High)",
                    "toolCall": {
                        "name": "invoke_subagent",
                        "args": {"TypeName": "task-runner", "Model": "Gemini Helium (High)"},
                    },
                },
                _sub_state(95_000, model="Gemini Neon (High)"),
            )
            self.assertEqual(res_neon.get("decision"), "allow")

    def test_ledger_emits_calls_over_110k(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tp = Path(td) / "transcript.jsonl"
            entries = [
                {"type": "SYSTEM_MESSAGE", "content": "Subagent start"},
                {"type": "PLANNER_RESPONSE", "model": "gemini-helium-high", "input_tokens": 90_000, "cache_read_tokens": 0, "tool_calls": []},
                {"type": "PLANNER_RESPONSE", "model": "gemini-helium-high", "input_tokens": 112_500, "cache_read_tokens": 0, "tool_calls": []},
            ]
            tp.write_text("\n".join(json.dumps(e) for e in entries) + "\n", encoding="utf-8")
            epochs = cb.parse_flight_epochs(tp, full_scan=True)
            self.assertEqual(len(epochs), 1)
            self.assertEqual(epochs[0].get("calls_over_110k"), 1)

    def test_media_reads_under_50k_allowance_and_thresholds(self) -> None:
        # 2 image reads <50k stay clean even if later non-media turns reach 68k
        steps_clean = [
            {"type": "USER_INPUT"},
            {
                "type": "PLANNER_RESPONSE",
                "input_tokens": 30_000,
                "tool_calls": [
                    {"name": "read_file", "args": {"Path": "/tmp/a.png"}},
                    {"name": "read_file", "args": {"Path": "/tmp/b.png"}},
                ],
            },
            {"type": "PLANNER_RESPONSE", "input_tokens": 68_000, "tool_calls": []},
        ]
        # 3rd image read <50k flags media_reads
        steps_third = [
            {"type": "USER_INPUT"},
            {
                "type": "PLANNER_RESPONSE",
                "input_tokens": 30_000,
                "tool_calls": [
                    {"name": "read_file", "args": {"Path": "/tmp/a.png"}},
                    {"name": "read_file", "args": {"Path": "/tmp/b.png"}},
                    {"name": "read_file", "args": {"Path": "/tmp/c.png"}},
                ],
            },
        ]
        # 1st image read >=50k flags media_reads
        steps_over = [
            {"type": "USER_INPUT"},
            {
                "type": "PLANNER_RESPONSE",
                "input_tokens": 52_000,
                "tool_calls": [
                    {"name": "read_file", "args": {"Path": "/tmp/a.png"}},
                ],
            },
        ]
        for label, steps, exp_media, exp_driver in (
            ("clean_two_under_50k", steps_clean, 0, "clean"),
            ("third_under_50k", steps_third, 1, "media_reads"),
            ("first_at_50k_plus", steps_over, 1, "media_reads"),
        ):
            with self.subTest(case=label):
                with tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False) as tf:
                    for st in steps:
                        tf.write(json.dumps(st) + "\n")
                    tmp_path = tf.name
                try:
                    epochs = cb.parse_flight_epochs(tmp_path, full_scan=True)
                finally:
                    os.unlink(tmp_path)
                self.assertEqual(len(epochs), 1)
                self.assertEqual(epochs[0]["driver_counts"]["media_reads"], exp_media)
                self.assertEqual(epochs[0]["top_driver"], exp_driver)

    def test_v2_scoreboard_model_aware_lock_and_archive_count(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ledger_path = Path(td) / "flight_ledger.jsonl"
            souls_dir = Path(td) / "souls"
            anansi_dir = souls_dir / "anansi"
            anansi_dir.mkdir(parents=True, exist_ok=True)
            (anansi_dir / "SOUL.md").write_text("# Anansi\n", encoding="utf-8")
            (anansi_dir / "OPS_LOG.md").write_text("# Log\n", encoding="utf-8")
            (anansi_dir / "OPS_ARCHIVE.md").write_text(
                "- [evicted:2026-12-01] **2026-11-20:** Old item 1\n"
                "- [evicted:2026-12-02] **2026-11-21:** Old item 2\n",
                encoding="utf-8",
            )
            rows = [
                {
                    "flight_id": "f1:0",
                    "conv_id": "f1",
                    "epoch_idx": 0,
                    "is_subagent": False,
                    "model": "Gemini 4 Hydrogen",
                    "peak_ctx": 98_000,
                    "calls": 4,
                    "delegated_after_gate": False,
                    "strike_trips": 0,
                },
                {
                    "flight_id": "f2:0",
                    "conv_id": "f2",
                    "epoch_idx": 0,
                    "is_subagent": False,
                    "model": "Gemini Carbon (High)",
                    "peak_ctx": 98_000,
                    "calls": 4,
                    "delegated_after_gate": False,
                    "strike_trips": 0,
                },
                {
                    "flight_id": "f3:0",
                    "conv_id": "f3",
                    "epoch_idx": 0,
                    "is_subagent": False,
                    "model": "Gemini Carbon (High)",
                    "peak_ctx": 70_000,
                    "calls": 3,
                    "delegated_after_gate": False,
                    "strike_trips": 0,
                },
            ]
            ledger_path.write_text(
                "\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8"
            )
            with mock.patch.dict(
                os.environ,
                {"AGY_SOULS_DIR": str(souls_dir), "AGY_FLIGHT_LEDGER_PATH": str(ledger_path)},
            ):
                cal = cb.load_calibration_summary()
                # 2 of 3 compliant: Hydrogen@98k (<=120k) + Carbon@70k (<=85k); Carbon@98k fails 85k lock
                self.assertAlmostEqual(cal["main_within_lock_pct"], 66.7, places=1)
                self.assertIn("v2_grade", cal)
                self.assertIn("v2_median_t_task", cal)
                self.assertIn("v2_s1_pct", cal)

                out = cb.handle_session_start({}, cb.default_state())
                msg = out["injectSteps"][0]["systemMessage"]["systemMessage"]
                self.assertIn("Flight Scoreboard (last 3 main):", msg)
                self.assertIn("Grade ", msg)
                self.assertIn("med T_task ", msg)
                self.assertIn("S_1 ", msg)
                self.assertIn("lock(85k/120k) 67%", msg)
                self.assertIn("| archive 2 ungrad", msg)

    def test_calibration_summary_groups_multi_epoch_conv_id_and_survives_corrupt_rows(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ledger_path = Path(td) / "flight_ledger.jsonl"
            souls_dir = Path(td) / "souls"
            anansi_dir = souls_dir / "anansi"
            anansi_dir.mkdir(parents=True, exist_ok=True)
            (anansi_dir / "SOUL.md").write_text("# Anansi\n", encoding="utf-8")
            (anansi_dir / "OPS_LOG.md").write_text("# Log\n", encoding="utf-8")
            rows = [
                {
                    "flight_id": "m1:0",
                    "conv_id": "m1",
                    "epoch_idx": 0,
                    "is_subagent": False,
                    "model": "Gemini 4 Hydrogen",
                    "peak_ctx": 48_000,
                    "calls": 3,
                    "delegated_after_gate": False,
                    "strike_trips": 0,
                    "ts": "2026-12-18T10:00:00Z",
                },
                {
                    "flight_id": "m1:1",
                    "conv_id": "m1",
                    "epoch_idx": 1,
                    "is_subagent": False,
                    "model": "Gemini 4 Hydrogen",
                    "peak_ctx": 45_000,
                    "calls": 3,
                    "delegated_after_gate": False,
                    "strike_trips": 0,
                    "ts": "2026-12-18T10:05:00Z",
                },
                {
                    "flight_id": "bad:0",
                    "conv_id": "bad",
                    "epoch_idx": 0,
                    "is_subagent": False,
                    "model": "Gemini 4 Hydrogen",
                    "peak_ctx": "bad",
                    "calls": "oops",
                    "ts": "2026-12-18T10:10:00Z",
                },
            ]
            ledger_path.write_text(
                "\n".join(json.dumps(r) for r in rows) + "\n{truncated\n",
                encoding="utf-8",
            )
            with mock.patch.dict(
                os.environ,
                {"AGY_SOULS_DIR": str(souls_dir), "AGY_FLIGHT_LEDGER_PATH": str(ledger_path)},
            ):
                cal = cb.load_calibration_summary()
                self.assertEqual(cal["v2_flights_window"], 1)
                self.assertEqual(cal["v2_s1_pct"], 0.0)
                self.assertIn("SALAMI_SLICE", cal.get("v2_flag_counts", {}))

                # SessionStart survives corrupt rows and v2_score=None
                out = cb.handle_session_start({}, cb.default_state())
                msg = out["injectSteps"][0]["systemMessage"]["systemMessage"]
                self.assertIn("Flight Scoreboard", msg)

                with mock.patch.object(
                    cb,
                    "load_calibration_summary",
                    return_value={**cal, "v2_score": None, "v2_grade": "N/A"},
                ):
                    out_none = cb.handle_session_start({}, cb.default_state())
                    self.assertIn("Flight Scoreboard", out_none["injectSteps"][0]["systemMessage"]["systemMessage"])

    def test_media_read_allowance_shared_across_read_file_and_view_file(self) -> None:
        # Direct predicate tests
        bloat, cnt = cb.classify_media_read_bloat("/tmp/1.png", 30_000, False, 0)
        self.assertFalse(bloat)
        self.assertEqual(cnt, 1)
        bloat, cnt = cb.classify_media_read_bloat("/tmp/2.png", 30_000, False, cnt)
        self.assertFalse(bloat)
        self.assertEqual(cnt, 2)
        bloat, cnt = cb.classify_media_read_bloat("/tmp/3.png", 30_000, False, cnt)
        self.assertTrue(bloat)
        self.assertEqual(cnt, 2)
        bloat, _ = cb.classify_media_read_bloat("/tmp/big.png", 50_000, False, 0)
        self.assertTrue(bloat)
        bloat, _ = cb.classify_media_read_bloat("/tmp/vid.mp4", 35_000, False, 0)
        self.assertTrue(bloat)
        bloat, _ = cb.classify_media_read_bloat("/tmp/subvid.mp4", 10_000, True, 0)
        self.assertTrue(bloat)

        # Shared allowance through handle_post_tool_use across read_file + view_file
        state = cb.default_state()
        state["last_context_tokens"] = 30_000
        state["is_subagent"] = False
        cb.handle_post_tool_use(
            {"toolCall": {"name": "read_file", "args": {"Path": "/tmp/a.png"}}}, state
        )
        cb.handle_post_tool_use(
            {"toolCall": {"name": "view_file", "args": {"AbsolutePath": "/tmp/b.png"}}}, state
        )
        self.assertEqual(state["bloat_drivers"]["media_reads"], 0)
        cb.handle_post_tool_use(
            {"toolCall": {"name": "read_file", "args": {"Path": "/tmp/c.png"}}}, state
        )
        self.assertEqual(state["bloat_drivers"]["media_reads"], 1)
        state["last_context_tokens"] = 50_000
        cb.handle_post_tool_use(
            {"toolCall": {"name": "view_file", "args": {"AbsolutePath": "/tmp/d.png"}}}, state
        )
        self.assertEqual(state["bloat_drivers"]["media_reads"], 2)
        state["last_context_tokens"] = 35_000
        cb.handle_post_tool_use(
            {"toolCall": {"name": "read_file", "args": {"Path": "/tmp/e.mp4"}}}, state
        )
        self.assertEqual(state["bloat_drivers"]["media_reads"], 3)
        state["is_subagent"] = True
        state["last_context_tokens"] = 10_000
        cb.handle_post_tool_use(
            {"toolCall": {"name": "view_file", "args": {"AbsolutePath": "/tmp/f.mp4"}}}, state
        )
        self.assertEqual(state["bloat_drivers"]["media_reads"], 4)

    def test_hooks_lib_acyclic_exports_and_sub_50ms_fast_path(self) -> None:
        import ast
        import time

        pg_path = Path(__file__).resolve().parents[1] / "hooks" / "lib" / "policy_gates.py"
        tree = ast.parse(pg_path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module and "transcript_telemetry" in node.module:
                self.fail(f"Cycle detected: policy_gates imports {node.module}")
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if "transcript_telemetry" in alias.name:
                        self.fail(f"Cycle detected: policy_gates imports {alias.name}")

        from hooks.lib import policy_gates as pg
        for sym in ("classify_media_read_bloat", "score_task_flight_v2", "grade_band_v2", "extract_epoch_peaks"):
            self.assertIn(sym, pg.__all__)

        audit_root = Path(os.environ.get("AGY_VAULT_ROOT") or str(Path.home() / "Documents/Vault"))
        audit_path = audit_root / "Machine/Scripts/audit_context_efficiency.py"
        if not audit_path.is_file():
            self.skipTest(f"audit_context_efficiency.py not found at {audit_path}")
        audit_src = audit_path.read_text(encoding="utf-8")
        self.assertIn("parse_transcript_for_three_tier", audit_src)

        with tempfile.TemporaryDirectory() as td:
            ledger_path = Path(td) / "ledger.jsonl"
            ledger_path.write_text(
                json.dumps({"flight_id": "x:0", "conv_id": "x", "peak_ctx": 50_000, "calls": 2}) + "\n",
                encoding="utf-8",
            )
            state = cb.default_state()
            state["last_context_tokens"] = 40_000
            with mock.patch.dict(os.environ, {"AGY_FLIGHT_LEDGER_PATH": str(ledger_path)}):
                # Warm once
                cb.handle_pre_tool_use({"toolCall": {"name": "read_file", "args": {"Path": "/tmp/x.py"}}}, state)
                cb.handle_post_tool_use({"toolCall": {"name": "read_file", "args": {"Path": "/tmp/x.py"}}}, state)
                cb.load_calibration_summary()
                t0 = time.perf_counter()
                cb.handle_pre_tool_use({"toolCall": {"name": "read_file", "args": {"Path": "/tmp/y.py"}}}, state)
                cb.handle_post_tool_use({"toolCall": {"name": "read_file", "args": {"Path": "/tmp/y.py"}}}, state)
                cb.load_calibration_summary()
                dt_ms = (time.perf_counter() - t0) * 1000.0
            self.assertLess(dt_ms, 50.0)

    def test_cli_help_ledger_health_and_malformed_stdin_guard(self) -> None:
        import subprocess
        import sys

        hook_script = str(HOOK_PATH)
        with tempfile.TemporaryDirectory() as td:
            ledger_path = Path(td) / "ledger.jsonl"
            ledger_path.write_text(
                json.dumps({"flight_id": "h1:0", "conv_id": "h1", "peak_ctx": 30_000, "calls": 2}) + "\n",
                encoding="utf-8",
            )
            env_base = {k: v for k, v in os.environ.items() if k != "AGY_HOOK_DEBUG"}
            env_base["AGY_FLIGHT_LEDGER_PATH"] = str(ledger_path)

            # --help exits 0 immediately without blocking on stdin
            hp = subprocess.run(
                [sys.executable, hook_script, "--help"],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=10,
                env=env_base,
                check=False,
            )
            self.assertEqual(hp.returncode, 0)
            for flag in ("--report", "--ledger-health", "--rotate-ledger", "--backfill"):
                self.assertIn(flag, hp.stdout)

            # --ledger-health returns JSON summary for isolated ledger
            lp = subprocess.run(
                [sys.executable, hook_script, "--ledger-health"],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=10,
                env=env_base,
                check=False,
            )
            self.assertEqual(lp.returncode, 0)
            lh = json.loads(lp.stdout)
            self.assertEqual(lh["active_path"], str(ledger_path))
            self.assertEqual(lh["records_total"], 1)
            self.assertEqual(lh["corrupt_json_lines"], 0)
            self.assertEqual(lh["read_errors"], 0)
            self.assertEqual(lh["orphan_tmp_files"], [])

            # Malformed & non-dict JSON stdin return {} exit 0; silent stderr by default
            for bad_input in ("{bad json", "[1, 2]"):
                silent = subprocess.run(
                    [sys.executable, hook_script],
                    input=bad_input,
                    capture_output=True,
                    text=True,
                    timeout=10,
                    env=env_base,
                    check=False,
                )
                self.assertEqual(silent.returncode, 0)
                self.assertEqual(silent.stdout.strip(), "{}")
                self.assertEqual(silent.stderr, "")

                debug_env = dict(env_base)
                debug_env["AGY_HOOK_DEBUG"] = "1"
                noisy = subprocess.run(
                    [sys.executable, hook_script],
                    input=bad_input,
                    capture_output=True,
                    text=True,
                    timeout=10,
                    env=debug_env,
                    check=False,
                )
                self.assertEqual(noisy.returncode, 0)
                self.assertEqual(noisy.stdout.strip(), "{}")
                self.assertNotEqual(noisy.stderr.strip(), "")

    def test_overrun_new_task_gate_thresholds_exemptions_and_compaction(self) -> None:
        def _write_transcript(path: Path, ctx: int, model: str, step: int = 1, cp_step: int | None = None) -> None:
            lines = [
                json.dumps({"type": "USER_INPUT"}),
                json.dumps(
                    {
                        "type": "PLANNER_RESPONSE",
                        "step": step,
                        "model": model,
                        "input_tokens": ctx,
                        "tool_calls": [],
                    }
                ),
            ]
            if cp_step is not None:
                lines.append(json.dumps({"type": "CHECKPOINT", "step": cp_step}))
            path.write_text("\n".join(lines) + "\n", encoding="utf-8")

        with tempfile.TemporaryDirectory() as td:
            sfile = Path(td) / "state.json"
            tfile = Path(td) / "transcript.jsonl"

            # 1a. Carbon/standard at 72k: second user prompt triggers even when epoch gates already fired
            st0 = cb.default_state("first task")
            st0["checkpoint_epoch"] = 0
            st0["warned_gate_epoch"] = 0
            st0["warned_85k_lock_epoch"] = 0
            st0["last_context_tokens"] = 72_000
            st0["model_name"] = "gemini-4-carbon"
            cb.save_state(sfile, st0)

            _write_transcript(tfile, 72_000, "gemini-4-carbon")
            st1 = cb.load_state(sfile, "start a brand new task")
            self.assertTrue(st1["new_user_turn_pending"])
            out_carbon = cb.handle_pre_invocation(
                {"transcriptPath": str(tfile), "modelName": "gemini-4-carbon", "invocationNum": 0, "lastUserInput": "start a brand new task"},
                st1,
            )
            self.assertFalse(st1["new_user_turn_pending"])
            steps = out_carbon.get("injectSteps", [])
            self.assertEqual(len(steps), 1)
            self.assertIn("[OVERRUN NEW-TASK GATE]", steps[0]["systemMessage"]["systemMessage"])
            self.assertIn("65k ceiling", steps[0]["systemMessage"]["systemMessage"])
            self.assertIn("Overrun New-Task Gate", steps[0]["systemMessage"]["metadata"]["user_markdown"])
            cb.save_state(sfile, st1)

            # 1b. Unchanged lastUserInput does NOT re-trigger
            st_same = cb.load_state(sfile, "start a brand new task")
            self.assertFalse(st_same["new_user_turn_pending"])
            out_same = cb.handle_pre_invocation(
                {"transcriptPath": str(tfile), "modelName": "gemini-4-carbon", "invocationNum": 0, "lastUserInput": "start a brand new task"},
                st_same,
            )
            self.assertNotIn("[OVERRUN NEW-TASK GATE]", json.dumps(out_same))

            # 1c. Hydrogen at 72k stays quiet (<95k), Hydrogen at 98k triggers even with warned_gate_epoch == epoch
            _write_transcript(tfile, 72_000, "gemini-4-hydrogen")
            st_h72 = cb.load_state(sfile, "second task h72")
            st_h72["warned_gate_epoch"] = 0
            out_h72 = cb.handle_pre_invocation(
                {"transcriptPath": str(tfile), "modelName": "gemini-4-hydrogen", "invocationNum": 0, "lastUserInput": "second task h72"},
                st_h72,
            )
            self.assertNotIn("[OVERRUN NEW-TASK GATE]", json.dumps(out_h72))

            _write_transcript(tfile, 98_000, "gemini-4-hydrogen")
            st_h98 = cb.load_state(sfile, "second task h98")
            st_h98["warned_gate_epoch"] = 0
            out_h98 = cb.handle_pre_invocation(
                {"transcriptPath": str(tfile), "modelName": "gemini-4-hydrogen", "invocationNum": 0, "lastUserInput": "second task h98"},
                st_h98,
            )
            self.assertIn("[OVERRUN NEW-TASK GATE]", json.dumps(out_h98))
            self.assertIn("95k ceiling", json.dumps(out_h98))
            self.assertEqual(len(out_h98["injectSteps"]), 1)

            # 2. Exemptions: invocationNum=1, [plan review], "run here anyway", /compact, empty <USER_REQUEST>
            _write_transcript(tfile, 72_000, "gemini-4-carbon")
            exempt_cases = [
                ("follow-up tool loop", 1),
                ("[Plan Review] proceed with step 2", 0),
                ("Please run here anyway and ship it", 0),
                ("/compact focus on tests", 0),
                ("The user has approved this document.\n<USER_REQUEST>\n  \n</USER_REQUEST>", 0),
            ]
            for user_text, inv_num in exempt_cases:
                st_ex = cb.load_state(sfile, user_text)
                out_ex = cb.handle_pre_invocation(
                    {"transcriptPath": str(tfile), "modelName": "gemini-4-carbon", "invocationNum": inv_num, "lastUserInput": user_text},
                    st_ex,
                )
                self.assertNotIn("[OVERRUN NEW-TASK GATE]", json.dumps(out_ex), f"Should exempt: {user_text!r} inv={inv_num}")
                self.assertFalse(st_ex["new_user_turn_pending"])
                cb.save_state(sfile, st_ex)

            # Non-empty <USER_REQUEST> inside approval message DOES trigger
            nonempty_approval = "The user has approved this document.\n<USER_REQUEST>also build a new dashboard</USER_REQUEST>"
            st_na = cb.load_state(sfile, nonempty_approval)
            out_na = cb.handle_pre_invocation(
                {"transcriptPath": str(tfile), "modelName": "gemini-4-carbon", "invocationNum": 0, "lastUserInput": nonempty_approval},
                st_na,
            )
            self.assertIn("[OVERRUN NEW-TASK GATE]", json.dumps(out_na))

            # 3. Compaction drop below 65k suppresses gate on the next user prompt
            st_pre_cp = cb.load_state(sfile, "after compact task")
            st_pre_cp["last_context_tokens"] = 90_000
            st_pre_cp["checkpoint_epoch"] = 0
            st_pre_cp["warned_gate_epoch"] = 0
            _write_transcript(tfile, 30_000, "gemini-4-carbon", step=5)
            out_cp = cb.handle_pre_invocation(
                {"transcriptPath": str(tfile), "modelName": "gemini-4-carbon", "invocationNum": 0, "lastUserInput": "after compact task"},
                st_pre_cp,
            )
            self.assertNotIn("[OVERRUN NEW-TASK GATE]", json.dumps(out_cp))
            self.assertGreaterEqual(st_pre_cp["checkpoint_epoch"], 1)

    def test_macos_firmlink_canonicalization_and_symlink_preserved(self) -> None:
        canon_fn = getattr(cb, "_canonical_user_path", None) or cb._canonical_home_path
        self.assertEqual(canon_fn("/private/var/folders/ab/c"), "/var/folders/ab/c")
        self.assertEqual(canon_fn("/private/var"), "/var")
        self.assertEqual(canon_fn("/private/tmp/vault"), "/tmp/vault")
        self.assertEqual(canon_fn("/private/tmp"), "/tmp")
        self.assertEqual(canon_fn("/private/etc/hosts"), "/etc/hosts")
        self.assertEqual(canon_fn("/private/Users/alice/Vault"), "/Users/alice/Vault")
        self.assertEqual(
            canon_fn(f"/var{Path.home()}/Documents/Vault"),
            f"{Path.home()}/Documents/Vault",
        )
        with mock.patch.object(cb.Path, "home", return_value=Path("/home/alice")):
            self.assertEqual(
                canon_fn("/var/home/alice/Documents/Vault"),
                "/home/alice/Documents/Vault",
            )
        # _ABS_PATH_LINE_RE covers /private/{var,tmp,etc,Users}/
        for sample in (
            "/private/var/folders/xx/yy/a.py:12",
            "/private/tmp/work/b.py:7",
            "/private/etc/foo/c.conf:3",
            "/private/Users/alice/proj/d.py:99",
        ):
            m = cb._ABS_PATH_LINE_RE.search(sample)
            self.assertIsNotNone(m, msg=sample)

        with tempfile.TemporaryDirectory() as tmpdir:
            real_vault = Path(tmpdir) / "real_vault"
            (real_vault / "Machine" / "Souls" / "scripts").mkdir(parents=True)
            log_ops = real_vault / "Machine" / "Souls" / "scripts" / "log_ops.py"
            log_ops.write_text("# stub\n", encoding="utf-8")
            ops_log = real_vault / "Machine" / "Souls" / "anansi" / "OPS_LOG.md"
            ops_log.parent.mkdir(parents=True)
            ops_log.write_text("# log\n", encoding="utf-8")

            sym_vault = Path(tmpdir) / "sym_vault"
            sym_vault.symlink_to(real_vault)
            sym_ops_log = sym_vault / "Machine" / "Souls" / "anansi" / "OPS_LOG.md"

            # Simulate AGY_VAULT_ROOT under /var/folders/... while edited path uses /private/var/folders/...
            with mock.patch.dict(
                os.environ,
                {"AGY_VAULT_ROOT": "/var/folders/test/sym_vault", "AGY_HOST_STACK_ENV": str(Path(tmpdir) / "missing.json")},
                clear=False,
            ), mock.patch("pathlib.Path.is_file", return_value=True), mock.patch(
                "pathlib.Path.is_dir", return_value=True
            ), mock.patch(
                "subprocess.run",
                return_value=mock.Mock(returncode=0, stdout="ok", stderr=""),
            ) as m_run:
                res = cb.run_post_edit_autogate("/private/var/folders/test/sym_vault/Machine/Souls/anansi/OPS_LOG.md")
                self.assertIn("log_ops --check: PASS", res or "")
                cmd = m_run.call_args[0][0]
                self.assertEqual(cmd[1], "/var/folders/test/sym_vault/Machine/Souls/scripts/log_ops.py")
                self.assertIn("--root", cmd)
                self.assertEqual(cmd[cmd.index("--root") + 1], "/var/folders/test/sym_vault/Machine/Souls")

            # Also verify symlink NOT collapsed via .resolve() on real FS (no FS mock)
            with mock.patch.dict(
                os.environ,
                {"AGY_VAULT_ROOT": str(sym_vault), "AGY_HOST_STACK_ENV": str(Path(tmpdir) / "missing.json")},
                clear=False,
            ), mock.patch(
                "subprocess.run",
                return_value=mock.Mock(returncode=0, stdout="ok", stderr=""),
            ) as m_run:
                res = cb.run_post_edit_autogate(str(sym_ops_log))
                self.assertIn("log_ops --check: PASS", res or "")
                cmd = m_run.call_args[0][0]
                self.assertIn("sym_vault", cmd[1])
                self.assertNotIn("real_vault", cmd[1])
                self.assertIn("--root", cmd)
                self.assertIn("sym_vault", cmd[cmd.index("--root") + 1])
                self.assertNotIn("real_vault", cmd[cmd.index("--root") + 1])

            # Simulate macOS /private/tmp firmlink matching against /tmp AGY_VAULT_ROOT on Linux
            orig_is_file = Path.is_file

            def _firmlink_is_file(self_p: Path) -> bool:
                return orig_is_file(Path(canon_fn(str(self_p))))

            with mock.patch.dict(
                os.environ,
                {"AGY_VAULT_ROOT": str(sym_vault), "AGY_HOST_STACK_ENV": str(Path(tmpdir) / "missing.json")},
                clear=False,
            ), mock.patch("pathlib.Path.is_file", new=_firmlink_is_file), mock.patch(
                "subprocess.run",
                return_value=mock.Mock(returncode=0, stdout="ok", stderr=""),
            ) as m_run:
                edited = str(sym_ops_log)
                if edited.startswith("/tmp/"):
                    edited = "/private" + edited
                res = cb.run_post_edit_autogate(edited)
                self.assertIn("log_ops --check: PASS", res or "")
                cmd = m_run.call_args[0][0]
                self.assertIn("sym_vault", cmd[1])
                self.assertNotIn("real_vault", cmd[1])
                self.assertIn("--root", cmd)
                self.assertIn("sym_vault", cmd[cmd.index("--root") + 1])
                self.assertNotIn("real_vault", cmd[cmd.index("--root") + 1])

    def test_host_stack_env_fallback_and_souls_dir_graceful_skip(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            custom_vault = root / "custom_vault"
            souls_dir = custom_vault / "Machine" / "Souls"
            (souls_dir / "scripts").mkdir(parents=True)
            log_ops = souls_dir / "scripts" / "log_ops.py"
            log_ops.write_text("# stub\n", encoding="utf-8")
            ops_log = souls_dir / "anansi" / "OPS_LOG.md"
            ops_log.parent.mkdir(parents=True)
            ops_log.write_text("# log\n", encoding="utf-8")

            env_json = root / "host_stack_env.json"
            env_json.write_text(
                json.dumps({"vault_root": str(custom_vault), "souls_dir": str(souls_dir)}),
                encoding="utf-8",
            )
            base_env = {
                k: v
                for k, v in os.environ.items()
                if k not in ("AGY_VAULT_ROOT", "AGY_SOULS_DIR", "AGY_HOMELAB_ROOT")
            }
            base_env["AGY_HOST_STACK_ENV"] = str(env_json)

            with mock.patch.dict(os.environ, base_env, clear=True), mock.patch(
                "subprocess.run",
                return_value=mock.Mock(returncode=0, stdout="ok", stderr=""),
            ) as m_run:
                res = cb.run_post_edit_autogate(str(ops_log))
                self.assertIn("log_ops --check: PASS", res or "")
                cmd = m_run.call_args[0][0]
                self.assertEqual(
                    cmd,
                    [cb.sys.executable, str(log_ops), "--root", str(souls_dir), "--check"],
                )

            # Corrupt host_stack_env.json fails soft to {}
            env_json.write_text("{not-json", encoding="utf-8")
            with mock.patch.dict(os.environ, {"AGY_HOST_STACK_ENV": str(env_json)}, clear=False):
                self.assertEqual(cb._load_host_stack_env(), {})

            # AGY_SOULS_DIR fallback when vault log_ops.py is absent
            alt_vault = root / "alt_vault"
            alt_skill = alt_vault / "Machine" / "Skills" / "demo.md"
            alt_skill.parent.mkdir(parents=True)
            alt_skill.write_text("# skill\n", encoding="utf-8")
            fallback_souls = root / "fallback_souls"
            (fallback_souls / "scripts").mkdir(parents=True)
            fb_log_ops = fallback_souls / "scripts" / "log_ops.py"
            fb_log_ops.write_text("# fallback\n", encoding="utf-8")

            with mock.patch.dict(
                os.environ,
                {
                    "AGY_VAULT_ROOT": str(alt_vault),
                    "AGY_SOULS_DIR": str(fallback_souls),
                    "AGY_HOST_STACK_ENV": str(root / "missing.json"),
                },
                clear=False,
            ), mock.patch(
                "subprocess.run",
                return_value=mock.Mock(returncode=0, stdout="ok", stderr=""),
            ) as m_run:
                res = cb.run_post_edit_autogate(str(alt_skill))
                self.assertIn("log_ops --check: PASS", res or "")
                cmd = m_run.call_args[0][0]
                self.assertEqual(
                    cmd,
                    [cb.sys.executable, str(fb_log_ops), "--root", str(fallback_souls), "--check"],
                )

            # Completely absent log_ops.py skips gracefully without calling subprocess.run
            fake_home = root / "empty_home"
            fake_home.mkdir()
            with mock.patch.dict(
                os.environ,
                {
                    "HOME": str(fake_home),
                    "AGY_VAULT_ROOT": str(alt_vault),
                    "AGY_SOULS_DIR": str(root / "no_souls"),
                    "AGY_HOST_STACK_ENV": str(root / "missing.json"),
                },
                clear=False,
            ), mock.patch("subprocess.run") as m_run:
                self.assertIsNone(cb.run_post_edit_autogate(str(alt_skill)))
                m_run.assert_not_called()

    def test_minimal_path_resolves_ruff_via_augmented_exec_path(self) -> None:
        minimal = "/usr/bin:/bin:/usr/sbin:/sbin"
        aug = cb._augmented_exec_path(minimal)
        parts = aug.split(os.pathsep)
        for expected in (
            str(Path.home() / ".local" / "bin"),
            "/opt/homebrew/bin",
            "/usr/local/bin",
            "/home/linuxbrew/.linuxbrew/bin",
        ):
            self.assertIn(expected, parts)
        self.assertEqual(len(parts), len(set(parts)))

        cb._RUFF_BIN_CACHE.clear()
        with mock.patch.dict(os.environ, {"PATH": minimal}, clear=False), mock.patch(
            "shutil.which", return_value="/opt/homebrew/bin/ruff"
        ) as m_which:
            found = cb._resolve_ruff_bin()
            self.assertEqual(found, "/opt/homebrew/bin/ruff")
            m_which.assert_called_once()
            self.assertIn("/opt/homebrew/bin", m_which.call_args.kwargs["path"])
        cb._RUFF_BIN_CACHE.clear()


if __name__ == "__main__":
    unittest.main()
