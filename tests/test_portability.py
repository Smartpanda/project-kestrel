"""Portability Phase 1 unit tests (Section 1.1: schema & Antigravity adapter)."""

from __future__ import annotations

import json
import os
import pathlib
import sys
import tempfile
import unittest
from unittest import mock

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
APP_DIR = REPO_ROOT / "app"
FIXTURES_DIR = pathlib.Path(__file__).resolve().parent / "fixtures"

if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from adapters import (  # noqa: E402
    ANTIGRAVITY_ROOTS,
    SCHEMA,
    AntigravityAdapter,
    ClaudeCodeAdapter,
    CodexAdapter,
    GeminiCliAdapter,
    UsageEvent,
    enabled_adapters,
)
from token_lab_engine import TokenLabEngine, _conv_from_events, _limit_for_conv  # noqa: E402


class TestSchema(unittest.TestCase):
    def _sample(self, **overrides):
        base = {
            "schema": SCHEMA,
            "source": "antigravity",
            "host": "selftest-node",
            "session_id": "conv-1",
            "parent_session_id": "",
            "is_subagent": False,
            "title": "Test",
            "ts": 1798160405.0,
            "turn": 1,
            "model": "gemini-4-carbon-high",
            "input_tokens": 12000,
            "cached_input_tokens": 10000,
            "cache_write_tokens": 0,
            "output_tokens": 450,
            "reasoning_tokens": 0,
            "context_tokens": 22000,
            "context_limit": 85000,
            "tool_name": "run_command",
            "prompt_snippet": "",
            "dedupe_key": "antigravity:conv-1:1:1",
        }
        base.update(overrides)
        return base

    def test_round_trip(self) -> None:
        raw = self._sample()
        ev = UsageEvent.from_dict(raw)
        self.assertEqual(ev.to_dict(), raw)
        ev.validate()

    def test_rejects_negative_tokens(self) -> None:
        for field in (
            "turn",
            "input_tokens",
            "cached_input_tokens",
            "cache_write_tokens",
            "output_tokens",
            "reasoning_tokens",
            "context_tokens",
            "context_limit",
        ):
            with self.subTest(field=field):
                with self.assertRaises(ValueError):
                    UsageEvent.from_dict(self._sample(**{field: -1}))

    def test_rejects_str_and_bool_tokens(self) -> None:
        for bad in ("100", True, False, 1.5):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    UsageEvent.from_dict(self._sample(input_tokens=bad))
        with self.assertRaises(ValueError):
            UsageEvent.from_dict(self._sample(context_limit="85000"))

    def test_rejects_invalid_source_or_schema(self) -> None:
        with self.assertRaises(ValueError):
            UsageEvent.from_dict(self._sample(source="unknown_tool"))
        with self.assertRaises(ValueError):
            UsageEvent.from_dict(self._sample(schema="kestrel.event/99"))

    def test_rejects_invalid_ts(self) -> None:
        for bad in (-1.0, float("nan"), float("inf"), True, "123"):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    UsageEvent.from_dict(self._sample(ts=bad))


class TestAntigravityAdapter(unittest.TestCase):
    def _write_selftest_brain(self, root: pathlib.Path) -> pathlib.Path:
        conv_log = root / "brain" / "conv-test-1" / ".system_generated" / "logs" / "transcript.jsonl"
        conv_log.parent.mkdir(parents=True, exist_ok=True)
        conv_log.write_text(
            "\n".join(
                [
                    json.dumps(
                        {
                            "step_index": 0,
                            "type": "USER_INPUT",
                            "source": "USER_EXPLICIT",
                            "content": "<USER_REQUEST>Check glide path</USER_REQUEST>",
                            "created_at": "2026-12-25T01:00:00Z",
                        }
                    ),
                    json.dumps(
                        {
                            "step_index": 1,
                            "type": "PLANNER_RESPONSE",
                            "source": "MODEL",
                            "model": "gemini-4-carbon-high",
                            "input_tokens": 12000,
                            "output_tokens": 450,
                            "cache_read_tokens": 10000,
                            "created_at": "2026-12-25T01:00:05Z",
                        }
                    ),
                    json.dumps(
                        {
                            "step_index": 2,
                            "type": "PLANNER_RESPONSE",
                            "source": "MODEL",
                            "model": "claude-sonnet-4",
                            "input_tokens": 2500,
                            "output_tokens": 300,
                            "cache_read_tokens": 90000,
                            "created_at": "2026-12-25T01:00:10Z",
                        }
                    ),
                    "{malformed-line",
                ]
            )
            + "\n",
            encoding="utf-8",
        )
        return conv_log

    def test_golden_usage_matches_apart_from_source(self) -> None:
        golden_path = FIXTURES_DIR / "golden_usage_antigravity.json"
        golden = json.loads(golden_path.read_text(encoding="utf-8"))

        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            self._write_selftest_brain(root)
            eng = TokenLabEngine(
                gemini_dir=root,
                run_dir=root / "run",
                toys_dir=APP_DIR / "toys",
                toy_feed_urls=("http://127.0.0.1:9/unreachable-manifest.json",),
                host_name="selftest-node",
            )
            # Freeze clock to fixture capture instant (2026-12-25T07:03:57Z) so 24h window is deterministic.
            with mock.patch("token_lab_engine.time.time", return_value=1798182237.0):
                usage = eng.get_usage()
                detail = eng.get_usage("conv-test-1")

        usage.pop("generated", None)
        for n in usage.get("nodes", []):
            n.pop("last_seen", None)
        if "rubric_v2" in usage and "glide_path" in usage["rubric_v2"]:
            usage["rubric_v2"]["glide_path"].pop("hours_to_reset", None)
            usage["rubric_v2"]["glide_path"].pop("delta_g", None)
            usage["rubric_v2"]["glide_path"].pop("mode", None)

        self.assertEqual(len(usage["conversations"]), 1)
        self.assertEqual(usage["conversations"][0].pop("source"), "antigravity")
        self.assertEqual(usage, golden)

        self.assertTrue(detail["ok"])
        self.assertEqual(detail["conversation"]["source"], "antigravity")
        self.assertEqual(len(detail["conversation"]["calls"]), 2)

    def test_probe_counts_skipped_lines_and_validates_schema(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            self._write_selftest_brain(root)
            adapter = AntigravityAdapter(host_name="selftest-node", roots_override=[root])
            report = adapter.probe()
            self.assertEqual(report["name"], "antigravity")
            self.assertEqual(report["roots_found"], [str(root)])
            self.assertEqual(report["files"], 1)
            self.assertTrue(report["schema_ok"])
            self.assertEqual(report["skipped_lines"], 1)
            self.assertIn("context_tokens", report["sample_keys"])

    def test_context_limit_override_precedence(self) -> None:
        self.assertEqual(_limit_for_conv("CARBON", False), 85_000)
        self.assertEqual(_limit_for_conv("HYDROGEN", False), 120_000)
        self.assertEqual(_limit_for_conv("CARBON", True), 110_000)
        self.assertEqual(_limit_for_conv("CARBON", False, 200_000), 200_000)
        ev = UsageEvent(
            source="antigravity",
            session_id="s1",
            ts=1798160405.0,
            turn=1,
            model="gemini-4-carbon-high",
            input_tokens=100_000,
            context_tokens=100_000,
            context_limit=200_000,
        )
        conv = _conv_from_events([ev], host_name="h1")
        assert conv is not None
        self.assertEqual(conv["calls"][0]["gate_flag"], "")

    def test_enabled_adapters_env_and_shared_roots(self) -> None:
        self.assertTrue(ANTIGRAVITY_ROOTS)
        with mock.patch.dict(os.environ, {"KESTREL_ADAPTERS": "antigravity"}, clear=False):
            ads = enabled_adapters()
            self.assertEqual([a.name for a in ads], ["antigravity"])
        with mock.patch.dict(os.environ, {"KESTREL_ADAPTERS": "nonexistent"}, clear=False):
            self.assertEqual(enabled_adapters(), [])


class TestClaudeCodeAdapter(unittest.TestCase):
    def test_fixture_dedupe_sidechain_context_and_corrupt_line(self) -> None:
        fixture_root = FIXTURES_DIR / "adapters" / "claude_code"
        adapter = ClaudeCodeAdapter(host_name="node-cc", roots_override=[fixture_root])
        report = adapter.probe()
        self.assertEqual(report["name"], "claude_code")
        self.assertEqual(report["files"], 1)
        self.assertTrue(report["schema_ok"])
        self.assertEqual(report["skipped_lines"], 1)

        events = adapter.parse_file(adapter.iter_session_files()[0])
        self.assertEqual(len(events), 2)

        main_ev, side_ev = events
        self.assertEqual(main_ev.source, "claude_code")
        self.assertEqual(main_ev.session_id, "cc-sess-1")
        self.assertEqual(main_ev.title, "Claude Code Refactor Audit")
        self.assertFalse(main_ev.is_subagent)
        # Deduped by message.id: keeps final streamed output_tokens=200.
        self.assertEqual(main_ev.output_tokens, 200)
        self.assertEqual(main_ev.input_tokens, 1000)
        self.assertEqual(main_ev.cached_input_tokens, 4000)
        self.assertEqual(main_ev.cache_write_tokens, 500)
        self.assertEqual(main_ev.context_tokens, 5500)
        self.assertEqual(main_ev.tool_name, "Read")

        self.assertTrue(side_ev.is_subagent)
        self.assertEqual(side_ev.model, "claude-haiku-4-5")
        self.assertEqual(side_ev.context_tokens, 1600)

    def test_cwd_title_fallback_and_env_root(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cfg = pathlib.Path(td)
            proj = cfg / "projects" / "my-proj"
            proj.mkdir(parents=True)
            log = proj / "s2.jsonl"
            log.write_text(
                json.dumps(
                    {
                        "type": "assistant",
                        "sessionId": "cc-sess-2",
                        "cwd": "/tmp/work/fallback-repo",
                        "timestamp": "2026-12-24T10:05:00Z",
                        "message": {
                            "id": "m1",
                            "model": "claude-sonnet-4",
                            "usage": {
                                "input_tokens": 200,
                                "cache_read_input_tokens": 300,
                                "cache_creation_input_tokens": 50,
                                "output_tokens": 40,
                            },
                        },
                    }
                )
                + "\n",
                encoding="utf-8",
            )
            with mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": str(cfg)}, clear=False):
                adapter = ClaudeCodeAdapter(host_name="node-cc")
                self.assertEqual(adapter.roots(), [cfg / "projects"])
                events = adapter.parse_file(adapter.iter_session_files()[0])
                self.assertEqual(len(events), 1)
                self.assertEqual(events[0].title, "fallback-repo")
                self.assertEqual(events[0].context_tokens, 550)

    def test_engine_picks_up_claude_code_source(self) -> None:
        fixture_root = FIXTURES_DIR / "adapters" / "claude_code"
        with tempfile.TemporaryDirectory() as td:
            empty = pathlib.Path(td)
            eng = TokenLabEngine(
                gemini_dir=empty,
                run_dir=empty / "run",
                toys_dir=APP_DIR / "toys",
                toy_feed_urls=("http://127.0.0.1:9/unreachable.json",),
                host_name="node-cc",
            )
            eng._adapters = [ClaudeCodeAdapter(host_name="node-cc", roots_override=[fixture_root])]
            with mock.patch("token_lab_engine.time.time", return_value=1798120000.0):
                usage = eng.get_usage()
            self.assertEqual(len(usage["conversations"]), 1)
            conv = usage["conversations"][0]
            self.assertEqual(conv["source"], "claude_code")
            self.assertEqual(conv["id"], "cc-sess-1")
            self.assertEqual(conv["title"], "Claude Code Refactor Audit")
            self.assertTrue(conv["is_subagent"])


class TestCodexAdapter(unittest.TestCase):
    def test_fixture_last_usage_window_shapes_null_info_and_archived(self) -> None:
        fixture_root = FIXTURES_DIR / "adapters" / "codex"
        adapter = CodexAdapter(
            host_name="node-codex",
            roots_override=[fixture_root / "sessions", fixture_root / "archived_sessions"],
        )
        report = adapter.probe()
        self.assertEqual(report["name"], "codex")
        self.assertEqual(report["files"], 2)
        self.assertTrue(report["schema_ok"])
        self.assertEqual(report["skipped_lines"], 1)

        files = adapter.iter_session_files()
        by_sid: dict[str, list[UsageEvent]] = {}
        for f in files:
            for ev in adapter.parse_file(f):
                by_sid.setdefault(ev.session_id, []).append(ev)

        self.assertEqual(set(by_sid.keys()), {"codex-sess-1", "codex-arch-1"})

        evs = by_sid["codex-sess-1"]
        # info:null record skipped; only 2 token_count events emitted.
        self.assertEqual(len(evs), 2)
        e1, e2 = evs
        self.assertEqual(e1.source, "codex")
        self.assertEqual(e1.title, "codex-repo")
        self.assertEqual(e1.model, "o4-mini")
        self.assertEqual(e1.input_tokens, 10000)
        self.assertEqual(e1.context_tokens, 10000)  # never sums total_token_usage
        self.assertEqual(e1.cached_input_tokens, 6000)
        self.assertEqual(e1.output_tokens, 400)
        self.assertEqual(e1.reasoning_tokens, 150)
        self.assertEqual(e1.context_limit, 200000)

        self.assertEqual(e2.model, "gpt-5-codex")
        self.assertEqual(e2.input_tokens, 15000)
        self.assertEqual(e2.context_tokens, 15000)
        self.assertEqual(e2.cached_input_tokens, 12000)
        self.assertEqual(e2.reasoning_tokens, 220)
        self.assertEqual(e2.context_limit, 128000)  # dict shape

        arch = by_sid["codex-arch-1"]
        self.assertEqual(len(arch), 1)
        self.assertEqual(arch[0].title, "archived-repo")
        self.assertEqual(arch[0].context_limit, 272000)

    def test_codex_home_env_override_and_engine_source(self) -> None:
        fixture_root = FIXTURES_DIR / "adapters" / "codex"
        with mock.patch.dict(os.environ, {"CODEX_HOME": str(fixture_root)}, clear=False):
            adapter = CodexAdapter(host_name="node-codex")
            self.assertEqual(
                adapter.roots(),
                [fixture_root / "sessions", fixture_root / "archived_sessions"],
            )
            self.assertEqual(len(adapter.iter_session_files()), 2)

            with tempfile.TemporaryDirectory() as td:
                empty = pathlib.Path(td)
                eng = TokenLabEngine(
                    gemini_dir=empty,
                    run_dir=empty / "run",
                    toys_dir=APP_DIR / "toys",
                    toy_feed_urls=("http://127.0.0.1:9/unreachable.json",),
                    host_name="node-codex",
                )
                eng._adapters = [adapter]
                with mock.patch("token_lab_engine.time.time", return_value=1798120000.0):
                    usage = eng.get_usage()
                sources = {c["source"] for c in usage["conversations"]}
                self.assertEqual(sources, {"codex"})


class TestGeminiCliAdapter(unittest.TestCase):
    def test_json_jsonl_rewind_and_scratch_guard(self) -> None:
        fixture_root = FIXTURES_DIR / "adapters" / "gemini_cli"
        adapter = GeminiCliAdapter(host_name="node-gem", roots_override=[fixture_root])

        roots = adapter.roots()
        self.assertEqual(
            [r.parent.name for r in roots],
            ["proj-a", "proj-b"],
        )
        self.assertTrue(all(r.name == "chats" for r in roots))

        report = adapter.probe()
        self.assertEqual(report["name"], "gemini_cli")
        self.assertEqual(report["files"], 2)
        self.assertTrue(report["schema_ok"])

        files = adapter.iter_session_files()
        by_sid: dict[str, list[UsageEvent]] = {}
        for f in files:
            for ev in adapter.parse_file(f):
                by_sid.setdefault(ev.session_id, []).append(ev)

        self.assertEqual(set(by_sid.keys()), {"gem-legacy-1", "gem-stream-1"})
        self.assertNotIn("scratch-ignored", by_sid)

        legacy = by_sid["gem-legacy-1"]
        self.assertEqual(len(legacy), 2)
        self.assertEqual(legacy[0].source, "gemini_cli")
        self.assertEqual(legacy[0].title, "Legacy Gemini CLI Session")
        self.assertEqual(legacy[0].model, "gemini-2.5-pro")
        self.assertEqual(legacy[0].input_tokens, 9000)
        self.assertEqual(legacy[0].context_tokens, 9000)
        self.assertEqual(legacy[0].cached_input_tokens, 4000)
        self.assertEqual(legacy[0].output_tokens, 300)
        self.assertEqual(legacy[0].reasoning_tokens, 120)
        self.assertEqual(legacy[0].tool_name, "read_file")
        self.assertEqual(legacy[1].model, "gemini-2.5-flash")
        self.assertEqual(legacy[1].context_tokens, 11000)

        stream = by_sid["gem-stream-1"]
        # g2 was dropped by {"$rewindTo": "g1"}; only g1 and g3 remain.
        self.assertEqual(len(stream), 2)
        self.assertEqual(stream[0].title, "Rewound Stream Session")
        self.assertEqual(stream[0].input_tokens, 5000)
        self.assertEqual(stream[0].context_tokens, 5000)
        self.assertEqual(stream[1].input_tokens, 6200)
        self.assertEqual(stream[1].output_tokens, 250)
        self.assertEqual(stream[1].reasoning_tokens, 40)
        self.assertEqual(adapter.skipped_lines, 1)

    def test_scratch_only_root_reports_no_roots_and_engine_source(self) -> None:
        scratch_only = FIXTURES_DIR / "adapters" / "gemini_cli" / "scratch"
        with tempfile.TemporaryDirectory() as td:
            tmp_parent = pathlib.Path(td)
            (tmp_parent / "scratch").mkdir()
            (tmp_parent / "scratch" / "junk.json").write_text(
                (scratch_only / "not-a-session.json").read_text(encoding="utf-8"),
                encoding="utf-8",
            )
            empty_adapter = GeminiCliAdapter(host_name="node-gem", roots_override=[tmp_parent])
            report = empty_adapter.probe()
            self.assertEqual(report["roots_found"], [])
            self.assertEqual(report["notes"], "no roots")

            eng = TokenLabEngine(
                gemini_dir=tmp_parent,
                run_dir=tmp_parent / "run",
                toys_dir=APP_DIR / "toys",
                toy_feed_urls=("http://127.0.0.1:9/unreachable.json",),
                host_name="node-gem",
            )
            eng._adapters = [
                GeminiCliAdapter(
                    host_name="node-gem",
                    roots_override=[FIXTURES_DIR / "adapters" / "gemini_cli"],
                )
            ]
            with mock.patch("token_lab_engine.time.time", return_value=1798120000.0):
                usage = eng.get_usage()
            sources = {c["source"] for c in usage["conversations"]}
            self.assertEqual(sources, {"gemini_cli"})
            self.assertEqual({c["id"] for c in usage["conversations"]}, {"gem-legacy-1", "gem-stream-1"})


from typing import Any


class TestSecurityAndRedaction(unittest.TestCase):
    def _start_server(
        self,
        *,
        remote_mode: bool = False,
        allowed_hosts: tuple[str, ...] = (),
        pairing_token: str | None = None,
    ) -> tuple[Any, Any, int, str, tempfile.TemporaryDirectory[str]]:
        import threading
        import server as srv_mod

        td = tempfile.TemporaryDirectory()
        run_dir = pathlib.Path(td.name) / "run"
        run_dir.mkdir(parents=True, exist_ok=True)
        with mock.patch.object(srv_mod, "discover_local_chats", return_value=[]):
            hub = srv_mod.EventHub()
        eng = TokenLabEngine(
            gemini_dir=pathlib.Path(td.name) / "empty-gemini",
            run_dir=run_dir,
            toys_dir=APP_DIR / "toys",
            toy_feed_urls=("http://127.0.0.1:9/unreachable.json",),
            host_name="sec-test",
        )
        server = srv_mod.KestrelHTTPServer(
            ("127.0.0.1", 0),
            srv_mod.TelemetryHandler,
            hub,
            engine=eng,
            remote_mode=remote_mode,
            allowed_hosts=allowed_hosts,
            pairing_token=pairing_token,
            run_dir=run_dir,
        )
        port = int(server.server_address[1])
        t = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        t.start()
        return server, hub, port, server.pairing_token, td

    def _stop_server(self, server: Any, hub: Any, td: tempfile.TemporaryDirectory[str]) -> None:
        hub.close()
        server.shutdown()
        server.server_close()
        td.cleanup()

    def _req(
        self,
        port: int,
        method: str,
        path: str,
        body: bytes | None = None,
        headers: dict[str, str] | None = None,
    ) -> tuple[int, dict[str, str], bytes]:
        import http.client

        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=3.0)
        try:
            conn.request(method, path, body=body, headers=headers or {})
            resp = conn.getresponse()
            data = resp.read()
            hdrs = {k.lower(): v for k, v in resp.getheaders()}
            return resp.status, hdrs, data
        finally:
            conn.close()

    def test_token_file_mode_and_env_override(self) -> None:
        import os
        import stat
        import security

        with tempfile.TemporaryDirectory() as td:
            run_dir = pathlib.Path(td) / "run"
            with mock.patch.dict(os.environ, {}, clear=False):
                os.environ.pop("KESTREL_PAIRING_TOKEN", None)
                tok1 = security.load_or_create_token(run_dir)
                tok_file = run_dir / "pairing_token"
                self.assertTrue(tok_file.is_file())
                if os.name != "nt":
                    mode = stat.S_IMODE(tok_file.stat().st_mode)
                    self.assertEqual(mode, 0o600)
                tok2 = security.load_or_create_token(run_dir)
                self.assertEqual(tok1, tok2)
            with mock.patch.dict(os.environ, {"KESTREL_PAIRING_TOKEN": "env-override-secret"}):
                self.assertEqual(security.load_or_create_token(run_dir), "env-override-secret")
                self.assertEqual(security.read_existing_token(run_dir), "env-override-secret")
            self.assertTrue(security.check_token(tok1, tok1))
            self.assertFalse(security.check_token(tok1, tok1 + "x"))
            self.assertFalse(security.check_token("", ""))

    def test_remote_auth_pairing_cookie_stream_cors_host_and_origin(self) -> None:
        import http.client
        import os
        import hook_bridge

        server, hub, port, token, td = self._start_server(
            remote_mode=True,
            allowed_hosts=("kestrel.example.test",),
        )
        try:
            self.assertTrue(len(token) >= 24)

            # Public /health returns minimal {ok: true} without auth.
            st, hdrs, raw = self._req(port, "GET", "/health")
            self.assertEqual(st, 200)
            self.assertEqual(json.loads(raw), {"ok": True})
            self.assertNotIn("access-control-allow-origin", hdrs)

            # Data routes require auth in remote mode.
            for route in ("/", "/chats", "/stream", "/api/usage", "/api/quota", "/api/toys"):
                st, hdrs, _ = self._req(port, "GET", route)
                self.assertEqual(st, 401, route)
                self.assertNotIn("access-control-allow-origin", hdrs)

            # OPTIONS returns 204 with no CORS headers (and remote auth gates non-public routes).
            st, hdrs, _ = self._req(port, "OPTIONS", "/health")
            self.assertEqual(st, 204)
            self.assertNotIn("access-control-allow-origin", hdrs)
            st, hdrs, _ = self._req(port, "OPTIONS", "/event", headers={"Authorization": f"Bearer {token}"})
            self.assertEqual(st, 204)
            self.assertNotIn("access-control-allow-origin", hdrs)

            # Bad Host rejected (DNS rebinding guard).
            st, _, _ = self._req(port, "GET", "/health", headers={"Host": "evil.example.com"})
            self.assertIn(st, (403, 421))

            # Allowed Host accepted.
            st, _, _ = self._req(port, "GET", "/health", headers={"Host": "kestrel.example.test"})
            self.assertEqual(st, 200)

            # Cross-site Origin POST rejected with 403.
            st, _, _ = self._req(
                port,
                "POST",
                "/event",
                body=b'{"state":"IDLE"}',
                headers={
                    "Content-Type": "application/json",
                    "Origin": "https://evil.example.com",
                    "Authorization": f"Bearer {token}",
                },
            )
            self.assertEqual(st, 403)

            # Sec-Fetch-Site: cross-site rejected with 403.
            st, _, _ = self._req(
                port,
                "GET",
                "/health",
                headers={"Sec-Fetch-Site": "cross-site"},
            )
            self.assertEqual(st, 403)

            # Bad token -> 401 HTML, backoff after 5 failures per IP.
            for i in range(5):
                st, hdrs, raw = self._req(port, "GET", "/pair?token=wrong")
                self.assertEqual(st, 401)
                self.assertIn("text/html", hdrs.get("content-type", ""))
                if i == 4:
                    self.assertIn("retry-after", hdrs)
            st, hdrs, _ = self._req(port, "GET", "/pair?token=wrong")
            self.assertEqual(st, 429)
            self.assertIn("retry-after", hdrs)

            # Good token from a different forwarded IP -> 302 + HttpOnly SameSite=Strict (+Secure on https).
            st, hdrs, _ = self._req(
                port,
                "GET",
                f"/pair?token={token}",
                headers={"X-Forwarded-Proto": "https", "X-Forwarded-For": "100.64.0.9"},
            )
            self.assertEqual(st, 302)
            self.assertEqual(hdrs.get("location"), "/")
            set_cookie = hdrs.get("set-cookie", "")
            self.assertIn("kestrel_session=", set_cookie)
            self.assertIn("HttpOnly", set_cookie)
            self.assertIn("SameSite=Strict", set_cookie)
            self.assertIn("Secure", set_cookie)
            cookie_kv = set_cookie.split(";", 1)[0]

            # Cookie alone on POST without Origin is rejected (CSRF guard).
            st, _, _ = self._req(
                port,
                "POST",
                "/event",
                body=b'{"state":"THINKING","task":"no-origin"}',
                headers={"Content-Type": "application/json", "Cookie": cookie_kv},
            )
            self.assertEqual(st, 403)

            # Authenticated /health returns full payload.
            st, _, raw = self._req(port, "GET", "/health", headers={"Cookie": cookie_kv})
            self.assertEqual(st, 200)
            self.assertIn("state", json.loads(raw))

            # Bearer token via hook_bridge._post_event succeeds in remote mode.
            orig_run_dir = hook_bridge.RUN_DIR
            try:
                hook_bridge.RUN_DIR = server.run_dir
                with mock.patch.dict(
                    os.environ,
                    {"KESTREL_HYPE_URL": f"http://127.0.0.1:{port}"},
                ):
                    os.environ.pop("KESTREL_PAIRING_TOKEN", None)
                    hook_bridge._post_event(
                        {
                            "state": "EXECUTING",
                            "tool": "pytest",
                            "task": "TOP_SECRET_SNIPPET",
                            "tokens": 120,
                            "conversation_id": "conv-sec-1",
                        }
                    )
            finally:
                hook_bridge.RUN_DIR = orig_run_dir

            # Session cookie opens /stream and sees redacted snapshot & live event under forwarding header.
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=3.0)
            try:
                conn.request(
                    "GET",
                    "/stream",
                    headers={
                        "Cookie": cookie_kv,
                        "Cf-Access-Jwt-Assertion": "eyJhbGciOiJSUzI1NiJ9.stub.sig",
                    },
                )
                resp = conn.getresponse()
                self.assertEqual(resp.status, 200)
                self.assertIsNone(resp.getheader("Access-Control-Allow-Origin"))
                snap_data = None
                for _ in range(10):
                    line = resp.fp.readline().decode("utf-8")
                    if line.startswith("data: "):
                        snap_data = json.loads(line[6:])
                        break
                self.assertIsNotNone(snap_data)
                self.assertTrue(snap_data.get("redacted"))
                self.assertEqual(snap_data["current"]["task"], "")
                self.assertNotIn("TOP_SECRET_SNIPPET", json.dumps(snap_data))

                # Publish a live event while subscribed; verify live frame is redacted without mutating hub.
                st, _, _ = self._req(
                    port,
                    "POST",
                    "/event",
                    body=json.dumps(
                        {
                            "state": "THINKING",
                            "tool": "read_file",
                            "task": "LIVE_SECRET_TASK",
                            "tokens": 50,
                            "conversation_id": "conv-sec-1",
                        }
                    ).encode("utf-8"),
                    headers={
                        "Content-Type": "application/json",
                        "Authorization": f"Bearer {token}",
                    },
                )
                self.assertEqual(st, 200)

                live_ev = None
                for _ in range(20):
                    line = resp.fp.readline().decode("utf-8")
                    if line.startswith("event: telemetry"):
                        while True:
                            dline = resp.fp.readline().decode("utf-8")
                            if dline.startswith("data: "):
                                live_ev = json.loads(dline[6:])
                                break
                        break
                self.assertIsNotNone(live_ev)
                self.assertTrue(live_ev.get("redacted"))
                self.assertEqual(live_ev["task"], "")
            finally:
                conn.close()

            # Local-style authenticated /chats (no forwarding header) retains full task (hub not mutated).
            st, _, raw = self._req(port, "GET", "/chats", headers={"Authorization": f"Bearer {token}"})
            self.assertEqual(st, 200)
            local_chats = json.loads(raw)
            self.assertNotIn("redacted", local_chats)
            self.assertEqual(local_chats["chats"][0]["task"], "LIVE_SECRET_TASK")

            # Forwarding header (Cf-Access-Jwt-Assertion) redacts /chats.
            st, _, raw = self._req(
                port,
                "GET",
                "/chats",
                headers={
                    "Authorization": f"Bearer {token}",
                    "Cf-Access-Jwt-Assertion": "eyJhbGciOiJSUzI1NiJ9.stub.sig",
                },
            )
            self.assertEqual(st, 200)
            cf_chats = json.loads(raw)
            self.assertTrue(cf_chats.get("redacted"))
            self.assertEqual(cf_chats["chats"][0]["task"], "")

            # POST /api/prefs {show_snippets: true} sets cookie allowing unredacted remote view.
            st, hdrs, raw = self._req(
                port,
                "POST",
                "/api/prefs",
                body=b'{"show_snippets":true}',
                headers={
                    "Content-Type": "application/json",
                    "Origin": f"http://127.0.0.1:{port}",
                    "Cookie": cookie_kv,
                },
            )
            self.assertEqual(st, 200)
            self.assertEqual(json.loads(raw), {"ok": True, "show_snippets": True})
            snip_cookie = hdrs.get("set-cookie", "").split(";", 1)[0]
            self.assertEqual(snip_cookie, "kestrel_snippets=1")

            st, _, raw = self._req(
                port,
                "GET",
                "/chats",
                headers={
                    "Cookie": f"{cookie_kv}; {snip_cookie}",
                    "Cf-Access-Jwt-Assertion": "eyJhbGciOiJSUzI1NiJ9.stub.sig",
                },
            )
            self.assertEqual(st, 200)
            unredacted_chats = json.loads(raw)
            self.assertNotIn("redacted", unredacted_chats)
            self.assertEqual(unredacted_chats["chats"][0]["task"], "LIVE_SECRET_TASK")
        finally:
            self._stop_server(server, hub, td)

    def test_local_mode_allows_no_origin_event_and_redacts_forwarded_usage(self) -> None:
        server, hub, port, _token, td = self._start_server(remote_mode=False)
        try:
            # Local POST /event with no Origin still returns 200 and no CORS header.
            st, hdrs, raw = self._req(
                port,
                "POST",
                "/event",
                body=json.dumps(
                    {
                        "state": "THINKING",
                        "tool": "edit_file",
                        "task": "LOCAL_VISIBLE_TASK",
                        "tokens": 42,
                        "conversation_id": "conv-local-1",
                    }
                ).encode("utf-8"),
                headers={"Content-Type": "application/json"},
            )
            self.assertEqual(st, 200)
            self.assertNotIn("access-control-allow-origin", hdrs)
            self.assertEqual(json.loads(raw)["event"]["task"], "LOCAL_VISIBLE_TASK")

            # Forwarding header triggers redaction on /api/usage too.
            st, _, raw = self._req(
                port,
                "GET",
                "/api/usage",
                headers={"X-Forwarded-For": "100.64.0.2"},
            )
            self.assertEqual(st, 200)
            self.assertTrue(json.loads(raw).get("redacted"))
        finally:
            self._stop_server(server, hub, td)


class TestPWA(unittest.TestCase):
    def _start_remote_server(self) -> tuple[Any, Any, int, tempfile.TemporaryDirectory[str]]:
        import threading
        import server as srv_mod

        td = tempfile.TemporaryDirectory()
        run_dir = pathlib.Path(td.name) / "run"
        run_dir.mkdir(parents=True, exist_ok=True)
        with mock.patch.object(srv_mod, "discover_local_chats", return_value=[]):
            hub = srv_mod.EventHub()
        eng = TokenLabEngine(
            gemini_dir=pathlib.Path(td.name) / "empty-gemini",
            run_dir=run_dir,
            toys_dir=APP_DIR / "toys",
            toy_feed_urls=("http://127.0.0.1:9/unreachable.json",),
            host_name="pwa-test",
        )
        server = srv_mod.KestrelHTTPServer(
            ("127.0.0.1", 0),
            srv_mod.TelemetryHandler,
            hub,
            engine=eng,
            remote_mode=True,
            run_dir=run_dir,
        )
        port = int(server.server_address[1])
        t = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        t.start()
        return server, hub, port, td

    def _stop_server(self, server: Any, hub: Any, td: tempfile.TemporaryDirectory[str]) -> None:
        hub.close()
        server.shutdown()
        server.server_close()
        td.cleanup()

    def _get(self, port: int, path: str) -> tuple[int, dict[str, str], bytes]:
        import http.client

        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=3.0)
        try:
            conn.request("GET", path)
            resp = conn.getresponse()
            data = resp.read()
            hdrs = {k.lower(): v for k, v in resp.getheaders()}
            return resp.status, hdrs, data
        finally:
            conn.close()

    def test_manifest_sw_and_icons_public_and_valid(self) -> None:
        import struct
        import server as srv_mod

        server, hub, port, td = self._start_remote_server()
        try:
            # Manifest: public in remote mode, valid schema, Helios #050508 colours
            st, hdrs, raw = self._get(port, "/manifest.webmanifest")
            self.assertEqual(st, 200)
            self.assertTrue(hdrs.get("content-type", "").startswith("application/manifest+json"))
            self.assertEqual(hdrs.get("cache-control"), "no-store")
            self.assertNotIn("access-control-allow-origin", hdrs)
            manifest = json.loads(raw.decode("utf-8"))
            self.assertEqual(manifest.get("name"), "Project Kestrel")
            self.assertEqual(manifest.get("short_name"), "Kestrel")
            self.assertEqual(manifest.get("start_url"), "/?source=pwa")
            self.assertEqual(manifest.get("scope"), "/")
            self.assertEqual(manifest.get("display"), "standalone")
            self.assertEqual(manifest.get("background_color"), "#050508")
            self.assertEqual(manifest.get("theme_color"), "#050508")
            icons = {(i.get("sizes"), i.get("purpose")): i.get("src") for i in manifest.get("icons", [])}
            self.assertIn(("192x192", "any"), icons)
            self.assertIn(("512x512", "any"), icons)
            self.assertIn(("512x512", "maskable"), icons)

            # Service worker: public in remote mode, headers, version substituted, exclusions
            st, hdrs, raw = self._get(port, "/sw.js")
            self.assertEqual(st, 200)
            self.assertTrue(hdrs.get("content-type", "").startswith("application/javascript"))
            self.assertEqual(hdrs.get("service-worker-allowed"), "/")
            self.assertEqual(hdrs.get("cache-control"), "no-store")
            sw_text = raw.decode("utf-8")
            self.assertNotIn("__UI_VERSION__", sw_text)
            expected_ver = srv_mod._ui_version() or "0"
            self.assertIn(f"kestrel-shell-{expected_ver}", sw_text)
            self.assertIn("'/stream'", sw_text)
            self.assertIn("'/api/'", sw_text)
            self.assertIn("'/toys'", sw_text)

            # All 4 icons: public in remote mode, PNG signature and exact IHDR dimensions
            expected_icons = {
                "icon-192.png": (192, 192),
                "icon-512.png": (512, 512),
                "icon-maskable-512.png": (512, 512),
                "apple-touch-icon-180.png": (180, 180),
            }
            for filename, (exp_w, exp_h) in expected_icons.items():
                st, hdrs, raw = self._get(port, f"/icons/{filename}")
                self.assertEqual(st, 200, filename)
                self.assertEqual(hdrs.get("content-type"), "image/png", filename)
                self.assertTrue(raw.startswith(b"\x89PNG\r\n\x1a\n"), filename)
                self.assertEqual(raw[12:16], b"IHDR", filename)
                w, h = struct.unpack(">II", raw[16:24])
                self.assertEqual((w, h), (exp_w, exp_h), filename)

            # Traversal and invalid icon paths return 404
            for bad_path in (
                "/icons/../server.py",
                "/icons/%2e%2e/server.py",
                "/icons/foo%2fbar.png",
                "/icons/icon.svg",
                "/icons/missing.png",
            ):
                st, _, _ = self._get(port, bad_path)
                self.assertEqual(st, 404, bad_path)
        finally:
            self._stop_server(server, hub, td)

    def test_index_html_pwa_tags_and_safe_area(self) -> None:
        html_text = (APP_DIR / "index.html").read_text(encoding="utf-8")
        self.assertIn("viewport-fit=cover", html_text)
        self.assertIn('rel="manifest" href="/manifest.webmanifest"', html_text)
        self.assertIn('<meta name="theme-color" content="#050508">', html_text)
        self.assertIn('<meta name="apple-mobile-web-app-capable" content="yes">', html_text)
        self.assertIn(
            '<meta name="apple-mobile-web-app-status-bar-style" content="black-translucent">',
            html_text,
        )
        self.assertIn('rel="apple-touch-icon" href="/icons/apple-touch-icon-180.png"', html_text)
        self.assertIn("env(safe-area-inset-top", html_text)
        self.assertIn('window.isSecureContext && "serviceWorker" in navigator', html_text)


class TestLoggingProxy(unittest.TestCase):
    def _start_fake_upstream(self) -> tuple[Any, list[dict[str, Any]], int]:
        import threading
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

        captured: list[dict[str, Any]] = []
        lock = threading.Lock()

        class FakeUpstreamHandler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                return

            def do_POST(self) -> None:  # noqa: N802
                length = int(self.headers.get("Content-Length") or "0")
                raw_body = self.rfile.read(length) if length > 0 else b""
                parsed_body = json.loads(raw_body.decode("utf-8")) if raw_body else {}
                rec = {
                    "path": self.path,
                    "auth": self.headers.get("Authorization"),
                    "accept_encoding": self.headers.get("Accept-Encoding"),
                    "kestrel_session": self.headers.get("X-Kestrel-Session"),
                    "body": parsed_body,
                }
                with lock:
                    captured.append(rec)

                if self.path.endswith("/v1/chat/completions") and parsed_body.get("model") == "fail-500":
                    err = json.dumps({"error": {"message": "upstream boom"}}).encode("utf-8")
                    self.send_response(500)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(err)))
                    self.send_header("Connection", "close")
                    self.end_headers()
                    self.wfile.write(err)
                    return

                if self.path.endswith("/v1/chat/completions") and parsed_body.get("stream") is True:
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream")
                    self.send_header("Connection", "close")
                    self.end_headers()
                    chunks = [
                        b'data: {"id":"cmpl-1","model":"gpt-4o-mini","choices":[{"delta":{"content":"hi"}}]}\n\n',
                        b'data: {"id":"cmpl-1","model":"gpt-4o-mini","choices":[],"usage":{"prompt_tokens":120,"completion_tokens":30,"prompt_tokens_details":{"cached_tokens":40},"completion_tokens_details":{"reasoning_tokens":10},"total_tokens":150}}\n\n',
                        b"data: [DONE]\n\n",
                    ]
                    for ch in chunks:
                        self.wfile.write(ch)
                        self.wfile.flush()
                    return

                if self.path.endswith("/v1/responses") and parsed_body.get("stream") is True:
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream")
                    self.send_header("Connection", "close")
                    self.end_headers()
                    resp_ev = {
                        "type": "response.completed",
                        "response": {
                            "model": "gpt-5-mini",
                            "usage": {
                                "input_tokens": 200,
                                "output_tokens": 50,
                                "input_tokens_details": {"cached_tokens": 60},
                                "output_tokens_details": {"reasoning_tokens": 15},
                            },
                        },
                    }
                    self.wfile.write(f"data: {json.dumps(resp_ev)}\n\n".encode("utf-8"))
                    self.wfile.write(b"data: [DONE]\n\n")
                    self.wfile.flush()
                    return

                if self.path.endswith("/v1/embeddings"):
                    body = json.dumps({
                        "model": "text-embedding-3-small",
                        "data": [{"embedding": [0.1, 0.2]}],
                        "usage": {"prompt_tokens": 42, "total_tokens": 42},
                    }).encode("utf-8")
                else:
                    body = json.dumps({
                        "id": "chatcmpl-1",
                        "model": "gpt-4o",
                        "choices": [{"message": {"role": "assistant", "content": "ok"}}],
                        "usage": {
                            "prompt_tokens": 300,
                            "completion_tokens": 75,
                            "prompt_tokens_details": {"cached_tokens": 100},
                            "completion_tokens_details": {"reasoning_tokens": 20},
                            "total_tokens": 375,
                        },
                    }).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Connection", "close")
                self.end_headers()
                self.wfile.write(body)

        srv = ThreadingHTTPServer(("127.0.0.1", 0), FakeUpstreamHandler)
        port = int(srv.server_address[1])
        t = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        t.start()
        return srv, captured, port

    def _start_proxy(
        self,
        upstream_url: str,
        log_path: pathlib.Path,
        *,
        no_inject_usage: bool = False,
        max_log_bytes: int = 10 * 1024 * 1024,
    ) -> tuple[Any, int]:
        import threading
        import proxy as proxy_mod

        srv = proxy_mod.KestrelProxyServer(
            ("127.0.0.1", 0),
            upstream=upstream_url,
            log_path=log_path,
            no_inject_usage=no_inject_usage,
            max_log_bytes=max_log_bytes,
            host_name="proxy-test-node",
            quiet=True,
        )
        port = int(srv.server_address[1])
        t = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        t.start()
        return srv, port

    def _post(
        self,
        port: int,
        path: str,
        payload: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> tuple[int, dict[str, str], bytes]:
        import http.client

        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5.0)
        try:
            body = json.dumps(payload).encode("utf-8") if payload is not None else b""
            hdrs = {"Content-Type": "application/json"}
            if headers:
                hdrs.update(headers)
            conn.request("POST", path, body=body, headers=hdrs)
            resp = conn.getresponse()
            data = resp.read()
            resp_hdrs = {k.lower(): v for k, v in resp.getheaders()}
            return resp.status, resp_hdrs, data
        finally:
            conn.close()

    def test_proxy_non_stream_stream_secrets_errors_and_adapter(self) -> None:
        import stat
        from adapters import REGISTRY, ProxyLogAdapter

        self.assertIn("proxy", REGISTRY)
        self.assertIs(REGISTRY["proxy"], ProxyLogAdapter)

        up_srv, captured, up_port = self._start_fake_upstream()
        td = tempfile.TemporaryDirectory()
        log_path = pathlib.Path(td.name) / "proxy_events.jsonl"
        px_srv, px_port = self._start_proxy(f"http://127.0.0.1:{up_port}/custom", log_path)
        secret_key = "sk-super-secret-test-key"
        secret_prompt = "secret user prompt text"
        try:
            # Adapter probes cleanly before any log file exists.
            empty_adapter = ProxyLogAdapter(host_name="proxy-test-node", roots_override=[pathlib.Path(td.name)])
            empty_probe = empty_adapter.probe()
            self.assertEqual(empty_probe["name"], "proxy")
            self.assertEqual(empty_probe["files"], 0)
            self.assertEqual(empty_probe["notes"], "no logs")

            # 1. Non-/v1/* path rejected with 404.
            st, _, _ = self._post(px_port, "/healthz", {})
            self.assertEqual(st, 404)

            # 2. Non-stream /v1/chat/completions logs exact UsageEvent and forwards Auth.
            st, _, raw = self._post(
                px_port,
                "/v1/chat/completions",
                {
                    "model": "gpt-4o",
                    "messages": [{"role": "user", "content": secret_prompt}],
                },
                headers={
                    "Authorization": f"Bearer {secret_key}",
                    "X-Kestrel-Session": "sess-alpha-1",
                },
            )
            self.assertEqual(st, 200)
            self.assertEqual(json.loads(raw)["model"], "gpt-4o")
            self.assertEqual(captured[-1]["path"], "/custom/v1/chat/completions")
            self.assertEqual(captured[-1]["auth"], f"Bearer {secret_key}")
            self.assertEqual(captured[-1]["accept_encoding"], "identity")
            self.assertIsNone(captured[-1]["kestrel_session"])

            # 3. Streaming /v1/chat/completions injects stream_options.include_usage=true.
            st, _, sse_raw = self._post(
                px_port,
                "/v1/chat/completions",
                {
                    "model": "gpt-4o-mini",
                    "stream": True,
                    "messages": [{"role": "user", "content": secret_prompt}],
                },
                headers={"Authorization": f"Bearer {secret_key}"},
            )
            self.assertEqual(st, 200)
            self.assertIn(b"data: [DONE]", sse_raw)
            self.assertEqual(captured[-1]["body"].get("stream_options", {}).get("include_usage"), True)

            # 4. Responses API streaming response.completed event.
            st, _, resp_sse = self._post(
                px_port,
                "/v1/responses",
                {"model": "gpt-5-mini", "stream": True, "input": secret_prompt},
                headers={"Authorization": f"Bearer {secret_key}"},
            )
            self.assertEqual(st, 200)
            self.assertIn(b"response.completed", resp_sse)

            # 5. Embeddings usage.
            st, _, emb_raw = self._post(
                px_port,
                "/v1/embeddings",
                {"model": "text-embedding-3-small", "input": secret_prompt},
            )
            self.assertEqual(st, 200)
            self.assertEqual(json.loads(emb_raw)["usage"]["prompt_tokens"], 42)

            # 6. Upstream HTTP 500 passes through and logs NO bogus usage.
            st, _, err_raw = self._post(
                px_port,
                "/v1/chat/completions",
                {"model": "fail-500", "messages": [{"role": "user", "content": secret_prompt}]},
            )
            self.assertEqual(st, 500)
            self.assertIn(b"upstream boom", err_raw)

            # Verify file perms, absence of secret key & prompt content, and event accuracy.
            self.assertTrue(log_path.is_file())
            if os.name != "nt":
                self.assertEqual(stat.S_IMODE(log_path.stat().st_mode) & 0o077, 0)
            log_text = log_path.read_text(encoding="utf-8")
            self.assertNotIn(secret_key, log_text)
            self.assertNotIn("Authorization", log_text)
            self.assertNotIn(secret_prompt, log_text)

            lines = [json.loads(ln) for ln in log_text.splitlines() if ln.strip()]
            self.assertEqual(len(lines), 4)
            events = [UsageEvent.from_dict(rec) for rec in lines]

            ev_chat, ev_stream, ev_resp, ev_emb = events
            self.assertEqual(ev_chat.source, "proxy")
            self.assertEqual(ev_chat.session_id, "sess-alpha-1")
            self.assertEqual(ev_chat.model, "gpt-4o")
            self.assertEqual(ev_chat.input_tokens, 300)
            self.assertEqual(ev_chat.cached_input_tokens, 100)
            self.assertEqual(ev_chat.output_tokens, 75)
            self.assertEqual(ev_chat.reasoning_tokens, 20)
            self.assertEqual(ev_chat.context_tokens, 300)
            self.assertEqual(ev_chat.prompt_snippet, "")

            self.assertEqual(ev_stream.source, "proxy")
            self.assertTrue(ev_stream.session_id.startswith("proxy:gpt-4o-mini:"))
            self.assertEqual(ev_stream.input_tokens, 120)
            self.assertEqual(ev_stream.cached_input_tokens, 40)
            self.assertEqual(ev_stream.output_tokens, 30)
            self.assertEqual(ev_stream.reasoning_tokens, 10)
            self.assertEqual(ev_stream.context_tokens, 120)

            self.assertEqual(ev_resp.model, "gpt-5-mini")
            self.assertEqual(ev_resp.input_tokens, 200)
            self.assertEqual(ev_resp.cached_input_tokens, 60)
            self.assertEqual(ev_resp.output_tokens, 50)
            self.assertEqual(ev_resp.reasoning_tokens, 15)

            self.assertEqual(ev_emb.model, "text-embedding-3-small")
            self.assertEqual(ev_emb.input_tokens, 42)
            self.assertEqual(ev_emb.output_tokens, 0)

            # Adapter reads events cleanly and integrates with TokenLabEngine.
            with mock.patch.dict(
                os.environ,
                {"KESTREL_ADAPTERS": "proxy", "KESTREL_PROXY_LOG": str(log_path)},
                clear=False,
            ):
                adapter = ProxyLogAdapter(host_name="proxy-test-node")
                probe = adapter.probe()
                self.assertTrue(probe["schema_ok"])
                self.assertEqual(probe["files"], 1)
                self.assertEqual(probe["skipped_lines"], 0)

                eng = TokenLabEngine(
                    gemini_dir=pathlib.Path(td.name) / "empty-gemini",
                    run_dir=pathlib.Path(td.name) / "run",
                    toy_feed_urls=("http://127.0.0.1:9/unreachable.json",),
                    host_name="proxy-test-node",
                )
                convs, _ = eng._scan_local_conversations()
                self.assertTrue(any(c["source"] == "proxy" and c["id"] == "sess-alpha-1" for c in convs))
        finally:
            px_srv.shutdown()
            px_srv.server_close()
            up_srv.shutdown()
            up_srv.server_close()
            td.cleanup()

    def test_proxy_refuses_non_loopback_without_allow_remote(self) -> None:
        import io
        import proxy as proxy_mod

        with tempfile.TemporaryDirectory() as td:
            log_path = pathlib.Path(td) / "proxy_events.jsonl"
            with self.assertRaises(ValueError):
                proxy_mod.KestrelProxyServer(
                    ("0.0.0.0", 0),
                    upstream="http://127.0.0.1:9",
                    log_path=log_path,
                )
            stderr = io.StringIO()
            with mock.patch("sys.stderr", stderr):
                rc = proxy_mod.main(["--listen", "0.0.0.0:0", "--log-path", str(log_path)])
            self.assertNotEqual(rc, 0)
            self.assertIn("allow-remote", stderr.getvalue())

    def test_proxy_no_inject_usage_and_rotation(self) -> None:
        up_srv, captured, up_port = self._start_fake_upstream()
        td = tempfile.TemporaryDirectory()
        log_path = pathlib.Path(td.name) / "proxy_events.jsonl"
        px_srv, px_port = self._start_proxy(
            f"http://127.0.0.1:{up_port}",
            log_path,
            no_inject_usage=True,
            max_log_bytes=200,
        )
        try:
            st, _, _ = self._post(
                px_port,
                "/v1/chat/completions",
                {"model": "gpt-4o-mini", "stream": True, "messages": [{"role": "user", "content": "hi"}]},
            )
            self.assertEqual(st, 200)
            self.assertNotIn("stream_options", captured[-1]["body"])

            # Second call triggers rotation because first event exceeds 200 bytes.
            st, _, _ = self._post(
                px_port,
                "/v1/chat/completions",
                {"model": "gpt-4o", "messages": [{"role": "user", "content": "hello"}]},
            )
            self.assertEqual(st, 200)
            rotated = log_path.with_name(log_path.name + ".1")
            self.assertTrue(rotated.is_file())
            self.assertTrue(log_path.is_file())

            from adapters.proxy_log import ProxyLogAdapter

            ad = ProxyLogAdapter(host_name="rot", roots_override=[pathlib.Path(td.name)])
            files = ad.iter_session_files()
            self.assertEqual(len(files), 2)
        finally:
            px_srv.shutdown()
            px_srv.server_close()
            up_srv.shutdown()
            up_srv.server_close()
            td.cleanup()


class TestKestrelCLI(unittest.TestCase):
    def _run_cli(self, *args: str, env: dict[str, str] | None = None) -> tuple[int, str, str]:
        import contextlib
        import io
        import kestrel

        out = io.StringIO()
        err = io.StringIO()
        rc = 0
        patch_ctx = mock.patch.dict(os.environ, env, clear=False) if env is not None else contextlib.nullcontext()
        with patch_ctx, contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                rc = kestrel.main(list(args))
            except SystemExit as exc:
                rc = int(exc.code) if isinstance(exc.code, int) else (0 if exc.code is None else 1)
        return rc, out.getvalue(), err.getvalue()

    def test_pair_url_output_with_env_token(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            rc, out, _ = self._run_cli(
                "pair",
                "--run-dir",
                td,
                "--no-qr",
                env={"KESTREL_PAIRING_TOKEN": "test-tok-123"},
            )
            self.assertEqual(rc, 0)
            self.assertEqual(out.strip(), "http://127.0.0.1:4242/pair?token=test-tok-123")

            rc, out, _ = self._run_cli(
                "pair",
                "--host",
                "mac.tailnet.example",
                "--run-dir",
                td,
                "--no-qr",
                env={"KESTREL_PAIRING_TOKEN": "test-tok-123"},
            )
            self.assertEqual(rc, 0)
            self.assertEqual(out.strip(), "https://mac.tailnet.example/pair?token=test-tok-123")

            rc, out, _ = self._run_cli(
                "pair",
                "--host",
                "kestrel.example.invalid",
                "--scheme",
                "http",
                "--run-dir",
                td,
                "--no-qr",
                env={"KESTREL_PAIRING_TOKEN": "test-tok-123"},
            )
            self.assertEqual(rc, 0)
            self.assertEqual(out.strip(), "http://kestrel.example.invalid/pair?token=test-tok-123")

    def test_pair_creates_token_file_when_env_unset(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            clean_env = {k: v for k, v in os.environ.items() if k != "KESTREL_PAIRING_TOKEN"}
            with mock.patch.dict(os.environ, clean_env, clear=True):
                rc, out, _ = self._run_cli("pair", "--run-dir", td, "--no-qr")
            self.assertEqual(rc, 0)
            token_path = pathlib.Path(td) / "pairing_token"
            self.assertTrue(token_path.is_file())
            tok = token_path.read_text(encoding="utf-8").strip()
            self.assertEqual(out.strip(), f"http://127.0.0.1:4242/pair?token={tok}")

    def test_adapters_doctor_json_and_table(self) -> None:
        from adapters import REGISTRY

        rc, out, _ = self._run_cli(
            "adapters",
            "doctor",
            "--json",
            env={"KESTREL_ADAPTERS": "antigravity,codex"},
        )
        self.assertEqual(rc, 0)
        payload = json.loads(out)
        rows = payload["adapters"]
        names = [r["name"] for r in rows]
        self.assertEqual(set(names), set(REGISTRY.keys()))
        by_name = {r["name"]: r for r in rows}
        self.assertTrue(by_name["antigravity"]["enabled"])
        self.assertTrue(by_name["codex"]["enabled"])
        self.assertFalse(by_name["claude_code"]["enabled"])
        for row in rows:
            for key in ("name", "roots_found", "files", "sample_keys", "schema_ok", "notes", "enabled"):
                self.assertIn(key, row)

        rc, table, _ = self._run_cli("adapters", "doctor")
        self.assertEqual(rc, 0)
        self.assertIn("NAME", table)
        self.assertIn("antigravity", table)
        self.assertIn("codex", table)

    def test_serve_and_proxy_help_exit_zero(self) -> None:
        rc_serve, out_serve, _ = self._run_cli("serve", "--help")
        self.assertEqual(rc_serve, 0)
        self.assertIn("--remote", out_serve)
        self.assertIn("--allowed-host", out_serve)

        rc_proxy, out_proxy, _ = self._run_cli("proxy", "--help")
        self.assertEqual(rc_proxy, 0)
        self.assertIn("--listen", out_proxy)
        self.assertIn("--upstream", out_proxy)


if __name__ == "__main__":
    unittest.main()
