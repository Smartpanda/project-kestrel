#!/usr/bin/env python3
"""Stdlib CLI pusher: package local TokenLabEngine telemetry and POST to /api/push."""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import pathlib
import sys
import time
import urllib.error
import urllib.request
from typing import Any

SCRIPT_DIR = pathlib.Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from security import read_existing_token  # noqa: E402
from token_lab_engine import TokenLabEngine  # noqa: E402

RUN_DIR = pathlib.Path(os.environ.get("KESTREL_RUN_DIR", "").strip() or (SCRIPT_DIR / ".run")).expanduser()


def _now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def build_push_payload(engine: TokenLabEngine, machine_name: str) -> dict[str, Any]:
    usage = engine.get_usage()
    quota = engine.get_quota()
    rubric = usage.get("rubric_v2") if isinstance(usage.get("rubric_v2"), dict) else {}
    context_health = {
        "s1_rate_pct": rubric.get("s1_rate_pct", 100.0),
        "lean_call_rate_pct": rubric.get("lean_call_rate_pct", 100.0),
        "lock_breaches_24h": rubric.get("lock_breaches_24h", 0),
        "lock_breaches_total": rubric.get("lock_breaches_total", 0),
        "anti_cobra_flags": rubric.get("anti_cobra_flags", {}),
    }
    orchestrator_efficiency = {
        "score": rubric.get("score", 100),
        "grade": rubric.get("grade", "A"),
        "median_t_task": rubric.get("median_t_task", 0),
        "glide_path": rubric.get("glide_path", {}),
        "three_tier": rubric.get("three_tier", {}),
    }
    return {
        "machine_name": machine_name,
        "timestamp": _now_iso(),
        "usage": usage,
        "quota": quota,
        "context_health": context_health,
        "orchestrator_efficiency": orchestrator_efficiency,
    }


def post_push(server_url: str, payload: dict[str, Any], token: str = "", timeout_s: float = 5.0) -> dict[str, Any]:
    endpoint = server_url.rstrip("/") + "/api/push"
    body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json",
        "User-Agent": "ProjectKestrelPush/1.0",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(endpoint, data=body, headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=timeout_s) as resp:
        raw = resp.read().decode("utf-8", errors="replace")
        return json.loads(raw) if raw.strip() else {"status": "ok"}


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Push local Project Kestrel Token Lab telemetry to a Kestrel server."
    )
    parser.add_argument(
        "--server",
        default=os.environ.get("KESTREL_SERVER_URL", "http://127.0.0.1:4242"),
        help="Target server base URL (default: $KESTREL_SERVER_URL or http://127.0.0.1:4242)",
    )
    parser.add_argument(
        "--token",
        default=os.environ.get("KESTREL_PUSH_TOKEN", ""),
        help="Optional Bearer token (default: $KESTREL_PUSH_TOKEN)",
    )
    parser.add_argument(
        "--machine",
        default=os.environ.get("KESTREL_MACHINE_NAME", ""),
        help="Machine name to report (default: hostname)",
    )
    parser.add_argument(
        "--gemini-dir",
        default=os.environ.get("KESTREL_GEMINI_DIR", ""),
        help="Path to local antigravity directory (default: ~/.gemini/antigravity)",
    )
    parser.add_argument(
        "--once",
        action="store_true",
        help="Send a single telemetry push and exit.",
    )
    parser.add_argument(
        "--interval",
        type=float,
        default=60.0,
        help="Loop interval in seconds when not using --once (default: 60).",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    engine = TokenLabEngine(
        gemini_dir=args.gemini_dir or None,
        host_name=args.machine or None,
        toy_feed_urls=(),
    )
    machine = engine.host_name
    interval = max(5.0, float(args.interval))
    auth_token = (args.token or "").strip() or read_existing_token(RUN_DIR)

    while True:
        payload = build_push_payload(engine, machine)
        try:
            res = post_push(args.server, payload, token=auth_token)
            print(
                f"[push_client] ok machine={machine} convs={payload['usage'].get('total_conversations', 0)} "
                f"resp={res.get('status', 'ok')}",
                flush=True,
            )
            if args.once:
                return 0
        except (urllib.error.URLError, urllib.error.HTTPError, OSError, json.JSONDecodeError) as exc:
            print(f"[push_client] failed posting to {args.server.rstrip('/')}/api/push: {exc}", file=sys.stderr, flush=True)
            if args.once:
                return 1
        time.sleep(interval)


if __name__ == "__main__":
    sys.exit(main())
