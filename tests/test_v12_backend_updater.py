#!/usr/bin/env python3
"""Hermetic unit & HTTP integration tests for Project Kestrel v1.2 backend & updater."""

from __future__ import annotations

import datetime as dt
import hashlib
import http.client
import io
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
import zipfile
from typing import Any
from unittest import mock

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
APP_DIR = REPO_ROOT / "app"
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

import dyad_prescriptions  # noqa: E402
import server  # noqa: E402
import token_lab_engine  # noqa: E402
import updater  # noqa: E402


class _FakeHTTPResponse:
    """Minimal context-manager HTTP response for stubbing urllib openers."""

    def __init__(self, body: bytes, status: int = 200, url: str = "") -> None:
        self._buf = io.BytesIO(body)
        self.status = status
        self._url = url

    def read(self, n: int = -1) -> bytes:
        return self._buf.read(n)

    def geturl(self) -> str:
        return self._url

    def __enter__(self) -> "_FakeHTTPResponse":
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> bool:
        return False


def _make_conv(
    cid: str,
    *,
    updated_at: str,
    family: str = "HYDROGEN",
    model: str = "gemini-2.5-pro",
    call_count: int = 4,
    total_tokens: int = 50_000,
    peak_context: int = 40_000,
    is_subagent: bool = False,
    calls: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    if calls is None:
        calls = [{"context_tokens": min(peak_context, 40_000)} for _ in range(call_count)]
    return {
        "id": cid,
        "title": f"Conv {cid}",
        "host": "test-host",
        "model": model,
        "family": family,
        "call_count": call_count,
        "total_tokens": total_tokens,
        "peak_context": peak_context,
        "last_context": peak_context,
        "updated_at": updated_at,
        "is_subagent": is_subagent,
        "spark": [peak_context],
        "calls": calls,
    }


def _iso_ago(now: dt.datetime, *, hours: float = 0.0, days: float = 0.0) -> str:
    ts = now - dt.timedelta(days=days, hours=hours)
    return ts.astimezone(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class _FakeServerThread:
    """Runs KestrelHTTPServer on an ephemeral loopback port and tears down cleanly."""

    def __init__(
        self,
        run_dir: pathlib.Path,
        *,
        gemini_dir: pathlib.Path | None = None,
        remote_mode: bool = False,
        pairing_token: str | None = None,
        server_cls: type[server.KestrelHTTPServer] = server.KestrelHTTPServer,
    ) -> None:
        self.run_dir = run_dir
        self.hub = server.EventHub()
        self.engine = token_lab_engine.TokenLabEngine(
            gemini_dir=gemini_dir or (run_dir / "empty_gemini"),
            run_dir=run_dir,
            upstream_url="",
            toy_feed_urls=(),
            host_name="test-kestrel",
        )
        self.httpd = server_cls(
            ("127.0.0.1", 0),
            server.TelemetryHandler,
            self.hub,
            engine=self.engine,
            remote_mode=remote_mode,
            pairing_token=pairing_token,
            run_dir=run_dir,
        )
        self.port = int(self.httpd.server_address[1])
        self.host_header = f"127.0.0.1:{self.port}"
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    def start(self) -> "_FakeServerThread":
        self.thread.start()
        return self

    def request(
        self,
        method: str,
        path: str,
        *,
        body: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> tuple[int, dict[str, Any]]:
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=3.0)
        hdrs = dict(headers or {})
        raw: bytes | None = None
        if body is not None:
            raw = json.dumps(body).encode("utf-8")
            hdrs.setdefault("Content-Type", "application/json")
            hdrs.setdefault("Content-Length", str(len(raw)))
        try:
            conn.request(method, path, body=raw, headers=hdrs)
            resp = conn.getresponse()
            data = json.loads(resp.read().decode("utf-8"))
            return int(resp.status), data
        finally:
            conn.close()

    def stop(self) -> None:
        if self.thread.is_alive():
            self.httpd.shutdown()
            self.thread.join(timeout=3.0)
        self.httpd.server_close()
        self.hub.close()


class TestCohortWindowAndGrade(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="kestrel_v12_cohort_")
        self.run_dir = pathlib.Path(self._tmp.name) / ".run"
        self.gemini_dir = pathlib.Path(self._tmp.name) / "gemini"
        self.run_dir.mkdir(parents=True, exist_ok=True)
        self.gemini_dir.mkdir(parents=True, exist_ok=True)
        self.engine = token_lab_engine.TokenLabEngine(
            gemini_dir=self.gemini_dir,
            run_dir=self.run_dir,
            upstream_url="",
            toy_feed_urls=(),
            host_name="cohort-host",
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_normalize_window_variants_and_fallback(self) -> None:
        self.assertEqual(token_lab_engine.normalize_window("24h"), ("24h", 86400.0))
        self.assertEqual(token_lab_engine.normalize_window("7d"), ("7d", 7 * 86400.0))
        self.assertEqual(token_lab_engine.normalize_window("30d"), ("30d", 30 * 86400.0))
        self.assertEqual(token_lab_engine.normalize_window("all"), ("all", None))
        self.assertEqual(token_lab_engine.normalize_window(1), ("24h", 86400.0))
        self.assertEqual(token_lab_engine.normalize_window(14), ("14d", 14 * 86400.0))
        self.assertEqual(token_lab_engine.normalize_window("invalid-token", default="30d"), ("30d", 30 * 86400.0))
        self.assertEqual(token_lab_engine.normalize_window(None, default="7d"), ("7d", 7 * 86400.0))

    def test_get_usage_window_filters_convs_and_flights_and_drilldown_all_time(self) -> None:
        now = dt.datetime.now(dt.timezone.utc)
        convs = [
            _make_conv("recent-6h", updated_at=_iso_ago(now, hours=6), model="neon"),
            _make_conv("mid-4d", updated_at=_iso_ago(now, days=4), model="hydrogen"),
            _make_conv("old-15d", updated_at=_iso_ago(now, days=15), model="helium"),
            _make_conv("ancient-45d", updated_at=_iso_ago(now, days=45), model="helium"),
        ]
        flights = [
            {"model": "neon", "is_subagent": True, "peak_context": 50_000, "timestamp": _iso_ago(now, hours=2)},
            {"model": "neon", "is_subagent": True, "peak_context": 50_000, "timestamp": _iso_ago(now, days=3)},
            {"model": "helium", "is_subagent": True, "peak_context": 50_000, "timestamp": _iso_ago(now, days=20)},
        ]

        with mock.patch.object(self.engine, "_scan_local_conversations", return_value=(convs, flights)):
            u24 = self.engine.get_usage(window="24h")
            self.assertEqual(u24["window"], "24h")
            self.assertEqual(u24["all_time_conversations"], 4)
            self.assertEqual(u24["total_conversations"], 1)
            self.assertEqual([c["id"] for c in u24["conversations"]], ["recent-6h"])
            self.assertEqual(u24["rubric_v2"]["three_tier"]["neon_shard_flights"], 1)
            self.assertEqual(u24["rubric_v2"]["three_tier"]["helium_leaf_flights"], 0)

            u7 = self.engine.get_usage(window="7d")
            self.assertEqual(u7["window"], "7d")
            self.assertEqual(u7["all_time_conversations"], 4)
            self.assertEqual({c["id"] for c in u7["conversations"]}, {"recent-6h", "mid-4d"})
            self.assertEqual(u7["rubric_v2"]["three_tier"]["neon_shard_flights"], 2)

            u30 = self.engine.get_usage(window="30d")
            self.assertEqual(u30["window"], "30d")
            self.assertEqual(u30["total_conversations"], 3)
            self.assertEqual(u30["rubric_v2"]["three_tier"]["helium_leaf_flights"], 1)

            uall = self.engine.get_usage(window="all")
            self.assertEqual(uall["window"], "all")
            self.assertEqual(uall["all_time_conversations"], 4)
            self.assertEqual(uall["total_conversations"], 4)

            # Historical drilldown must succeed across all-time conversations even under window="24h"
            drill = self.engine.get_usage(conversation_id="ancient-45d", window="24h")
            self.assertTrue(drill["ok"])
            self.assertEqual(drill["conversation"]["id"], "ancient-45d")

    def test_kestrel_grade_windows_days_and_source_tag(self) -> None:
        sample_usage = {
            "rubric_v2": {
                "grade": "A",
                "score": 92,
                "median_t_task": 62_000,
                "s1_rate_pct": 85.0,
                "lean_call_rate_pct": 91.5,
                "glide_path": {"mode": "CRUISE"},
                "anti_cobra_flags": {"THRUST_HOARDING": False},
            }
        }
        cases = [
            ({"window": "24h"}, "24h", 1),
            ({"window": "7d"}, "7d", 7),
            ({"window": "30d"}, "30d", 30),
            ({"window": "all"}, "all", 0),
            ({"window": "14d"}, "14d", 14),
            ({"days": 0}, "all", 0),
            ({"days": 1}, "24h", 1),
            ({"days": 14}, "14d", 14),
        ]
        for kwargs, exp_win, exp_days in cases:
            with self.subTest(kwargs=kwargs):
                res = dyad_prescriptions.kestrel_grade(
                    self.run_dir,
                    live_usage=sample_usage,
                    prefer_live=True,
                    **kwargs,
                )
                self.assertTrue(res["ok"])
                self.assertEqual(res["source"], "live")
                self.assertEqual(res["window"], exp_win)
                self.assertEqual(res["days"], exp_days)
                self.assertIn(f"[live {exp_win}]", res["summary"])

        # Offline path calls engine.get_usage(window=...) and tags [offline <label>]
        seen_windows: list[str] = []

        class _StubEngine:
            def get_usage(self, window: str = "7d") -> dict[str, Any]:
                seen_windows.append(window)
                return sample_usage

        with mock.patch.object(dyad_prescriptions, "_load_token_lab_engine", return_value=_StubEngine()):
            res_off = dyad_prescriptions.kestrel_grade(
                self.run_dir,
                window="30d",
                prefer_live=False,
            )
        self.assertEqual(res_off["source"], "offline")
        self.assertEqual(res_off["window"], "30d")
        self.assertEqual(res_off["days"], 30)
        self.assertEqual(seen_windows, ["30d"])
        self.assertIn("[offline 30d]", res_off["summary"])


class TestRubricV2GlideAndFlags(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="kestrel_v12_rubric_")
        self.engine = token_lab_engine.TokenLabEngine(
            gemini_dir=pathlib.Path(self._tmp.name) / "g",
            run_dir=pathlib.Path(self._tmp.name) / "r",
            upstream_url="",
            toy_feed_urls=(),
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_delta_g_clamping_and_glide_modes(self) -> None:
        # 00:00 UTC -> target_burn_pct = 0.0; 5M+ tokens -> quota_used_pct = 100.0 -> delta_g = +1.0, CONSERVE
        midnight = dt.datetime(2026, 6, 1, 0, 0, tzinfo=dt.timezone.utc)
        c_hot = _make_conv("hot", updated_at=_iso_ago(midnight, hours=1), total_tokens=9_000_000, call_count=5)
        r_conserve = self.engine._compute_rubric_v2([c_hot], [], now_dt=midnight)
        gp_con = r_conserve["glide_path"]
        self.assertEqual(gp_con["mode"], "CONSERVE")
        self.assertEqual(gp_con["delta_g"], 1.0)
        self.assertGreaterEqual(gp_con["delta_g"], -1.0)
        self.assertLessEqual(gp_con["delta_g"], 1.0)

        # 23:30 UTC -> hours_to_reset = 0.5, target_burn_pct = 97.9; low burn -> AFTERBURNER, delta_g in [-1, 0)
        late = dt.datetime(2026, 6, 1, 23, 30, tzinfo=dt.timezone.utc)
        c_cold = _make_conv("cold", updated_at=_iso_ago(late, hours=1), total_tokens=100_000, call_count=5)
        r_after = self.engine._compute_rubric_v2([c_cold], [], now_dt=late)
        gp_aft = r_after["glide_path"]
        self.assertEqual(gp_aft["mode"], "AFTERBURNER")
        self.assertLess(gp_aft["delta_g"], -0.15)
        self.assertGreaterEqual(gp_aft["delta_g"], -1.0)
        self.assertLessEqual(gp_aft["delta_g"], 1.0)

        # 12:00 UTC -> target_burn_pct = 50.0; 2.5M tokens -> quota_used_pct = 50.0 -> delta_g = 0.0, CRUISE
        noon = dt.datetime(2026, 6, 1, 12, 0, tzinfo=dt.timezone.utc)
        c_mid = _make_conv("mid", updated_at=_iso_ago(noon, hours=1), total_tokens=2_500_000, call_count=5)
        r_cruise = self.engine._compute_rubric_v2([c_mid], [], now_dt=noon)
        gp_cru = r_cruise["glide_path"]
        self.assertEqual(gp_cru["mode"], "CRUISE")
        self.assertEqual(gp_cru["delta_g"], 0.0)

    def test_thrust_hoarding_conditions(self) -> None:
        late = dt.datetime(2026, 6, 1, 20, 0, tzinfo=dt.timezone.utc)  # hours_to_reset = 4.0 <= 6.0

        # 100% burn -> False
        c_full = _make_conv("full", updated_at=_iso_ago(late, hours=1), total_tokens=5_000_000, call_count=15)
        self.assertFalse(
            self.engine._compute_rubric_v2([c_full], [], now_dt=late)["anti_cobra_flags"]["THRUST_HOARDING"]
        )

        # Final quarter + delta_g < -0.25 + quota < 50% + total_calls >= 10 + 0 subagents -> True
        c_hoard = _make_conv("hoard", updated_at=_iso_ago(late, hours=1), total_tokens=500_000, call_count=12)
        self.assertTrue(
            self.engine._compute_rubric_v2([c_hoard], [], now_dt=late)["anti_cobra_flags"]["THRUST_HOARDING"]
        )

        # With subagent conversation -> False
        c_sub = _make_conv("sub", updated_at=_iso_ago(late, hours=1), total_tokens=100_000, call_count=2, is_subagent=True)
        self.assertFalse(
            self.engine._compute_rubric_v2([c_hoard, c_sub], [], now_dt=late)["anti_cobra_flags"]["THRUST_HOARDING"]
        )

        # With NEON shard flight -> False
        neon_flight = [{"model": "neon", "is_subagent": True, "peak_context": 40_000}]
        self.assertFalse(
            self.engine._compute_rubric_v2([c_hoard], neon_flight, now_dt=late)["anti_cobra_flags"]["THRUST_HOARDING"]
        )

    def test_zero_subagent_and_nonzero_depth2_pct(self) -> None:
        now = dt.datetime(2026, 6, 1, 12, 0, tzinfo=dt.timezone.utc)

        # 0 subagents, lock_breaches_total > 0 -> 0.0
        c_breach = _make_conv(
            "breach",
            updated_at=_iso_ago(now, hours=1),
            family="HYDROGEN",
            peak_context=150_000,
            call_count=2,
            is_subagent=False,
        )
        r_breach = self.engine._compute_rubric_v2([c_breach], [], now_dt=now)
        self.assertGreater(r_breach["lock_breaches_total"], 0)
        self.assertEqual(r_breach["three_tier"]["depth2_compliant_pct"], 0.0)

        # 0 subagents, lock_breaches_total == 0 -> 100.0
        c_clean = _make_conv(
            "clean",
            updated_at=_iso_ago(now, hours=1),
            family="HYDROGEN",
            peak_context=60_000,
            call_count=2,
            is_subagent=False,
        )
        r_clean = self.engine._compute_rubric_v2([c_clean], [], now_dt=now)
        self.assertEqual(r_clean["lock_breaches_total"], 0)
        self.assertEqual(r_clean["three_tier"]["depth2_compliant_pct"], 100.0)

        # 4 subagents, 3 compliant (<=110k) and 1 over (>110k) -> 75.0
        subs = [
            _make_conv(f"s{i}", updated_at=_iso_ago(now, hours=1), family="HELIUM", peak_context=80_000, is_subagent=True)
            for i in range(3)
        ] + [
            _make_conv("s_over", updated_at=_iso_ago(now, hours=1), family="HELIUM", peak_context=125_000, is_subagent=True)
        ]
        r_ratio = self.engine._compute_rubric_v2(subs, [], now_dt=now)
        self.assertEqual(r_ratio["three_tier"]["depth2_compliant_pct"], 75.0)


class TestUpdaterAndRunDir(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="kestrel_v12_updater_")
        self.root = pathlib.Path(self._tmp.name)
        self.run_dir = self.root / ".run"
        self.app_dir = self.root / "app_portable"
        self.run_dir.mkdir(parents=True, exist_ok=True)
        self.app_dir.mkdir(parents=True, exist_ok=True)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_version_constants_and_semver_helpers(self) -> None:
        self.assertEqual(updater.APP_VERSION, "1.2.0")
        self.assertEqual(updater.GITHUB_REPO, "Smartpanda/project-kestrel")
        self.assertEqual(updater.parse_semver("v1.2.0"), (1, 2, 0))
        self.assertEqual(updater.parse_semver("1.3.0-rc.1+build.4"), (1, 3, 0))
        self.assertIsNone(updater.parse_semver("not-a-version"))
        self.assertTrue(updater.is_newer_version("v1.2.1", "1.2.0"))
        self.assertTrue(updater.is_newer_version("2.0.0", "1.9.9"))
        self.assertFalse(updater.is_newer_version("v1.2.0", "1.2.0"))
        self.assertFalse(updater.is_newer_version("1.1.9", "1.2.0"))

    def test_check_for_update_cache_ttl_and_force_refresh(self) -> None:
        calls: list[str] = []

        def fake_opener(req: Any, timeout: float = 1.0) -> _FakeHTTPResponse:
            calls.append(req.full_url)
            payload = {
                "tag_name": "v1.3.0",
                "html_url": "https://github.com/Smartpanda/project-kestrel/releases/tag/v1.3.0",
                "published_at": "2026-12-26T00:00:00Z",
                "assets": [
                    {
                        "name": "kestrel-portable.zip",
                        "browser_download_url": "https://github.com/Smartpanda/project-kestrel/releases/download/v1.3.0/kestrel-portable.zip",
                    },
                    {
                        "name": "SHA256SUMS.txt",
                        "browser_download_url": "https://github.com/Smartpanda/project-kestrel/releases/download/v1.3.0/SHA256SUMS.txt",
                    },
                ],
            }
            return _FakeHTTPResponse(json.dumps(payload).encode("utf-8"))

        first = updater.check_for_update(
            self.run_dir, opener=fake_opener, env={}, app_dir=self.app_dir, frozen=False
        )
        self.assertTrue(first["ok"])
        self.assertTrue(first["update_available"])
        self.assertFalse(first["cached"])
        self.assertEqual(len(calls), 1)
        self.assertTrue((self.run_dir / "update_check.json").is_file())

        # Within 6h TTL -> cache hit avoids opener
        second = updater.check_for_update(
            self.run_dir, opener=fake_opener, env={}, app_dir=self.app_dir, frozen=False
        )
        self.assertTrue(second["cached"])
        self.assertEqual(second["latest_version"], "1.3.0")
        self.assertEqual(len(calls), 1)

        # force=True bypasses cache
        third = updater.check_for_update(
            self.run_dir, force=True, opener=fake_opener, env={}, app_dir=self.app_dir, frozen=False
        )
        self.assertFalse(third["cached"])
        self.assertEqual(len(calls), 2)

    def test_no_update_check_env_disables_network(self) -> None:
        opener = mock.Mock(side_effect=AssertionError("opener must not be called"))
        res = updater.check_for_update(
            self.run_dir,
            opener=opener,
            env={"KESTREL_NO_UPDATE_CHECK": "1"},
            app_dir=self.app_dir,
            frozen=False,
        )
        self.assertTrue(res["ok"])
        self.assertTrue(res["disabled"])
        self.assertFalse(res["update_available"])
        opener.assert_not_called()

    def test_sha256_manifest_and_apply_mismatch_rejection(self) -> None:
        zip_bytes = self._build_zip({"hello.txt": b"v1.3 payload"})
        good_hash = _sha256_bytes(zip_bytes)
        bad_hash = "0" * 64

        f = self.root / "kestrel-portable.zip"
        f.write_bytes(zip_bytes)

        ok, exp, act = updater.verify_sha256_manifest(
            f"{good_hash}  kestrel-portable.zip\n", "kestrel-portable.zip", f
        )
        self.assertTrue(ok)
        self.assertEqual(exp, good_hash)
        self.assertEqual(act, good_hash)

        ok_bad, exp_bad, act_bad = updater.verify_sha256_manifest(
            f"{bad_hash}  kestrel-portable.zip\n", "kestrel-portable.zip", f
        )
        self.assertFalse(ok_bad)
        self.assertEqual(exp_bad, bad_hash)
        self.assertEqual(act_bad, good_hash)

        # Live file must remain untouched on checksum mismatch in apply_update
        live_file = self.app_dir / "hello.txt"
        live_file.write_text("original", encoding="utf-8")
        opener = self._release_opener(zip_bytes, f"{bad_hash}  kestrel-portable.zip\n")
        res = updater.apply_update(
            self.run_dir, opener=opener, env={}, app_dir=self.app_dir, frozen=False
        )
        self.assertFalse(res["ok"])
        self.assertEqual(res["status"], "checksum_mismatch")
        self.assertEqual(live_file.read_text(encoding="utf-8"), "original")

    def test_zip_slip_rejected_in_safe_extract_and_apply(self) -> None:
        for bad_name in ("../escape.txt", "/etc/passwd_fake", "dir/../../escape2.txt"):
            with self.subTest(bad_name=bad_name):
                zip_bytes = self._build_zip({bad_name: b"evil"})
                zip_path = self.root / "bad.zip"
                zip_path.write_bytes(zip_bytes)
                extract_dest = self.root / "extract_out"
                with self.assertRaises(ValueError):
                    updater.safe_extract_zip(zip_path, extract_dest)

                good_hash = _sha256_bytes(zip_bytes)
                opener = self._release_opener(zip_bytes, f"{good_hash}  kestrel-portable.zip\n")
                res = updater.apply_update(
                    self.run_dir, opener=opener, env={}, app_dir=self.app_dir, frozen=False
                )
                self.assertFalse(res["ok"])
                self.assertEqual(res["status"], "invalid_archive")
                self.assertFalse((self.root / "escape.txt").exists())

    def test_dirty_git_refuses_update_without_mutation(self) -> None:
        repo = self.root / "git_repo"
        repo.mkdir()
        subprocess.run(["git", "init", "-b", "main"], cwd=repo, check=True, capture_output=True)
        subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repo, check=True, capture_output=True)
        subprocess.run(["git", "config", "user.name", "Test"], cwd=repo, check=True, capture_output=True)
        tracked = repo / "app.txt"
        tracked.write_text("clean\n", encoding="utf-8")
        subprocess.run(["git", "add", "app.txt"], cwd=repo, check=True, capture_output=True)
        subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, capture_output=True)
        tracked.write_text("dirty\n", encoding="utf-8")

        opener = mock.Mock(side_effect=AssertionError("opener must not be called when git is dirty"))
        res = updater.apply_update(
            self.run_dir, opener=opener, env={}, app_dir=repo, frozen=False
        )
        self.assertFalse(res["ok"])
        self.assertEqual(res["status"], "blocked_dirty_git")
        self.assertTrue(res["git_dirty"])
        self.assertEqual(tracked.read_text(encoding="utf-8"), "dirty\n")
        opener.assert_not_called()

    def test_swap_and_verify_binary_rollback_and_success(self) -> None:
        live = self.root / "kestrel.exe"
        new_bad = self.root / "kestrel_bad.exe"
        live.write_bytes(b"OLD_BIN_BYTES")
        new_bad.write_bytes(b"NEW_BAD_BYTES")

        fake_proc = mock.Mock()
        fake_proc.poll.return_value = None
        fake_proc.pid = 4242

        res_fail = updater.swap_and_verify_binary(
            live,
            new_bad,
            health_url="http://127.0.0.1:1/health",
            launch_fn=lambda path, args: fake_proc,
            health_check_fn=lambda url: False,
            health_timeout_s=0.06,
            poll_interval_s=0.02,
        )
        self.assertFalse(res_fail["ok"])
        self.assertEqual(res_fail["status"], "health_check_failed")
        self.assertTrue(res_fail["rolled_back"])
        self.assertEqual(live.read_bytes(), b"OLD_BIN_BYTES")
        fake_proc.terminate.assert_called_once()

        new_good = self.root / "kestrel_good.exe"
        new_good.write_bytes(b"NEW_GOOD_BYTES")
        res_ok = updater.swap_and_verify_binary(
            live,
            new_good,
            health_url="http://127.0.0.1:1/health",
            launch_fn=lambda path, args: fake_proc,
            health_check_fn=lambda url: True,
            health_timeout_s=0.2,
            poll_interval_s=0.02,
        )
        self.assertTrue(res_ok["ok"])
        self.assertEqual(res_ok["status"], "swapped")
        self.assertFalse(res_ok["rolled_back"])
        self.assertEqual(live.read_bytes(), b"NEW_GOOD_BYTES")
        self.assertEqual(live.with_name("kestrel.exe.old").read_bytes(), b"OLD_BIN_BYTES")

    def test_server_default_run_dir_env_and_program_files_fallback(self) -> None:
        override = self.root / "env_run"
        with mock.patch.dict(os.environ, {"KESTREL_RUN_DIR": str(override)}, clear=False):
            self.assertEqual(server._default_run_dir(), override)

        pf_dir = self.root / "Program Files"
        exe_path = pf_dir / "ProjectKestrel" / "kestrel.exe"
        exe_path.parent.mkdir(parents=True, exist_ok=True)
        local_app_data = self.root / "LocalAppData"
        clean_env = {
            k: v
            for k, v in os.environ.items()
            if k not in ("KESTREL_RUN_DIR", "ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA")
        }
        clean_env["ProgramFiles"] = str(pf_dir)
        clean_env["LOCALAPPDATA"] = str(local_app_data)
        with (
            mock.patch.dict(os.environ, clean_env, clear=True),
            mock.patch.object(sys, "frozen", True, create=True),
            mock.patch.object(sys, "executable", str(exe_path)),
        ):
            self.assertEqual(
                server._default_run_dir(),
                local_app_data / "ProjectKestrel" / ".run",
            )

    @staticmethod
    def _build_zip(files: dict[str, bytes]) -> bytes:
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for name, data in files.items():
                zf.writestr(name, data)
        return buf.getvalue()

    @staticmethod
    def _release_opener(zip_bytes: bytes, manifest_text: str):
        release = {
            "tag_name": "v1.3.0",
            "html_url": "https://github.com/Smartpanda/project-kestrel/releases/tag/v1.3.0",
            "assets": [
                {
                    "name": "kestrel-portable.zip",
                    "browser_download_url": "https://github.com/Smartpanda/project-kestrel/releases/download/v1.3.0/kestrel-portable.zip",
                },
                {
                    "name": "SHA256SUMS.txt",
                    "browser_download_url": "https://github.com/Smartpanda/project-kestrel/releases/download/v1.3.0/SHA256SUMS.txt",
                },
            ],
        }

        def _opener(req: Any, timeout: float = 1.0) -> _FakeHTTPResponse:
            url = req.full_url
            if url.endswith("/releases/latest"):
                return _FakeHTTPResponse(json.dumps(release).encode("utf-8"), url=url)
            if url.endswith("SHA256SUMS.txt"):
                return _FakeHTTPResponse(manifest_text.encode("utf-8"), url=url)
            if url.endswith("kestrel-portable.zip"):
                return _FakeHTTPResponse(zip_bytes, url=url)
            raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)

        return _opener


class TestServerV12HTTP(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="kestrel_v12_http_")
        self.run_dir = pathlib.Path(self._tmp.name) / ".run"
        self.run_dir.mkdir(parents=True, exist_ok=True)
        self._env_patch = mock.patch.dict(os.environ, {"KESTREL_NO_UPDATE_CHECK": "1"}, clear=False)
        self._env_patch.start()

    def tearDown(self) -> None:
        self._env_patch.stop()
        self._tmp.cleanup()

    def test_health_version_pid_lifecycle_and_api_usage_and_update(self) -> None:
        srv = _FakeServerThread(self.run_dir).start()
        try:
            pid_path = srv.httpd.write_pid_file()
            self.assertTrue(pid_path.is_file())
            self.assertEqual(pid_path, self.run_dir / "server.pid")

            status, health = srv.request("GET", "/health")
            self.assertEqual(status, 200)
            self.assertEqual(health.get("version"), "1.2.0")

            now = dt.datetime.now(dt.timezone.utc)
            convs = [
                _make_conv("now-conv", updated_at=_iso_ago(now, hours=2)),
                _make_conv("old-conv", updated_at=_iso_ago(now, days=12)),
            ]
            with mock.patch.object(srv.engine, "_scan_local_conversations", return_value=(convs, [])):
                s24, u24 = srv.request("GET", "/api/usage?window=24h")
                self.assertEqual(s24, 200)
                self.assertEqual(u24["window"], "24h")
                self.assertEqual(u24["all_time_conversations"], 2)
                self.assertEqual(u24["total_conversations"], 1)

                sall, uall = srv.request("GET", "/api/usage?window=all")
                self.assertEqual(sall, 200)
                self.assertEqual(uall["window"], "all")
                self.assertEqual(uall["total_conversations"], 2)

                sdrill, drill = srv.request("GET", "/api/usage?window=24h&conversation=old-conv")
                self.assertEqual(sdrill, 200)
                self.assertTrue(drill["ok"])
                self.assertEqual(drill["conversation"]["id"], "old-conv")

            supd, upd = srv.request("GET", "/api/update")
            self.assertEqual(supd, 200)
            self.assertTrue(upd["disabled"])
            self.assertFalse(upd["update_available"])
        finally:
            srv.stop()

        self.assertFalse((self.run_dir / "server.pid").exists())

    def test_post_update_security_and_status_codes(self) -> None:
        token = "test-pairing-token-123"
        srv = _FakeServerThread(self.run_dir, pairing_token=token).start()
        same_origin = f"http://{srv.host_header}"
        try:
            # Forwarded headers rejected with 403 even with valid Bearer token
            for hdr in ("X-Forwarded-For", "CF-Connecting-IP"):
                with self.subTest(hdr=hdr):
                    st, _ = srv.request(
                        "POST",
                        "/api/update",
                        body={"action": "check"},
                        headers={
                            "Origin": same_origin,
                            "Authorization": f"Bearer {token}",
                            hdr: "203.0.113.10",
                        },
                    )
                    self.assertEqual(st, 403)

            # Cross-origin rejected with 403
            st_cors, _ = srv.request(
                "POST",
                "/api/update",
                body={"action": "check"},
                headers={"Origin": "https://evil.example"},
            )
            self.assertEqual(st_cors, 403)

            # 409 on blocked_dirty_git
            with mock.patch.object(
                updater,
                "apply_update",
                return_value={"ok": False, "status": "blocked_dirty_git", "git_dirty": True},
            ):
                st_dirty, dirty = srv.request(
                    "POST",
                    "/api/update",
                    body={"action": "apply"},
                    headers={"Origin": same_origin},
                )
            self.assertEqual(st_dirty, 409)
            self.assertEqual(dirty["status"], "blocked_dirty_git")

            # 422 on checksum_mismatch
            with mock.patch.object(
                updater,
                "apply_update",
                return_value={"ok": False, "status": "checksum_mismatch"},
            ):
                st_sum, body_sum = srv.request(
                    "POST",
                    "/api/update",
                    body={"action": "apply"},
                    headers={"Origin": same_origin},
                )
            self.assertEqual(st_sum, 422)
            self.assertEqual(body_sum["status"], "checksum_mismatch")

            # 200 on {"action": "check"}
            st_chk, chk = srv.request(
                "POST",
                "/api/update",
                body={"action": "check"},
                headers={"Origin": same_origin},
            )
            self.assertEqual(st_chk, 200)
            self.assertTrue(chk["disabled"])
        finally:
            srv.stop()

    def test_post_update_non_loopback_peer_and_remote_mode_auth(self) -> None:
        token = "remote-secret-token"

        # Non-loopback peer IP rejected with 403 even with valid Bearer token
        class _SpoofedPeerServer(server.KestrelHTTPServer):
            def finish_request(self, request: Any, client_address: Any) -> None:
                super().finish_request(request, ("203.0.113.42", client_address[1]))

        srv_peer = _FakeServerThread(
            self.run_dir, pairing_token=token, server_cls=_SpoofedPeerServer
        ).start()
        try:
            st_peer, _ = srv_peer.request(
                "POST",
                "/api/update",
                body={"action": "check"},
                headers={
                    "Origin": f"http://{srv_peer.host_header}",
                    "Authorization": f"Bearer {token}",
                },
            )
            self.assertEqual(st_peer, 403)
        finally:
            srv_peer.stop()

        # Remote mode without token -> 401
        srv_remote = _FakeServerThread(
            self.run_dir, remote_mode=True, pairing_token=token
        ).start()
        try:
            st_401, _ = srv_remote.request(
                "POST",
                "/api/update",
                body={"action": "check"},
                headers={"Origin": f"http://{srv_remote.host_header}"},
            )
            self.assertEqual(st_401, 401)
        finally:
            srv_remote.stop()

    def test_post_shutdown_forwarded_403_and_valid_stops_server(self) -> None:
        srv = _FakeServerThread(self.run_dir).start()
        same_origin = f"http://{srv.host_header}"
        try:
            st_fwd, _ = srv.request(
                "POST",
                "/api/shutdown",
                body={},
                headers={
                    "Origin": same_origin,
                    "X-Forwarded-For": "198.51.100.5",
                },
            )
            self.assertEqual(st_fwd, 403)
            self.assertTrue(srv.thread.is_alive())

            st_ok, body = srv.request(
                "POST",
                "/api/shutdown",
                body={},
                headers={"Origin": same_origin},
            )
            self.assertEqual(st_ok, 200)
            self.assertEqual(body, {"ok": True, "stopping": True})
            srv.thread.join(timeout=3.0)
            self.assertFalse(srv.thread.is_alive())
        finally:
            srv.stop()


class TestV12AdversarialBoundaries(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="kestrel_v12_adv_")
        self.root = pathlib.Path(self._tmp.name)
        self.run_dir = self.root / ".run"
        self.app_dir = self.root / "app_portable"
        self.run_dir.mkdir(parents=True, exist_ok=True)
        self.app_dir.mkdir(parents=True, exist_ok=True)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_redirect_guard_blocks_untrusted_and_http_before_second_hop(self) -> None:
        import urllib.request

        handler = updater._SafeHttpsRedirectHandler()
        orig_req = urllib.request.Request("https://api.github.com/repos/Smartpanda/project-kestrel/releases/latest")
        for bad_target in (
            "http://objects.githubusercontent.com/pkg.zip",
            "https://evil.example.com/pkg.zip",
            "https://user:pass@github.com/pkg.zip",
            "file:///etc/passwd",
        ):
            with self.subTest(bad_target=bad_target):
                with self.assertRaises(ValueError):
                    handler.redirect_request(orig_req, None, 302, "Found", {}, bad_target)

        # End-to-end opener test: 302 response must raise BEFORE firing any request to the redirect target.
        class _RedirectResp:
            def __init__(self, location: str, url: str) -> None:
                self.status = 302
                self.code = 302
                self.msg = "Found"
                self.url = url
                self.headers = http.client.HTTPMessage()
                self.headers["Location"] = location
                self._buf = io.BytesIO(b"")

            def read(self, n: int = -1) -> bytes:
                return self._buf.read(n)

            def geturl(self) -> str:
                return self.url

            def info(self) -> http.client.HTTPMessage:
                return self.headers

            def close(self) -> None:
                pass

        for redirect_target in (
            "https://evil.example.com/payload.zip",
            "http://objects.githubusercontent.com/pkg.zip",
        ):
            called_urls: list[str] = []

            class _StubHttpsHandler(urllib.request.HTTPSHandler):
                def https_open(self, req: urllib.request.Request) -> Any:
                    called_urls.append(req.full_url)
                    if req.full_url.startswith("https://api.github.com/"):
                        return _RedirectResp(redirect_target, req.full_url)
                    raise AssertionError(f"Second HTTPS hop must never fire: {req.full_url}")

            class _StubHttpHandler(urllib.request.HTTPHandler):
                def http_open(self, req: urllib.request.Request) -> Any:
                    called_urls.append(req.full_url)
                    raise AssertionError(f"HTTP downgrade hop must never fire: {req.full_url}")

            # Subclassing HTTPSHandler/HTTPHandler replaces the default handlers in build_opener
            # so HTTPErrorProcessor -> _SafeHttpsRedirectHandler runs completely offline.
            safe_opener = urllib.request.build_opener(
                _StubHttpsHandler(),
                _StubHttpHandler(),
                updater._SafeHttpsRedirectHandler(),
            )
            start_url = "https://api.github.com/repos/Smartpanda/project-kestrel/releases/latest"
            with self.subTest(opener_redirect=redirect_target):
                with self.assertRaises(ValueError):
                    safe_opener.open(start_url)
                self.assertEqual(called_urls, [start_url])

    def test_zip_bomb_cap_and_stage_cleanup_on_failure(self) -> None:
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("big.bin", b"A" * 1024 * 64)
        zip_path = self.root / "bomb.zip"
        zip_path.write_bytes(buf.getvalue())

        with self.assertRaises(ValueError) as ctx:
            updater.safe_extract_zip(zip_path, self.root / "out_bytes", max_total_bytes=4096)
        self.assertIn("extracted limit", str(ctx.exception))

        # Entry-count cap
        buf_entries = io.BytesIO()
        with zipfile.ZipFile(buf_entries, "w", compression=zipfile.ZIP_STORED) as zf:
            for i in range(6):
                zf.writestr(f"f{i}.txt", b"x")
        entries_zip = self.root / "many.zip"
        entries_zip.write_bytes(buf_entries.getvalue())
        with self.assertRaises(ValueError) as ctx2:
            updater.safe_extract_zip(entries_zip, self.root / "out_entries", max_entries=4)
        self.assertIn("entry limit", str(ctx2.exception))

        # apply_update cleans up stage_dir on checksum mismatch and zip-bomb failure
        bad_zip_bytes = buf.getvalue()
        good_hash = _sha256_bytes(bad_zip_bytes)
        bad_hash = "f" * 64
        opener_bad_sum = TestUpdaterAndRunDir._release_opener(
            bad_zip_bytes, f"{bad_hash}  kestrel-portable.zip\n"
        )
        res_sum = updater.apply_update(
            self.run_dir, opener=opener_bad_sum, env={}, app_dir=self.app_dir, frozen=False
        )
        self.assertFalse(res_sum["ok"])
        self.assertEqual(res_sum["status"], "checksum_mismatch")
        self.assertFalse((self.run_dir / "update-stage" / "v1.3.0").exists())

        opener_bomb = TestUpdaterAndRunDir._release_opener(
            bad_zip_bytes, f"{good_hash}  kestrel-portable.zip\n"
        )
        with mock.patch.object(updater, "MAX_EXTRACT_TOTAL_BYTES", 4096):
            res_bomb = updater.apply_update(
                self.run_dir, opener=opener_bomb, env={}, app_dir=self.app_dir, frozen=False
            )
        self.assertFalse(res_bomb["ok"])
        self.assertEqual(res_bomb["status"], "invalid_archive")
        self.assertFalse((self.run_dir / "update-stage" / "v1.3.0").exists())

    def test_concurrent_apply_lock_busy_and_http_409_and_stale_reclaim(self) -> None:
        # 1) Module thread lock held -> immediate status == "busy"
        lock = threading.Lock()
        lock.acquire()
        try:
            res_busy = updater.apply_update(
                self.run_dir,
                env={"KESTREL_NO_UPDATE_CHECK": "1"},
                app_dir=self.app_dir,
                frozen=False,
                _thread_lock=lock,
            )
        finally:
            lock.release()
        self.assertFalse(res_busy["ok"])
        self.assertEqual(res_busy["status"], "busy")

        # 2) Fresh lock file owned by current live PID -> busy
        lock_file = self.run_dir / updater.UPDATE_LOCK_FILENAME
        lock_file.write_text(json.dumps({"pid": os.getpid(), "ts": dt.datetime.now(dt.timezone.utc).timestamp()}), encoding="utf-8")
        res_file_busy = updater.apply_update(
            self.run_dir,
            env={"KESTREL_NO_UPDATE_CHECK": "1"},
            app_dir=self.app_dir,
            frozen=False,
        )
        self.assertEqual(res_file_busy["status"], "busy")

        # 3) Stale lock file (>600s old) -> reclaimed and proceeds
        lock_file.write_text(json.dumps({"pid": os.getpid(), "ts": 1.0}), encoding="utf-8")
        res_reclaimed = updater.apply_update(
            self.run_dir,
            env={"KESTREL_NO_UPDATE_CHECK": "1"},
            app_dir=self.app_dir,
            frozen=False,
        )
        self.assertEqual(res_reclaimed["status"], "disabled")
        self.assertFalse(lock_file.exists())

        # 4) HTTP POST /api/update maps status == "busy" to 409
        with mock.patch.dict(os.environ, {"KESTREL_NO_UPDATE_CHECK": "1"}, clear=False):
            srv = _FakeServerThread(self.run_dir).start()
            try:
                with mock.patch.object(
                    updater,
                    "apply_update",
                    return_value={"ok": False, "status": "busy", "error": "An update is already in progress."},
                ):
                    st, body = srv.request(
                        "POST",
                        "/api/update",
                        body={"action": "apply"},
                        headers={"Origin": f"http://{srv.host_header}"},
                    )
                self.assertEqual(st, 409)
                self.assertEqual(body["status"], "busy")
            finally:
                srv.stop()

    def test_corrupt_update_cache_and_server_pid_quarantined_fail_open(self) -> None:
        cache_path = self.run_dir / updater.CACHE_FILENAME
        cache_path.write_text("{not-valid-json", encoding="utf-8")

        def fake_opener(req: Any, timeout: float = 1.0) -> _FakeHTTPResponse:
            payload = {
                "tag_name": "v1.2.0",
                "html_url": "https://github.com/Smartpanda/project-kestrel/releases/tag/v1.2.0",
                "assets": [],
            }
            return _FakeHTTPResponse(json.dumps(payload).encode("utf-8"))

        res = updater.check_for_update(
            self.run_dir, force=False, opener=fake_opener, env={}, app_dir=self.app_dir, frozen=False
        )
        self.assertTrue(res["ok"])
        self.assertFalse(res["cached"])
        corrupt_cache = self.run_dir / f"{updater.CACHE_FILENAME}.corrupt"
        self.assertTrue(corrupt_cache.is_file())
        self.assertEqual(corrupt_cache.read_text(encoding="utf-8"), "{not-valid-json")
        self.assertTrue(cache_path.is_file())

        # Corrupt server.pid quarantined cleanly on _remove_pid_file
        pid_path = self.run_dir / "server.pid"
        pid_path.write_text("not-json-at-all", encoding="utf-8")
        server._remove_pid_file(pid_path, expected_pid=os.getpid())
        self.assertFalse(pid_path.exists())
        self.assertTrue((self.run_dir / "server.pid.corrupt").is_file())

    def test_early_403_and_413_drain_body_without_reset_and_keep_alive(self) -> None:
        with mock.patch.dict(os.environ, {"KESTREL_NO_UPDATE_CHECK": "1"}, clear=False):
            srv = _FakeServerThread(self.run_dir).start()
            try:
                conn = http.client.HTTPConnection("127.0.0.1", srv.port, timeout=3.0)
                try:
                    # Send 403 early-rejected POST with unread body, then follow with GET /health on SAME socket.
                    body_403 = json.dumps({"action": "check", "pad": "x" * 2048}).encode("utf-8")
                    conn.request(
                        "POST",
                        "/api/update",
                        body=body_403,
                        headers={
                            "Origin": "https://evil.example",
                            "Content-Type": "application/json",
                            "Content-Length": str(len(body_403)),
                        },
                    )
                    r1 = conn.getresponse()
                    r1.read()
                    self.assertEqual(r1.status, 403)

                    conn.request("GET", "/health")
                    r2 = conn.getresponse()
                    health = json.loads(r2.read().decode("utf-8"))
                    self.assertEqual(r2.status, 200)
                    self.assertTrue(health["ok"])
                finally:
                    conn.close()

                # Oversized 413 POST must return clean 413 JSON with no BrokenPipeError/ConnectionResetError.
                conn2 = http.client.HTTPConnection("127.0.0.1", srv.port, timeout=3.0)
                try:
                    oversized = b'{"x":"' + (b"a" * (server.MAX_BODY_BYTES + 128)) + b'"}'
                    conn2.request(
                        "POST",
                        "/api/update",
                        body=oversized,
                        headers={
                            "Origin": f"http://{srv.host_header}",
                            "Content-Type": "application/json",
                            "Content-Length": str(len(oversized)),
                        },
                    )
                    r3 = conn2.getresponse()
                    data3 = json.loads(r3.read().decode("utf-8"))
                    self.assertEqual(r3.status, 413)
                    self.assertFalse(data3["ok"])
                finally:
                    conn2.close()
            finally:
                srv.stop()

    def test_windows_swap_helper_exact_pid_quoting_and_rollback_wait_order(self) -> None:
        stage = self.root / "stage"
        stage.mkdir()
        live = self.root / "Project Kestrel.exe"
        new = stage / "Project Kestrel.exe"
        helper = updater._write_windows_swap_helper(stage, live, new, 123)
        text = helper.read_text(encoding="utf-8")
        self.assertIn(f'set "LIVE={live}"', text)
        self.assertIn(f'set "NEW={new}"', text)
        self.assertIn('tasklist /FI "PID eq 123" /FO CSV /NH | findstr /I /C:"\\"123\\"" >nul', text)
        self.assertNotIn('find "123"', text)

        # Verify exact substring does NOT match PID 1234 CSV row
        needle = '"123"'
        self.assertIn(needle, '"Project Kestrel.exe","123","Console","1","10,000 K"')
        self.assertNotIn(needle, '"Project Kestrel.exe","1234","Console","1","10,000 K"')

        # Unsafe path characters rejected
        for bad in ('bad"name.exe', "bad%VAR%.exe", "bad\nname.exe"):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    updater._write_windows_swap_helper(stage, self.root / bad, new, 123)

        # Verify proc.terminate() and proc.wait() execute strictly BEFORE os.replace(backup, live)
        live.write_bytes(b"OLD")
        new_bad = self.root / "new_bad.exe"
        new_bad.write_bytes(b"NEW")
        order: list[str] = []

        class _OrderedProc:
            pid = 999

            def poll(self) -> None:
                return None

            def terminate(self) -> None:
                order.append("terminate")

            def wait(self, timeout: float | None = None) -> int:
                order.append("wait")
                return 0

            def kill(self) -> None:
                order.append("kill")

        real_replace = os.replace

        def tracked_replace(src: Any, dst: Any) -> None:
            if str(src).endswith(".old"):
                order.append("replace")
            real_replace(src, dst)

        with mock.patch("os.replace", side_effect=tracked_replace):
            res = updater.swap_and_verify_binary(
                live,
                new_bad,
                health_url="http://127.0.0.1:1/health",
                launch_fn=lambda path, args: _OrderedProc(),
                health_check_fn=lambda url: False,
                health_timeout_s=0.05,
                poll_interval_s=0.02,
            )
        self.assertFalse(res["ok"])
        self.assertTrue(res["rolled_back"])
        self.assertEqual(order, ["terminate", "wait", "replace"])

    def test_server_caches_usage_signature_across_requests(self) -> None:
        with mock.patch.dict(os.environ, {"KESTREL_NO_UPDATE_CHECK": "1"}, clear=False):
            srv = _FakeServerThread(self.run_dir).start()
            try:
                with (
                    mock.patch.object(srv.engine, "_scan_local_conversations", return_value=([], [])),
                    mock.patch("inspect.signature", side_effect=AssertionError("inspect.signature must be cached")),
                ):
                    s1, _ = srv.request("GET", "/api/usage?window=7d")
                    s2, _ = srv.request("GET", "/api/usage?window=24h")
                self.assertEqual((s1, s2), (200, 200))
            finally:
                srv.stop()


if __name__ == "__main__":
    unittest.main()
