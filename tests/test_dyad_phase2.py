"""Phase 2 adversarial tests for Project Kestrel Dual-Mode Human-AI Dyad."""

from __future__ import annotations

import io
import json
import math
import os
import pathlib
import re
import socket
import statistics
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
import dyad_mcp  # noqa: E402
import dyad_prescriptions  # noqa: E402
import hook_bridge  # noqa: E402
import model_catalog  # noqa: E402
import security  # noqa: E402
import server as srv_mod  # noqa: E402
from token_lab_engine import TokenLabEngine  # noqa: E402

HOOK_BRIDGE = APP_DIR / "hook_bridge.py"
GATE_LITERAL_RE = re.compile(r"\b(?:65_?000|85_?000|110_?000|120_?000)\b")


def _http_req(
    url: str,
    *,
    method: str = "GET",
    body: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    timeout: float = 5.0,
) -> tuple[int, dict[str, Any]]:
    hdrs = dict(headers or {})
    data: bytes | None = None
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        hdrs.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
            return resp.status, (json.loads(raw) if raw else {})
    except urllib.error.HTTPError as exc:
        try:
            raw = exc.read().decode("utf-8", errors="replace")
            code = exc.code
        finally:
            exc.close()
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            parsed = {"raw": raw}
        return code, parsed


def _start_server() -> tuple[Any, Any, int, str, pathlib.Path, tempfile.TemporaryDirectory[str]]:
    td = tempfile.TemporaryDirectory(prefix="kestrel-dyad-p2-")
    root = pathlib.Path(td.name)
    run_dir = root / "run"
    run_dir.mkdir(parents=True, exist_ok=True)
    hub = srv_mod.EventHub(discover_on_init=False)
    eng = TokenLabEngine(
        gemini_dir=root / "gemini",
        run_dir=run_dir,
        toys_dir=srv_mod.TOYS_DIR,
        toy_feed_urls=("http://127.0.0.1:9/unreachable.json",),
        host_name="dyad-p2-test",
    )
    server = srv_mod.KestrelHTTPServer(
        ("127.0.0.1", 0),
        srv_mod.TelemetryHandler,
        hub,
        engine=eng,
        remote_mode=False,
        allowed_hosts=("127.0.0.1", "localhost"),
        pairing_token=None,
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


def _run_hook(
    payload: dict[str, Any],
    *,
    run_dir: pathlib.Path,
    url: str,
    timeout: float = 2.0,
) -> tuple[float, int, str, str]:
    env = os.environ.copy()
    env["KESTREL_RUN_DIR"] = str(run_dir)
    env["KESTREL_HYPE_URL"] = url
    t0 = time.perf_counter()
    proc = subprocess.run(
        [sys.executable, str(HOOK_BRIDGE)],
        input=json.dumps(payload),
        text=True,
        capture_output=True,
        env=env,
        timeout=timeout,
    )
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    return elapsed_ms, proc.returncode, proc.stdout, proc.stderr


def _parse_content_length_frames(raw_bytes: bytes) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    pos = 0
    total = len(raw_bytes)
    while pos < total:
        sep = raw_bytes.find(b"\r\n\r\n", pos)
        if sep < 0:
            raise AssertionError(f"Missing header terminator in {raw_bytes[pos:]!r}")
        hdr = raw_bytes[pos:sep].decode("ascii")
        length = None
        for line in hdr.split("\r\n"):
            if line.lower().startswith("content-length:"):
                length = int(line.split(":", 1)[1].strip())
        if length is None:
            raise AssertionError(f"Missing Content-Length in {hdr!r}")
        body_start = sep + 4
        body_end = body_start + length
        out.append(json.loads(raw_bytes[body_start:body_end].decode("utf-8")))
        pos = body_end
    return out


class _BlackholeServer:
    """TCP listener that accepts connections and sleeps 2.0s without replying."""

    def __init__(self) -> None:
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._sock.bind(("127.0.0.1", 0))
        self._sock.listen(32)
        self._sock.settimeout(0.2)
        self.port = int(self._sock.getsockname()[1])
        self._stop = threading.Event()
        self._conns: list[socket.socket] = []
        self._conns_lock = threading.Lock()
        self._thread = threading.Thread(target=self._serve, daemon=True)

    def _handle(self, conn: socket.socket) -> None:
        try:
            self._stop.wait(2.0)
        finally:
            try:
                conn.close()
            except OSError:
                pass

    def _serve(self) -> None:
        while not self._stop.is_set():
            try:
                conn, _ = self._sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            with self._conns_lock:
                self._conns.append(conn)
            threading.Thread(target=self._handle, args=(conn,), daemon=True).start()

    def __enter__(self) -> "_BlackholeServer":
        self._thread.start()
        return self

    def __exit__(self, *_: Any) -> None:
        self._stop.set()
        try:
            self._sock.close()
        except OSError:
            pass
        with self._conns_lock:
            for c in self._conns:
                try:
                    c.close()
                except OSError:
                    pass
        self._thread.join(timeout=1.0)


def _spawn_lock_holder(lock_paths: list[pathlib.Path], hold_s: float) -> subprocess.Popen[str]:
    script = (
        "import json, sys, time\n"
        "try:\n"
        "    import fcntl\n"
        "    msvcrt = None\n"
        "except ImportError:\n"
        "    fcntl = None\n"
        "    import msvcrt\n"
        "paths = json.loads(sys.argv[1])\n"
        "hold_s = float(sys.argv[2])\n"
        "fhs = []\n"
        "try:\n"
        "    for p in paths:\n"
        "        fh = open(p, 'a+b')\n"
        "        if fcntl is not None:\n"
        "            fcntl.flock(fh.fileno(), fcntl.LOCK_EX)\n"
        "        else:\n"
        "            fh.seek(0)\n"
        "            msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)\n"
        "        fhs.append(fh)\n"
        "    sys.stdout.write('LOCKED\\n')\n"
        "    sys.stdout.flush()\n"
        "    time.sleep(hold_s)\n"
        "finally:\n"
        "    for fh in fhs:\n"
        "        try:\n"
        "            if fcntl is not None:\n"
        "                fcntl.flock(fh.fileno(), fcntl.LOCK_UN)\n"
        "            else:\n"
        "                fh.seek(0)\n"
        "                msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)\n"
        "        except OSError:\n"
        "            pass\n"
        "        fh.close()\n"
    )
    proc = subprocess.Popen(
        [sys.executable, "-c", script, json.dumps([str(p) for p in lock_paths]), str(hold_s)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    assert proc.stdout is not None
    ready = proc.stdout.readline().strip()
    if ready != "LOCKED":
        stderr = proc.stderr.read() if proc.stderr else ""
        proc.kill()
        if proc.stdout:
            proc.stdout.close()
        if proc.stderr:
            proc.stderr.close()
        proc.wait(timeout=3.0)
        raise RuntimeError(f"Lock holder failed to acquire locks: {ready!r} {stderr!r}")
    return proc


class TestDyadPhase2Adversarial(unittest.TestCase):
    # ------------------------------------------------------------------
    # 1. Concurrency & Lock Contention
    # ------------------------------------------------------------------
    def test_concurrent_trim_and_hook_whisper_delivery_at_most_once(self) -> None:
        with tempfile.TemporaryDirectory(prefix="kestrel-conc-") as td:
            run_dir = pathlib.Path(td)
            dyad.update_trim(run_dir, {"glide_override": "CRUISE", "whisper": "WHISPER-ONE"})
            init_state = dyad.get_public_dyad_state(run_dir)
            init_trim_rev = int(init_state["trim_rev"])

            barrier = threading.Barrier(8)
            delivered: list[str] = []
            delivered_lock = threading.Lock()
            committed_trims = 0
            trim_lock = threading.Lock()
            errors: list[BaseException] = []
            glide_cycle = ("CRUISE", "CONSERVE", "AFTERBURNER", "STUDIO_16GB")

            def trim_worker(idx: int) -> None:
                nonlocal committed_trims
                try:
                    barrier.wait(timeout=5.0)
                    for step in range(8):
                        target = glide_cycle[(idx + step) % len(glide_cycle)]
                        _, changed = dyad.update_trim(
                            run_dir,
                            {"glide_override": target},
                            lock_timeout_s=2.0,
                        )
                        if changed:
                            with trim_lock:
                                committed_trims += 1
                except BaseException as exc:
                    errors.append(exc)

            def hook_worker(idx: int) -> None:
                try:
                    barrier.wait(timeout=5.0)
                    for _ in range(8):
                        res = dyad.evaluate_hook_dyad(
                            run_dir,
                            conversation_id=f"race-conv-{idx}",
                            hook_event="PreInvocation",
                            context_tokens=10_000,
                            tier="HELIUM",
                            is_subagent=False,
                            consume=True,
                            lock_timeout_s=2.0,
                        )
                        txt = str(res.get("inject_text") or "")
                        if "WHISPER-ONE" in txt:
                            with delivered_lock:
                                delivered.append(f"race-conv-{idx}")
                except BaseException as exc:
                    errors.append(exc)

            threads = [
                threading.Thread(target=trim_worker, args=(i,)) if i < 4 else threading.Thread(target=hook_worker, args=(i,))
                for i in range(8)
            ]
            for t in threads:
                t.start()
            for t in threads:
                t.join(timeout=15.0)

            self.assertEqual(errors, [], f"Unexpected thread errors: {errors}")
            self.assertLessEqual(len(delivered), 1, f"Whisper delivered more than once: {delivered}")
            self.assertEqual(len(delivered), 1, "Queued whisper should have been delivered once")

            state_path = run_dir / dyad.DYAD_STATE_FILENAME
            raw_state = json.loads(state_path.read_text(encoding="utf-8"))
            self.assertEqual(raw_state["schema"], dyad.DYAD_SCHEMA)
            self.assertEqual(raw_state["trim_rev"], init_trim_rev + committed_trims)
            self.assertEqual(raw_state["whisper"]["status"], "delivered")

    def test_contended_lock_raises_503_and_hook_fails_open(self) -> None:
        server, hub, port, token, run_dir, td = _start_server()
        try:
            url = f"http://127.0.0.1:{port}"
            headers = {"Authorization": f"Bearer {token}"}
            dyad.update_trim(run_dir, {"glide_override": "CONSERVE", "whisper": "keep-safe"})
            state_path = run_dir / dyad.DYAD_STATE_FILENAME
            before_bytes = state_path.read_bytes()
            before_json = json.loads(before_bytes.decode("utf-8"))

            ht_path = run_dir / "hook_tokens.json"
            ht_before = json.dumps({"seed-conv": {"last_tokens": 1234, "ts": 100.0}})
            ht_path.write_text(ht_before, encoding="utf-8")

            lock_paths = [run_dir / dyad.DYAD_LOCK_FILENAME, run_dir / "hook_tokens.lock"]
            hold_s = 1.2 if os.name == "nt" else 0.9
            holder = _spawn_lock_holder(lock_paths, hold_s=hold_s)
            try:
                with self.assertRaises(dyad.DyadLockError):
                    dyad.update_trim(run_dir, {"glide_override": "AFTERBURNER"}, lock_timeout_s=0.04)

                # Hook fails open quickly under contended locks while server is unreachable.
                closed_url = f"http://127.0.0.1:{_closed_local_port()}"
                elapsed_ms, rc, stdout, stderr = _run_hook(
                    {"hookEventName": "PreInvocation", "conversationId": "contend-1"},
                    run_dir=run_dir,
                    url=closed_url,
                )
                self.assertEqual(rc, 0, f"hook stderr={stderr!r}")
                parsed_hook = json.loads(stdout.strip())
                self.assertIsInstance(parsed_hook, dict)
                contended_budget_ms = 450.0 if os.name == "nt" else 150.0
                self.assertLess(
                    elapsed_ms,
                    contended_budget_ms,
                    f"Contended hook exceeded {contended_budget_ms:.0f}ms: {elapsed_ms:.1f}ms",
                )

                # HTTP /api/dyad/trim returns 503 and leaves state intact.
                status, body = _http_req(
                    f"{url}/api/dyad/trim",
                    method="POST",
                    body={"glide_override": "AFTERBURNER"},
                    headers=headers,
                )
                self.assertEqual(status, 503, f"Expected 503, got {status}: {body}")
                self.assertFalse(body.get("ok", True))

                after_json = json.loads(state_path.read_text(encoding="utf-8"))
                self.assertEqual(after_json, before_json)
                self.assertEqual(json.loads(ht_path.read_text(encoding="utf-8")), json.loads(ht_before))
            finally:
                holder.wait(timeout=5.0)
                if holder.stdout:
                    holder.stdout.close()
                if holder.stderr:
                    holder.stderr.close()
        finally:
            _stop_server(server, hub, td)

    # ------------------------------------------------------------------
    # 2. <150ms Hook Fail-Open Latency SLA Under Blackhole Socket
    # ------------------------------------------------------------------
    def test_blackhole_socket_hook_latency_and_protojson(self) -> None:
        with tempfile.TemporaryDirectory(prefix="kestrel-bh-") as td, _BlackholeServer() as bh:
            run_dir = pathlib.Path(td)
            bh_url = f"http://127.0.0.1:{bh.port}"
            events = [
                ("SessionStart", {"hookEventName": "SessionStart", "conversationId": "bh-ss", "modelName": "gemini-2.5-flash"}),
                ("PreInvocation", {"hookEventName": "PreInvocation", "conversationId": "bh-pi", "modelName": "gemini-2.5-flash"}),
                ("PreToolUse", {"hookEventName": "PreToolUse", "conversationId": "bh-pt", "toolCall": {"name": "read_file", "args": {"Path": "/tmp/x"}}}),
                ("Stop", {"hookEventName": "Stop", "conversationId": "bh-st"}),
            ]
            for ev_name, payload in events:
                timings: list[float] = []
                for _ in range(5):
                    ms, rc, stdout, stderr = _run_hook(payload, run_dir=run_dir, url=bh_url)
                    self.assertEqual(rc, 0, f"{ev_name} stderr={stderr!r}")
                    obj = json.loads(stdout.strip())
                    self.assertIsInstance(obj, dict)
                    if ev_name in ("SessionStart", "PreInvocation"):
                        self.assertIn(obj, ({},)) if "injectSteps" not in obj else self.assertIsInstance(obj["injectSteps"], list)
                        self.assertNotIn("decision", obj)
                    else:
                        if obj:
                            self.assertEqual(obj, {"decision": "allow"})
                        self.assertNotIn("injectSteps", obj)
                    single_ceiling_ms = 450.0 if os.name == "nt" else 180.0
                    self.assertLess(
                        ms,
                        single_ceiling_ms,
                        f"{ev_name} single run exceeded {single_ceiling_ms:.0f}ms jitter ceiling: {ms:.1f}ms",
                    )
                    timings.append(ms)
                med = statistics.median(timings)
                median_ceiling_ms = 350.0 if os.name == "nt" else 150.0
                self.assertLess(
                    med,
                    median_ceiling_ms,
                    f"{ev_name} median exceeded {median_ceiling_ms:.0f}ms: {med:.1f}ms ({timings})",
                )

    # ------------------------------------------------------------------
    # 3. Offline hook_tokens.json End-to-End Parity
    # ------------------------------------------------------------------
    def test_offline_hook_tokens_end_to_end_parity(self) -> None:
        sub_cap = int(model_catalog.GATES["subagent_cap"])
        main_ctx = 54_321
        sub_hot_ctx = sub_cap + 12_000
        sub_warm_ctx = 18_500
        closed_url = f"http://127.0.0.1:{_closed_local_port()}"

        with tempfile.TemporaryDirectory(prefix="kestrel-offline-") as td:
            root = pathlib.Path(td)
            run_dir = root / "run"
            run_dir.mkdir(parents=True, exist_ok=True)
            tx_dir = root / "tx"
            tx_dir.mkdir(parents=True, exist_ok=True)

            main_tx = tx_dir / "main.jsonl"
            main_tx.write_text(
                "\n".join(
                    [
                        json.dumps({"type": "USER_INPUT", "text": "check parity"}),
                        json.dumps({"type": "PLANNER_RESPONSE", "input_tokens": 50_000, "cache_read_tokens": 4_321}),
                    ]
                )
                + "\n",
                encoding="utf-8",
            )
            sub_hot_tx = tx_dir / "sub_hot.jsonl"
            sub_hot_tx.write_text(
                json.dumps({"type": "PLANNER_RESPONSE", "input_tokens": sub_cap, "cache_read_tokens": 12_000}) + "\n",
                encoding="utf-8",
            )
            sub_warm_tx = tx_dir / "sub_warm.jsonl"
            sub_warm_tx.write_text(
                json.dumps({"type": "PLANNER_RESPONSE", "input_tokens": 18_000, "cache_read_tokens": 500}) + "\n",
                encoding="utf-8",
            )

            for cid, tx, model in (
                ("main-conv-1", main_tx, "claude-opus-4-6"),
                ("sub-hot-1", sub_hot_tx, "gemini-2.5-flash"),
                ("sub-warm-1", sub_warm_tx, "gemini-2.5-flash"),
            ):
                _, rc, stdout, stderr = _run_hook(
                    {
                        "hookEventName": "PreInvocation",
                        "conversationId": cid,
                        "transcriptPath": str(tx),
                        "modelName": model,
                    },
                    run_dir=run_dir,
                    url=closed_url,
                )
                self.assertEqual(rc, 0, f"{cid} stderr={stderr!r}")
                json.loads(stdout.strip())

            ht_file = run_dir / "hook_tokens.json"
            self.assertTrue(ht_file.is_file(), "hook_bridge did not populate hook_tokens.json")

            pulse = dyad.kestrel_pulse(run_dir, conversation_id="main-conv-1", prefer_live=False)
            self.assertEqual(pulse["source"], "offline")
            self.assertEqual(pulse["context_tokens"], main_ctx)
            self.assertEqual(pulse["conversation_id"], "main-conv-1")

            fleet = dyad.kestrel_fleet(run_dir, prefer_live=False)
            self.assertEqual(fleet["source"], "offline")
            self.assertEqual(fleet["total_conversations"], 3)
            self.assertEqual(fleet["subagent_count"], 2)
            self.assertEqual(fleet["hottest_subagent_id"], "sub-hot-1")
            self.assertEqual(fleet["hottest_subagent_tokens"], sub_hot_ctx)
            self.assertEqual(fleet["subagents_over_cap"], 1)
            self.assertGreater(sub_hot_ctx, sub_warm_ctx)

    # ------------------------------------------------------------------
    # 4. Numeric, Control/ANSI, Whisper Reset & <120-Token Fuzz Invariants
    # ------------------------------------------------------------------
    def test_numeric_fuzz_control_ansi_whisper_reset_and_token_budget(self) -> None:
        bad_vals: list[Any] = [float("nan"), float("inf"), float("-inf"), float("1e309"), True, False]
        for v in bad_vals:
            self.assertEqual(dyad._safe_nonneg_int(v, 9), 9)
            self.assertEqual(dyad._safe_nonneg_float(v, 3.5), 3.5)
            rem, dg = dyad_prescriptions._extract_quota_snapshot({"pools": [{"remaining_pct": v}]})
            self.assertIsNone(rem)
            self.assertEqual(dg, "CRUISE")

        with tempfile.TemporaryDirectory(prefix="kestrel-fuzz-") as td:
            run_dir = pathlib.Path(td)

            # kestrel_grade survives hostile numeric values.
            for v in bad_vals:
                gr = dyad.kestrel_grade(
                    run_dir,
                    days=v,
                    prefer_live=False,
                    live_usage={
                        "rubric_v2": {
                            "grade": "B",
                            "score": v,
                            "median_t_task": v,
                            "s1_rate_pct": v,
                            "lean_call_rate_pct": v,
                            "glide_path": {"mode": "CRUISE"},
                        }
                    },
                )
                self.assertEqual(gr["score"], 0)
                self.assertEqual(gr["median_t_task"], 0)
                self.assertTrue(math.isfinite(gr["s1_pct"]))
                self.assertTrue(math.isfinite(gr["lock_adherence_pct"]))
                self.assertGreaterEqual(gr["days"], 1)
                self.assertLessEqual(gr["days"], 90)

            # Control & ANSI stripping in whispers and titles.
            state, changed = dyad.update_trim(
                run_dir,
                {"whisper": "ok\x00\x1b[31mALERT\x1b[0m now"},
            )
            self.assertTrue(changed)
            self.assertEqual(state["whisper"]["text"], "okALERT now")
            self.assertGreater(state["whisper"]["queued_at"], 0.0)
            self.assertNotIn("\x00", state["whisper"]["text"])
            self.assertNotIn("\x1b", state["whisper"]["text"])

            norm_rec = dyad_prescriptions._normalize_hook_token_record(
                {"model_name": "gemini\x00\x1b[31mALERT\x1b[0m", "last_tokens": 500, "ts": 1.0}
            )
            self.assertNotIn("\x00", norm_rec["model_name"])
            self.assertNotIn("\x1b", norm_rec["model_name"])
            self.assertEqual(norm_rec["model_name"], "geminiALERT")

            # Control-only whisper rejected.
            with self.assertRaises(ValueError):
                dyad.update_trim(run_dir, {"whisper": "\x00\x1b[31m\x1b[0m"})

            # clear_whisper=True resets queued_at to 0.0.
            cleared, changed = dyad.update_trim(run_dir, {"clear_whisper": True})
            self.assertTrue(changed)
            self.assertEqual(cleared["whisper"]["status"], "none")
            self.assertEqual(cleared["whisper"]["text"], "")
            self.assertEqual(cleared["whisper"]["queued_at"], 0.0)

            # Adversarial space-free 240-char strings stay <120 tokens.
            long_blob = "X" * 240
            dyad.update_trim(run_dir, {"whisper": "W" * 140})
            pulse = dyad.kestrel_pulse(
                run_dir,
                prefer_live=False,
                live_glance={"main": {"cid": long_blob, "family": long_blob, "ctx": 999_999}},
                live_quota={"pools": [{"remaining_pct": 12.5}]},
            )
            fleet = dyad.kestrel_fleet(
                run_dir,
                prefer_live=False,
                live_chats={
                    "chats": [
                        {"id": long_blob, "is_subagent": True, "context_tokens": 999_999, "state": long_blob}
                    ]
                },
            )
            grade = dyad.kestrel_grade(
                run_dir,
                prefer_live=False,
                live_usage={
                    "rubric_v2": {
                        "grade": "F",
                        "score": 12,
                        "median_t_task": 999_999,
                        "s1_rate_pct": 10.0,
                        "lean_call_rate_pct": 20.0,
                        "glide_path": {"mode": long_blob},
                        "anti_cobra_flags": {long_blob: True},
                    }
                },
            )
            hook_ev = dyad.evaluate_hook_dyad(
                run_dir,
                conversation_id=long_blob,
                hook_event="PreInvocation",
                context_tokens=999_999,
                tier="CARBON",
                is_subagent=False,
                consume=True,
            )
            for label, txt in (
                ("pulse", pulse["summary"]),
                ("fleet", fleet["summary"]),
                ("grade", grade["summary"]),
                ("notice", hook_ev["inject_text"]),
            ):
                toks = dyad.estimate_tokens(txt)
                self.assertLess(toks, 120, f"{label} exceeded 120 tokens ({toks}): {txt!r}")

        # Verify HTTP 400 on control-only whisper too.
        server, hub, port, token, _, td_srv = _start_server()
        try:
            st, body = _http_req(
                f"http://127.0.0.1:{port}/api/dyad/trim",
                method="POST",
                body={"whisper": "\x00\x1b[31m\x1b[0m"},
                headers={"Authorization": f"Bearer {token}"},
            )
            self.assertEqual(st, 400, f"Expected 400, got {st}: {body}")
        finally:
            _stop_server(server, hub, td_srv)

    # ------------------------------------------------------------------
    # 5. MCP Framing & JSON-RPC 2.0 Adversarial Cases
    # ------------------------------------------------------------------
    def test_mcp_framing_multibyte_and_malformed_frames(self) -> None:
        with tempfile.TemporaryDirectory(prefix="kestrel-mcp-") as td:
            run_dir = pathlib.Path(td)
            msg = {
                "jsonrpc": "2.0",
                "id": 7,
                "method": "tools/call",
                "params": {"name": "kestrel_pulse", "arguments": {"conversation_id": "em—dash🦅µs"}},
            }
            body_bytes = json.dumps(msg, ensure_ascii=False).encode("utf-8")
            frame = (
                f"Content-Type: application/vscode-jsonrpc; charset=utf-8\r\n"
                f"Content-Length: {len(body_bytes)}\r\n\r\n"
            ).encode("ascii") + body_bytes

            # Binary-wrapped TextIOWrapper
            bin_in = io.TextIOWrapper(io.BytesIO(frame), encoding="utf-8")
            bin_out_raw = io.BytesIO()
            bin_out = io.TextIOWrapper(bin_out_raw, encoding="utf-8")
            rc = dyad_mcp.run_mcp_stdio(run_dir, stdin=bin_in, stdout=bin_out)
            self.assertEqual(rc, 0)
            replies = _parse_content_length_frames(bin_out_raw.getvalue())
            self.assertEqual(len(replies), 1)
            self.assertEqual(replies[0]["id"], 7)
            self.assertIn("result", replies[0])

            # Pure StringIO
            str_in = io.StringIO(frame.decode("utf-8"))
            str_out = io.StringIO()
            rc2 = dyad_mcp.run_mcp_stdio(run_dir, stdin=str_in, stdout=str_out)
            self.assertEqual(rc2, 0)
            replies2 = _parse_content_length_frames(str_out.getvalue().encode("utf-8"))
            self.assertEqual(len(replies2), 1)
            self.assertEqual(replies2[0]["id"], 7)
            self.assertIn("result", replies2[0])

            # Oversized, negative, >32 header flood, partial EOF mid-body.
            flood = "".join(f"X-Pad-{i}: val\r\n" for i in range(40)) + "Content-Length: 2\r\n\r\n{}"
            bad_frames = [
                b"Content-Length: 999999999\r\n\r\n{}",
                b"Content-Length: -10\r\n\r\n{}",
                flood.encode("ascii"),
                b"Content-Length: 100\r\n\r\n{\"jsonrpc\":",
            ]
            for raw_bad in bad_frames:
                out_raw = io.BytesIO()
                out_wrap = io.TextIOWrapper(out_raw, encoding="utf-8")
                in_wrap = io.TextIOWrapper(io.BytesIO(raw_bad), encoding="utf-8")
                dyad_mcp.run_mcp_stdio(run_dir, stdin=in_wrap, stdout=out_wrap)
                out_wrap.flush()
                bad_replies = _parse_content_length_frames(out_raw.getvalue())
                in_wrap.close()
                out_wrap.close()
                self.assertEqual(len(bad_replies), 1)
                self.assertIn("error", bad_replies[0])
                self.assertLess(bad_replies[0]["error"]["code"], 0)

    def test_mcp_jsonrpc_validation_errors(self) -> None:
        with tempfile.TemporaryDirectory(prefix="kestrel-mcp-rpc-") as td:
            run_dir = pathlib.Path(td)
            cases: list[tuple[Any, set[int] | None]] = [
                ({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": "bad"}, {-32602, -32600}),
                ({"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "kestrel_grade", "arguments": "bad"}}, {-32602}),
                ({"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "kestrel_grade", "arguments": {"days": True}}}, {-32602}),
                ({"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "kestrel_grade", "arguments": {"days": 0}}}, {-32602}),
                ({"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "kestrel_grade", "arguments": {"days": 999}}}, {-32602}),
                ({"jsonrpc": "2.0", "id": 6, "method": "tools/call", "params": {"name": "kestrel_grade", "arguments": {"extra": 1}}}, {-32602}),
                ([{"jsonrpc": "2.0", "id": 7, "method": "tools/list"}], None),
                ([], {-32600}),
                ({"jsonrpc": "2.0", "id": None, "method": "tools/list"}, {-32600}),
                ({"jsonrpc": "2.0", "id": True, "method": "tools/list"}, {-32600}),
                ({"jsonrpc": "2.0", "id": {}, "method": "tools/list"}, {-32600}),
            ]
            lines = "\n".join(json.dumps(obj) for obj, _ in cases) + "\n"
            out_buf = io.StringIO()
            rc = dyad_mcp.run_mcp_stdio(run_dir, stdin=io.StringIO(lines), stdout=out_buf)
            self.assertEqual(rc, 0)
            replies = [json.loads(ln) for ln in out_buf.getvalue().splitlines() if ln.strip()]
            self.assertEqual(len(replies), len(cases))
            for (_, allowed_codes), reply in zip(cases, replies):
                if allowed_codes is None:
                    self.assertIsInstance(reply, list)
                    self.assertEqual(len(reply), 1)
                    self.assertEqual(reply[0]["id"], 7)
                    self.assertIn("result", reply[0])
                else:
                    self.assertIn("error", reply, f"Expected error reply, got {reply}")
                    self.assertIn(reply["error"]["code"], allowed_codes, f"Unexpected error code in {reply}")

    # ------------------------------------------------------------------
    # 6. Modularity & Guardrail Invariants
    # ------------------------------------------------------------------
    def test_modularity_line_caps_gate_literals_and_auth_boundary(self) -> None:
        for fname in ("dyad.py", "dyad_prescriptions.py", "dyad_mcp.py"):
            path = APP_DIR / fname
            text = path.read_text(encoding="utf-8")
            line_count = len(text.splitlines())
            self.assertLess(line_count, 1000, f"{fname} has {line_count} lines (>=1000)")
            hits = GATE_LITERAL_RE.findall(text)
            self.assertEqual(hits, [], f"Raw gate literal(s) found in {fname}: {hits}")

        for p in security.PUBLIC_EXACT_PATHS:
            self.assertFalse(p.startswith("/api/dyad"), f"Dyad path leaked into PUBLIC_EXACT_PATHS: {p}")
        self.assertNotIn("/api/dyad", security.PUBLIC_EXACT_PATHS)
        self.assertNotIn("/api/dyad/trim", security.PUBLIC_EXACT_PATHS)
        self.assertNotIn("/api/dyad/pulse", security.PUBLIC_EXACT_PATHS)


if __name__ == "__main__":
    unittest.main()
