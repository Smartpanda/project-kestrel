#!/usr/bin/env python3
"""Track A tests: single model catalog, /api/models, HTML injection, and zero literal gates."""

from __future__ import annotations

import ast
import json
import os
import pathlib
import re
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from typing import Any

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
APP_DIR = REPO_ROOT / "app"
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

import http.server
import queue
import socket
import time
import alerts  # noqa: E402
import kestrel  # noqa: E402
import model_catalog  # noqa: E402
import server as srv_mod  # noqa: E402
from token_lab_engine import TokenLabEngine  # noqa: E402


def _http_get(url: str, headers: dict[str, str] | None = None) -> tuple[int, bytes, dict[str, str]]:
    req = urllib.request.Request(url, headers=headers or {}, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=5.0) as resp:
            return resp.status, resp.read(), dict(resp.headers.items())
    except urllib.error.HTTPError as exc:
        body = exc.read()
        return exc.code, body, dict(exc.headers.items())


def _start_server(
    *,
    remote_mode: bool = False,
    allowed_hosts: tuple[str, ...] = ("127.0.0.1", "localhost"),
    pairing_token: str | None = None,
    alert_dispatcher: Any = None,
) -> tuple[Any, Any, int, str, tempfile.TemporaryDirectory[str]]:
    td = tempfile.TemporaryDirectory(prefix="kestrel-p2-")
    root = pathlib.Path(td.name)
    run_dir = root / "run"
    run_dir.mkdir(parents=True, exist_ok=True)
    hub = srv_mod.EventHub(discover_on_init=False, alerts=alert_dispatcher)
    eng = TokenLabEngine(
        gemini_dir=root / "gemini",
        run_dir=run_dir,
        toys_dir=srv_mod.TOYS_DIR,
        toy_feed_urls=("http://127.0.0.1:9/unreachable.json",),
        host_name="p2-test",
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


def _stop_server(server: Any, hub: Any, td: tempfile.TemporaryDirectory[str]) -> None:
    hub.close()
    server.shutdown()
    server.server_close()
    td.cleanup()


class CatalogTests(unittest.TestCase):
    def test_expected_eleven_families_and_gates(self) -> None:
        self.assertEqual(model_catalog.CATALOG["schema"], "kestrel.models/1")
        self.assertEqual(
            model_catalog.FAMILY_IDS,
            (
                "CARBON",
                "NEON",
                "HELIUM",
                "HYDROGEN",
                "ARGON",
                "CLAUDE",
                "FLASH",
                "LOCAL",
                "OPENAI",
                "GEMINI",
                "OTHER",
            ),
        )
        self.assertEqual(model_catalog.GATES["approach"], 65_000)
        self.assertEqual(model_catalog.GATES["lock"], 85_000)
        self.assertEqual(model_catalog.GATES["subagent_cap"], 110_000)
        self.assertEqual(model_catalog.MAX_LOCK, 120_000)
        self.assertEqual(model_catalog.lock_for("CARBON"), 85_000)
        self.assertEqual(model_catalog.lock_for("HYDROGEN"), 120_000)
        self.assertEqual(model_catalog.lock_for("CARBON", is_subagent=True), 110_000)
        self.assertEqual(model_catalog.lock_for("HYDROGEN", is_subagent=True), 110_000)
        self.assertEqual(model_catalog.window_for("CLAUDE"), 200_000)
        self.assertEqual(model_catalog.window_for("LOCAL"), 131_072)
        self.assertIsNone(model_catalog.window_for("OTHER"))

    def test_golden_and_d2_classification_table(self) -> None:
        cases = (
            ("Gemini Carbon (High)", "CARBON"),
            ("Neon Pro", "NEON"),
            ("Gemini Helium", "HELIUM"),
            ("hydrogen-pro", "HYDROGEN"),
            ("gemini-argon-preview", "ARGON"),
            ("claude-opus-4", "CLAUDE"),
            ("claude-sonnet", "CLAUDE"),
            ("sonnet-4", "CLAUDE"),
            ("claude-haiku-4", "CLAUDE"),
            ("gemini-2.5-flash", "FLASH"),
            ("ollama/qwen2.5-coder:7b", "LOCAL"),
            ("mlx-llama-3", "LOCAL"),
            ("deepseek-r1", "LOCAL"),
            ("mistral-small", "LOCAL"),
            ("gemma-3", "LOCAL"),
            ("phi-4", "LOCAL"),
            ("lmstudio/model", "LOCAL"),
            ("gpt-4o", "OPENAI"),
            ("o3-mini", "OPENAI"),
            ("o4-mini", "OPENAI"),
            ("codex", "OPENAI"),
            ("gemini-2.5-pro", "GEMINI"),
            ("mystery-model-x", "OTHER"),
        )
        for model_name, expected in cases:
            with self.subTest(model=model_name):
                self.assertEqual(model_catalog.classify(model_name), expected)

        self.assertEqual(model_catalog.classify("", fallback="CARBON"), "CARBON")
        self.assertEqual(model_catalog.classify("", fallback="BOGUS"), "OTHER")
        self.assertEqual(
            model_catalog.classify("", fallback="", preserve_empty_fallback=True),
            "",
        )

    def test_schema_validation_rejects_malformed_catalogs(self) -> None:
        with tempfile.TemporaryDirectory(prefix="kestrel-badcat-") as td:
            root = pathlib.Path(td)

            # Missing file
            with self.assertRaises(ValueError):
                model_catalog.load_catalog(root / "does-not-exist.json")

            # Invalid JSON
            bad_json = root / "bad.json"
            bad_json.write_text("{not valid json", encoding="utf-8")
            with self.assertRaises(ValueError):
                model_catalog.load_catalog(bad_json)

            def _write(name: str, obj: dict[str, Any]) -> pathlib.Path:
                p = root / name
                p.write_text(json.dumps(obj), encoding="utf-8")
                return p

            valid = {
                "schema": "kestrel.models/1",
                "gates": {"approach": 100, "lock": 200, "subagent_cap": 300},
                "families": [
                    {"id": "ALPHA", "match": ["alpha"], "context_window": 1000, "lock": 200},
                    {"id": "OTHER", "match": [], "context_window": None, "lock": 200},
                ],
            }
            # Valid sanity check
            self.assertEqual(model_catalog.load_catalog(_write("ok.json", valid))["schema"], "kestrel.models/1")

            # Wrong schema
            with self.assertRaises(ValueError):
                model_catalog.load_catalog(_write("schema.json", {**valid, "schema": "kestrel.models/99"}))

            # Bad gate ordering
            with self.assertRaises(ValueError):
                model_catalog.load_catalog(
                    _write("gates.json", {**valid, "gates": {"approach": 200, "lock": 200, "subagent_cap": 300}})
                )

            # Bool rejected as int
            with self.assertRaises(ValueError):
                model_catalog.load_catalog(
                    _write("bool.json", {**valid, "gates": {"approach": True, "lock": 200, "subagent_cap": 300}})
                )

            # Duplicate family id
            with self.assertRaises(ValueError):
                model_catalog.load_catalog(
                    _write(
                        "dup.json",
                        {
                            **valid,
                            "families": [
                                {"id": "ALPHA", "match": ["a"], "context_window": 1000, "lock": 200},
                                {"id": "ALPHA", "match": ["b"], "context_window": 1000, "lock": 200},
                                {"id": "OTHER", "match": [], "context_window": None, "lock": 200},
                            ],
                        },
                    )
                )

            # Last entry must be OTHER with empty match
            with self.assertRaises(ValueError):
                model_catalog.load_catalog(
                    _write(
                        "last.json",
                        {
                            **valid,
                            "families": [
                                {"id": "OTHER", "match": [], "context_window": None, "lock": 200},
                                {"id": "ALPHA", "match": ["alpha"], "context_window": 1000, "lock": 200},
                            ],
                        },
                    )
                )
            with self.assertRaises(ValueError):
                model_catalog.load_catalog(
                    _write(
                        "other_match.json",
                        {
                            **valid,
                            "families": [
                                {"id": "OTHER", "match": ["x"], "context_window": None, "lock": 200},
                            ],
                        },
                    )
                )

    def test_malformed_catalog_server_fails_hook_fails_open(self) -> None:
        with tempfile.TemporaryDirectory(prefix="kestrel-malformed-") as td:
            bad_path = pathlib.Path(td) / "bad_catalog.json"
            bad_path.write_text("{corrupt", encoding="utf-8")
            env = {**os.environ, "KESTREL_MODEL_CATALOG": str(bad_path)}

            srv_proc = subprocess.run(
                [sys.executable, str(APP_DIR / "server.py"), "--self-test"],
                env=env,
                capture_output=True,
                text=True,
                timeout=30,
            )
            self.assertNotEqual(srv_proc.returncode, 0, "server.py --self-test must fail on malformed catalog")

            hook_selftest = subprocess.run(
                [sys.executable, str(APP_DIR / "hook_bridge.py"), "--self-test"],
                env=env,
                capture_output=True,
                text=True,
                timeout=30,
            )
            self.assertNotEqual(hook_selftest.returncode, 0, "hook_bridge.py --self-test must fail on malformed catalog")

            hook_proc = subprocess.run(
                [sys.executable, str(APP_DIR / "hook_bridge.py")],
                input=json.dumps({"hookEventName": "PreInvocation", "conversationId": "c1"}),
                env=env,
                capture_output=True,
                text=True,
                timeout=30,
            )
            self.assertEqual(hook_proc.returncode, 0, f"hook_bridge hook mode must fail open: {hook_proc.stderr}")
            parsed = json.loads(hook_proc.stdout.strip())
            self.assertIsInstance(parsed, dict)

    def test_api_models_guard_and_payload(self) -> None:
        server, hub, port, token, td = _start_server(
            remote_mode=True,
            allowed_hosts=("127.0.0.1", "localhost"),
        )
        try:
            status_no_auth, body_no_auth, _ = _http_get(f"http://127.0.0.1:{port}/api/models")
            self.assertEqual(status_no_auth, 401, body_no_auth.decode("utf-8", "replace"))

            status_ok, body_ok, _ = _http_get(
                f"http://127.0.0.1:{port}/api/models",
                headers={"Authorization": f"Bearer {token}"},
            )
            self.assertEqual(status_ok, 200)
            payload = json.loads(body_ok.decode("utf-8"))
            self.assertEqual(payload, model_catalog.as_public_dict())
            self.assertEqual(len(payload["families"]), 11)
        finally:
            _stop_server(server, hub, td)

    def test_served_index_injects_catalog_json(self) -> None:
        server, hub, port, _token, td = _start_server(remote_mode=False)
        try:
            status, body, _ = _http_get(f"http://127.0.0.1:{port}/")
            self.assertEqual(status, 200)
            html = body.decode("utf-8")
            self.assertNotIn("/*__KESTREL_MODELS__*/null", html)
            m = re.search(r"window\.KESTREL_MODELS\s*=\s*(\{.*?\});</script>", html)
            self.assertIsNotNone(m, "Injected window.KESTREL_MODELS JSON script not found")
            injected = json.loads(m.group(1))
            self.assertEqual(injected, model_catalog.as_public_dict())
        finally:
            _stop_server(server, hub, td)

    def test_no_literal_gate_constants_in_runtime_sources(self) -> None:
        pattern = re.compile(r"\b(?:65_?000|85_?000|120_?000|110_?000)\b")
        targets = (
            "app/token-lab-ui.js",
            "app/index.html",
            "app/hook_bridge.py",
            "app/server.py",
            "app/token_lab_engine.py",
        )
        hits: list[str] = []
        for rel in targets:
            text = (REPO_ROOT / rel).read_text(encoding="utf-8")
            for lineno, line in enumerate(text.splitlines(), start=1):
                if pattern.search(line):
                    hits.append(f"{rel}:{lineno}: {line.strip()}")
        self.assertEqual(hits, [], "Found hardcoded gate constants:\n" + "\n".join(hits))


class LauncherTests(unittest.TestCase):
    def test_resolve_launch_cmd_matrix(self) -> None:
        url = "http://127.0.0.1:4242/"
        cases: list[tuple[str, str, dict[str, str], set[str], dict[str, str], bool, list[str]]] = [
            # darwin
            (
                "darwin-system-app",
                "darwin",
                {},
                {"/Applications/Google Chrome.app"},
                {"HOME": "/alt/home"},
                True,
                ["open", "-na", "/Applications/Google Chrome.app", "--args", f"--app={url}"],
            ),
            (
                "darwin-user-app",
                "darwin",
                {},
                {"/alt/home/Applications/Brave Browser.app"},
                {"HOME": "/alt/home"},
                True,
                ["open", "-na", "/alt/home/Applications/Brave Browser.app", "--args", f"--app={url}"],
            ),
            (
                "darwin-fallback-open",
                "darwin",
                {},
                set(),
                {"HOME": "/alt/home"},
                True,
                ["open", url],
            ),
            (
                "darwin-app-mode-false",
                "darwin",
                {},
                {"/Applications/Google Chrome.app"},
                {"HOME": "/alt/home"},
                False,
                ["open", url],
            ),
            # linux
            (
                "linux-google-chrome",
                "linux",
                {"google-chrome": "/usr/bin/google-chrome"},
                set(),
                {"HOME": "/home/tester"},
                True,
                ["/usr/bin/google-chrome", f"--app={url}"],
            ),
            (
                "linux-chromium",
                "linux",
                {"chromium": "/usr/bin/chromium"},
                set(),
                {"HOME": "/home/tester"},
                True,
                ["/usr/bin/chromium", f"--app={url}"],
            ),
            (
                "linux-brave-browser",
                "linux",
                {"brave-browser": "/usr/bin/brave-browser"},
                set(),
                {"HOME": "/home/tester"},
                True,
                ["/usr/bin/brave-browser", f"--app={url}"],
            ),
            (
                "linux-flatpak-system",
                "linux",
                {"flatpak": "/usr/bin/flatpak"},
                {"/var/lib/flatpak/app/org.chromium.Chromium"},
                {"HOME": "/home/tester"},
                True,
                ["flatpak", "run", "org.chromium.Chromium", f"--app={url}"],
            ),
            (
                "linux-flatpak-user",
                "linux",
                {"flatpak": "/usr/bin/flatpak"},
                {"/home/tester/.local/share/flatpak/app/com.brave.Browser"},
                {"HOME": "/home/tester"},
                True,
                ["flatpak", "run", "com.brave.Browser", f"--app={url}"],
            ),
            (
                "linux-fallback-xdg-open",
                "linux",
                {},
                set(),
                {"HOME": "/home/tester"},
                True,
                ["xdg-open", url],
            ),
            (
                "linux-app-mode-false",
                "linux",
                {"google-chrome": "/usr/bin/google-chrome"},
                set(),
                {"HOME": "/home/tester"},
                False,
                ["xdg-open", url],
            ),
            # win32
            (
                "win32-chrome-programfiles",
                "win32",
                {},
                {r"C:\Program Files\Google\Chrome\Application\chrome.exe"},
                {
                    "ProgramFiles": r"C:\Program Files",
                    "ProgramFiles(x86)": r"C:\Program Files (x86)",
                    "LocalAppData": r"C:\AppData\Local",
                },
                True,
                [r"C:\Program Files\Google\Chrome\Application\chrome.exe", f"--app={url}"],
            ),
            (
                "win32-chrome-programfiles-x86",
                "win32",
                {},
                {r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"},
                {
                    "ProgramFiles": r"C:\Program Files",
                    "ProgramFiles(x86)": r"C:\Program Files (x86)",
                    "LocalAppData": r"C:\AppData\Local",
                },
                True,
                [r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe", f"--app={url}"],
            ),
            (
                "win32-chrome-localappdata",
                "win32",
                {},
                {r"C:\AppData\Local\Google\Chrome\Application\chrome.exe"},
                {
                    "ProgramFiles": r"C:\Program Files",
                    "ProgramFiles(x86)": r"C:\Program Files (x86)",
                    "LocalAppData": r"C:\AppData\Local",
                },
                True,
                [r"C:\AppData\Local\Google\Chrome\Application\chrome.exe", f"--app={url}"],
            ),
            (
                "win32-msedge-programfiles",
                "win32",
                {},
                {r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"},
                {
                    "ProgramFiles": r"C:\Program Files",
                    "ProgramFiles(x86)": r"C:\Program Files (x86)",
                    "LocalAppData": r"C:\AppData\Local",
                },
                True,
                [r"C:\Program Files\Microsoft\Edge\Application\msedge.exe", f"--app={url}"],
            ),
            (
                "win32-msedge-programfiles-x86",
                "win32",
                {},
                {r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"},
                {
                    "ProgramFiles": r"C:\Program Files",
                    "ProgramFiles(x86)": r"C:\Program Files (x86)",
                    "LocalAppData": r"C:\AppData\Local",
                },
                True,
                [r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe", f"--app={url}"],
            ),
            (
                "win32-msedge-localappdata",
                "win32",
                {},
                {r"C:\AppData\Local\Microsoft\Edge\Application\msedge.exe"},
                {
                    "ProgramFiles": r"C:\Program Files",
                    "ProgramFiles(x86)": r"C:\Program Files (x86)",
                    "LocalAppData": r"C:\AppData\Local",
                },
                True,
                [r"C:\AppData\Local\Microsoft\Edge\Application\msedge.exe", f"--app={url}"],
            ),
            (
                "win32-fallback-startfile",
                "win32",
                {},
                set(),
                {
                    "ProgramFiles": r"C:\Program Files",
                    "ProgramFiles(x86)": r"C:\Program Files (x86)",
                    "LocalAppData": r"C:\AppData\Local",
                },
                True,
                ["os.startfile", url],
            ),
            (
                "win32-app-mode-false",
                "win32",
                {},
                {r"C:\Program Files\Google\Chrome\Application\chrome.exe"},
                {"ProgramFiles": r"C:\Program Files"},
                False,
                ["os.startfile", url],
            ),
            # unknown platform
            (
                "unknown-platform-fallback",
                "freebsd14",
                {"google-chrome": "/usr/local/bin/google-chrome"},
                set(),
                {},
                True,
                ["xdg-open", url],
            ),
        ]

        for name, platform, bins, existing, env, app_mode, expected in cases:
            with self.subTest(case=name):
                actual = kestrel.resolve_launch_cmd(
                    platform,
                    url,
                    lambda b, _bins=bins: _bins.get(b),
                    lambda p, _existing=existing: p in _existing,
                    env,
                    app_mode=app_mode,
                )
                self.assertEqual(actual, expected)

    def test_kestrel_never_uses_shell_true(self) -> None:
        source = (APP_DIR / "kestrel.py").read_text(encoding="utf-8")
        tree = ast.parse(source, filename="app/kestrel.py")
        shell_true_hits: list[int] = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                for kw in node.keywords:
                    if kw.arg == "shell" and isinstance(kw.value, ast.Constant) and kw.value.value is True:
                        shell_true_hits.append(node.lineno)
        self.assertEqual(shell_true_hits, [], f"shell=True found at lines: {shell_true_hits}")
        self.assertNotRegex(source, r"\bshell\s*=\s*True\b")

    @unittest.skipIf(os.name == "nt", "POSIX bash syntax check")
    def test_ctl_sh_syntax(self) -> None:
        proc = subprocess.run(
            ["bash", "-n", str(APP_DIR / "ctl.sh")],
            capture_output=True,
            text=True,
            timeout=10,
        )
        self.assertEqual(proc.returncode, 0, f"bash -n app/ctl.sh failed: {proc.stderr}")


class _FakeNtfyServer:
    """Minimal local HTTP server recording incoming ntfy POST requests."""

    def __init__(self, gate_event: threading.Event | None = None) -> None:
        self.requests: list[dict[str, Any]] = []
        self._lock = threading.Lock()
        self._gate_event = gate_event
        outer = self

        class _Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self) -> None:  # noqa: N802
                if outer._gate_event is not None:
                    outer._gate_event.wait(timeout=3.0)
                length = int(self.headers.get("Content-Length", "0") or 0)
                body = self.rfile.read(length).decode("utf-8", "replace")
                with outer._lock:
                    outer.requests.append(
                        {
                            "path": self.path,
                            "headers": {k.lower(): v for k, v in self.headers.items()},
                            "body": body,
                        }
                    )
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(b'{"id":"ok"}')

            def log_message(self, fmt: str, *args: Any) -> None:
                return

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self.server.daemon_threads = True
        self.port = int(self.server.server_address[1])
        self.url = f"http://127.0.0.1:{self.port}/kestrel-test-topic"
        self.thread = threading.Thread(
            target=self.server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True
        )
        self.thread.start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


def _parse_kv_body(body: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for line in body.splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            out[k.strip()] = v.strip()
    return out


class AlertTests(unittest.TestCase):
    def test_hysteresis_edge_sequence_and_rearm(self) -> None:
        fake = _FakeNtfyServer()
        dispatcher = alerts.AlertDispatcher(
            ntfy_url=fake.url,
            token="ntfy-secret-tok",
            include_titles=False,
        )
        hub = srv_mod.EventHub(discover_on_init=False, alerts=dispatcher)
        try:
            for ctx in (60_000, 70_000, 90_000, 80_000, 90_000, 70_000, 90_000):
                hub.validate_and_publish(
                    {
                        "state": "EXECUTING",
                        "conversation_id": "chat-hyst",
                        "chat_title": "Secret Chat Heading",
                        "model": "Gemini Carbon (High)",
                        "context_tokens": ctx,
                    }
                )
            self.assertTrue(dispatcher.flush(timeout=3.0))
            self.assertEqual(len(fake.requests), 3, fake.requests)

            parsed = [_parse_kv_body(r["body"]) for r in fake.requests]
            self.assertEqual(
                [(p["gate"], p["context_tokens"]) for p in parsed],
                [("approach", "70000"), ("lock", "90000"), ("lock", "90000")],
            )
            self.assertEqual(fake.requests[0]["headers"]["priority"], "default")
            self.assertEqual(fake.requests[1]["headers"]["priority"], "high")
            self.assertEqual(fake.requests[2]["headers"]["priority"], "high")
            self.assertEqual(
                fake.requests[0]["headers"]["authorization"],
                "Bearer ntfy-secret-tok",
            )
            for req in fake.requests:
                self.assertNotIn("Secret Chat Heading", req["body"])

            stats = hub.alert_stats()
            self.assertTrue(stats["enabled"])
            self.assertEqual(stats["sent"], 3)
            self.assertEqual(stats["failed"], 0)
            self.assertEqual(stats["dropped"], 0)
            self.assertIsNone(stats["last_error"])
        finally:
            hub.close()
            fake.close()

    def test_new_chat_starting_at_90k_emits_single_lock_alert(self) -> None:
        fake = _FakeNtfyServer()
        dispatcher = alerts.AlertDispatcher(ntfy_url=fake.url)
        hub = srv_mod.EventHub(discover_on_init=False, alerts=dispatcher)
        try:
            hub.validate_and_publish(
                {
                    "state": "THINKING",
                    "conversation_id": "brand-new-90k",
                    "model": "Gemini Carbon (High)",
                    "context_tokens": 90_000,
                }
            )
            self.assertTrue(dispatcher.flush(timeout=3.0))
            self.assertEqual(len(fake.requests), 1)
            kv = _parse_kv_body(fake.requests[0]["body"])
            self.assertEqual(kv["kind"], "gate")
            self.assertEqual(kv["gate"], "lock")
            self.assertEqual(kv["context_tokens"], "90000")
            self.assertEqual(kv["lock_limit"], "85000")
        finally:
            hub.close()
            fake.close()

    def test_subagent_finish_emits_alert_with_parent_duration_and_ctx(self) -> None:
        fake = _FakeNtfyServer()
        dispatcher = alerts.AlertDispatcher(ntfy_url=fake.url)
        hub = srv_mod.EventHub(discover_on_init=False, alerts=dispatcher)
        try:
            hub.validate_and_publish(
                {
                    "state": "SUBAGENT",
                    "conversation_id": "parent-1",
                    "model": "Gemini Carbon (High)",
                    "context_tokens": 20_000,
                }
            )
            hub.validate_and_publish(
                {
                    "state": "EXECUTING",
                    "hook_event": "PreToolUse",
                    "conversation_id": "sub-1",
                    "parent_conversation_id": "parent-1",
                    "is_subagent": True,
                    "model": "Gemini Helium",
                    "context_tokens": 12_000,
                    "tool": "CANARY_TOOL_SUB",
                    "task": "CANARY_TASK_SUB",
                }
            )
            time.sleep(0.03)
            hub.validate_and_publish(
                {
                    "state": "COMPLETE",
                    "hook_event": "Stop",
                    "conversation_id": "sub-1",
                    "parent_conversation_id": "parent-1",
                    "is_subagent": True,
                    "context_tokens": 18_500,
                    "task": "CANARY_TASK_STOP",
                }
            )
            self.assertTrue(dispatcher.flush(timeout=3.0))
            self.assertEqual(len(fake.requests), 1, fake.requests)
            req = fake.requests[0]
            self.assertEqual(req["headers"]["priority"], "low")
            kv = _parse_kv_body(req["body"])
            self.assertEqual(kv["kind"], "subagent_finish")
            self.assertEqual(kv["parent_id"], "parent-1")
            self.assertEqual(kv["context_tokens"], "18500")
            self.assertGreaterEqual(int(kv["duration_ms"]), 0)
            self.assertEqual(kv["family"], "HELIUM")
            self.assertIsNotNone(hub._last_subagent_finish_ts)
            self.assertNotIn("CANARY_TOOL_SUB", req["body"])
            self.assertNotIn("CANARY_TASK_SUB", req["body"])
            self.assertNotIn("CANARY_TASK_STOP", req["body"])
        finally:
            hub.close()
            fake.close()

    def test_full_queue_drops_oldest_and_increments_dropped(self) -> None:
        release = threading.Event()
        fake = _FakeNtfyServer(gate_event=release)
        dispatcher = alerts.AlertDispatcher(ntfy_url=fake.url, max_queue=2)
        try:
            # First alert is picked up and blocked in _post_alert; queue fills with 2, 3;
            # 4 evicts 2; 5 evicts 3.
            for idx in range(1, 6):
                ok = dispatcher.enqueue(
                    {
                        "kind": "gate",
                        "gate": "approach",
                        "family": "CARBON",
                        "context_tokens": 70_000 + idx,
                        "lock_limit": 85_000,
                        "ts": idx,
                    }
                )
                self.assertTrue(ok)
                if idx == 1:
                    time.sleep(0.08)
            stats_mid = dispatcher.stats()
            self.assertEqual(stats_mid["dropped"], 2)
            release.set()
            self.assertTrue(dispatcher.flush(timeout=3.0))
            delivered_ctx = [
                _parse_kv_body(r["body"])["context_tokens"] for r in fake.requests
            ]
            self.assertEqual(delivered_ctx, ["70001", "70004", "70005"])
            self.assertEqual(dispatcher.stats()["sent"], 3)
            self.assertEqual(dispatcher.stats()["dropped"], 2)
        finally:
            release.set()
            dispatcher.close()
            fake.close()

    def test_privacy_canaries_and_title_opt_in(self) -> None:
        fake = _FakeNtfyServer()
        d_no_title = alerts.AlertDispatcher.from_env(
            {"KESTREL_NTFY_URL": fake.url, "KESTREL_ALERT_TITLES": "0"}
        )
        d_with_title = alerts.AlertDispatcher.from_env(
            {"KESTREL_NTFY_URL": fake.url, "KESTREL_ALERT_TITLES": "1"}
        )
        hub_hidden = srv_mod.EventHub(discover_on_init=False, alerts=d_no_title)
        hub_shown = srv_mod.EventHub(discover_on_init=False, alerts=d_with_title)
        try:
            payload = {
                "state": "EXECUTING",
                "conversation_id": "priv-chat",
                "chat_title": "Visible When Opted In",
                "model": "Gemini Carbon (High)",
                "context_tokens": 70_000,
                "prompt": "CANARY_PROMPT_9911",
                "task": "CANARY_TASK_9922",
                "tool": "CANARY_TOOL_9933",
            }
            hub_hidden.validate_and_publish(payload)
            self.assertTrue(d_no_title.flush(timeout=3.0))
            body_hidden = fake.requests[-1]["body"]
            for secret in (
                "CANARY_PROMPT_9911",
                "CANARY_TASK_9922",
                "CANARY_TOOL_9933",
                "Visible When Opted In",
            ):
                self.assertNotIn(secret, body_hidden)

            hub_shown.validate_and_publish(payload)
            self.assertTrue(d_with_title.flush(timeout=3.0))
            body_shown = fake.requests[-1]["body"]
            self.assertIn("title=Visible When Opted In", body_shown)
            for secret in ("CANARY_PROMPT_9911", "CANARY_TASK_9922", "CANARY_TOOL_9933"):
                self.assertNotIn(secret, body_shown)
        finally:
            hub_hidden.close()
            hub_shown.close()
            fake.close()

    def test_unset_ntfy_url_starts_zero_threads(self) -> None:
        dispatcher = alerts.AlertDispatcher.from_env({})
        try:
            self.assertFalse(dispatcher.enabled)
            self.assertIsNone(dispatcher._thread)
            self.assertFalse(
                dispatcher.enqueue(
                    {
                        "kind": "gate",
                        "gate": "lock",
                        "family": "CARBON",
                        "context_tokens": 90_000,
                        "lock_limit": 85_000,
                        "ts": 1,
                    }
                )
            )
            stats = dispatcher.stats()
            self.assertEqual(
                stats,
                {
                    "enabled": False,
                    "sent": 0,
                    "failed": 0,
                    "dropped": 0,
                    "last_ts": None,
                    "last_error": None,
                },
            )
        finally:
            dispatcher.close()

    def test_dead_endpoint_records_failure_without_blocking(self) -> None:
        # Grab an ephemeral port and close it immediately so connects fail fast.
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.bind(("127.0.0.1", 0))
            dead_port = sock.getsockname()[1]

        dispatcher = alerts.AlertDispatcher(
            ntfy_url=f"http://127.0.0.1:{dead_port}/dead",
            timeout_s=0.5,
        )
        hub = srv_mod.EventHub(discover_on_init=False, alerts=dispatcher)
        try:
            t0 = time.monotonic()
            hub.validate_and_publish(
                {
                    "state": "EXECUTING",
                    "conversation_id": "dead-test",
                    "model": "Gemini Carbon (High)",
                    "context_tokens": 90_000,
                }
            )
            elapsed = time.monotonic() - t0
            self.assertLess(elapsed, 0.5)
            self.assertTrue(dispatcher.flush(timeout=3.0))
            stats = hub.alert_stats()
            self.assertEqual(stats["failed"], 1)
            self.assertEqual(stats["sent"], 0)
            self.assertIsNotNone(stats["last_error"])
        finally:
            hub.close()
            dispatcher.close()

    def test_sse_emits_alert_event_on_gate_crossing(self) -> None:
        dispatcher = alerts.AlertDispatcher.from_env({})
        hub = srv_mod.EventHub(discover_on_init=False, alerts=dispatcher)
        q, _snap = hub.subscribe()
        try:
            hub.validate_and_publish(
                {
                    "state": "EXECUTING",
                    "conversation_id": "sse-chat",
                    "chat_title": "Hidden SSE Title",
                    "model": "Gemini Carbon (High)",
                    "context_tokens": 70_000,
                    "task": "CANARY_SSE_TASK",
                }
            )
            alert_items: list[dict[str, Any]] = []
            while True:
                try:
                    kind, payload = q.get_nowait()
                except queue.Empty:
                    break
                if kind == "alert":
                    alert_items.append(payload)
            self.assertEqual(len(alert_items), 1)
            self.assertEqual(alert_items[0]["kind"], "gate")
            self.assertEqual(alert_items[0]["gate"], "approach")
            self.assertEqual(alert_items[0]["context_tokens"], 70_000)
            self.assertNotIn("title", alert_items[0])
            self.assertNotIn("task", alert_items[0])
        finally:
            hub.unsubscribe(q)
            hub.close()

    def test_adapters_doctor_includes_secret_safe_alerts_summary(self) -> None:
        secret = "SUPER_SECRET_NTFY_BEARER_TOKEN_XYZ"
        env = {
            **os.environ,
            "KESTREL_NTFY_URL": "https://ntfy.sh/example-topic",
            "KESTREL_NTFY_TOKEN": secret,
            "KESTREL_ALERT_TITLES": "1",
        }
        proc_json = subprocess.run(
            [sys.executable, str(APP_DIR / "kestrel.py"), "adapters", "doctor", "--json"],
            env=env,
            capture_output=True,
            text=True,
            timeout=15,
        )
        self.assertEqual(proc_json.returncode, 0, proc_json.stderr)
        self.assertNotIn(secret, proc_json.stdout)
        data = json.loads(proc_json.stdout)
        self.assertIn("adapters", data)
        self.assertEqual(
            data["alerts"],
            {
                "configured": True,
                "backend": "ntfy",
                "has_token": True,
                "include_titles": True,
            },
        )

        proc_tbl = subprocess.run(
            [sys.executable, str(APP_DIR / "kestrel.py"), "adapters", "doctor"],
            env=env,
            capture_output=True,
            text=True,
            timeout=15,
        )
        self.assertEqual(proc_tbl.returncode, 0, proc_tbl.stderr)
        self.assertNotIn(secret, proc_tbl.stdout)
        self.assertIn("alerts: backend=ntfy configured=yes has_token=yes include_titles=yes", proc_tbl.stdout)


class GlanceTests(unittest.TestCase):
    def test_glance_shape_gates_and_size_bound(self) -> None:
        server, hub, port, _tok, td = _start_server(remote_mode=False)
        try:
            approach = model_catalog.GATES["approach"]
            carbon_lock = model_catalog.lock_for("CARBON")
            hard_cap = max(carbon_lock, model_catalog.GATES["subagent_cap"])
            long_cid = "cid-" + ("x" * 180)
            long_title = "Very Long Session Title " + ("Z" * 400)

            cases = (
                (0, "ok"),
                (approach, "approach"),
                (carbon_lock, "lock"),
                (hard_cap, "hard"),
            )
            for ctx_val, expected_gate in cases:
                with self.subTest(ctx=ctx_val, gate=expected_gate):
                    hub.validate_and_publish(
                        {
                            "state": "THINKING",
                            "conversation_id": long_cid,
                            "chat_title": long_title,
                            "model": "Gemini Carbon (High)",
                            "context_tokens": ctx_val,
                        }
                    )
                    status, body, headers = _http_get(f"http://127.0.0.1:{port}/api/glance")
                    self.assertEqual(status, 200)
                    self.assertLessEqual(len(body), 1024, f"Glance payload exceeded 1024 bytes: {len(body)}")
                    cc = headers.get("Cache-Control", headers.get("cache-control", ""))
                    self.assertEqual(cc, "no-store")
                    data = json.loads(body.decode("utf-8"))
                    self.assertEqual(data["v"], 1)
                    self.assertIsInstance(data["ts"], int)
                    main = data["main"]
                    self.assertEqual(
                        set(main.keys()),
                        {"cid", "title", "family", "ctx", "lock", "window", "pct", "gate"},
                    )
                    self.assertLessEqual(len(main["cid"]), 64)
                    self.assertLessEqual(len(main["title"]), 80)
                    self.assertTrue(main["title"].startswith("Very Long Session Title"))
                    self.assertEqual(main["family"], "CARBON")
                    self.assertEqual(main["ctx"], ctx_val)
                    self.assertEqual(main["lock"], carbon_lock)
                    self.assertEqual(main["gate"], expected_gate)
                    self.assertIn(main["gate"], ("ok", "approach", "lock", "hard"))
                    self.assertEqual(set(data["subagents"].keys()), {"active", "last_finish_ts"})
                    self.assertIsInstance(data["subagents"]["active"], int)
                    self.assertEqual(set(data["alerts"].keys()), {"sent", "failed", "last_ts"})
                    self.assertIsInstance(data["alerts"]["sent"], int)
                    self.assertIsInstance(data["alerts"]["failed"], int)
        finally:
            _stop_server(server, hub, td)

    def test_glance_remote_auth_and_title_redaction(self) -> None:
        server, hub, port, tok, td = _start_server(remote_mode=True)
        try:
            hub.validate_and_publish(
                {
                    "state": "EXECUTING",
                    "conversation_id": "remote-cid-1",
                    "chat_title": "Secret Prompt Title",
                    "model": "claude-sonnet-4",
                    "context_tokens": 12_345,
                }
            )
            # 401 without auth in remote mode
            st_unauth, _, _ = _http_get(f"http://127.0.0.1:{port}/api/glance")
            self.assertEqual(st_unauth, 401)

            # Authenticated remote request without snippets cookie blanks title
            st_auth, body_auth, headers_auth = _http_get(
                f"http://127.0.0.1:{port}/api/glance",
                headers={"Authorization": f"Bearer {tok}"},
            )
            self.assertEqual(st_auth, 200)
            cc = headers_auth.get("Cache-Control", headers_auth.get("cache-control", ""))
            self.assertEqual(cc, "no-store")
            data_redacted = json.loads(body_auth.decode("utf-8"))
            self.assertEqual(data_redacted["main"]["title"], "")
            self.assertEqual(data_redacted["main"]["family"], "CLAUDE")

            # Authenticated remote request WITH snippets cookie reveals title
            st_snip, body_snip, _ = _http_get(
                f"http://127.0.0.1:{port}/api/glance",
                headers={
                    "Authorization": f"Bearer {tok}",
                    "Cookie": f"{srv_mod.SNIPPETS_COOKIE}=1",
                },
            )
            self.assertEqual(st_snip, 200)
            data_snip = json.loads(body_snip.decode("utf-8"))
            self.assertEqual(data_snip["main"]["title"], "Secret Prompt Title")
        finally:
            _stop_server(server, hub, td)

    def test_glance_reflects_live_subagent_finish_and_alerts(self) -> None:
        fake = _FakeNtfyServer()
        dispatcher = alerts.AlertDispatcher(ntfy_url=fake.url)
        server, hub, port, _tok, td = _start_server(remote_mode=False, alert_dispatcher=dispatcher)
        try:
            hub.validate_and_publish(
                {
                    "state": "SUBAGENT",
                    "conversation_id": "glance-parent-1",
                    "model": "Gemini Carbon (High)",
                    "context_tokens": model_catalog.GATES["approach"],
                }
            )
            hub.validate_and_publish(
                {
                    "state": "EXECUTING",
                    "hook_event": "PreToolUse",
                    "conversation_id": "glance-sub-1",
                    "parent_conversation_id": "glance-parent-1",
                    "is_subagent": True,
                    "model": "Gemini Helium",
                    "context_tokens": 10_000,
                }
            )
            hub.validate_and_publish(
                {
                    "state": "COMPLETE",
                    "hook_event": "Stop",
                    "conversation_id": "glance-sub-1",
                    "parent_conversation_id": "glance-parent-1",
                    "is_subagent": True,
                    "context_tokens": 14_000,
                }
            )
            self.assertTrue(dispatcher.flush(timeout=2.0))
            status, body, _ = _http_get(f"http://127.0.0.1:{port}/api/glance")
            self.assertEqual(status, 200)
            data = json.loads(body.decode("utf-8"))
            self.assertIsInstance(data["subagents"]["last_finish_ts"], int)
            self.assertGreater(data["subagents"]["last_finish_ts"], 0)
            self.assertGreaterEqual(data["alerts"]["sent"], 2)
            self.assertEqual(data["alerts"]["failed"], 0)
            self.assertIsInstance(data["alerts"]["last_ts"], int)
            self.assertGreater(data["alerts"]["last_ts"], 0)
        finally:
            _stop_server(server, hub, td)
            fake.close()


if __name__ == "__main__":
    unittest.main()
