#!/usr/bin/env python3
"""Phase 2 adversarial & regression verification suite for Project Kestrel.

Standard-library only. Strictly isolated from live :4242 and host config files
via temporary directories, ephemeral TCP ports, and environment overrides.
"""

from __future__ import annotations

import concurrent.futures
import http.client
import json
import os
import pathlib
import re
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from typing import Any

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
APP_DIR = REPO_ROOT / "app"
TESTS_DIR = REPO_ROOT / "tests"
CTL_SH = APP_DIR / "ctl.sh"
HOOK_BRIDGE_PY = APP_DIR / "hook_bridge.py"
SERVER_PY = APP_DIR / "server.py"
INDEX_HTML = APP_DIR / "index.html"

SKIP_DIRS = frozenset({".git", ".run", "__pycache__", "node_modules", ".pytest_cache"})
TEXT_EXTS = frozenset(
    {
        ".py",
        ".sh",
        ".js",
        ".mjs",
        ".css",
        ".html",
        ".json",
        ".md",
        ".txt",
        ".yaml",
        ".yml",
        ".toml",
        ".svg",
        ".plist",
        ".xml",
    }
)


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _closed_port() -> int:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    port = int(sock.getsockname()[1])
    sock.close()
    return port


def _build_leak_pattern() -> re.Pattern[str]:
    # Assembled dynamically so this test file does not self-match repo scans.
    parts = [
        "/Users/" + "bassweaver",
        "com" + r"\." + "bassweaver",
        "ko" + "bel",
        "192" + r"\." + "168" + r"\.",
        r"\bCT" + r"\s*" + r"10[358]\b",
        r"\bCT" + r"\s*" + r"113\b",
        "/10" + r"5\b",
        "baz" + "zite",
        "storm-" + "stryker",
        "00 " + "Human",
        "power/" + "wake",
        "power/" + "shutdown",
        "sentinel/" + "summary",
        "orb/" + "summary",
        "xps/" + "stats",
        r"\.ts" + r"\.net",
    ]
    return re.compile("|".join(f"(?:{p})" for p in parts), re.IGNORECASE)


def _http_request(
    port: int,
    method: str,
    path: str,
    body: bytes | None = None,
    headers: dict[str, str] | None = None,
    timeout: float = 4.0,
) -> tuple[int, bytes]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
    try:
        conn.request(method, path, body=body, headers=headers or {})
        resp = conn.getresponse()
        data = resp.read()
        return resp.status, data
    finally:
        conn.close()


@unittest.skipIf(os.name == "nt", "POSIX ctl.sh lifecycle tests require POSIX shell environment")
class TestCtlHookLifecycle(unittest.TestCase):
    """Verify ctl.sh hook key alignment, dry-run safety, backup, and corrupt-file guard."""

    def _run_ctl(
        self, args: list[str], hooks_path: pathlib.Path, run_dir: pathlib.Path
    ) -> subprocess.CompletedProcess[str]:
        env = dict(os.environ)
        env["KESTREL_HOOKS_FILE"] = str(hooks_path)
        env["KESTREL_RUN_DIR"] = str(run_dir)
        env["KESTREL_HYPE_PORT"] = str(_closed_port())
        return subprocess.run(
            ["bash", str(CTL_SH), *args],
            env=env,
            capture_output=True,
            text=True,
            timeout=15,
        )

    def test_empty_hooks_lifecycle(self) -> None:
        with tempfile.TemporaryDirectory(prefix="kestrel-ctl-empty-") as tmp:
            tmp_dir = pathlib.Path(tmp)
            hooks_path = tmp_dir / "hooks.json"
            run_dir = tmp_dir / "run"
            hooks_path.write_text("{}\n", encoding="utf-8")

            check_fail = self._run_ctl(["check"], hooks_path, run_dir)
            self.assertNotEqual(check_fail.returncode, 0)
            self.assertIn("project-kestrel-telemetry", check_fail.stderr)
            self.assertNotIn("kestrel-hype-telemetry", check_fail.stderr)

            dry = self._run_ctl(["install-hooks", "--dry-run"], hooks_path, run_dir)
            self.assertEqual(dry.returncode, 0, msg=dry.stderr)
            self.assertEqual(hooks_path.read_text(encoding="utf-8"), "{}\n")
            self.assertEqual(list(tmp_dir.glob("hooks.json.bak.*")), [])

            install = self._run_ctl(["install-hooks"], hooks_path, run_dir)
            self.assertEqual(install.returncode, 0, msg=install.stderr)
            backups = list(tmp_dir.glob("hooks.json.bak.*"))
            self.assertEqual(len(backups), 1, msg=f"expected 1 backup, got {backups}")

            data = json.loads(hooks_path.read_text(encoding="utf-8"))
            self.assertIn("project-kestrel-telemetry", data)
            entry = data["project-kestrel-telemetry"]
            self.assertIsInstance(entry, dict)
            self.assertIn("hook_bridge.py", entry.get("command", ""))

            check_ok = self._run_ctl(["check"], hooks_path, run_dir)
            self.assertEqual(check_ok.returncode, 0, msg=check_ok.stderr)

    def test_corrupt_hooks_refuses_overwrite(self) -> None:
        with tempfile.TemporaryDirectory(prefix="kestrel-ctl-corrupt-") as tmp:
            tmp_dir = pathlib.Path(tmp)
            hooks_path = tmp_dir / "hooks.json"
            run_dir = tmp_dir / "run"
            hooks_path.write_text("{bad", encoding="utf-8")

            check_res = self._run_ctl(["check"], hooks_path, run_dir)
            self.assertNotEqual(check_res.returncode, 0)
            self.assertTrue(check_res.stderr.strip(), "expected contextual stderr from check")
            self.assertEqual(hooks_path.read_text(encoding="utf-8"), "{bad")

            install_res = self._run_ctl(["install-hooks"], hooks_path, run_dir)
            self.assertNotEqual(install_res.returncode, 0)
            self.assertTrue(install_res.stderr.strip(), "expected contextual stderr from install-hooks")
            self.assertEqual(hooks_path.read_text(encoding="utf-8"), "{bad")
            self.assertEqual(list(tmp_dir.glob("hooks.json.bak.*")), [])


class TestHookBridgeFailOpen(unittest.TestCase):
    """Ensure hook_bridge.py always fails open in <1s against a closed localhost port."""

    def test_fail_open_inputs_and_latency(self) -> None:
        closed_port = _closed_port()
        with tempfile.TemporaryDirectory(prefix="kestrel-bridge-") as tmp:
            env = dict(os.environ)
            env["KESTREL_HYPE_URL"] = f"http://127.0.0.1:{closed_port}"
            env["KESTREL_RUN_DIR"] = tmp

            cases: list[tuple[str, bytes]] = [
                ("malformed_json", b"{not valid json"),
                ("empty_stdin", b""),
                ("nul_bytes", b"\x00\x01\x02\xff\x00"),
                (
                    "huge_256kb",
                    json.dumps(
                        {
                            "hook_event_name": "PostToolUse",
                            "conversation_id": "adv-huge-001",
                            "tool_name": "read_file",
                            "tool_input": {"blob": "x" * (256 * 1024)},
                        }
                    ).encode("utf-8"),
                ),
                (
                    "valid_post_tool_use",
                    json.dumps(
                        {
                            "hook_event_name": "PostToolUse",
                            "conversation_id": "adv-valid-001",
                            "tool_name": "run_command",
                            "tool_input": {"CommandLine": "echo ok"},
                        }
                    ).encode("utf-8"),
                ),
            ]

            for label, payload in cases:
                with self.subTest(case=label):
                    t0 = time.monotonic()
                    proc = subprocess.run(
                        [sys.executable, str(HOOK_BRIDGE_PY)],
                        input=payload,
                        env=env,
                        capture_output=True,
                        timeout=3.0,
                    )
                    elapsed = time.monotonic() - t0
                    self.assertEqual(proc.returncode, 0, msg=f"{label} stderr={proc.stderr!r}")
                    self.assertLess(elapsed, 1.0, msg=f"{label} took {elapsed:.3f}s")
                    out_obj = json.loads(proc.stdout.decode("utf-8"))
                    self.assertIsInstance(out_obj, dict)


class TestServerAdversarialHttp(unittest.TestCase):
    """Verify server self-test, malformed HTTP resilience, and 20-thread mixed load."""

    _tmp_dir: tempfile.TemporaryDirectory[str]
    _proc: subprocess.Popen[bytes]
    _port: int

    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp_dir = tempfile.TemporaryDirectory(prefix="kestrel-srv-")
        tmp_path = pathlib.Path(cls._tmp_dir.name)
        run_dir = tmp_path / "run"
        gemini_dir = tmp_path / "gemini"
        run_dir.mkdir(parents=True, exist_ok=True)
        gemini_dir.mkdir(parents=True, exist_ok=True)

        cls._port = _free_port()
        env = dict(os.environ)
        env["KESTREL_RUN_DIR"] = str(run_dir)
        env["KESTREL_GEMINI_DIR"] = str(gemini_dir)
        env["KESTREL_TOY_FEED_URL"] = "off"
        env["KESTREL_TOKEN_LAB_URL"] = ""
        env["KESTREL_PUSH_TOKEN"] = ""

        cls._proc = subprocess.Popen(
            [sys.executable, str(SERVER_PY), "--host", "127.0.0.1", "--port", str(cls._port)],
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
        )

        deadline = time.monotonic() + 5.0
        last_err: Exception | None = None
        while time.monotonic() < deadline:
            if cls._proc.poll() is not None:
                stderr = (cls._proc.stderr.read() if cls._proc.stderr else b"").decode("utf-8", "replace")
                raise RuntimeError(f"server exited early ({cls._proc.returncode}): {stderr}")
            try:
                status, _ = _http_request(cls._port, "GET", "/health", timeout=1.0)
                if status == 200:
                    return
            except Exception as exc:
                last_err = exc
                time.sleep(0.05)
        cls.tearDownClass()
        raise RuntimeError(f"ephemeral server did not become healthy on :{cls._port}: {last_err}")

    @classmethod
    def tearDownClass(cls) -> None:
        proc = getattr(cls, "_proc", None)
        if proc is not None and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=3.0)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=2.0)
        if proc is not None and proc.stderr is not None:
            proc.stderr.close()
        tmp_dir = getattr(cls, "_tmp_dir", None)
        if tmp_dir is not None:
            tmp_dir.cleanup()

    def test_server_self_test(self) -> None:
        res = subprocess.run(
            [sys.executable, str(SERVER_PY), "--self-test"],
            capture_output=True,
            text=True,
            timeout=20.0,
        )
        self.assertEqual(res.returncode, 0, msg=res.stderr or res.stdout)

    def test_malformed_and_edge_requests(self) -> None:
        json_hdr = {"Content-Type": "application/json"}
        checks: list[tuple[str, str, str, bytes | None, dict[str, str], set[int]]] = [
            ("malformed_event", "POST", "/event", b"{bad", json_hdr, {400}),
            ("malformed_pin", "POST", "/pin", b"[1,2,3", json_hdr, {400}),
            ("malformed_push", "POST", "/api/push", b"{oops", json_hdr, {400}),
            ("binary_event", "POST", "/event", b"\x00\xff\xfe\x80", json_hdr, {400}),
            ("binary_push", "POST", "/api/push", b"\x00\x01\xff\x02", json_hdr, {400}),
            (
                "negative_huge_event",
                "POST",
                "/event",
                json.dumps(
                    {
                        "state": "EXECUTING",
                        "tool": "adv_test",
                        "tokens_used": -999999,
                        "tokens_max": 10**18,
                    }
                ).encode("utf-8"),
                json_hdr,
                {200, 400},
            ),
            (
                "negative_huge_push",
                "POST",
                "/api/push",
                json.dumps(
                    {
                        "machine_name": "adv-node",
                        "usage": {"tokens": -1, "huge": 10**20},
                    }
                ).encode("utf-8"),
                json_hdr,
                {200, 400},
            ),
            ("unknown_get", "GET", "/api/nonexistent", None, {}, {404}),
            ("unknown_post", "POST", "/api/nonexistent", b"{}", json_hdr, {404}),
            ("wrong_verb_get_event", "GET", "/event", None, {}, {404, 405}),
            ("wrong_verb_post_health", "POST", "/health", b"{}", json_hdr, {404, 405}),
            ("wrong_verb_delete_usage", "DELETE", "/api/usage", None, {}, {404, 405, 501}),
            ("traversal_toys", "GET", "/toys/../../server.py", None, {}, {400, 403, 404}),
        ]

        for label, method, path, body, headers, allowed in checks:
            with self.subTest(case=label):
                status, _ = _http_request(self._port, method, path, body=body, headers=headers)
                self.assertNotEqual(status, 500, msg=f"{label} returned 500")
                self.assertIn(status, allowed, msg=f"{label}: got {status}, expected one of {allowed}")

        h_status, h_body = _http_request(self._port, "GET", "/health")
        self.assertEqual(h_status, 200)
        h_json = json.loads(h_body.decode("utf-8"))
        self.assertTrue(h_json.get("ok"))

    def test_concurrent_mixed_load(self) -> None:
        workers = 20
        barrier = threading.Barrier(workers)
        json_hdr = {"Content-Type": "application/json"}

        def _worker(idx: int) -> dict[str, Any]:
            barrier.wait(timeout=5.0)
            op = idx % 5
            if op == 0:
                payload = json.dumps(
                    {
                        "machine_name": f"adv-worker-{idx}",
                        "usage": {"total_tokens": 100 + idx},
                    }
                ).encode("utf-8")
                status, raw = _http_request(self._port, "POST", "/api/push", body=payload, headers=json_hdr)
                return {"op": "push", "status": status, "body": json.loads(raw)}
            if op == 1:
                payload = json.dumps(
                    {"state": "THINKING" if idx % 2 else "EXECUTING", "tool": f"w{idx}"}
                ).encode("utf-8")
                status, raw = _http_request(self._port, "POST", "/event", body=payload, headers=json_hdr)
                return {"op": "event", "status": status, "body": json.loads(raw)}
            if op == 2:
                status, raw = _http_request(self._port, "GET", "/api/toys")
                return {"op": "toys", "status": status, "body": json.loads(raw)}
            if op == 3:
                status, raw = _http_request(self._port, "GET", "/api/usage")
                return {"op": "usage", "status": status, "body": json.loads(raw)}
            status, raw = _http_request(self._port, "GET", "/health")
            return {"op": "health", "status": status, "body": json.loads(raw)}

        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
            results = list(pool.map(_worker, range(workers)))

        self.assertEqual(len(results), workers)
        for item in results:
            self.assertEqual(item["status"], 200, msg=f"unexpected status in {item}")
            if item["op"] == "toys":
                self.assertEqual(item["body"].get("source"), "local_fallback")
            if item["op"] == "health":
                self.assertTrue(item["body"].get("ok"))

        h_status, h_raw = _http_request(self._port, "GET", "/health")
        self.assertEqual(h_status, 200)
        self.assertTrue(json.loads(h_raw.decode("utf-8")).get("ok"))


class TestCreditsAndZeroLeak(unittest.TestCase):
    """Verify UI credits/disclosures and zero personal/homelab leaks in app/ & tests/."""

    def test_credits_and_disclosures_present(self) -> None:
        html = INDEX_HTML.read_text(encoding="utf-8")
        html_lower = html.lower()
        required = [
            "bass weaver",
            "sundogsyndicate.com",
            "peakproductionsllc.com",
            "ff.bio/ui/evangelion",
            "hypeframework.org",
            "ai disclosure",
        ]
        for needle in required:
            with self.subTest(needle=needle):
                self.assertIn(needle, html_lower)
        self.assertIn("evangelion", html_lower)
        self.assertIn("hype", html_lower)

    def test_zero_leak_app_and_tests(self) -> None:
        pat = _build_leak_pattern()
        hits: list[str] = []
        for root_dir in (APP_DIR, TESTS_DIR):
            if not root_dir.is_dir():
                continue
            for dirpath, dirnames, filenames in os.walk(root_dir):
                dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
                for fname in filenames:
                    fpath = pathlib.Path(dirpath) / fname
                    if fpath.suffix.lower() not in TEXT_EXTS:
                        continue
                    try:
                        text = fpath.read_text(encoding="utf-8")
                    except (OSError, UnicodeDecodeError):
                        continue
                    for lineno, line in enumerate(text.splitlines(), start=1):
                        m = pat.search(line)
                        if m:
                            rel = fpath.relative_to(REPO_ROOT)
                            hits.append(f"{rel}:{lineno}: matched forbidden pattern {m.group(0)!r}")
        self.assertEqual(hits, [], msg="Leak scan hits:\n" + "\n".join(hits))


def _stack_populated() -> bool:
    stack_dir = REPO_ROOT / "stack"
    return stack_dir.is_dir() and any(stack_dir.iterdir())


class TestCompactHeaderControls(unittest.TestCase):
    """Regression guard: compact header keeps Theme/Mute/Volume/Reset visible."""

    def test_compact_hides_state_btns_not_controls_cluster(self) -> None:
        html = INDEX_HTML.read_text(encoding="utf-8")
        display_none_rules = re.findall(r"([^{};]+)\{[^{}]*display\s*:\s*none\b[^{}]*\}", html)
        hidden_selectors = [
            sel.strip()
            for block in display_none_rules
            for sel in block.split(",")
            if sel.strip()
        ]
        self.assertNotIn("body.compact .controls-cluster", hidden_selectors)
        self.assertNotIn(".controls-cluster", hidden_selectors)
        self.assertIn("body.compact .controls-cluster .state-btn", hidden_selectors)


@unittest.skipUnless(_stack_populated(), "stack/ not populated yet (handled in Wave 2)")
class TestStackSanity(unittest.TestCase):
    """Lightweight sanity hook for Wave 2 once stack/ is populated."""

    def test_stack_has_markdown_docs(self) -> None:
        stack_dir = REPO_ROOT / "stack"
        md_files = list(stack_dir.rglob("*.md"))
        self.assertGreater(len(md_files), 0, msg="expected markdown files under stack/")


if __name__ == "__main__":
    unittest.main()
