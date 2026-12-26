#!/usr/bin/env python3
"""Project Kestrel — unified cross-platform CLI launcher (stdlib only)."""

from __future__ import annotations

import argparse
import json
import ntpath
import os
import pathlib
import shutil
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable, Mapping

APP_DIR = pathlib.Path(__file__).resolve().parent
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from adapters import REGISTRY  # noqa: E402
from alerts import alert_config_summary  # noqa: E402
import dyad  # noqa: E402
import dyad_prescriptions  # noqa: E402
from security import is_loopback_host, load_or_create_token, read_existing_token  # noqa: E402

DEFAULT_HOST = "127.0.0.1:4242"


def _default_server_url() -> str:
    env_url = os.environ.get("KESTREL_HYPE_URL", "").strip()
    if env_url:
        return env_url.rstrip("/")
    host = os.environ.get("KESTREL_HYPE_HOST", "127.0.0.1").strip() or "127.0.0.1"
    port = os.environ.get("KESTREL_HYPE_PORT", "4242").strip() or "4242"
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    return f"http://{host}:{port}"


def _is_under_program_files(path: pathlib.Path) -> bool:
    try:
        exe_resolved = pathlib.Path(path).resolve()
    except OSError:
        exe_resolved = pathlib.Path(path)
    exe_norm = os.path.normcase(str(exe_resolved))
    norm_slash = exe_norm.replace("\\", "/").rstrip("/").lower()
    for var in ("ProgramFiles", "ProgramFiles(x86)"):
        root = os.environ.get(var, "").strip()
        if not root:
            continue
        try:
            pf_norm = os.path.normcase(str(pathlib.Path(root).resolve()))
        except OSError:
            pf_norm = os.path.normcase(root)
        if pf_norm and (exe_norm == pf_norm or exe_norm.startswith(pf_norm + os.sep)):
            return True
    for part in norm_slash.split("/"):
        if part in ("program files", "program files (x86)"):
            return True
    return False


def _is_writable_dir(directory: pathlib.Path) -> bool:
    run_sub = directory / ".run"
    target = run_sub if run_sub.is_dir() else directory
    try:
        if not target.is_dir():
            return False
        probe = target / f".kestrel_write_probe_{os.getpid()}_{time.monotonic_ns()}"
        with open(probe, "wb"):
            pass
        probe.unlink(missing_ok=True)
        return True
    except OSError:
        return False


def _default_run_dir() -> pathlib.Path:
    env_run = os.environ.get("KESTREL_RUN_DIR", "").strip()
    if env_run:
        return pathlib.Path(env_run).expanduser()
    if getattr(sys, "frozen", False):
        exe_dir = pathlib.Path(sys.executable).resolve().parent
        if not _is_under_program_files(exe_dir) and _is_writable_dir(exe_dir):
            return exe_dir / ".run"
        local_base = os.environ.get("LOCALAPPDATA") or str(pathlib.Path.home())
        return pathlib.Path(local_base) / "ProjectKestrel" / ".run"
    return APP_DIR / ".run"


def resolve_server_spawn_cmd(
    *,
    frozen: bool | None = None,
    executable: str | None = None,
    script_path: str | None = None,
) -> list[str]:
    is_frozen = bool(getattr(sys, "frozen", False)) if frozen is None else bool(frozen)
    exe = sys.executable if executable is None else executable
    if is_frozen:
        return [exe, "serve"]
    script = str(pathlib.Path(__file__).resolve()) if script_path is None else script_path
    return [exe, script, "serve"]


def _win_popen_kwargs(platform: str | None = None) -> dict[str, Any]:
    plat = sys.platform if platform is None else platform
    if plat == "win32":
        return {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)}
    return {"start_new_session": True}


def _extract_host_only(host_spec: str) -> str:
    raw = host_spec.strip()
    if raw.startswith("["):
        end = raw.find("]")
        return raw[1:end] if end > 0 else raw.strip("[]")
    if raw.count(":") == 1:
        return raw.rsplit(":", 1)[0]
    return raw


def resolve_launch_cmd(
    platform: str,
    url: str,
    which: Callable[[str], str | None],
    exists: Callable[[str], bool],
    env: Mapping[str, str],
    *,
    app_mode: bool = True,
) -> list[str]:
    home = (env.get("HOME") or "").rstrip("/")

    if platform == "darwin":
        if app_mode:
            for app_name in (
                "Google Chrome",
                "Chromium",
                "Microsoft Edge",
                "Brave Browser",
            ):
                candidates = [f"/Applications/{app_name}.app"]
                if home:
                    candidates.append(f"{home}/Applications/{app_name}.app")
                for app_path in candidates:
                    if exists(app_path):
                        return ["open", "-na", app_path, "--args", f"--app={url}"]
        return ["open", url]

    if platform.startswith("linux"):
        if app_mode:
            for binary in (
                "google-chrome",
                "google-chrome-stable",
                "chromium",
                "chromium-browser",
                "microsoft-edge",
                "brave-browser",
            ):
                resolved = which(binary)
                if resolved:
                    return [resolved, f"--app={url}"]
            if which("flatpak"):
                for app_id in (
                    "com.google.Chrome",
                    "org.chromium.Chromium",
                    "com.microsoft.Edge",
                    "com.brave.Browser",
                ):
                    candidates = [f"/var/lib/flatpak/app/{app_id}"]
                    if home:
                        candidates.append(f"{home}/.local/share/flatpak/app/{app_id}")
                    if any(exists(path) for path in candidates):
                        return ["flatpak", "run", app_id, f"--app={url}"]
        return ["xdg-open", url]

    if platform == "win32":
        if app_mode:
            roots = [
                env.get(var, "")
                for var in ("ProgramFiles", "ProgramFiles(x86)", "LocalAppData")
            ]
            for rel_exe in (
                r"Google\Chrome\Application\chrome.exe",
                r"Microsoft\Edge\Application\msedge.exe",
            ):
                for root in roots:
                    if not root:
                        continue
                    exe_path = ntpath.join(root, rel_exe)
                    if exists(exe_path):
                        return [exe_path, f"--app={url}"]
        return ["os.startfile", url]

    return ["xdg-open", url]


def _default_launch_url(compact: bool = False) -> str:
    host = os.environ.get("KESTREL_HYPE_HOST", "").strip() or "127.0.0.1"
    port = os.environ.get("KESTREL_HYPE_PORT", "").strip() or "4242"
    base_url = f"http://{host}:{port}"
    return f"{base_url}/?compact=1" if compact else f"{base_url}/"


def _apply_compact_query(url: str) -> str:
    parts = urllib.parse.urlsplit(url)
    query = urllib.parse.parse_qsl(parts.query, keep_blank_values=True)
    if any(k == "compact" for k, _ in query):
        return url
    query.append(("compact", "1"))
    return urllib.parse.urlunsplit(
        (parts.scheme, parts.netloc, parts.path or "/", urllib.parse.urlencode(query), parts.fragment)
    )


def _base_url_for(url: str) -> str:
    parts = urllib.parse.urlsplit(url)
    if parts.scheme and parts.netloc:
        return f"{parts.scheme}://{parts.netloc}"
    return f"http://{DEFAULT_HOST}"


def _health_url_for(url: str) -> str:
    return f"{_base_url_for(url)}/health"


def _is_loopback_url(url: str) -> bool:
    parts = urllib.parse.urlsplit(url)
    host = parts.hostname or ""
    return bool(host) and is_loopback_host(host)


def _probe_health(health_url: str, timeout: float = 1.5) -> bool:
    try:
        with urllib.request.urlopen(health_url, timeout=timeout) as resp:
            return int(getattr(resp, "status", 0) or resp.getcode()) == 200
    except (urllib.error.URLError, OSError, ValueError):
        return False


def _pid_matches_kestrel(pid: int) -> bool:
    """Return True iff pid is alive and appears to belong to Python or Kestrel."""
    if pid <= 0:
        return False
    try:
        if sys.platform == "win32":
            proc = subprocess.run(
                ["tasklist", "/FI", f"PID eq {int(pid)}", "/FO", "CSV", "/NH"],
                capture_output=True,
                text=True,
                timeout=2.0,
                check=False,
            )
            out = (proc.stdout or "").lower()
            needle = f'"{int(pid)}"'
            return proc.returncode == 0 and needle in out and ("python" in out or "kestrel" in out)
        proc = subprocess.run(
            ["ps", "-p", str(int(pid)), "-o", "comm="],
            capture_output=True,
            text=True,
            timeout=2.0,
            check=False,
        )
        if proc.returncode != 0:
            return False
        comm = (proc.stdout or "").strip().lower()
        return "python" in comm or "kestrel" in comm
    except (OSError, subprocess.TimeoutExpired):
        return False


def _stop_server(url: str, run_dir: pathlib.Path, *, timeout: float = 5.0) -> bool:
    base_url = _base_url_for(url)
    health_url = f"{base_url}/health"
    total_timeout = max(0.0, float(timeout))
    if not _probe_health(health_url, timeout=min(1.0, max(0.2, total_timeout))):
        return True

    deadline = time.monotonic() + total_timeout

    if _is_loopback_url(base_url):
        headers = {
            "Content-Type": "application/json",
            "Origin": base_url,
        }
        try:
            tok = read_existing_token(run_dir)
            if tok:
                headers["Authorization"] = f"Bearer {tok}"
        except OSError:
            pass
        req = urllib.request.Request(
            f"{base_url}/api/shutdown",
            data=b"{}",
            headers=headers,
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=min(1.5, max(0.2, total_timeout))):
                pass
        except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, OSError, ValueError):
            pass

    graceful_deadline = min(deadline, time.monotonic() + min(1.5, max(0.3, total_timeout * 0.4)))
    while True:
        remaining = graceful_deadline - time.monotonic()
        if not _probe_health(health_url, timeout=min(0.5, max(0.15, remaining))):
            return True
        if remaining <= 0:
            break
        time.sleep(min(0.1, remaining))

    pid_file = run_dir / "server.pid"
    if pid_file.is_file():
        try:
            payload = json.loads(pid_file.read_text(encoding="utf-8"))
            raw_pid = payload.get("pid") if isinstance(payload, dict) else None
            if (
                isinstance(raw_pid, int)
                and not isinstance(raw_pid, bool)
                and raw_pid > 0
                and raw_pid != os.getpid()
                and _pid_matches_kestrel(raw_pid)
            ):
                os.kill(raw_pid, signal.SIGTERM)
        except (json.JSONDecodeError, OSError, ProcessLookupError, PermissionError, ValueError):
            pass

    while True:
        remaining = deadline - time.monotonic()
        if not _probe_health(health_url, timeout=min(0.5, max(0.15, remaining))):
            return True
        if remaining <= 0:
            return False
        time.sleep(min(0.1, remaining))


def _print_usage() -> None:
    print(
        "usage: kestrel.py <command> [args...]\n"
        "\n"
        "commands:\n"
        "  serve [args...]            Run the Kestrel HTTP/SSE telemetry server (server.py)\n"
        "  launch [options]           Ensure server is running and open the dashboard\n"
        "  stop [options]             Stop the running local Kestrel server\n"
        "  update [--check|--apply]   Check for or apply a Project Kestrel update\n"
        "  pair [options]             Print pairing URL (and optional UTF-8 QR via qrencode)\n"
        "  adapters doctor [--json]   Probe all telemetry adapters in REGISTRY\n"
        "  mcp [options]              Run JSON-RPC 2.0 MCP stdio server (pulse/fleet/grade)\n"
        "  pulse [--json]             Print compact live-or-offline flight pulse prescription\n"
        "  fleet [--json]             Print compact fleet & subagent cap prescription\n"
        "  grade [--json] [--window]  Print rubric v2 flight grade prescription (24h|7d|30d|all)\n"
        "  trim [options]             Read or set dyad glide/gate/whisper trim controls\n"
        "  proxy [args...]            Run the opt-in OpenAI-compatible logging proxy (proxy.py)"
    )


def _cmd_stop(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="kestrel.py stop",
        description="Stop the running local Kestrel telemetry server.",
    )
    parser.add_argument(
        "--url",
        default="",
        help="Server URL to stop (default: http://$KESTREL_HYPE_HOST:$KESTREL_HYPE_PORT).",
    )
    parser.add_argument(
        "--run-dir",
        default="",
        help="Override runtime directory storing pairing_token and server.pid.",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=5.0,
        help="Seconds to wait for server shutdown (default: 5.0).",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Emit structured JSON output.",
    )
    args = parser.parse_args(argv)

    run_dir = pathlib.Path(args.run_dir).expanduser() if args.run_dir else _default_run_dir()
    url = args.url or _default_server_url()
    stopped = _stop_server(url, run_dir, timeout=args.timeout)
    if args.json:
        print(json.dumps({"ok": stopped, "stopped": stopped, "url": _base_url_for(url)}, indent=2))
    elif stopped:
        print(f"Kestrel server stopped ({_base_url_for(url)}).")
    else:
        print(f"Kestrel server did not stop within {args.timeout:.1f}s ({_base_url_for(url)}).")
    return 0 if stopped else 1


def _cmd_launch(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="kestrel.py launch",
        description="Start the local telemetry server if needed and open the dashboard.",
    )
    parser.add_argument(
        "--url",
        default="",
        help="Dashboard URL to open (default: http://$KESTREL_HYPE_HOST:$KESTREL_HYPE_PORT/).",
    )
    parser.add_argument(
        "--run-dir",
        default="",
        help="Override runtime directory (default: $KESTREL_RUN_DIR or frozen-safe .run).",
    )
    parser.add_argument(
        "--no-start",
        action="store_true",
        help="Do not probe or start the background server before opening.",
    )
    parser.add_argument(
        "--no-app",
        action="store_true",
        help="Open in the default browser instead of app mode.",
    )
    parser.add_argument(
        "--compact",
        action="store_true",
        help="Open the compact HUD view (?compact=1).",
    )
    parser.add_argument(
        "--stop",
        action="store_true",
        help="Stop the running local server and exit without opening the dashboard.",
    )
    parser.add_argument(
        "--restart",
        action="store_true",
        help="Stop any running local server before starting a fresh instance.",
    )
    args = parser.parse_args(argv)

    if args.url:
        url = _apply_compact_query(args.url) if args.compact else args.url
    else:
        url = _default_launch_url(compact=args.compact)

    run_dir = pathlib.Path(args.run_dir).expanduser() if args.run_dir else _default_run_dir()

    if args.stop:
        return 0 if _stop_server(url, run_dir) else 1

    if args.restart:
        _stop_server(url, run_dir)

    if not args.no_start:
        health_url = _health_url_for(url)
        if not _probe_health(health_url, timeout=1.5):
            run_dir.mkdir(parents=True, exist_ok=True)
            log_path = run_dir / "serve.log"
            with open(log_path, "ab") as log_fh:
                subprocess.Popen(
                    resolve_server_spawn_cmd(),
                    stdin=subprocess.DEVNULL,
                    stdout=log_fh,
                    stderr=log_fh,
                    **_win_popen_kwargs(),
                )
            deadline = time.monotonic() + 5.0
            while time.monotonic() < deadline:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                if _probe_health(health_url, timeout=min(1.5, remaining)):
                    break
                time.sleep(0.15)

    cmd = resolve_launch_cmd(
        sys.platform,
        url,
        shutil.which,
        lambda p: pathlib.Path(p).exists(),
        os.environ,
        app_mode=not args.no_app,
    )
    if cmd[0] == "os.startfile":
        os.startfile(url)  # type: ignore[attr-defined]
    else:
        subprocess.Popen(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            **_win_popen_kwargs(),
        )
    return 0


def _cmd_serve(argv: list[str]) -> int:
    import server

    return int(server.main(argv) or 0)


def _cmd_proxy(argv: list[str]) -> int:
    import proxy

    return int(proxy.main(argv) or 0)


def _cmd_pair(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="kestrel.py pair",
        description="Load or create the pairing token and print the pairing URL.",
    )
    parser.add_argument(
        "--host",
        default="",
        help=f"Target host[:port] for the pairing link (default: {DEFAULT_HOST}).",
    )
    parser.add_argument(
        "--scheme",
        choices=("http", "https"),
        default=None,
        help="URL scheme (default: http for loopback host, https for remote hosts).",
    )
    parser.add_argument(
        "--run-dir",
        default="",
        help="Override runtime directory storing pairing_token (default: $KESTREL_RUN_DIR or app/.run).",
    )
    parser.add_argument(
        "--no-qr",
        action="store_true",
        help="Skip terminal QR output even if qrencode is installed.",
    )
    args = parser.parse_args(argv)

    run_dir = pathlib.Path(args.run_dir).expanduser() if args.run_dir else _default_run_dir()
    token = load_or_create_token(run_dir)

    host = (args.host or "").strip().rstrip("/") or DEFAULT_HOST
    scheme = args.scheme
    if scheme is None:
        scheme = "http" if is_loopback_host(_extract_host_only(host)) else "https"

    url = f"{scheme}://{host}/pair?token={urllib.parse.quote(token, safe='')}"
    print(url)

    if not args.no_qr and shutil.which("qrencode"):
        try:
            subprocess.run(["qrencode", "-t", "UTF8", url], check=False)
        except OSError:
            pass
    return 0


def _enabled_adapter_names() -> set[str]:
    raw = os.environ.get("KESTREL_ADAPTERS", "").strip()
    if not raw:
        return set(REGISTRY.keys())
    return {part.strip().lower() for part in raw.split(",") if part.strip()}


def _probe_all_adapters() -> list[dict[str, Any]]:
    enabled_names = _enabled_adapter_names()
    rows: list[dict[str, Any]] = []
    for name, cls in REGISTRY.items():
        adapter = cls()
        info = dict(adapter.probe())
        info.setdefault("name", name)
        info["enabled"] = name in enabled_names
        rows.append(info)
    return rows


def _format_doctor_table(rows: list[dict[str, Any]]) -> str:
    headers = ("NAME", "ENABLED", "ROOTS", "FILES", "SKIPPED", "SCHEMA", "NOTES")
    formatted: list[tuple[str, ...]] = [headers]
    extra_keys: list[str] = []

    for row in rows:
        roots = row.get("roots_found") or []
        schema_val = row.get("schema_ok")
        schema_str = "yes" if schema_val is True else ("no" if schema_val is False else "-")
        formatted.append(
            (
                str(row.get("name", "")),
                "yes" if row.get("enabled", True) else "no",
                str(len(roots)),
                str(row.get("files", 0)),
                str(row.get("skipped_lines", 0)),
                schema_str,
                str(row.get("notes", "")),
            )
        )
        keys = row.get("sample_keys") or []
        if keys:
            extra_keys.append(f"  {row.get('name')}: {', '.join(str(k) for k in keys)}")

    widths = [max(len(r[i]) for r in formatted) for i in range(len(headers))]
    lines = []
    for r in formatted:
        lines.append("  ".join(val.ljust(widths[i]) for i, val in enumerate(r)).rstrip())
    if extra_keys:
        lines.append("")
        lines.append("sample_keys:")
        lines.extend(extra_keys)
    return "\n".join(lines)


def _cmd_adapters(argv: list[str]) -> int:
    if not argv or argv[0] in ("-h", "--help"):
        print("usage: kestrel.py adapters doctor [--json]")
        return 0 if (argv and argv[0] in ("-h", "--help")) else 2

    sub = argv[0]
    if sub != "doctor":
        sys.stderr.write(f"kestrel.py adapters: unknown subcommand '{sub}' (expected 'doctor')\n")
        return 2

    parser = argparse.ArgumentParser(
        prog="kestrel.py adapters doctor",
        description="Run probe() on every adapter in adapters.REGISTRY.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Output machine-readable JSON.",
    )
    args = parser.parse_args(argv[1:])

    rows = _probe_all_adapters()
    alerts_info = alert_config_summary()
    if args.json:
        print(json.dumps({"adapters": rows, "alerts": alerts_info}, indent=2))
    else:
        print(_format_doctor_table(rows))
        print("")
        print(
            "alerts: "
            f"backend={alerts_info['backend']} "
            f"configured={'yes' if alerts_info['configured'] else 'no'} "
            f"has_token={'yes' if alerts_info['has_token'] else 'no'} "
            f"include_titles={'yes' if alerts_info['include_titles'] else 'no'}"
        )
    return 0


def _cmd_mcp(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="kestrel.py mcp",
        description="Run the Project Kestrel JSON-RPC 2.0 MCP server over stdio.",
    )
    parser.add_argument("--run-dir", default=None, help="Override Kestrel runtime directory.")
    parser.add_argument("--url", default=None, help="Override live Kestrel server base URL.")
    args = parser.parse_args(argv)
    run_dir = pathlib.Path(args.run_dir).expanduser() if args.run_dir else _default_run_dir()
    live_url = (args.url or _default_server_url()).rstrip("/")
    return dyad.run_mcp_stdio(run_dir, live_url=live_url)


def _cmd_pulse(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="kestrel.py pulse",
        description="Print compact live-or-offline Kestrel flight pulse prescription.",
    )
    parser.add_argument("--json", action="store_true", help="Emit structured JSON output.")
    parser.add_argument("--offline", action="store_true", help="Skip live server query and read local files only.")
    parser.add_argument("--conversation", default=None, help="Target conversation ID.")
    parser.add_argument("--run-dir", default=None, help="Override Kestrel runtime directory.")
    parser.add_argument("--url", default=None, help="Override live Kestrel server base URL.")
    args = parser.parse_args(argv)
    run_dir = pathlib.Path(args.run_dir).expanduser() if args.run_dir else _default_run_dir()
    live_url = (args.url or _default_server_url()).rstrip("/")
    res = dyad.kestrel_pulse(
        run_dir,
        conversation_id=args.conversation,
        live_url=None if args.offline else live_url,
        prefer_live=not args.offline,
    )
    if args.json:
        print(json.dumps(res, indent=2))
    else:
        print(res["summary"])
    return 0


def _cmd_fleet(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="kestrel.py fleet",
        description="Print compact live-or-offline Kestrel fleet & subagent cap prescription.",
    )
    parser.add_argument("--json", action="store_true", help="Emit structured JSON output.")
    parser.add_argument("--offline", action="store_true", help="Skip live server query and read local files only.")
    parser.add_argument("--run-dir", default=None, help="Override Kestrel runtime directory.")
    parser.add_argument("--url", default=None, help="Override live Kestrel server base URL.")
    args = parser.parse_args(argv)
    run_dir = pathlib.Path(args.run_dir).expanduser() if args.run_dir else _default_run_dir()
    live_url = (args.url or _default_server_url()).rstrip("/")
    res = dyad.kestrel_fleet(
        run_dir,
        live_url=None if args.offline else live_url,
        prefer_live=not args.offline,
    )
    if args.json:
        print(json.dumps(res, indent=2))
    else:
        print(res["summary"])
    return 0


_GRADE_WINDOWS: dict[str, int] = {"24h": 1, "7d": 7, "30d": 30, "all": 3650}


def _cmd_grade(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="kestrel.py grade",
        description="Print compact rubric v2 flight grade prescription.",
    )
    parser.add_argument("--json", action="store_true", help="Emit structured JSON output.")
    parser.add_argument(
        "--window",
        choices=("24h", "7d", "30d", "all"),
        default="7d",
        help="Evaluation window (default: 7d).",
    )
    parser.add_argument("--offline", action="store_true", help="Skip live server query and read local files only.")
    parser.add_argument("--run-dir", default=None, help="Override Kestrel runtime directory.")
    parser.add_argument("--url", default=None, help="Override live Kestrel server base URL.")
    args = parser.parse_args(argv)
    run_dir = pathlib.Path(args.run_dir).expanduser() if args.run_dir else _default_run_dir()
    live_url = (args.url or _default_server_url()).rstrip("/")
    try:
        res = dyad_prescriptions.kestrel_grade(
            run_dir,
            window=args.window,
            live_url=None if args.offline else live_url,
            prefer_live=not args.offline,
        )
    except TypeError:
        res = dyad_prescriptions.kestrel_grade(
            run_dir,
            days=_GRADE_WINDOWS[args.window],
            live_url=None if args.offline else live_url,
            prefer_live=not args.offline,
        )
    if args.json:
        print(json.dumps(res, indent=2))
    else:
        print(res["summary"])
    return 0


def _cmd_update(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="kestrel.py update",
        description="Check for or apply a Project Kestrel update.",
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="Check for available updates (default).")
    mode.add_argument("--apply", action="store_true", help="Apply an available update.")
    parser.add_argument("--force", action="store_true", help="Force update check or apply.")
    parser.add_argument("--offline", action="store_true", help="Skip live server and call updater module directly.")
    parser.add_argument("--json", action="store_true", help="Emit structured JSON output.")
    parser.add_argument("--run-dir", default=None, help="Override Kestrel runtime directory.")
    parser.add_argument("--url", default=None, help="Override live Kestrel server base URL.")
    args = parser.parse_args(argv)

    action = "apply" if args.apply else "check"
    run_dir = pathlib.Path(args.run_dir).expanduser() if args.run_dir else _default_run_dir()
    live_url = (args.url or _default_server_url()).rstrip("/")

    def _emit_error(msg: str) -> int:
        if args.json:
            print(json.dumps({"ok": False, "error": msg}, indent=2))
        else:
            sys.stderr.write(f"kestrel.py update: {msg}\n")
        return 2

    def _emit_result(data: dict[str, Any], source: str) -> int:
        out = dict(data)
        out.setdefault("source", source)
        if args.json:
            print(json.dumps(out, indent=2))
        else:
            if out.get("error"):
                print(f"KESTREL UPDATE [{source}] error={out['error']}")
            elif action == "apply":
                status = "ok" if out.get("ok", True) else "failed"
                ver = out.get("latest_version") or out.get("version") or ""
                ver_part = f" version={ver}" if ver else ""
                print(f"KESTREL UPDATE [{source}] apply={status}{ver_part}")
            else:
                avail = out.get("update_available")
                cur = out.get("current_version") or ""
                latest = out.get("latest_version") or ""
                flag = "available" if avail else "up-to-date"
                print(f"KESTREL UPDATE [{source}] {flag} current={cur} latest={latest}".rstrip())
        return 0 if out.get("ok", True) else 2

    if not args.offline:
        headers: dict[str, str] = {"Accept": "application/json"}
        try:
            tok = read_existing_token(run_dir)
            if tok:
                headers["Authorization"] = f"Bearer {tok}"
        except OSError:
            pass
        if action == "check":
            endpoint = f"{live_url}/api/update?force=1" if args.force else f"{live_url}/api/update"
            req = urllib.request.Request(endpoint, headers=headers, method="GET")
            req_timeout = 12.0
        else:
            headers["Content-Type"] = "application/json"
            headers["Origin"] = live_url
            req = urllib.request.Request(
                f"{live_url}/api/update",
                data=json.dumps(
                    {"action": "apply", "force": bool(args.force)},
                    separators=(",", ":"),
                ).encode("utf-8"),
                headers=headers,
                method="POST",
            )
            req_timeout = 65.0
        try:
            with urllib.request.urlopen(req, timeout=req_timeout) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                if isinstance(data, dict):
                    return _emit_result(data, "live")
        except urllib.error.HTTPError as exc:
            if exc.code not in (404, 502, 504):
                return _emit_error(f"HTTP {exc.code}: {_clean_http_error(exc)}")
        except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError, ValueError):
            pass

    try:
        import updater  # type: ignore[import-not-found]
    except ImportError as exc:
        return _emit_error(f"updater module unavailable ({exc})")

    if action == "apply":
        fn = getattr(updater, "apply_update", None)
    else:
        fn = getattr(updater, "check_for_update", None) or getattr(updater, "check_update", None)
    if fn is None:
        return _emit_error(f"updater module missing handler for '{action}'")

    try:
        if action == "apply":
            result = fn(run_dir)
        else:
            result = fn(run_dir, force=bool(args.force))
    except (OSError, RuntimeError, ValueError) as exc:
        return _emit_error(str(exc))

    if not isinstance(result, dict):
        result = {"ok": bool(result), "result": result}
    return _emit_result(result, "offline")


def _clean_http_error(exc: urllib.error.HTTPError) -> str:
    raw = ""
    try:
        raw = exc.read(2048).decode("utf-8", errors="replace")
    except OSError:
        raw = ""
    detail = ""
    if raw:
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, dict) and parsed.get("error"):
                detail = str(parsed["error"])
            else:
                detail = raw
        except (json.JSONDecodeError, ValueError):
            detail = raw
    if not detail:
        detail = str(exc.reason or exc)
    cleaned = dyad._collapse_ws(detail)[:160]
    hint = ""
    if exc.code in (401, 403):
        hint = " (check auth token in --run-dir)"
    elif exc.code == 503:
        hint = " (dyad lock busy; retry)"
    return f"{cleaned}{hint}"


def _cmd_trim(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="kestrel.py trim",
        description="Inspect or update human-AI dyad glide, gate directive, and whisper trim.",
    )
    parser.add_argument("--glide", default=None, help=f"Set glide_override ({'|'.join(dyad.GLIDE_OVERRIDES)}).")
    parser.add_argument("--gate", default=None, help=f"Set gate_directive ({'|'.join(dyad.GATE_DIRECTIVES)}).")
    parser.add_argument("--whisper", default=None, help=f"Queue one-shot whisper (<= {dyad.MAX_WHISPER_CHARS} chars).")
    parser.add_argument("--clear-whisper", action="store_true", help="Clear any active whisper.")
    parser.add_argument("--offline", action="store_true", help="Read/write local dyad_state.json without HTTP.")
    parser.add_argument("--diagnose", action="store_true", help="Include dyad diagnostics and recovery hint.")
    parser.add_argument("--json", action="store_true", help="Emit structured JSON output.")
    parser.add_argument("--run-dir", default=None, help="Override Kestrel runtime directory.")
    parser.add_argument("--url", default=None, help="Override live Kestrel server base URL.")
    args = parser.parse_args(argv)

    run_dir = pathlib.Path(args.run_dir).expanduser() if args.run_dir else _default_run_dir()
    live_url = (args.url or _default_server_url()).rstrip("/")

    patch: dict[str, Any] = {}
    if args.glide is not None:
        patch["glide_override"] = args.glide
    if args.gate is not None:
        patch["gate_directive"] = args.gate
    if args.whisper is not None:
        patch["whisper"] = args.whisper
    if args.clear_whisper:
        patch["clear_whisper"] = True

    def _auth_headers() -> dict[str, str]:
        headers = {"Accept": "application/json"}
        try:
            tok = read_existing_token(run_dir)
            if tok:
                headers["Authorization"] = f"Bearer {tok}"
        except OSError:
            pass
        return headers

    def _fmt_trim(
        state: dict[str, Any],
        source: str,
        changed: bool | None = None,
        fallback_reason: str | None = None,
    ) -> None:
        diag = dyad.get_dyad_diagnostics(run_dir) if args.diagnose else None
        if args.json:
            out: dict[str, Any] = {"ok": True, "source": source, "dyad": state}
            if changed is not None:
                out["changed"] = changed
            if fallback_reason:
                out["fallback_reason"] = fallback_reason
            if diag is not None:
                out["diagnostics"] = diag
            print(json.dumps(out, indent=2))
            return
        w = state.get("whisper") or {}
        w_part = f' whisper[{w.get("status", "none")}]="{w.get("text", "")}"' if w.get("text") else ""
        chg_part = f" changed={str(changed).lower()}" if changed is not None else ""
        print(
            f"KESTREL TRIM [{source}] rev={state.get('trim_rev', 0)} "
            f"glide={state.get('glide_override', 'AUTO')} "
            f"gate={state.get('gate_directive', 'RUN')}{w_part}{chg_part}"
        )
        if diag is not None:
            status = "ok" if diag.get("ok") else "degraded"
            if diag.get("corrupt_quarantined") and not diag.get("state_exists"):
                st_label = "quarantined"
            elif diag.get("state_exists"):
                st_label = "ok"
            else:
                st_label = "missing"
            warns = ",".join(diag.get("warnings") or []) or "none"
            hint = str(diag.get("recovery_hint") or "")
            hint_part = f' hint="{hint}"' if hint else ""
            print(
                f"KESTREL DIAG status={status} lock={diag.get('lock_status', 'unknown')} "
                f"state={st_label} convs={diag.get('tracked_conversations', 0)} "
                f"warnings={warns}{hint_part}"
            )

    fallback_reason: str | None = None
    if not patch:
        if not args.offline:
            req = urllib.request.Request(f"{live_url}/api/dyad", headers=_auth_headers(), method="GET")
            try:
                with urllib.request.urlopen(req, timeout=1.0) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                    if isinstance(data, dict) and isinstance(data.get("dyad"), dict):
                        _fmt_trim(data["dyad"], "live")
                        return 0
            except urllib.error.HTTPError as exc:
                fallback_reason = f"live_http_{exc.code}"
            except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError, ValueError):
                fallback_reason = "live_unreachable"
        try:
            offline_state = dyad.get_public_dyad_state(run_dir)
        except OSError as exc:
            sys.stderr.write(f"kestrel.py trim: {dyad._collapse_ws(str(exc))}\n")
            return 2
        _fmt_trim(offline_state, "offline", fallback_reason=fallback_reason)
        return 0

    if not args.offline:
        headers = _auth_headers()
        headers["Content-Type"] = "application/json"
        headers["Origin"] = live_url
        req = urllib.request.Request(
            f"{live_url}/api/dyad/trim",
            data=json.dumps(patch, separators=(",", ":")).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=1.0) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                if isinstance(data, dict) and isinstance(data.get("dyad"), dict):
                    _fmt_trim(data["dyad"], "live", bool(data.get("changed", False)))
                    return 0
        except urllib.error.HTTPError as exc:
            if exc.code in (404, 502, 504):
                fallback_reason = f"live_http_{exc.code}"
            else:
                sys.stderr.write(f"kestrel.py trim: HTTP {exc.code}: {_clean_http_error(exc)}\n")
                return 2
        except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError, ValueError):
            fallback_reason = "live_unreachable"

    try:
        state, changed = dyad.update_trim(run_dir, patch)
    except dyad.DyadLockError as exc:
        sys.stderr.write(f"kestrel.py trim: {dyad._collapse_ws(str(exc))} — retry once concurrent update finishes\n")
        return 2
    except (ValueError, OSError) as exc:
        sys.stderr.write(f"kestrel.py trim: {dyad._collapse_ws(str(exc))}\n")
        return 2
    _fmt_trim(state, "offline", changed, fallback_reason=fallback_reason)
    return 0


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args:
        if getattr(sys, "frozen", False):
            return _cmd_launch([])
        _print_usage()
        return 0
    if args[0] in ("-h", "--help"):
        _print_usage()
        return 0

    cmd, rest = args[0], args[1:]
    if cmd == "serve":
        return _cmd_serve(rest)
    if cmd == "launch":
        return _cmd_launch(rest)
    if cmd == "stop":
        return _cmd_stop(rest)
    if cmd == "update":
        return _cmd_update(rest)
    if cmd == "pair":
        return _cmd_pair(rest)
    if cmd == "adapters":
        return _cmd_adapters(rest)
    if cmd == "mcp":
        return _cmd_mcp(rest)
    if cmd == "pulse":
        return _cmd_pulse(rest)
    if cmd == "fleet":
        return _cmd_fleet(rest)
    if cmd == "grade":
        return _cmd_grade(rest)
    if cmd == "trim":
        return _cmd_trim(rest)
    if cmd == "proxy":
        return _cmd_proxy(rest)

    sys.stderr.write(f"kestrel.py: unknown command '{cmd}'\n")
    _print_usage()
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
