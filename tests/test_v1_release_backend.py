#!/usr/bin/env python3
"""Behavioral release tests for Project Kestrel v1 backend shard (stdlib unittest)."""

from __future__ import annotations

import json
import pathlib
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from unittest import mock

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
APP_DIR = REPO_ROOT / "app"
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

import hook_bridge  # noqa: E402
import token_lab_engine  # noqa: E402


class TestV1ReleaseBackend(unittest.TestCase):
    def test_hook_bridge_lock_noop_fallback_persists_deltas(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            run_dir = pathlib.Path(td) / "run"
            with (
                mock.patch.object(hook_bridge, "_fcntl", None),
                mock.patch.object(hook_bridge, "_msvcrt", None),
                mock.patch.object(hook_bridge, "RUN_DIR", run_dir),
                mock.patch.object(hook_bridge, "HOOK_TOKENS_PATH", run_dir / "hook_tokens.json"),
                mock.patch.object(hook_bridge, "HOOK_TOKENS_LOCK", run_dir / "hook_tokens.lock"),
            ):
                delta1, latch1 = hook_bridge._update_turn_store(
                    "conv-win",
                    1200,
                    {"turn_delegated": True, "model_name": "gemini-pro"},
                )
                self.assertEqual(delta1, 1200)
                self.assertTrue(latch1["turn_delegated"])
                self.assertEqual(latch1["model_name"], "gemini-pro")

                self.assertEqual(hook_bridge._compute_token_delta("conv-win", 1750), 550)
                self.assertEqual(hook_bridge._compute_token_delta("conv-win", 1500), 0)

                stored = json.loads((run_dir / "hook_tokens.json").read_text(encoding="utf-8"))
                self.assertEqual(stored["conv-win"]["last_tokens"], 1500)
                self.assertTrue(stored["conv-win"]["turn_delegated"])

    def test_hook_bridge_lock_msvcrt_branch(self) -> None:
        calls: list[tuple[str, int]] = []

        class FakeMsvcrt:
            LK_LOCK = 1
            LK_UNLCK = 2

            @staticmethod
            def locking(fd: int, mode: int, nbytes: int) -> None:
                assert isinstance(fd, int)
                assert nbytes == 1
                op = "lock" if mode == FakeMsvcrt.LK_LOCK else "unlock"
                calls.append((op, mode))

        with tempfile.TemporaryDirectory() as td:
            run_dir = pathlib.Path(td) / "run"
            with (
                mock.patch.object(hook_bridge, "_fcntl", None),
                mock.patch.object(hook_bridge, "_msvcrt", FakeMsvcrt),
                mock.patch.object(hook_bridge, "RUN_DIR", run_dir),
                mock.patch.object(hook_bridge, "HOOK_TOKENS_PATH", run_dir / "hook_tokens.json"),
                mock.patch.object(hook_bridge, "HOOK_TOKENS_LOCK", run_dir / "hook_tokens.lock"),
            ):
                delta = hook_bridge._compute_token_delta("conv-msvcrt", 400)
                self.assertEqual(delta, 400)
                self.assertEqual(calls, [("lock", FakeMsvcrt.LK_LOCK), ("unlock", FakeMsvcrt.LK_UNLCK)])

    def test_get_toys_nonblocking_single_flight_and_negative_cache(self) -> None:
        self.assertEqual(token_lab_engine.TOY_FEED_ERROR_TTL_S, 900)

        feed_urls = (
            "https://example.invalid/tools/toys/toys-manifest.json",
            "https://example.invalid/tools/toy/toys-manifest.json",
        )
        count_lock = threading.Lock()
        call_count = 0

        def fake_urlopen(req, timeout=0):
            nonlocal call_count
            with count_lock:
                call_count += 1
            url = req.full_url if hasattr(req, "full_url") else str(req)
            time.sleep(0.25)
            raise urllib.error.HTTPError(url, 401, "Unauthorized", {}, None)

        with tempfile.TemporaryDirectory() as td, mock.patch.object(urllib.request, "urlopen", fake_urlopen):
            tmp_path = pathlib.Path(td)
            engine = token_lab_engine.TokenLabEngine(
                gemini_dir=tmp_path / "gemini",
                run_dir=tmp_path / "run",
                toys_dir=APP_DIR / "toys",
                upstream_url="",
                toy_feed_urls=feed_urls,
            )

            t0 = time.monotonic()
            res = engine.get_toys()
            cold_elapsed = time.monotonic() - t0
            self.assertLess(cold_elapsed, 0.05)
            self.assertTrue(res["ok"])
            self.assertEqual(res["source"], "local_fallback")
            self.assertTrue(
                any(
                    t["id"] == "merkaba-chladni"
                    and "merkaba" in t["name"].lower()
                    and "chladni" in t["name"].lower()
                    for t in res["toys"]
                )
            )

            for _ in range(3):
                t_hit = time.monotonic()
                res_hit = engine.get_toys()
                self.assertLess(time.monotonic() - t_hit, 0.05)
                self.assertTrue(res_hit["ok"])
                self.assertEqual(res_hit["source"], "local_fallback")

            first_thread = engine._toy_refresh_thread
            self.assertIsNotNone(first_thread)
            first_thread.join(timeout=2.0)  # type: ignore[union-attr]
            self.assertFalse(engine._toy_refreshing)
            self.assertEqual(call_count, len(feed_urls))

            # Negative cache hit: no new HTTP calls within 900s.
            cached_res = engine.get_toys()
            self.assertTrue(cached_res["ok"])
            self.assertEqual(cached_res["source"], "local_fallback")
            time.sleep(0.05)
            self.assertEqual(call_count, len(feed_urls))

            # Simulate 901s elapsed -> negative cache expires and triggers a fresh flight.
            self.assertIsNotNone(engine._toy_cache)
            ts, payload = engine._toy_cache  # type: ignore[misc]
            engine._toy_cache = (ts - 901.0, payload)
            t_exp = time.monotonic()
            exp_res = engine.get_toys()
            self.assertLess(time.monotonic() - t_exp, 0.05)
            self.assertTrue(exp_res["ok"])

            second_thread = engine._toy_refresh_thread
            self.assertIsNotNone(second_thread)
            second_thread.join(timeout=2.0)  # type: ignore[union-attr]
            self.assertFalse(engine._toy_refreshing)
            self.assertEqual(call_count, len(feed_urls) * 2)

    def test_sfx_manifest_and_check_gate(self) -> None:
        proc = subprocess.run(
            [sys.executable, "tools/prepare-sfx.py", "--out", "app/sfx", "--check"],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(proc.returncode, 0, f"prepare-sfx --check failed: {proc.stderr or proc.stdout}")

        manifest_path = APP_DIR / "sfx" / "manifest.json"
        manifest_text = manifest_path.read_text(encoding="utf-8")
        manifest = json.loads(manifest_text)
        self.assertEqual(manifest["assetCount"], 10)
        assets = manifest.get("assets", {})
        self.assertNotIn("state-complete-lock", assets)
        self.assertFalse((APP_DIR / "sfx" / "state-complete-lock.wav").exists())

        script_text = (REPO_ROOT / "tools" / "prepare-sfx.py").read_text(encoding="utf-8")
        banned = ("cyberpunk", "cyberware", "ui_menu_", "ui_main_menu_")
        for token in banned:
            self.assertNotIn(token, manifest_text.lower(), f"banned token {token!r} in app/sfx/manifest.json")
            self.assertNotIn(token, script_text.lower(), f"banned token {token!r} in tools/prepare-sfx.py")

    def test_server_startup_banner_lists_glance_and_models(self) -> None:
        server_src = (APP_DIR / "server.py").read_text(encoding="utf-8")
        banner_lines = [line for line in server_src.splitlines() if "[project-kestrel] listening on" in line]
        self.assertEqual(len(banner_lines), 1)
        banner = banner_lines[0]
        self.assertIn("/api/glance", banner)
        self.assertIn("/api/models", banner)

    def test_get_quota_local_telemetry_shares_and_decouples_live_state(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp_path = pathlib.Path(td)
            engine = token_lab_engine.TokenLabEngine(
                gemini_dir=tmp_path / "gemini",
                run_dir=tmp_path / "run",
                toys_dir=APP_DIR / "toys",
                upstream_url="",
            )
            fake_usage = {
                "recent_family_totals": {"CARBON": 3000, "NEON": 1000, "HELIUM": 0},
                "model_stats": [],
                "rubric_v2": {"glide_path": {"quota_used_pct": 12.5, "hours_to_reset": 8.0, "mode": "CRUISE"}},
            }
            with mock.patch.object(engine, "get_usage", return_value=fake_usage):
                q = engine.get_quota(live_state={"quota_pct": 97.0})

            self.assertTrue(q["ok"])
            self.assertEqual(q["plan"], "local-telemetry")
            self.assertTrue(q["telemetry_only"])
            self.assertEqual(q["total_tokens_24h"], 4000)
            self.assertEqual(q["pools"][0]["used_pct"], 12.5)
            self.assertEqual(q["pools"][0]["remaining_pct"], 87.5)
            by_id = {g["id"]: g for g in q["groups"]}
            self.assertEqual(by_id["carbon"]["share_pct"], 75.0)
            self.assertEqual(by_id["neon"]["share_pct"], 25.0)
            self.assertEqual(by_id["helium"]["share_pct"], 0.0)


if __name__ == "__main__":
    unittest.main()
