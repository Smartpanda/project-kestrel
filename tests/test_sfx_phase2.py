#!/usr/bin/env python3
"""Phase 2 SFX, Range, HEAD, pitch-lock, and Service Worker tests."""

from __future__ import annotations

import http.client
import json
import pathlib
import re
import sys
import tempfile
import threading
import time
import unittest
from typing import Any
from unittest import mock

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
APP_DIR = REPO_ROOT / "app"
SFX_DIR = APP_DIR / "sfx"
INDEX_HTML = APP_DIR / "index.html"
SW_JS = APP_DIR / "sw.js"

if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

import server as srv_mod  # noqa: E402
from token_lab_engine import TokenLabEngine  # noqa: E402


class TestSfxPhase2(unittest.TestCase):
    """Verify remote /sfx auth, traversal guards, RFC 9110 Range, HEAD, pitch lock, and SW."""

    def _start_server(self, *, remote_mode: bool = True) -> tuple[Any, Any, int, tempfile.TemporaryDirectory[str]]:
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
            host_name="sfx-phase2-test",
        )
        server = srv_mod.KestrelHTTPServer(
            ("127.0.0.1", 0),
            srv_mod.TelemetryHandler,
            hub,
            engine=eng,
            remote_mode=remote_mode,
            run_dir=run_dir,
        )
        port = int(server.server_address[1])
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        thread.start()
        return server, hub, port, td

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
        headers: dict[str, str] | None = None,
        timeout: float = 2.0,
    ) -> tuple[int, dict[str, str], bytes]:
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
        try:
            conn.request(method, path, headers=headers or {})
            resp = conn.getresponse()
            body = resp.read()
            hdrs = {k.lower(): v for k, v in resp.getheaders()}
            return resp.status, hdrs, body
        finally:
            conn.close()

    def test_remote_public_sfx_and_protected_routes(self) -> None:
        server, hub, port, td = self._start_server(remote_mode=True)
        try:
            remote_hdrs = {"X-Forwarded-For": "100.64.0.42"}
            status, hdrs, body = self._req(port, "GET", "/sfx/manifest.json", headers=remote_hdrs)
            self.assertEqual(status, 200)
            self.assertIn("application/json", hdrs.get("content-type", ""))
            manifest = json.loads(body.decode("utf-8"))
            self.assertIn("assets", manifest)

            status, hdrs, body = self._req(port, "GET", "/sfx/ui-tick.wav", headers=remote_hdrs)
            self.assertEqual(status, 200)
            self.assertEqual(hdrs.get("accept-ranges"), "bytes")
            self.assertTrue(body.startswith(b"RIFF"))
            self.assertEqual(body[8:12], b"WAVE")

            for protected in ("/chats", "/api/usage", "/toys/"):
                status, _, _ = self._req(port, "GET", protected, headers=remote_hdrs)
                self.assertEqual(status, 401, f"Expected 401 for unpaired remote {protected}")
        finally:
            self._stop_server(server, hub, td)

    def test_sfx_traversal_dotfile_null_mime_and_missing(self) -> None:
        server, hub, port, td = self._start_server(remote_mode=True)
        try:
            forbidden_paths = (
                "/sfx/../server.py",
                "/sfx/%2e%2e%2fserver.py",
                "/sfx/.secret.wav",
                "/sfx/readme.txt",
                "/sfx/ui-tick.wav%00.png",
            )
            for method in ("GET", "HEAD"):
                for path in forbidden_paths:
                    status, _, body = self._req(port, method, path)
                    self.assertEqual(status, 403, f"Expected 403 for {method} {path}")
                    if method == "HEAD":
                        self.assertEqual(body, b"")

                status, _, body = self._req(port, method, "/sfx/nonexistent.wav")
                self.assertEqual(status, 404, f"Expected 404 for {method} /sfx/nonexistent.wav")
                if method == "HEAD":
                    self.assertEqual(body, b"")
        finally:
            self._stop_server(server, hub, td)

    def test_rfc9110_byte_range_semantics(self) -> None:
        wav_path = SFX_DIR / "drone-bed-sub.wav"
        expected = wav_path.read_bytes()
        total = len(expected)

        server, hub, port, td = self._start_server(remote_mode=False)
        try:
            status, hdrs, body = self._req(port, "GET", "/sfx/drone-bed-sub.wav", headers={"Range": "bytes=0-43"})
            self.assertEqual(status, 206)
            self.assertEqual(hdrs.get("content-range"), f"bytes 0-43/{total}")
            self.assertEqual(hdrs.get("content-length"), "44")
            self.assertEqual(hdrs.get("accept-ranges"), "bytes")
            self.assertEqual(body, expected[:44])
            self.assertEqual(body[:4], b"RIFF")
            self.assertEqual(body[8:12], b"WAVE")

            status, hdrs, body = self._req(port, "GET", "/sfx/drone-bed-sub.wav", headers={"Range": "bytes=1024-"})
            self.assertEqual(status, 206)
            self.assertEqual(hdrs.get("content-range"), f"bytes 1024-{total - 1}/{total}")
            self.assertEqual(body, expected[1024:])

            status, hdrs, body = self._req(port, "GET", "/sfx/drone-bed-sub.wav", headers={"Range": "bytes=-128"})
            self.assertEqual(status, 206)
            self.assertEqual(hdrs.get("content-range"), f"bytes {total - 128}-{total - 1}/{total}")
            self.assertEqual(body, expected[-128:])

            for bad_range in ("bytes=99999999-", "bytes=300-100", "bytes=-0", "bytes=abc-def", "bytes=-"):
                status, hdrs, body = self._req(
                    port, "GET", "/sfx/drone-bed-sub.wav", headers={"Range": bad_range}
                )
                self.assertEqual(status, 416, f"Expected 416 for Range: {bad_range}")
                self.assertEqual(hdrs.get("content-range"), f"bytes */{total}")
                self.assertEqual(hdrs.get("accept-ranges"), "bytes")
                self.assertEqual(hdrs.get("content-length"), "0")
                self.assertEqual(body, b"")

            for fallback_range in ("bytes=0-15,32-47", "items=0-5"):
                status, hdrs, body = self._req(
                    port, "GET", "/sfx/drone-bed-sub.wav", headers={"Range": fallback_range}
                )
                self.assertEqual(status, 200, f"Expected 200 fallback for Range: {fallback_range}")
                self.assertEqual(hdrs.get("content-length"), str(total))
                self.assertEqual(body, expected)
        finally:
            self._stop_server(server, hub, td)

    def test_head_parity_and_stateful_405_guards(self) -> None:
        wav_bytes = (SFX_DIR / "drone-bed-sub.wav").read_bytes()
        total = len(wav_bytes)

        server, hub, port, td = self._start_server(remote_mode=False)
        try:
            status, hdrs, body = self._req(port, "HEAD", "/sfx/drone-bed-sub.wav")
            self.assertEqual(status, 200)
            self.assertEqual(hdrs.get("content-length"), str(total))
            self.assertEqual(hdrs.get("accept-ranges"), "bytes")
            self.assertEqual(body, b"")

            status, hdrs, body = self._req(
                port, "HEAD", "/sfx/drone-bed-sub.wav", headers={"Range": "bytes=0-43"}
            )
            self.assertEqual(status, 206)
            self.assertEqual(hdrs.get("content-range"), f"bytes 0-43/{total}")
            self.assertEqual(hdrs.get("content-length"), "44")
            self.assertEqual(body, b"")

            status, hdrs, body = self._req(port, "HEAD", "/health")
            self.assertEqual(status, 200)
            self.assertGreater(int(hdrs.get("content-length", "0")), 0)
            self.assertEqual(body, b"")

            for stateful in ("/stream", "/pair", "/chats", "/api/usage"):
                t0 = time.monotonic()
                status, hdrs, body = self._req(port, "HEAD", stateful, timeout=1.0)
                elapsed = time.monotonic() - t0
                self.assertEqual(status, 405, f"Expected 405 for HEAD {stateful}")
                self.assertEqual(hdrs.get("allow"), "GET")
                self.assertNotIn("set-cookie", hdrs)
                self.assertEqual(body, b"")
                self.assertLess(elapsed, 1.0, f"HEAD {stateful} took {elapsed:.3f}s")
        finally:
            self._stop_server(server, hub, td)

    def test_drone_d1_d2_pitch_lock_contract(self) -> None:
        manifest = json.loads((SFX_DIR / "manifest.json").read_text(encoding="utf-8"))
        assets = manifest["assets"]
        mid_hz = float(assets["drone-bed-mid"]["fundamentalHz"])
        sub_hz = float(assets["drone-bed-sub"]["fundamentalHz"])

        html = INDEX_HTML.read_text(encoding="utf-8")

        def _const(name: str) -> float:
            m = re.search(rf"const\s+{name}\s*=\s*([0-9]+(?:\.[0-9]+)?)\s*;", html)
            self.assertIsNotNone(m, f"Missing JS constant {name}")
            return float(m.group(1))

        mid_target = _const("DRONE_MID_TARGET_HZ")
        sub_target = _const("DRONE_SUB_TARGET_HZ")
        mid_min = _const("DRONE_MID_RATE_MIN")
        mid_max = _const("DRONE_MID_RATE_MAX")
        sub_min = _const("DRONE_SUB_RATE_MIN")
        sub_max = _const("DRONE_SUB_RATE_MAX")

        mid_rate = max(mid_min, min(mid_max, mid_target / mid_hz))
        sub_rate = max(sub_min, min(sub_max, sub_target / sub_hz))

        self.assertAlmostEqual(mid_hz * mid_rate, 73.42, delta=0.01)
        self.assertAlmostEqual(sub_hz * sub_rate, 36.71, delta=0.01)
        self.assertGreaterEqual(sub_min, 0.75)

    def test_service_worker_skips_range_and_requires_200(self) -> None:
        sw_text = SW_JS.read_text(encoding="utf-8")
        self.assertIn("e.request.method !== 'GET'", sw_text)
        self.assertIn("e.request.headers.has('range')", sw_text)
        self.assertIn("r.status === 200", sw_text)
        self.assertNotIn("if (r && r.ok)", sw_text)

    def test_running_state_drone_pitch_lock_and_cue(self) -> None:
        html = INDEX_HTML.read_text(encoding="utf-8")
        self.assertIn('function playRunningCue()', html)
        self.assertIn('if (nextState === "RUNNING")', html)
        self.assertIn('playRunningCue();', html)
        m = re.search(r'if \(st === "RUNNING"\)\s*\{(.*?)\n    \}', html, flags=re.DOTALL)
        self.assertIsNotNone(m, "Missing RUNNING drone profile branch")
        block = m.group(1)
        saw_m = re.search(r"sawHz:\s*([0-9.]+)", block)
        sq_m = re.search(r"sqHz:\s*([0-9.]+)", block)
        gain_m = re.search(r"droneGain:\s*([0-9.]+)", block)
        self.assertIsNotNone(saw_m)
        self.assertIsNotNone(sq_m)
        self.assertIsNotNone(gain_m)
        self.assertAlmostEqual(float(saw_m.group(1)), 73.42, places=2)
        self.assertAlmostEqual(float(sq_m.group(1)), 55.00, places=2)
        self.assertAlmostEqual(float(gain_m.group(1)), 0.098, delta=0.01)


if __name__ == "__main__":
    unittest.main()
