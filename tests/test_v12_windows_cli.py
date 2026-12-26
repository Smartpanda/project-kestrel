"""Deterministic offline tests for Project Kestrel v1.2 Windows packaging & CLI."""

from __future__ import annotations

import contextlib
import io
import json
import os
import pathlib
import signal
import struct
import sys
import tempfile
import types
import unittest
import urllib.error
from unittest import mock

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
APP_DIR = REPO_ROOT / "app"
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

import dyad_prescriptions  # noqa: E402
import kestrel  # noqa: E402

PNG_SIG = b"\x89PNG\r\n\x1a\n"


class _FakeHTTPResponse:
    def __init__(self, status: int = 200, body: bytes = b"{}") -> None:
        self.status = status
        self._body = body

    def read(self, amt: int = -1) -> bytes:
        return self._body if amt < 0 else self._body[:amt]

    def getcode(self) -> int:
        return self.status

    def __enter__(self) -> "_FakeHTTPResponse":
        return self

    def __exit__(self, *args: object) -> bool:
        return False


class TestV12WindowsIcons(unittest.TestCase):
    def test_ico_contains_four_png_frames(self) -> None:
        ico_path = APP_DIR / "icons" / "kestrel.ico"
        self.assertTrue(ico_path.is_file(), f"Missing icon file: {ico_path}")
        raw = ico_path.read_bytes()
        self.assertGreaterEqual(len(raw), 6)

        reserved, img_type, count = struct.unpack_from("<HHH", raw, 0)
        self.assertEqual(reserved, 0)
        self.assertEqual(img_type, 1)
        self.assertEqual(count, 4)

        expected_sizes = [16, 32, 48, 256]
        found_sizes: list[int] = []
        for idx in range(count):
            entry_offset = 6 + idx * 16
            width, height, colors, entry_reserved, planes, bit_count, size, offset = struct.unpack_from(
                "<BBBBHHII", raw, entry_offset
            )
            self.assertEqual(entry_reserved, 0)
            self.assertEqual(colors, 0)
            self.assertIn(planes, (0, 1))
            self.assertEqual(bit_count, 32)
            self.assertGreater(size, 24)
            self.assertLessEqual(offset + size, len(raw))

            frame = raw[offset : offset + size]
            self.assertTrue(frame.startswith(PNG_SIG), f"Frame {idx} is not a PNG payload")
            ihdr_len, ihdr_type = struct.unpack_from(">I4s", frame, 8)
            self.assertEqual(ihdr_len, 13)
            self.assertEqual(ihdr_type, b"IHDR")
            ihdr_w, ihdr_h = struct.unpack_from(">II", frame, 16)
            self.assertEqual(ihdr_w, ihdr_h)

            if ihdr_w == 256:
                self.assertEqual(width, 0)
                self.assertEqual(height, 0)
            else:
                self.assertEqual(width, ihdr_w)
                self.assertEqual(height, ihdr_h)
            found_sizes.append(ihdr_w)

        self.assertEqual(sorted(found_sizes), expected_sizes)


class TestV12WindowsCliHelpers(unittest.TestCase):
    def test_resolve_server_spawn_cmd_frozen_vs_unfrozen(self) -> None:
        self.assertEqual(
            kestrel.resolve_server_spawn_cmd(frozen=True, executable=r"C:\Kestrel\Project Kestrel.exe"),
            [r"C:\Kestrel\Project Kestrel.exe", "serve"],
        )
        self.assertEqual(
            kestrel.resolve_server_spawn_cmd(
                frozen=False,
                executable="/usr/bin/python3",
                script_path="/opt/kestrel/app/kestrel.py",
            ),
            ["/usr/bin/python3", "/opt/kestrel/app/kestrel.py", "serve"],
        )

    def test_win_popen_kwargs(self) -> None:
        win_kw = kestrel._win_popen_kwargs("win32")
        self.assertEqual(win_kw, {"creationflags": getattr(subprocess_mod(), "CREATE_NO_WINDOW", 0x08000000)})
        self.assertNotIn("start_new_session", win_kw)

        for plat in ("linux", "darwin"):
            posix_kw = kestrel._win_popen_kwargs(plat)
            self.assertEqual(posix_kw, {"start_new_session": True})
            self.assertNotIn("creationflags", posix_kw)

    def test_default_run_dir_frozen_and_overrides(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = pathlib.Path(tmp).resolve()
            override_dir = tmp_path / "custom-run"
            meipass_dir = tmp_path / "_MEI12345"
            exe_dir = tmp_path / "portable"
            local_app_data = tmp_path / "localappdata"
            exe_dir.mkdir()
            meipass_dir.mkdir()
            local_app_data.mkdir()

            # 1) KESTREL_RUN_DIR always wins.
            with mock.patch.dict(os.environ, {"KESTREL_RUN_DIR": str(override_dir)}, clear=False):
                self.assertEqual(kestrel._default_run_dir(), override_dir)

            env_clean = {
                k: v
                for k, v in os.environ.items()
                if k not in ("KESTREL_RUN_DIR", "ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA")
            }
            env_clean["LOCALAPPDATA"] = str(local_app_data)

            # 2) Frozen writable portable exe_dir persists outside _MEIPASS.
            with (
                mock.patch.dict(os.environ, env_clean, clear=True),
                mock.patch.object(sys, "frozen", True, create=True),
                mock.patch.object(sys, "_MEIPASS", str(meipass_dir), create=True),
                mock.patch.object(sys, "executable", str(exe_dir / "Project Kestrel.exe")),
            ):
                run_dir = kestrel._default_run_dir()
                self.assertEqual(run_dir, exe_dir / ".run")
                self.assertNotEqual(run_dir.parent, meipass_dir)

            # 3) ProgramFiles and ProgramFiles(x86) fall back to LOCALAPPDATA/ProjectKestrel/.run.
            for pf_var, folder in (
                ("ProgramFiles", "Program Files"),
                ("ProgramFiles(x86)", "Program Files (x86)"),
            ):
                pf_root = tmp_path / folder
                pf_exe_dir = pf_root / "Project Kestrel"
                pf_exe_dir.mkdir(parents=True, exist_ok=True)
                env_pf = dict(env_clean)
                env_pf[pf_var] = str(pf_root)
                with (
                    mock.patch.dict(os.environ, env_pf, clear=True),
                    mock.patch.object(sys, "frozen", True, create=True),
                    mock.patch.object(sys, "executable", str(pf_exe_dir / "Project Kestrel.exe")),
                ):
                    self.assertEqual(
                        kestrel._default_run_dir(),
                        local_app_data / "ProjectKestrel" / ".run",
                    )

            # 4) Unwritable exe_dir falls back to LOCALAPPDATA/ProjectKestrel/.run.
            with (
                mock.patch.dict(os.environ, env_clean, clear=True),
                mock.patch.object(sys, "frozen", True, create=True),
                mock.patch.object(sys, "executable", str(exe_dir / "Project Kestrel.exe")),
                mock.patch.object(kestrel, "_is_writable_dir", return_value=False),
            ):
                self.assertEqual(
                    kestrel._default_run_dir(),
                    local_app_data / "ProjectKestrel" / ".run",
                )

            # 5) Unfrozen defaults to APP_DIR/.run.
            with (
                mock.patch.dict(os.environ, env_clean, clear=True),
                mock.patch.object(sys, "frozen", False, create=True),
            ):
                self.assertEqual(kestrel._default_run_dir(), kestrel.APP_DIR / ".run")

    def test_frozen_empty_argv_dispatch(self) -> None:
        with (
            mock.patch.object(sys, "frozen", True, create=True),
            mock.patch.object(kestrel, "_cmd_launch", return_value=7) as m_launch,
            mock.patch.object(kestrel, "_print_usage") as m_usage,
        ):
            self.assertEqual(kestrel.main([]), 7)
            m_launch.assert_called_once_with([])
            m_usage.assert_not_called()

        with (
            mock.patch.object(sys, "frozen", True, create=True),
            mock.patch.object(kestrel, "_cmd_launch") as m_launch,
            mock.patch.object(kestrel, "_print_usage") as m_usage,
        ):
            self.assertEqual(kestrel.main(["--help"]), 0)
            m_usage.assert_called_once()
            m_launch.assert_not_called()

        with (
            mock.patch.object(sys, "frozen", False, create=True),
            mock.patch.object(kestrel, "_cmd_launch") as m_launch,
            mock.patch.object(kestrel, "_print_usage") as m_usage,
        ):
            self.assertEqual(kestrel.main([]), 0)
            m_usage.assert_called_once()
            m_launch.assert_not_called()


class TestV12StopRestartAndLaunch(unittest.TestCase):
    def test_stop_posts_shutdown_with_bearer_and_origin(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = pathlib.Path(tmp)
            (run_dir / "pairing_token").write_text("tok-secret-123\n", encoding="utf-8")

            captured_reqs: list[object] = []
            health_checks = [True, False]

            def fake_urlopen(req: object, timeout: float = 1.0) -> _FakeHTTPResponse:
                if isinstance(req, str):
                    alive = health_checks.pop(0) if health_checks else False
                    if alive:
                        return _FakeHTTPResponse(200, b'{"ok":true}')
                    raise urllib.error.URLError("down")
                captured_reqs.append(req)
                return _FakeHTTPResponse(200, b'{"ok":true}')

            stdout_buf = io.StringIO()
            with (
                mock.patch("urllib.request.urlopen", side_effect=fake_urlopen),
                contextlib.redirect_stdout(stdout_buf),
            ):
                rc = kestrel.main(
                    ["stop", "--url", "http://127.0.0.1:4242", "--run-dir", str(run_dir), "--timeout", "2.0", "--json"]
                )

            self.assertEqual(rc, 0)
            payload = json.loads(stdout_buf.getvalue())
            self.assertTrue(payload["ok"])
            self.assertTrue(payload["stopped"])
            self.assertEqual(len(captured_reqs), 1)
            req = captured_reqs[0]
            self.assertEqual(req.get_method(), "POST")
            self.assertEqual(req.full_url, "http://127.0.0.1:4242/api/shutdown")
            self.assertEqual(req.get_header("Authorization"), "Bearer tok-secret-123")
            self.assertEqual(req.get_header("Origin"), "http://127.0.0.1:4242")

    def test_stop_falls_back_to_server_pid_sigterm(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = pathlib.Path(tmp)
            fake_pid = os.getpid() + 50000
            (run_dir / "server.pid").write_text(json.dumps({"pid": fake_pid}), encoding="utf-8")

            killed: list[tuple[int, int]] = []
            state = {"killed": False}

            def fake_kill(pid: int, sig: int) -> None:
                killed.append((pid, sig))
                state["killed"] = True

            def fake_urlopen(req: object, timeout: float = 1.0) -> _FakeHTTPResponse:
                if isinstance(req, str):
                    if state["killed"]:
                        raise urllib.error.URLError("down")
                    return _FakeHTTPResponse(200, b'{"ok":true}')
                return _FakeHTTPResponse(200, b'{"ok":true}')

            with (
                mock.patch("urllib.request.urlopen", side_effect=fake_urlopen),
                mock.patch.object(kestrel, "_pid_matches_kestrel", return_value=True) as m_match,
                mock.patch("os.kill", side_effect=fake_kill),
                mock.patch("time.sleep", return_value=None),
            ):
                stopped = kestrel._stop_server("http://127.0.0.1:4242", run_dir, timeout=0.6)

            self.assertTrue(stopped)
            m_match.assert_called_once_with(fake_pid)
            self.assertEqual(killed, [(fake_pid, signal.SIGTERM)])

    def test_stop_does_not_kill_recycled_pid(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = pathlib.Path(tmp)
            fake_pid = os.getpid() + 50001
            (run_dir / "server.pid").write_text(json.dumps({"pid": fake_pid}), encoding="utf-8")

            def fake_urlopen(req: object, timeout: float = 1.0) -> _FakeHTTPResponse:
                if isinstance(req, str):
                    return _FakeHTTPResponse(200, b'{"ok":true}')
                return _FakeHTTPResponse(200, b'{"ok":true}')

            with (
                mock.patch("urllib.request.urlopen", side_effect=fake_urlopen),
                mock.patch.object(kestrel, "_pid_matches_kestrel", return_value=False) as m_match,
                mock.patch("os.kill") as m_kill,
                mock.patch("time.sleep", return_value=None),
            ):
                stopped = kestrel._stop_server("http://127.0.0.1:4242", run_dir, timeout=0.4)

            self.assertFalse(stopped)
            m_match.assert_called_once_with(fake_pid)
            m_kill.assert_not_called()

    def test_launch_stop_and_restart_flags(self) -> None:
        with (
            mock.patch.object(kestrel, "_stop_server", return_value=True) as m_stop,
            mock.patch("subprocess.Popen") as m_popen,
        ):
            rc = kestrel.main(["launch", "--stop", "--url", "http://127.0.0.1:4242/"])
            self.assertEqual(rc, 0)
            m_stop.assert_called_once()
            m_popen.assert_not_called()

        with (
            mock.patch.object(kestrel, "_stop_server", return_value=True) as m_stop,
            mock.patch.object(kestrel, "_probe_health", side_effect=[False, True]),
            mock.patch.object(kestrel, "resolve_launch_cmd", return_value=["chrome", "--app=http://127.0.0.1:4242/"]),
            mock.patch("subprocess.Popen") as m_popen,
        ):
            rc = kestrel.main(["launch", "--restart", "--url", "http://127.0.0.1:4242/"])
            self.assertEqual(rc, 0)
            m_stop.assert_called_once()
            self.assertEqual(m_popen.call_count, 2)
            # First Popen is server spawn using resolve_server_spawn_cmd + _win_popen_kwargs.
            first_call = m_popen.call_args_list[0]
            self.assertEqual(first_call.args[0], kestrel.resolve_server_spawn_cmd())
            for k, v in kestrel._win_popen_kwargs().items():
                self.assertEqual(first_call.kwargs[k], v)


class TestV12GradeAndUpdate(unittest.TestCase):
    def test_cmd_grade_window_all_and_typeerror_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = pathlib.Path(tmp)
            calls: list[dict[str, object]] = []

            def fake_grade(rd: object, **kwargs: object) -> dict[str, object]:
                calls.append({"run_dir": rd, **kwargs})
                return {"summary": "GRADE OK", "window": kwargs.get("window", "legacy")}

            buf = io.StringIO()
            with (
                mock.patch.object(dyad_prescriptions, "kestrel_grade", side_effect=fake_grade),
                contextlib.redirect_stdout(buf),
            ):
                rc = kestrel.main(["grade", "--offline", "--window", "all", "--json", "--run-dir", str(run_dir)])
            self.assertEqual(rc, 0)
            self.assertEqual(calls[0]["window"], "all")
            self.assertEqual(json.loads(buf.getvalue())["window"], "all")

            legacy_calls: list[dict[str, object]] = []

            def legacy_grade(rd: object, *, days: int = 7, live_url: object = None, prefer_live: bool = True) -> dict[str, object]:
                legacy_calls.append({"run_dir": rd, "days": days, "live_url": live_url, "prefer_live": prefer_live})
                return {"summary": "LEGACY OK", "days": days}

            buf2 = io.StringIO()
            with (
                mock.patch.object(dyad_prescriptions, "kestrel_grade", side_effect=legacy_grade),
                contextlib.redirect_stdout(buf2),
            ):
                rc2 = kestrel.main(["grade", "--offline", "--window", "all", "--json", "--run-dir", str(run_dir)])
            self.assertEqual(rc2, 0)
            self.assertEqual(legacy_calls[0]["days"], 3650)
            self.assertEqual(json.loads(buf2.getvalue())["days"], 3650)

    def test_update_check_live_and_offline(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = pathlib.Path(tmp)
            (run_dir / "pairing_token").write_text("upd-tok\n", encoding="utf-8")

            live_reqs: list[tuple[object, float]] = []

            def fake_urlopen(req: object, timeout: float = 5.0) -> _FakeHTTPResponse:
                live_reqs.append((req, timeout))
                return _FakeHTTPResponse(
                    200,
                    json.dumps(
                        {
                            "ok": True,
                            "current_version": "1.1.0",
                            "latest_version": "1.2.0",
                            "update_available": True,
                        }
                    ).encode("utf-8"),
                )

            buf = io.StringIO()
            with (
                mock.patch("urllib.request.urlopen", side_effect=fake_urlopen),
                contextlib.redirect_stdout(buf),
            ):
                rc = kestrel.main(
                    ["update", "--check", "--force", "--json", "--url", "http://127.0.0.1:4242", "--run-dir", str(run_dir)]
                )
            self.assertEqual(rc, 0)
            out = json.loads(buf.getvalue())
            self.assertEqual(out["source"], "live")
            self.assertTrue(out["update_available"])
            req0, timeout0 = live_reqs[0]
            self.assertEqual(req0.get_method(), "GET")
            self.assertEqual(req0.full_url, "http://127.0.0.1:4242/api/update?force=1")
            self.assertEqual(req0.get_header("Authorization"), "Bearer upd-tok")
            self.assertEqual(timeout0, 12.0)

            # Offline lazy import of updater using real signatures (run_dir required; apply_update has no force kwarg).
            import inspect
            import updater as real_updater

            real_check_sig = inspect.signature(real_updater.check_for_update)
            real_apply_sig = inspect.signature(real_updater.apply_update)
            self.assertIn("run_dir", real_check_sig.parameters)
            self.assertIn("force", real_check_sig.parameters)
            self.assertIn("run_dir", real_apply_sig.parameters)
            self.assertNotIn("force", real_apply_sig.parameters)

            seen_check: list[tuple[pathlib.Path, bool]] = []
            seen_apply: list[pathlib.Path] = []

            def strict_check(rd: pathlib.Path, *, force: bool = False) -> dict[str, object]:
                seen_check.append((pathlib.Path(rd), force))
                return {
                    "ok": True,
                    "current_version": "1.2.0",
                    "latest_version": "1.2.0",
                    "update_available": False,
                    "forced": force,
                }

            def strict_apply(rd: pathlib.Path) -> dict[str, object]:
                seen_apply.append(pathlib.Path(rd))
                return {
                    "ok": True,
                    "version": "1.2.1",
                    "run_dir": str(rd),
                }

            fake_updater = types.ModuleType("updater")
            fake_updater.check_for_update = strict_check
            fake_updater.apply_update = strict_apply
            buf_off = io.StringIO()
            with (
                mock.patch.dict(sys.modules, {"updater": fake_updater}),
                contextlib.redirect_stdout(buf_off),
            ):
                rc_off = kestrel.main(["update", "--check", "--offline", "--force", "--json", "--run-dir", str(run_dir)])
            self.assertEqual(rc_off, 0)
            out_off = json.loads(buf_off.getvalue())
            self.assertEqual(out_off["source"], "offline")
            self.assertTrue(out_off["forced"])
            self.assertEqual(seen_check, [(run_dir, True)])

            # --apply via live POST must send {"action": "apply", ...} with 65s timeout.
            apply_reqs: list[tuple[object, float]] = []

            def fake_apply_urlopen(req: object, timeout: float = 5.0) -> _FakeHTTPResponse:
                apply_reqs.append((req, timeout))
                return _FakeHTTPResponse(200, json.dumps({"ok": True, "version": "1.2.0"}).encode("utf-8"))

            buf_apply = io.StringIO()
            with (
                mock.patch("urllib.request.urlopen", side_effect=fake_apply_urlopen),
                contextlib.redirect_stdout(buf_apply),
            ):
                rc_apply = kestrel.main(
                    ["update", "--apply", "--json", "--url", "http://127.0.0.1:4242", "--run-dir", str(run_dir)]
                )
            self.assertEqual(rc_apply, 0)
            req_apply, timeout_apply = apply_reqs[0]
            self.assertEqual(req_apply.get_method(), "POST")
            self.assertEqual(req_apply.full_url, "http://127.0.0.1:4242/api/update")
            self.assertEqual(req_apply.get_header("Origin"), "http://127.0.0.1:4242")
            self.assertEqual(req_apply.get_header("Authorization"), "Bearer upd-tok")
            self.assertEqual(json.loads(req_apply.data.decode("utf-8")), {"action": "apply", "force": False})
            self.assertEqual(timeout_apply, 65.0)

            # --apply offline passes run_dir explicitly to apply_update(run_dir).
            buf_apply_off = io.StringIO()
            with (
                mock.patch.dict(sys.modules, {"updater": fake_updater}),
                contextlib.redirect_stdout(buf_apply_off),
            ):
                rc_apply_off = kestrel.main(
                    ["update", "--apply", "--offline", "--json", "--run-dir", str(run_dir)]
                )
            self.assertEqual(rc_apply_off, 0)
            parsed_apply_off = json.loads(buf_apply_off.getvalue())
            self.assertEqual(parsed_apply_off["version"], "1.2.1")
            self.assertEqual(parsed_apply_off["run_dir"], str(run_dir))
            self.assertEqual(seen_apply, [run_dir])

            # Verify real updater module offline path does not raise TypeError when disabled.
            buf_real = io.StringIO()
            with (
                mock.patch.dict(os.environ, {"KESTREL_NO_UPDATE_CHECK": "1"}, clear=False),
                contextlib.redirect_stdout(buf_real),
            ):
                rc_real = kestrel.main(
                    ["update", "--apply", "--offline", "--json", "--run-dir", str(run_dir)]
                )
            self.assertEqual(rc_real, 2)
            out_real = json.loads(buf_real.getvalue())
            self.assertEqual(out_real["source"], "offline")
            self.assertIn(out_real["status"], ("disabled", "blocked_dirty_git"))


class TestV12BuildScriptAndWorkflow(unittest.TestCase):
    def test_build_win_ps1_contract(self) -> None:
        ps1_path = APP_DIR / "build-win.ps1"
        self.assertTrue(ps1_path.is_file(), f"Missing {ps1_path}")
        text = ps1_path.read_text(encoding="utf-8")
        for token in (
            "[switch]$LocalOnly",
            "[switch]$Uninstall",
            "[switch]$DryRun",
            "--onefile",
            "--noconsole",
            "--icon",
            "ProjectKestrel-Windows-x64.zip",
            "SHA256SUMS.txt",
            "Preserved user .run/ data directory",
            "if ($_.Name -in @(\"__pycache__\", \".run\"",
        ):
            self.assertIn(token, text)

    def test_release_workflow_contract(self) -> None:
        yml_path = REPO_ROOT / ".github" / "workflows" / "release.yml"
        self.assertTrue(yml_path.is_file(), f"Missing {yml_path}")
        text = yml_path.read_text(encoding="utf-8")
        for token in (
            "'v*'",
            "workflow_dispatch:",
            "runs-on: windows-latest",
            "python-version: '3.11'",
            "python -m unittest discover -s tests",
            "pyinstaller",
            "app/build-win.ps1",
            "SHA256SUMS.txt",
            "softprops/action-gh-release",
        ):
            self.assertIn(token, text)


def subprocess_mod() -> object:
    import subprocess

    return subprocess


if __name__ == "__main__":
    unittest.main()
