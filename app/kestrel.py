#!/usr/bin/env python3
"""Project Kestrel — unified cross-platform CLI launcher (stdlib only)."""

from __future__ import annotations

import argparse
import json
import ntpath
import os
import pathlib
import shutil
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
from security import is_loopback_host, load_or_create_token  # noqa: E402

DEFAULT_HOST = "127.0.0.1:4242"


def _default_run_dir() -> pathlib.Path:
    env_run = os.environ.get("KESTREL_RUN_DIR", "").strip()
    if env_run:
        return pathlib.Path(env_run).expanduser()
    return APP_DIR / ".run"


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


def _health_url_for(url: str) -> str:
    parts = urllib.parse.urlsplit(url)
    if parts.scheme and parts.netloc:
        return f"{parts.scheme}://{parts.netloc}/health"
    return f"http://{DEFAULT_HOST}/health"


def _probe_health(health_url: str, timeout: float = 1.5) -> bool:
    try:
        with urllib.request.urlopen(health_url, timeout=timeout) as resp:
            return int(getattr(resp, "status", 0) or resp.getcode()) == 200
    except (urllib.error.URLError, OSError, ValueError):
        return False


def _print_usage() -> None:
    print(
        "usage: kestrel.py <command> [args...]\n"
        "\n"
        "commands:\n"
        "  serve [args...]            Run the Kestrel HTTP/SSE telemetry server (server.py)\n"
        "  launch [options]           Ensure server is running and open the dashboard\n"
        "  pair [options]             Print pairing URL (and optional UTF-8 QR via qrencode)\n"
        "  adapters doctor [--json]   Probe all telemetry adapters in REGISTRY\n"
        "  proxy [args...]            Run the opt-in OpenAI-compatible logging proxy (proxy.py)"
    )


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
    args = parser.parse_args(argv)

    if args.url:
        url = _apply_compact_query(args.url) if args.compact else args.url
    else:
        url = _default_launch_url(compact=args.compact)

    if not args.no_start:
        health_url = _health_url_for(url)
        if not _probe_health(health_url, timeout=1.5):
            run_dir = _default_run_dir()
            run_dir.mkdir(parents=True, exist_ok=True)
            log_path = run_dir / "serve.log"
            with open(log_path, "ab") as log_fh:
                subprocess.Popen(
                    [sys.executable, str(pathlib.Path(__file__).resolve()), "serve"],
                    stdin=subprocess.DEVNULL,
                    stdout=log_fh,
                    stderr=log_fh,
                    start_new_session=True,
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
            start_new_session=True,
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


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args or args[0] in ("-h", "--help"):
        _print_usage()
        return 0

    cmd, rest = args[0], args[1:]
    if cmd == "serve":
        return _cmd_serve(rest)
    if cmd == "launch":
        return _cmd_launch(rest)
    if cmd == "pair":
        return _cmd_pair(rest)
    if cmd == "adapters":
        return _cmd_adapters(rest)
    if cmd == "proxy":
        return _cmd_proxy(rest)

    sys.stderr.write(f"kestrel.py: unknown command '{cmd}'\n")
    _print_usage()
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
