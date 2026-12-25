"""Phase 1 tests for Project Kestrel Dual-Mode Human-AI Dyad."""

from __future__ import annotations

import http.client
import io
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
import urllib.error
import urllib.request
from typing import Any

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
APP_DIR = REPO_ROOT / "app"
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

import dyad  # noqa: E402
import model_catalog  # noqa: E402
import server as srv_mod  # noqa: E402
from token_lab_engine import TokenLabEngine  # noqa: E402

KESTREL_CLI = APP_DIR / "kestrel.py"
HOOK_BRIDGE = APP_DIR / "hook_bridge.py"
GATE_LITERAL_RE = re.compile(r"\b(?:65_?000|85_?000|110_?000|120_?000)\b")


def _http_req(
    url: str,
    *,
    method: str = "GET",
    body: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    timeout: float = 5.0,
) -> tuple[int, dict[str, Any], dict[str, str]]:
    hdrs = dict(headers or {})
    data: bytes | None = None
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        hdrs.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
            return resp.status, (json.loads(raw) if raw else {}), dict(resp.headers.items())
    except urllib.error.HTTPError as exc:
        try:
            raw = exc.read().decode("utf-8", errors="replace")
            headers_out = dict(exc.headers.items())
            code = exc.code
        finally:
            exc.close()
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            parsed = {"raw": raw}
        return code, parsed, headers_out


def _start_server(
    *,
    remote_mode: bool = False,
    allowed_hosts: tuple[str, ...] = ("127.0.0.1", "localhost"),
    pairing_token: str | None = None,
) -> tuple[Any, Any, int, str, pathlib.Path, tempfile.TemporaryDirectory[str]]:
    td = tempfile.TemporaryDirectory(prefix="kestrel-dyad-p1-")
    root = pathlib.Path(td.name)
    run_dir = root / "run"
    run_dir.mkdir(parents=True, exist_ok=True)
    hub = srv_mod.EventHub(discover_on_init=False)
    eng = TokenLabEngine(
        gemini_dir=root / "gemini",
        run_dir=run_dir,
        toys_dir=srv_mod.TOYS_DIR,
        toy_feed_urls=("http://127.0.0.1:9/unreachable.json",),
        host_name="dyad-p1-test",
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
    thread = threading.Thread(
        target=server.serve_forever,
        kwargs={"poll_interval": 0.05},
        daemon=True,
    )
    thread.start()
    return server, hub, port, server.pairing_token, run_dir, td


def _stop_server(server: Any, hub: Any, td: tempfile.TemporaryDirectory[str]) -> None:
    hub.close()
    server.shutdown()
    server.server_close()
    td.cleanup()


def _closed_local_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _read_ndjson_replies(raw_bytes: bytes) -> list[dict[str, Any]]:
    replies: list[dict[str, Any]] = []
    for line in raw_bytes.decode("utf-8").splitlines():
        s = line.strip()
        if s:
            replies.append(json.loads(s))
    return replies


def _encode_content_length(payload: str) -> bytes:
    body = payload.encode("utf-8")
    return f"Content-Length: {len(body)}\r\n\r\n".encode("ascii") + body


def _read_content_length_replies(raw_bytes: bytes) -> list[dict[str, Any]]:
    replies: list[dict[str, Any]] = []
    buf = raw_bytes
    while buf:
        buf = buf.lstrip(b"\r\n")
        if not buf:
            break
        sep = buf.find(b"\r\n\r\n")
        if sep == -1:
            raise AssertionError(f"Malformed Content-Length reply: {buf!r}")
        header = buf[:sep].decode("ascii")
        length = 0
        for hline in header.split("\r\n"):
            if hline.lower().startswith("content-length:"):
                length = int(hline.split(":", 1)[1].strip())
        start = sep + 4
        end = start + length
        body = buf[start:end]
        if len(body) != length:
            raise AssertionError(f"Truncated Content-Length body: expected {length}, got {len(body)}")
        replies.append(json.loads(body.decode("utf-8")))
        buf = buf[end:]
    return replies


def _run_cli(*args: str, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(KESTREL_CLI), *args],
        capture_output=True,
        text=True,
        timeout=5.0,
        env=env,
    )


def _run_hook(
    payload: dict[str, Any],
    *,
    run_dir: pathlib.Path,
    server_url: str,
) -> tuple[subprocess.CompletedProcess[str], float]:
    env = os.environ.copy()
    env["KESTREL_RUN_DIR"] = str(run_dir)
    env["KESTREL_HYPE_URL"] = server_url
    start = time.monotonic()
    proc = subprocess.run(
        [sys.executable, str(HOOK_BRIDGE)],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        timeout=5.0,
        env=env,
    )
    elapsed_ms = (time.monotonic() - start) * 1000.0
    return proc, elapsed_ms


class _SSEReader:
    """Background SSE reader waiting for specific event names on /stream."""

    def __init__(self, port: int) -> None:
        self.port = port
        self.events: list[tuple[str, dict[str, Any]]] = []
        self._ready = threading.Event()
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._conn: http.client.HTTPConnection | None = None
        self._thread = threading.Thread(target=self._loop, daemon=True)

    def start(self, timeout: float = 2.0) -> None:
        self._thread.start()
        if not self._ready.wait(timeout):
            raise AssertionError("SSE stream did not become ready in time")

    def _loop(self) -> None:
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=3.0)
        self._conn = conn
        try:
            conn.request("GET", "/stream", headers={"Accept": "text/event-stream"})
            resp = conn.getresponse()
            if resp.status != 200:
                return
            self._ready.set()
            cur_event = "message"
            cur_data: list[str] = []
            while not self._stop.is_set():
                line_raw = resp.readline()
                if not line_raw:
                    break
                line = line_raw.decode("utf-8", errors="replace").rstrip("\r\n")
                if line == "":
                    if cur_data:
                        joined = "\n".join(cur_data)
                        try:
                            parsed = json.loads(joined)
                        except json.JSONDecodeError:
                            parsed = {"raw": joined}
                        with self._lock:
                            self.events.append((cur_event, parsed))
                    cur_event = "message"
                    cur_data = []
                elif line.startswith("event:"):
                    cur_event = line.split(":", 1)[1].strip()
                elif line.startswith("data:"):
                    cur_data.append(line.split(":", 1)[1].strip())
        except OSError:
            pass
        finally:
            try:
                conn.close()
            except OSError:
                pass

    def wait_for(self, event_name: str, *, min_count: int = 1, timeout: float = 2.0) -> list[dict[str, Any]]:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            with self._lock:
                matched = [d for e, d in self.events if e == event_name]
            if len(matched) >= min_count:
                return matched
            time.sleep(0.02)
        with self._lock:
            seen = [e for e, _ in self.events]
        raise AssertionError(f"Timed out waiting for {min_count}x event '{event_name}'; saw {seen}")

    def close(self) -> None:
        self._stop.set()
        if self._conn is not None:
            try:
                self._conn.close()
            except OSError:
                pass
        self._thread.join(timeout=1.5)


class DyadStoreAndPrescriptionsTests(unittest.TestCase):
    def test_atomic_persistence_and_corruption_recovery(self) -> None:
        with tempfile.TemporaryDirectory(prefix="kestrel-dyad-store-") as td:
            run_dir = pathlib.Path(td)
            init = dyad.get_public_dyad_state(run_dir)
            self.assertEqual(init["glide_override"], "AUTO")
            self.assertEqual(init["gate_directive"], "RUN")
            self.assertEqual(init["trim_rev"], 0)
            self.assertEqual(init["whisper"]["status"], "none")

            state1, chg1 = dyad.update_trim(run_dir, {"glide_override": "conserve", "gate_directive": "wrap_at_gate"})
            self.assertTrue(chg1)
            self.assertEqual(state1["glide_override"], "CONSERVE")
            self.assertEqual(state1["gate_directive"], "WRAP_AT_GATE")
            self.assertEqual(state1["trim_rev"], 1)

            # Re-read from disk
            reloaded = dyad.load_dyad_state(run_dir)
            self.assertEqual(reloaded["glide_override"], "CONSERVE")
            self.assertEqual(reloaded["gate_directive"], "WRAP_AT_GATE")
            self.assertEqual(reloaded["trim_rev"], 1)

            # Corrupt file recovers cleanly to default_dyad_state()
            state_path = run_dir / dyad.DYAD_STATE_FILENAME
            state_path.write_text("{not valid json!!!", encoding="utf-8")
            recovered = dyad.load_dyad_state(run_dir)
            default_state = dyad.default_dyad_state()
            self.assertEqual(recovered["glide_override"], default_state["glide_override"])
            self.assertEqual(recovered["gate_directive"], default_state["gate_directive"])
            self.assertEqual(recovered["trim_rev"], default_state["trim_rev"])
            self.assertEqual(recovered["whisper"], default_state["whisper"])

    def test_update_trim_validation_and_rev_semantics(self) -> None:
        with tempfile.TemporaryDirectory(prefix="kestrel-dyad-trim-") as td:
            run_dir = pathlib.Path(td)
            # Same default glide/gate -> no change, rev stays 0
            s0, chg0 = dyad.update_trim(run_dir, {"glide_override": "AUTO", "gate_directive": "RUN"})
            self.assertFalse(chg0)
            self.assertEqual(s0["trim_rev"], 0)

            # Change glide -> rev increments to 1
            s1, chg1 = dyad.update_trim(run_dir, {"glide_override": "STUDIO_16GB"})
            self.assertTrue(chg1)
            self.assertEqual(s1["trim_rev"], 1)

            # Queue whisper -> id increments, status=queued, trim_rev does NOT increment
            s2, chg2 = dyad.update_trim(run_dir, {"whisper": "  keep   diffs small  "})
            self.assertTrue(chg2)
            self.assertEqual(s2["trim_rev"], 1)
            self.assertEqual(s2["whisper"]["id"], 1)
            self.assertEqual(s2["whisper"]["status"], "queued")
            self.assertEqual(s2["whisper"]["text"], "keep diffs small")

            # Another whisper increments id again, trim_rev still 1
            s3, chg3 = dyad.update_trim(run_dir, {"whisper": "checkpoint now"})
            self.assertTrue(chg3)
            self.assertEqual(s3["trim_rev"], 1)
            self.assertEqual(s3["whisper"]["id"], 2)
            self.assertEqual(s3["whisper"]["status"], "queued")

            # Clear whisper resets to none, trim_rev still 1
            s4, chg4 = dyad.update_trim(run_dir, {"clear_whisper": True})
            self.assertTrue(chg4)
            self.assertEqual(s4["trim_rev"], 1)
            self.assertEqual(s4["whisper"]["status"], "none")
            self.assertEqual(s4["whisper"]["text"], "")

            # Gate change increments trim_rev to 2
            s5, chg5 = dyad.update_trim(run_dir, {"gate_directive": "EMIT_HANDOFF"})
            self.assertTrue(chg5)
            self.assertEqual(s5["trim_rev"], 2)

            # Validation errors
            for bad in (
                {},
                {"unknown_key": 1},
                {"glide_override": "WARP_SPEED"},
                {"gate_directive": "IGNORE_GATE"},
                {"whisper": "x" * (dyad.MAX_WHISPER_CHARS + 1)},
                {"clear_whisper": True, "whisper": "conflict"},
            ):
                with self.assertRaises(ValueError, msg=f"Expected ValueError for {bad}"):
                    dyad.update_trim(run_dir, bad)

    def test_prescription_token_and_char_budgets(self) -> None:
        with tempfile.TemporaryDirectory(prefix="kestrel-dyad-rx-") as td:
            run_dir = pathlib.Path(td)
            dyad.update_trim(
                run_dir,
                {
                    "glide_override": "STUDIO_16GB",
                    "gate_directive": "WRAP_AT_GATE",
                    "whisper": "Stay lean and concise for studio session.",
                },
            )
            results = {
                "pulse": dyad.kestrel_pulse(run_dir, prefer_live=False),
                "fleet": dyad.kestrel_fleet(run_dir, prefer_live=False),
                "grade": dyad.kestrel_grade(run_dir, prefer_live=False),
            }
            for name, res in results.items():
                self.assertTrue(res.get("ok"), f"{name} returned ok!=True: {res}")
                summary = res["summary"]
                tok_est = dyad.estimate_tokens(summary)
                self.assertLess(tok_est, 120, f"{name} summary too many tokens ({tok_est}): {summary!r}")
                self.assertLessEqual(len(summary), 420, f"{name} summary too long ({len(summary)} chars): {summary!r}")

    def test_no_literal_gate_constants_in_dyad(self) -> None:
        src = (APP_DIR / "dyad.py").read_text(encoding="utf-8")
        hits = [
            f"app/dyad.py:{idx}: {line.strip()}"
            for idx, line in enumerate(src.splitlines(), start=1)
            if GATE_LITERAL_RE.search(line)
        ]
        self.assertEqual(hits, [], "Found hardcoded gate constants in app/dyad.py:\n" + "\n".join(hits))


class DyadMCPProtocolTests(unittest.TestCase):
    def _exercise_framing(self, *, live_url: str | None, framing: str) -> None:
        with tempfile.TemporaryDirectory(prefix="kestrel-dyad-mcp-") as td:
            run_dir = pathlib.Path(td)
            messages = [
                json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05"}}),
                json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}),
                json.dumps({"jsonrpc": "2.0", "id": 2, "method": "ping"}),
                json.dumps({"jsonrpc": "2.0", "id": 3, "method": "tools/list"}),
                json.dumps({"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "kestrel_pulse", "arguments": {}}}),
                json.dumps({"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "kestrel_fleet", "arguments": {}}}),
                json.dumps({"jsonrpc": "2.0", "id": 6, "method": "tools/call", "params": {"name": "kestrel_grade", "arguments": {"days": 7}}}),
                json.dumps({"jsonrpc": "2.0", "id": 7, "method": "tools/call", "params": {"name": "no_such_tool", "arguments": {}}}),
                json.dumps({"jsonrpc": "2.0", "id": 8, "method": "no/suchMethod"}),
                "{bad json",
            ]
            if framing == "ndjson":
                in_buf = io.BytesIO(("\n".join(messages) + "\n").encode("utf-8"))
                out_buf = io.BytesIO()
                rc = dyad.run_mcp_stdio(run_dir, live_url=live_url, stdin=in_buf, stdout=out_buf)
                self.assertEqual(rc, 0)
                replies = _read_ndjson_replies(out_buf.getvalue())
            else:
                payload = b"".join(_encode_content_length(m) for m in messages)
                in_buf = io.BytesIO(payload)
                out_buf = io.BytesIO()
                rc = dyad.run_mcp_stdio(run_dir, live_url=live_url, stdin=in_buf, stdout=out_buf)
                self.assertEqual(rc, 0)
                replies = _read_content_length_replies(out_buf.getvalue())

            # Notification MUST produce no reply: 10 requests - 1 notification = 9 replies.
            self.assertEqual(len(replies), 9, f"[{framing}] Unexpected reply count: {replies}")
            by_id = {r.get("id"): r for r in replies}

            # initialize
            self.assertEqual(by_id[1]["result"]["protocolVersion"], dyad.MCP_PROTOCOL_VERSION)
            self.assertIn("tools", by_id[1]["result"]["capabilities"])
            # ping
            self.assertEqual(by_id[2]["result"], {})
            # tools/list
            tools = by_id[3]["result"]["tools"]
            tool_names = [t["name"] for t in tools]
            self.assertEqual(tool_names, ["kestrel_pulse", "kestrel_fleet", "kestrel_grade"])
            for t in tools:
                self.assertIn("inputSchema", t)
                self.assertIn("description", t)
            # tools/call valid tools
            expected_source = "live" if live_url else "offline"
            for rid, tname in ((4, "kestrel_pulse"), (5, "kestrel_fleet"), (6, "kestrel_grade")):
                res = by_id[rid]["result"]
                self.assertFalse(res.get("isError", False), f"{tname} returned isError: {res}")
                text = res["content"][0]["text"]
                self.assertLess(dyad.estimate_tokens(text), 120)
                self.assertLessEqual(len(text), 420)
                sc = res.get("structuredContent", {})
                self.assertEqual(sc.get("source"), expected_source, f"{tname} source mismatch: {sc}")
            # unknown tool -> isError: True
            self.assertTrue(by_id[7]["result"].get("isError"), f"Unknown tool should set isError: {by_id[7]}")
            # unknown method -> -32601
            self.assertEqual(by_id[8]["error"]["code"], -32601)
            # malformed JSON -> -32700
            self.assertEqual(by_id[None]["error"]["code"], -32700)

    def test_mcp_ndjson_and_content_length_offline(self) -> None:
        self._exercise_framing(live_url=None, framing="ndjson")
        self._exercise_framing(live_url=None, framing="content_length")

    def test_mcp_ndjson_and_content_length_live(self) -> None:
        server, hub, port, _tok, _run_dir, td = _start_server(remote_mode=False)
        try:
            url = f"http://127.0.0.1:{port}"
            self._exercise_framing(live_url=url, framing="ndjson")
            self._exercise_framing(live_url=url, framing="content_length")
        finally:
            _stop_server(server, hub, td)


class DyadCLITests(unittest.TestCase):
    def test_cli_pulse_and_trim_offline_and_validation(self) -> None:
        with tempfile.TemporaryDirectory(prefix="kestrel-dyad-cli-") as td:
            run_dir = str(pathlib.Path(td))
            p_txt = _run_cli("pulse", "--offline", "--run-dir", run_dir)
            self.assertEqual(p_txt.returncode, 0, p_txt.stderr)
            self.assertIn("KESTREL", p_txt.stdout)

            p_json = _run_cli("pulse", "--offline", "--json", "--run-dir", run_dir)
            self.assertEqual(p_json.returncode, 0, p_json.stderr)
            pj = json.loads(p_json.stdout)
            self.assertTrue(pj["ok"])
            self.assertEqual(pj["source"], "offline")

            # Read-only trim
            t0 = _run_cli("trim", "--offline", "--json", "--run-dir", run_dir)
            self.assertEqual(t0.returncode, 0, t0.stderr)
            self.assertEqual(json.loads(t0.stdout)["dyad"]["trim_rev"], 0)

            # Mutate trim offline
            t1 = _run_cli(
                "trim", "--offline", "--json", "--run-dir", run_dir,
                "--glide", "CONSERVE", "--gate", "WRAP_AT_GATE", "--whisper", "ship lean",
            )
            self.assertEqual(t1.returncode, 0, t1.stderr)
            d1 = json.loads(t1.stdout)["dyad"]
            self.assertEqual(d1["glide_override"], "CONSERVE")
            self.assertEqual(d1["gate_directive"], "WRAP_AT_GATE")
            self.assertEqual(d1["whisper"]["text"], "ship lean")
            self.assertEqual(d1["whisper"]["status"], "queued")

            # Clear whisper offline
            t2 = _run_cli("trim", "--offline", "--json", "--run-dir", run_dir, "--clear-whisper")
            self.assertEqual(t2.returncode, 0, t2.stderr)
            self.assertEqual(json.loads(t2.stdout)["dyad"]["whisper"]["status"], "none")

            # Exit code 2 on invalid glide, gate, overlong whisper
            for bad_args in (
                ("--glide", "INVALID_MODE"),
                ("--gate", "INVALID_GATE"),
                ("--whisper", "z" * (dyad.MAX_WHISPER_CHARS + 1)),
            ):
                bad = _run_cli("trim", "--offline", "--run-dir", run_dir, *bad_args)
                self.assertEqual(bad.returncode, 2, f"Expected exit 2 for {bad_args}, got {bad.returncode}: {bad.stderr}")

    def test_cli_pulse_and_trim_live(self) -> None:
        server, hub, port, _tok, run_dir, td = _start_server(remote_mode=False)
        try:
            url = f"http://127.0.0.1:{port}"
            p_json = _run_cli("pulse", "--json", "--url", url, "--run-dir", str(run_dir))
            self.assertEqual(p_json.returncode, 0, p_json.stderr)
            self.assertEqual(json.loads(p_json.stdout)["source"], "live")

            t1 = _run_cli(
                "trim", "--json", "--url", url, "--run-dir", str(run_dir),
                "--glide", "AFTERBURNER", "--whisper", "full steam",
            )
            self.assertEqual(t1.returncode, 0, t1.stderr)
            out1 = json.loads(t1.stdout)
            self.assertEqual(out1["source"], "live")
            self.assertEqual(out1["dyad"]["glide_override"], "AFTERBURNER")
            self.assertEqual(out1["dyad"]["whisper"]["status"], "queued")

            # Live validation error -> HTTP 400 -> exit 2
            bad = _run_cli("trim", "--url", url, "--run-dir", str(run_dir), "--glide", "BOGUS")
            self.assertEqual(bad.returncode, 2, bad.stderr)
        finally:
            _stop_server(server, hub, td)


class DyadServerAndSSETests(unittest.TestCase):
    def test_remote_auth_and_title_redaction(self) -> None:
        server, hub, port, token, _run_dir, td = _start_server(remote_mode=True)
        try:
            secret_title = "TopSecretMissionTitle42"
            hub.validate_and_publish({
                "conversation_id": "conv-secret",
                "title": secret_title,
                "state": "THINKING",
                "tier": "CARBON",
                "context_tokens": 20_000,
            })
            base = f"http://127.0.0.1:{port}"

            # Unauthenticated GET & POST -> 401
            st, _, _ = _http_req(f"{base}/api/dyad")
            self.assertEqual(st, 401)
            st, _, _ = _http_req(f"{base}/api/dyad/trim", method="POST", body={"glide_override": "CONSERVE"})
            self.assertEqual(st, 401)

            # Wrong Bearer token -> 401 or 403
            st, _, _ = _http_req(f"{base}/api/dyad", headers={"Authorization": "Bearer wrong-token"})
            self.assertIn(st, (401, 403))
            st, _, _ = _http_req(
                f"{base}/api/dyad/trim",
                method="POST",
                body={"glide_override": "CONSERVE"},
                headers={"Authorization": "Bearer wrong-token", "Origin": base},
            )
            self.assertIn(st, (401, 403))

            # Valid Bearer token (with matching Origin) -> 200 and title redacted
            auth_hdr = {"Authorization": f"Bearer {token}", "Origin": base}
            st, body, _ = _http_req(f"{base}/api/dyad", headers=auth_hdr)
            self.assertEqual(st, 200)
            self.assertTrue(body["ok"])
            self.assertNotIn(secret_title, json.dumps(body))

            st, body, _ = _http_req(
                f"{base}/api/dyad/trim",
                method="POST",
                body={"glide_override": "CONSERVE"},
                headers=auth_hdr,
            )
            self.assertEqual(st, 200)
            self.assertEqual(body["dyad"]["glide_override"], "CONSERVE")

            # Valid non-browser Bearer without Origin also -> 200
            st, body, _ = _http_req(
                f"{base}/api/dyad",
                headers={"Authorization": f"Bearer {token}"},
            )
            self.assertEqual(st, 200)
        finally:
            _stop_server(server, hub, td)

    def test_validation_400_and_sse_broadcasts(self) -> None:
        server, hub, port, _tok, _run_dir, td = _start_server(remote_mode=False)
        sse = _SSEReader(port)
        try:
            base = f"http://127.0.0.1:{port}"
            for bad in (
                {},
                {"glide_override": "NOPE"},
                {"gate_directive": "NOPE"},
                {"whisper": "w" * (dyad.MAX_WHISPER_CHARS + 1)},
            ):
                st, _, _ = _http_req(f"{base}/api/dyad/trim", method="POST", body=bad)
                self.assertEqual(st, 400, f"Expected 400 for {bad}, got {st}")

            sse.start()
            # POST /api/dyad/trim triggers event: dyad
            st, body, _ = _http_req(
                f"{base}/api/dyad/trim",
                method="POST",
                body={"glide_override": "STUDIO_16GB", "whisper": "ack me"},
            )
            self.assertEqual(st, 200)
            self.assertTrue(body["changed"])
            dyad_events = sse.wait_for("dyad", min_count=1)
            self.assertEqual(dyad_events[0]["whisper"]["status"], "queued")

            # POST /event on PreInvocation consumes whisper -> whisper_acked -> returns dyad delta + broadcasts SSE
            st, ev_body, _ = _http_req(
                f"{base}/event",
                method="POST",
                body={
                    "conversation_id": "conv-sse-ack",
                    "hook_event": "PreInvocation",
                    "state": "THINKING",
                    "tier": "CARBON",
                    "context_tokens": 10_000,
                },
            )
            self.assertEqual(st, 200)
            self.assertIn("dyad", ev_body)
            self.assertTrue(ev_body["dyad"].get("whisper_acked"))
            self.assertIn("[KESTREL DYAD]", ev_body["dyad"].get("inject_text", ""))
            self.assertIn("ack me", ev_body["dyad"].get("inject_text", ""))

            dyad_events = sse.wait_for("dyad", min_count=2)
            self.assertEqual(dyad_events[-1]["whisper"]["status"], "delivered")
        finally:
            sse.close()
            _stop_server(server, hub, td)


class DyadHookBridgeSubprocessTests(unittest.TestCase):
    def _write_transcript(self, path: pathlib.Path, context_tokens: int) -> str:
        header = {"type": "USER_INPUT", "content": "hi"}
        entry = {
            "type": "PLANNER_RESPONSE",
            "input_tokens": context_tokens,
            "cache_read_tokens": 0,
        }
        path.write_text(json.dumps(header) + "\n" + json.dumps(entry) + "\n", encoding="utf-8")
        return str(path)

    def _write_checkpoint(self, path: pathlib.Path) -> str:
        header = {"type": "USER_INPUT", "content": "hi"}
        path.write_text(json.dumps(header) + "\n" + json.dumps({"type": "CHECKPOINT"}) + "\n", encoding="utf-8")
        return str(path)

    def test_edge_triggered_whisper_and_gate_bucket_lifecycle(self) -> None:
        server, hub, port, _tok, run_dir, td = _start_server(remote_mode=False)
        try:
            base = f"http://127.0.0.1:{port}"
            tp = pathlib.Path(td.name) / "transcript.jsonl"
            conv = "conv-hook-edge"
            lock_ctx = int(model_catalog.lock_for("CARBON", is_subagent=False))
            approach_ctx = min(int(model_catalog.GATES["approach"]), lock_ctx)
            ok_ctx = max(1_000, approach_ctx // 3)

            # 1) Quiet PreInvocation emits {} and exits 0
            tp_path = self._write_transcript(tp, ok_ctx)
            proc, _ = _run_hook(
                {"hookEventName": "PreInvocation", "conversationId": conv, "transcriptPath": tp_path, "modelName": "Gemini Carbon"},
                run_dir=run_dir,
                server_url=base,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual(json.loads(proc.stdout.strip()), {})

            # 2) Queue whisper; PreToolUse emits {"decision":"allow"} and does NOT consume whisper
            st, _, _ = _http_req(f"{base}/api/dyad/trim", method="POST", body={"whisper": "hold tight"})
            self.assertEqual(st, 200)
            proc, _ = _run_hook(
                {
                    "hookEventName": "PreToolUse",
                    "conversationId": conv,
                    "transcriptPath": tp_path,
                    "toolCall": {"name": "read_file", "args": {"Path": "/tmp/x"}},
                },
                run_dir=run_dir,
                server_url=base,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual(json.loads(proc.stdout.strip()), {"decision": "allow"})
            self.assertEqual(dyad.get_public_dyad_state(run_dir)["whisper"]["status"], "queued")

            # 3) First PreInvocation injects whisper and flips queued -> delivered
            proc, _ = _run_hook(
                {"hookEventName": "PreInvocation", "conversationId": conv, "transcriptPath": tp_path, "modelName": "Gemini Carbon"},
                run_dir=run_dir,
                server_url=base,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            out = json.loads(proc.stdout.strip())
            msg = out["injectSteps"][0]["systemMessage"]["systemMessage"]
            self.assertIn("[KESTREL DYAD]", msg)
            self.assertIn("hold tight", msg)
            self.assertEqual(dyad.get_public_dyad_state(run_dir)["whisper"]["status"], "delivered")

            # 4) Second PreInvocation is quiet {}
            proc, _ = _run_hook(
                {"hookEventName": "PreInvocation", "conversationId": conv, "transcriptPath": tp_path, "modelName": "Gemini Carbon"},
                run_dir=run_dir,
                server_url=base,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual(json.loads(proc.stdout.strip()), {})

            # 5) Gate climb: OK -> APPROACH injects once
            tp_path = self._write_transcript(tp, approach_ctx)
            proc, _ = _run_hook(
                {"hookEventName": "PreInvocation", "conversationId": conv, "transcriptPath": tp_path, "modelName": "Gemini Carbon"},
                run_dir=run_dir,
                server_url=base,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            out = json.loads(proc.stdout.strip())
            self.assertIn("[KESTREL DYAD]", out["injectSteps"][0]["systemMessage"]["systemMessage"])
            self.assertIn("APPROACH", out["injectSteps"][0]["systemMessage"]["systemMessage"])

            # Stay in APPROACH -> quiet {}
            tp_path = self._write_transcript(tp, approach_ctx + 1_000)
            proc, _ = _run_hook(
                {"hookEventName": "PreInvocation", "conversationId": conv, "transcriptPath": tp_path, "modelName": "Gemini Carbon"},
                run_dir=run_dir,
                server_url=base,
            )
            self.assertEqual(json.loads(proc.stdout.strip()), {})

            # Climb APPROACH -> LOCK injects once
            tp_path = self._write_transcript(tp, lock_ctx)
            proc, _ = _run_hook(
                {"hookEventName": "PreInvocation", "conversationId": conv, "transcriptPath": tp_path, "modelName": "Gemini Carbon"},
                run_dir=run_dir,
                server_url=base,
            )
            out = json.loads(proc.stdout.strip())
            self.assertIn("LOCK", out["injectSteps"][0]["systemMessage"]["systemMessage"])

            # Stay in LOCK -> quiet {}
            tp_path = self._write_transcript(tp, lock_ctx + 2_000)
            proc, _ = _run_hook(
                {"hookEventName": "PreInvocation", "conversationId": conv, "transcriptPath": tp_path, "modelName": "Gemini Carbon"},
                run_dir=run_dir,
                server_url=base,
            )
            self.assertEqual(json.loads(proc.stdout.strip()), {})

            # Compact down to OK via CHECKPOINT + low tokens -> rearms silently ({})
            tp_path = self._write_checkpoint(tp)
            proc, _ = _run_hook(
                {"hookEventName": "PreInvocation", "conversationId": conv, "transcriptPath": tp_path, "modelName": "Gemini Carbon"},
                run_dir=run_dir,
                server_url=base,
            )
            self.assertEqual(json.loads(proc.stdout.strip()), {})
            tp_path = self._write_transcript(tp, ok_ctx)
            proc, _ = _run_hook(
                {"hookEventName": "PreInvocation", "conversationId": conv, "transcriptPath": tp_path, "modelName": "Gemini Carbon"},
                run_dir=run_dir,
                server_url=base,
            )
            self.assertEqual(json.loads(proc.stdout.strip()), {})

            # Climb back to APPROACH -> injects again!
            tp_path = self._write_transcript(tp, approach_ctx)
            proc, _ = _run_hook(
                {"hookEventName": "PreInvocation", "conversationId": conv, "transcriptPath": tp_path, "modelName": "Gemini Carbon"},
                run_dir=run_dir,
                server_url=base,
            )
            out = json.loads(proc.stdout.strip())
            self.assertIn("APPROACH", out["injectSteps"][0]["systemMessage"]["systemMessage"])
        finally:
            _stop_server(server, hub, td)

    def test_offline_fail_open_budget_and_whisper_injection(self) -> None:
        with tempfile.TemporaryDirectory(prefix="kestrel-dyad-offline-hook-") as td:
            run_dir = pathlib.Path(td) / "run"
            run_dir.mkdir(parents=True, exist_ok=True)
            dyad.update_trim(run_dir, {"whisper": "offline beacon"})
            dead_port = _closed_local_port()
            proc, elapsed_ms = _run_hook(
                {"hookEventName": "PreInvocation", "conversationId": "conv-offline-hook"},
                run_dir=run_dir,
                server_url=f"http://127.0.0.1:{dead_port}",
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertLess(elapsed_ms, 500.0, f"Offline hook took {elapsed_ms:.1f}ms (>=500ms)")
            out = json.loads(proc.stdout.strip())
            msg = out["injectSteps"][0]["systemMessage"]["systemMessage"]
            self.assertIn("[KESTREL DYAD]", msg)
            self.assertIn("offline beacon", msg)
            self.assertEqual(dyad.get_public_dyad_state(run_dir)["whisper"]["status"], "delivered")


if __name__ == "__main__":
    unittest.main()
