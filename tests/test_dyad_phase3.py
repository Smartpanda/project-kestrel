#!/usr/bin/env python3
"""Project Kestrel — Dyad Phase 3 (Upscale & Polish) behavioral & adversarial tests."""

from __future__ import annotations

import http.server
import io
import json
import pathlib
import re
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest import mock
import urllib.error
import urllib.request

ROOT_DIR = pathlib.Path(__file__).resolve().parent.parent
APP_DIR = ROOT_DIR / "app"
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

import dyad  # noqa: E402
import dyad_mcp  # noqa: E402
import dyad_prescriptions  # noqa: E402
import hook_bridge  # noqa: E402
import kestrel  # noqa: E402
import server  # noqa: E402
from token_lab_engine import TokenLabEngine  # noqa: E402


class _MiniHTTPServer:
    def __init__(self, handler_cls: type[http.server.BaseHTTPRequestHandler]):
        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
        self.port = int(self.httpd.server_address[1])
        self.url = f"http://127.0.0.1:{self.port}"
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    def __enter__(self) -> "_MiniHTTPServer":
        self.thread.start()
        return self

    def __exit__(self, *_: object) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=2.0)


def _start_kestrel_server(run_dir: pathlib.Path) -> tuple[server.KestrelHTTPServer, int, threading.Thread]:
    root = run_dir.parent
    hub = server.EventHub(discover_on_init=False)
    eng = TokenLabEngine(
        gemini_dir=root / "gemini",
        run_dir=run_dir,
        toys_dir=server.TOYS_DIR,
        toy_feed_urls=("http://127.0.0.1:9/unreachable.json",),
        host_name="dyad-p3-test",
    )
    httpd = server.KestrelHTTPServer(
        ("127.0.0.1", 0),
        server.TelemetryHandler,
        hub,
        engine=eng,
        remote_mode=False,
        allowed_hosts=("127.0.0.1", "localhost"),
        pairing_token=None,
        run_dir=run_dir,
    )
    port = int(httpd.server_address[1])
    t = threading.Thread(target=httpd.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    t.start()
    return httpd, port, t


def _stop_kestrel_server(httpd: server.KestrelHTTPServer, t: threading.Thread) -> None:
    httpd.hub.close()
    httpd.shutdown()
    httpd.server_close()
    t.join(timeout=2.0)


def _spawn_lock_holder(lock_path: pathlib.Path) -> tuple[subprocess.Popen[str], str]:
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    code = (
        "import sys\n"
        "try:\n"
        "    import fcntl\n"
        "    msvcrt = None\n"
        "except ImportError:\n"
        "    fcntl = None\n"
        "    import msvcrt\n"
        "fh = open(sys.argv[1], 'a+b')\n"
        "try:\n"
        "    if fcntl is not None:\n"
        "        fcntl.flock(fh.fileno(), fcntl.LOCK_EX)\n"
        "    else:\n"
        "        fh.seek(0)\n"
        "        msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)\n"
        "    print('LOCKED', flush=True)\n"
        "    sys.stdin.readline()\n"
        "finally:\n"
        "    try:\n"
        "        if fcntl is not None:\n"
        "            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)\n"
        "        else:\n"
        "            fh.seek(0)\n"
        "            msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)\n"
        "    except OSError:\n"
        "        pass\n"
        "    fh.close()\n"
    )
    proc = subprocess.Popen(
        [sys.executable, "-c", code, str(lock_path)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    assert proc.stdout is not None
    line = proc.stdout.readline().strip()
    return proc, line


class TestDyadPhase3(unittest.TestCase):
    def test_ansi_osc_c0_parity_and_bounds(self) -> None:
        samples = [
            "ok\x00\x1b[31mALERT\x1b[0m now",
            "\x1b]0;malicious title\x07clean\x1b]52;c;abcd\x1b\\text",
            "a\x07\x08\x0b\x0c\x7f\x9b31mZ\x1bM\x1b_app\x1b\\b",
            "gemini\x00\x1b[31mALERT\x1b[0m",
        ]
        for s in samples:
            h_clean = hook_bridge._clean_single_line(s, 120)
            d_clean = dyad._collapse_ws(s)
            self.assertNotIn("\x1b", h_clean)
            self.assertNotIn("\x00", h_clean)
            self.assertNotIn("\x7f", h_clean)
            self.assertNotIn("\x9b", h_clean)
            self.assertEqual(h_clean, d_clean)

        self.assertEqual(hook_bridge._clean_single_line("ok\x00\x1b[31mALERT\x1b[0m now", 80), "okALERT now")
        self.assertEqual(dyad._collapse_ws("gemini\x00\x1b[31mALERT\x1b[0m"), "geminiALERT")
        self.assertEqual(
            hook_bridge._clean_single_line(
                "noise <USER_REQUEST>\x1b]0;t\x07Line 1\n\tLine\x00 2</USER_REQUEST> tail",
                80,
            ),
            "Line 1 Line 2",
        )
        self.assertEqual(hook_bridge._clean_single_line("abcdef", 0), "")
        self.assertEqual(hook_bridge._clean_single_line("abcdef", -5), "")
        self.assertEqual(hook_bridge._clean_single_line("abcdef", 1), "a")
        self.assertEqual(hook_bridge._clean_single_line("abcdef", 6), "abcdef")
        self.assertEqual(hook_bridge._clean_single_line("abcdef", 4), "abc…")

    def test_corrupt_state_quarantine_and_lock_diagnostics(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            run_dir = pathlib.Path(td) / "run"
            run_dir.mkdir(parents=True)
            state_path = run_dir / dyad.DYAD_STATE_FILENAME
            corrupt_path = run_dir / dyad.DYAD_CORRUPT_FILENAME

            state_path.write_text("{not-json", encoding="utf-8")
            loaded = dyad.load_dyad_state(run_dir)
            self.assertEqual(loaded, dyad.default_dyad_state())
            self.assertFalse(state_path.exists())
            self.assertTrue(corrupt_path.is_file())
            first_mtime = corrupt_path.stat().st_mtime

            # Non-dict JSON also quarantines by overwriting the single .corrupt file.
            state_path.write_text("[1,2,3]", encoding="utf-8")
            self.assertEqual(dyad.load_dyad_state(run_dir), dyad.default_dyad_state())
            self.assertFalse(state_path.exists())
            self.assertTrue(corrupt_path.is_file())
            self.assertGreaterEqual(corrupt_path.stat().st_mtime, first_mtime)

            # Corrupt hook_tokens.json triggers diagnostic warning.
            (run_dir / "hook_tokens.json").write_text("broken", encoding="utf-8")
            diag = dyad.get_dyad_diagnostics(run_dir)
            self.assertFalse(diag["ok"])
            self.assertTrue(diag["corrupt_quarantined"])
            self.assertGreater(diag["corrupt_mtime"], 0.0)
            self.assertIn("corrupt_state_quarantined", diag["warnings"])
            self.assertIn("hook_tokens_corrupt", diag["warnings"])
            self.assertTrue(diag["recovery_hint"])

            # Fresh writable dir not yet created reports ready & ok.
            fresh_dir = pathlib.Path(td) / "does_not_exist_yet"
            fresh_diag = dyad.get_dyad_diagnostics(fresh_dir)
            self.assertTrue(fresh_diag["ok"])
            self.assertEqual(fresh_diag["lock_status"], "ready")
            self.assertFalse(fresh_dir.exists())

            # Contended lock reports lock_contended without crashing load_dyad_state.
            dyad.update_trim(run_dir, {"glide_override": "CONSERVE"})
            proc, status = _spawn_lock_holder(run_dir / dyad.DYAD_LOCK_FILENAME)
            try:
                self.assertEqual(status, "LOCKED")
                st = dyad.load_dyad_state(run_dir, timeout_s=0.01)
                self.assertEqual(st["glide_override"], "CONSERVE")
                c_diag = dyad.get_dyad_diagnostics(run_dir)
                self.assertEqual(c_diag["lock_status"], "contended")
                self.assertIn("lock_contended", c_diag["warnings"])
                self.assertTrue(c_diag["recovery_hint"])
            finally:
                if proc.poll() is None and proc.stdin is not None:
                    try:
                        proc.stdin.write("\n")
                        proc.stdin.flush()
                    except OSError:
                        pass
                for pipe in (proc.stdin, proc.stdout, proc.stderr):
                    if pipe is not None:
                        try:
                            pipe.close()
                        except OSError:
                            pass
                proc.wait(timeout=3.0)

    def test_prescription_observability_resanitization_and_token_lab_error(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            run_dir = pathlib.Path(td) / "run"
            run_dir.mkdir(parents=True)

            # Dirty disk state & hook_tokens with ANSI/OSC/C0.
            (run_dir / dyad.DYAD_STATE_FILENAME).write_text(
                json.dumps(
                    {
                        "schema": dyad.DYAD_SCHEMA,
                        "trim_rev": 1,
                        "glide_override": "AUTO",
                        "gate_directive": "RUN",
                        "whisper": {
                            "id": 1,
                            "text": "hi\x1b]0;bad\x07\x1b[31mTEAM\x1b[0m\x00",
                            "status": "queued",
                            "queued_at": 1.0,
                        },
                        "cursors": {},
                    }
                ),
                encoding="utf-8",
            )
            (run_dir / "hook_tokens.json").write_text(
                json.dumps(
                    {
                        "conv\x1b[31m1": {
                            "last_tokens": 12_000,
                            "ts": 100.0,
                            "model_name": "gemini\x1b]0;x\x07-pro",
                        }
                    }
                ),
                encoding="utf-8",
            )

            # Live /api/glance succeeds, /api/quota fails with 503.
            class _PartialLive(http.server.BaseHTTPRequestHandler):
                def log_message(self, format: str, *args: object) -> None:
                    return

                def do_GET(self) -> None:
                    if self.path == "/api/glance":
                        body = json.dumps(
                            {"main": {"cid": "c\x1b[32m1", "family": "PRO", "ctx": 15_000}}
                        ).encode("utf-8")
                        self.send_response(200)
                        self.send_header("Content-Type", "application/json")
                        self.end_headers()
                        self.wfile.write(body)
                    elif self.path == "/api/quota":
                        self.send_response(503)
                        self.end_headers()
                    else:
                        self.send_response(404)
                        self.end_headers()

            with _MiniHTTPServer(_PartialLive) as srv:
                pulse = dyad_prescriptions.kestrel_pulse(run_dir, live_url=srv.url, prefer_live=True)
                self.assertEqual(pulse["source"], "live")
                self.assertIsNone(pulse["fallback_reason"])
                self.assertIn("quota_unavailable", pulse["degraded"])
                self.assertNotIn("\x1b", pulse["summary"])
                self.assertNotIn("\x07", pulse["summary"])
                self.assertIn("hiTEAM", pulse["summary"])
                self.assertLess(pulse["summary_tokens"], 120)
                self.assertLessEqual(len(pulse["summary"]), 420)

                # Grade falls back on 404 and records TokenLabEngine error.
                class _BoomEngine:
                    def get_usage(self) -> dict[str, object]:
                        raise RuntimeError("boom db")

                with mock.patch.object(dyad_prescriptions, "_load_token_lab_engine", return_value=_BoomEngine()):
                    grade = dyad_prescriptions.kestrel_grade(run_dir, live_url=srv.url, prefer_live=True)
                self.assertEqual(grade["source"], "offline")
                self.assertEqual(grade["fallback_reason"], "live_http_404")
                self.assertIn("token_lab_error:RuntimeError", grade["degraded"])
                self.assertLess(grade["summary_tokens"], 120)
                self.assertLessEqual(len(grade["summary"]), 420)

            # Worst-case long strings stay <120 tokens & <=420 chars.
            dyad.update_trim(run_dir, {"whisper": "W" * 140})
            blob = "X" * 300
            p_max = dyad_prescriptions.kestrel_pulse(
                run_dir,
                prefer_live=False,
                live_glance={"main": {"cid": blob, "family": blob, "ctx": 999_999}},
            )
            f_max = dyad_prescriptions.kestrel_fleet(
                run_dir,
                prefer_live=False,
                live_chats={"chats": [{"id": blob, "is_subagent": True, "context_tokens": 999_999}]},
            )
            g_max = dyad_prescriptions.kestrel_grade(
                run_dir,
                prefer_live=False,
                live_usage={"rubric_v2": {"grade": "F", "score": 1, "anti_cobra_flags": {blob: True}}},
            )
            for rx in (p_max, f_max, g_max):
                self.assertLess(rx["summary_tokens"], 120)
                self.assertLessEqual(len(rx["summary"]), 420)

    def test_mcp_oversized_line_drain_and_error_redaction(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            run_dir = pathlib.Path(td) / "run"
            run_dir.mkdir(parents=True)

            oversized = b'{"jsonrpc":"2.0","id":1,"pad":"' + (b"A" * (dyad_mcp.MAX_MCP_LINE_BYTES + 2048)) + b'"}\n'
            valid_next = b'{"jsonrpc":"2.0","id":2,"method":"ping"}\n'
            in_buf = io.BytesIO(oversized + valid_next)
            out_buf = io.BytesIO()
            stats: dict[str, int] = {}

            rc = dyad_mcp.run_mcp_stdio(run_dir, stdin=in_buf, stdout=out_buf, stats_out=stats)
            self.assertEqual(rc, 0)
            lines = [json.loads(line) for line in out_buf.getvalue().decode("utf-8").splitlines() if line.strip()]
            self.assertEqual(len(lines), 2)
            self.assertEqual(lines[0]["error"]["code"], -32600)
            self.assertEqual(lines[1]["id"], 2)
            self.assertEqual(lines[1]["result"], {})
            self.assertEqual(stats["frame_errors"], 1)
            self.assertEqual(stats["frames_ok"], 1)

            # tools/call error path redacts home & run_dir and strips ANSI.
            home_path = str(pathlib.Path.home())
            secret_err = RuntimeError(f"fail {home_path}/secret \x1b[31mBOOM\x1b[0m at {run_dir}/dyad_state.json")
            call_in = io.BytesIO(
                (json.dumps({"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "kestrel_fleet"}}) + "\n").encode("utf-8")
            )
            call_out = io.BytesIO()
            call_stats: dict[str, int] = {}
            with mock.patch.object(dyad, "kestrel_fleet", side_effect=secret_err):
                dyad_mcp.run_mcp_stdio(run_dir, stdin=call_in, stdout=call_out, stats_out=call_stats)
            reply = json.loads(call_out.getvalue().decode("utf-8").strip())
            self.assertTrue(reply["result"]["isError"])
            text = reply["result"]["content"][0]["text"]
            self.assertNotIn(home_path, text)
            self.assertNotIn(str(run_dir), text)
            self.assertNotIn("\x1b", text)
            self.assertIn("~", text)
            self.assertIn("<run_dir>", text)
            self.assertEqual(call_stats["tool_calls"], 1)
            self.assertEqual(call_stats["tool_errors"], 1)

    def test_server_and_cli_phase3_contracts(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            run_dir = pathlib.Path(td) / "run"
            run_dir.mkdir(parents=True)
            httpd, port, thread = _start_kestrel_server(run_dir)
            base_url = f"http://127.0.0.1:{port}"
            try:
                with urllib.request.urlopen(f"{base_url}/api/dyad", timeout=2.0) as resp:
                    self.assertEqual(resp.status, 200)
                    data = json.loads(resp.read().decode("utf-8"))
                self.assertIn("diagnostics", data)
                self.assertEqual(data["diagnostics"]["lock_status"], "ready")

                # Contended lock on POST /api/dyad/trim returns 503 + Retry-After: 1 + code.
                dyad.update_trim(run_dir, {"glide_override": "AUTO"})
                proc, status = _spawn_lock_holder(run_dir / dyad.DYAD_LOCK_FILENAME)
                try:
                    self.assertEqual(status, "LOCKED")
                    req = urllib.request.Request(
                        f"{base_url}/api/dyad/trim",
                        data=json.dumps({"glide_override": "CONSERVE"}).encode("utf-8"),
                        headers={"Content-Type": "application/json", "Origin": base_url},
                        method="POST",
                    )
                    with self.assertRaises(urllib.error.HTTPError) as ctx:
                        urllib.request.urlopen(req, timeout=2.0)
                    self.assertEqual(ctx.exception.code, 503)
                    self.assertEqual(ctx.exception.headers.get("Retry-After"), "1")
                    err_body = json.loads(ctx.exception.read().decode("utf-8"))
                    self.assertEqual(err_body["code"], "dyad_lock_busy")
                    self.assertEqual(err_body["retry_after_s"], 1)
                finally:
                    if proc.poll() is None and proc.stdin is not None:
                        try:
                            proc.stdin.write("\n")
                            proc.stdin.flush()
                        except OSError:
                            pass
                    for pipe in (proc.stdin, proc.stdout, proc.stderr):
                        if pipe is not None:
                            try:
                                pipe.close()
                            except OSError:
                                pass
                    proc.wait(timeout=3.0)
            finally:
                _stop_kestrel_server(httpd, thread)

            # CLI: fleet, grade --window 7d, trim --diagnose --offline --json & text.
            buf_fleet = io.StringIO()
            with mock.patch("sys.stdout", buf_fleet):
                self.assertEqual(kestrel.main(["fleet", "--offline", "--json", "--run-dir", str(run_dir)]), 0)
            self.assertEqual(json.loads(buf_fleet.getvalue())["source"], "offline")

            buf_grade = io.StringIO()
            with mock.patch("sys.stdout", buf_grade):
                self.assertEqual(kestrel.main(["grade", "--offline", "--window", "7d", "--json", "--run-dir", str(run_dir)]), 0)
            self.assertEqual(json.loads(buf_grade.getvalue())["days"], 7)

            buf_diag_json = io.StringIO()
            with mock.patch("sys.stdout", buf_diag_json):
                self.assertEqual(kestrel.main(["trim", "--offline", "--diagnose", "--json", "--run-dir", str(run_dir)]), 0)
            diag_payload = json.loads(buf_diag_json.getvalue())
            self.assertIn("diagnostics", diag_payload)

            buf_diag_txt = io.StringIO()
            with mock.patch("sys.stdout", buf_diag_txt):
                self.assertEqual(kestrel.main(["trim", "--offline", "--diagnose", "--run-dir", str(run_dir)]), 0)
            txt_lines = buf_diag_txt.getvalue().splitlines()
            self.assertTrue(txt_lines[0].startswith("KESTREL TRIM [offline] rev="))
            self.assertTrue(txt_lines[1].startswith("KESTREL DIAG status="))

            # CLI: trim against 401 and ANSI-laden 503 exits rc=2 with sanitized stderr.
            class _ErrServer(http.server.BaseHTTPRequestHandler):
                mode = 401

                def log_message(self, format: str, *args: object) -> None:
                    return

                def do_POST(self) -> None:
                    clen = int(self.headers.get("Content-Length", "0") or "0")
                    if clen > 0:
                        _ = self.rfile.read(clen)
                    if self.mode == 401:
                        body = json.dumps({"error": "bad token"}).encode("utf-8")
                        self.send_response(401)
                    else:
                        body = json.dumps({"error": "busy \x1b[31mLOCK\x1b[0m\x07"}).encode("utf-8")
                        self.send_response(503)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)

            with _MiniHTTPServer(_ErrServer) as err_srv:
                err_buf = io.StringIO()
                with mock.patch("sys.stderr", err_buf):
                    rc = kestrel.main(
                        ["trim", "--glide", "CONSERVE", "--url", err_srv.url, "--run-dir", str(run_dir)]
                    )
                self.assertEqual(rc, 2)
                self.assertIn("check auth token", err_buf.getvalue())

                _ErrServer.mode = 503
                err_buf2 = io.StringIO()
                with mock.patch("sys.stderr", err_buf2):
                    rc2 = kestrel.main(
                        ["trim", "--glide", "CONSERVE", "--url", err_srv.url, "--run-dir", str(run_dir)]
                    )
                self.assertEqual(rc2, 2)
                self.assertNotIn("\x1b", err_buf2.getvalue())
                self.assertNotIn("\x07", err_buf2.getvalue())
                self.assertIn("LOCK", err_buf2.getvalue())
                self.assertIn("retry", err_buf2.getvalue())

    def test_module_size_and_no_raw_gate_literals(self) -> None:
        raw_gate_re = re.compile(r"\b(?:65_?000|85_?000|110_?000|120_?000)\b")
        for fname in ("dyad.py", "dyad_prescriptions.py", "dyad_mcp.py"):
            fpath = APP_DIR / fname
            text = fpath.read_text(encoding="utf-8")
            line_count = len(text.splitlines())
            self.assertLess(line_count, 1000, f"{fname} exceeded 1000 lines ({line_count})")
            self.assertIsNone(raw_gate_re.search(text), f"{fname} contains raw gate literal")

        server_text = (APP_DIR / "server.py").read_text(encoding="utf-8")
        banner_lines = [ln for ln in server_text.splitlines() if "[project-kestrel] listening on" in ln]
        self.assertEqual(len(banner_lines), 1)
        for ep in ("/api/glance", "/api/models", "/api/dyad"):
            self.assertIn(ep, banner_lines[0])


if __name__ == "__main__":
    unittest.main()
