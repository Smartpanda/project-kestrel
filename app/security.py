#!/usr/bin/env python3
"""Project Kestrel — pairing token, Host/Origin CSRF guard, and snippet redaction."""

from __future__ import annotations

import hashlib
import hmac
import http.cookies
import ipaddress
import os
import pathlib
import secrets
import tempfile
import threading
import time
import urllib.parse
from typing import Any, Iterable, Mapping

PAIRING_COOKIE = "kestrel_session"
SNIPPETS_COOKIE = "kestrel_snippets"
TOKEN_FILENAME = "pairing_token"

REMOTE_HEADERS: tuple[str, ...] = (
    "X-Forwarded-For",
    "X-Forwarded-Proto",
    "Tailscale-User-Login",
    "Cf-Connecting-Ip",
    "Cf-Access-Jwt-Assertion",
)

PUBLIC_EXACT_PATHS: frozenset[str] = frozenset(
    {
        "/pair",
        "/manifest.webmanifest",
        "/sw.js",
        "/health",
    }
)

LOOPBACK_HOSTS: frozenset[str] = frozenset({"127.0.0.1", "localhost", "::1", "::ffff:127.0.0.1"})

MAX_PAIR_FAILURES = 5
PAIR_BACKOFF_S = 1.0
_MAX_TRACKED_IPS = 1024

_CONTAINER_KEYS: tuple[str, ...] = (
    "current",
    "history",
    "chats",
    "conversations",
    "conversation",
    "calls",
    "agents",
    "units",
    "events",
)
_SNIPPET_KEYS: tuple[str, ...] = ("task", "prompt_snippet")


def is_loopback_ip(raw_ip: str) -> bool:
    ip_str = (raw_ip or "").strip().strip("[]")
    if not ip_str:
        return False
    if ip_str in LOOPBACK_HOSTS:
        return True
    try:
        addr = ipaddress.ip_address(ip_str)
    except ValueError:
        return False
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        return addr.ipv4_mapped.is_loopback
    return addr.is_loopback


def is_loopback_host(host: str) -> bool:
    h = (host or "").strip().lower().strip("[]")
    if h == "localhost":
        return True
    return is_loopback_ip(h)


def read_existing_token(run_dir: pathlib.Path | None = None) -> str:
    env_tok = os.environ.get("KESTREL_PAIRING_TOKEN", "").strip()
    if env_tok:
        return env_tok
    if run_dir is None:
        return ""
    token_path = pathlib.Path(run_dir) / TOKEN_FILENAME
    try:
        if token_path.is_file():
            return token_path.read_text(encoding="utf-8").strip()
    except OSError:
        return ""
    return ""


def load_or_create_token(run_dir: pathlib.Path) -> str:
    env_tok = os.environ.get("KESTREL_PAIRING_TOKEN", "").strip()
    if env_tok:
        return env_tok
    run_path = pathlib.Path(run_dir)
    token_path = run_path / TOKEN_FILENAME
    existing = read_existing_token(run_path)
    if existing:
        try:
            mode = token_path.stat().st_mode & 0o777
            if mode != 0o600:
                os.chmod(token_path, 0o600)
        except OSError:
            pass
        return existing

    run_path.mkdir(parents=True, exist_ok=True)
    token = secrets.token_urlsafe(32)
    fd, tmp_name = tempfile.mkstemp(prefix=".pairing_token.", dir=str(run_path))
    tmp_path = pathlib.Path(tmp_name)
    try:
        os.chmod(tmp_path, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(token + "\n")
        os.replace(tmp_path, token_path)
        os.chmod(token_path, 0o600)
    except Exception:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    return token


def check_token(expected: str, supplied: str) -> bool:
    if not expected or not supplied:
        return False
    return hmac.compare_digest(expected.encode("utf-8"), supplied.encode("utf-8"))


def session_cookie_value(token: str) -> str:
    return hmac.new(token.encode("utf-8"), b"kestrel-session", hashlib.sha256).hexdigest()


def check_session_cookie(token: str, cookie_val: str) -> bool:
    if not token or not cookie_val:
        return False
    expected = session_cookie_value(token)
    return hmac.compare_digest(expected.encode("utf-8"), cookie_val.encode("utf-8"))


def parse_cookies(cookie_header: str) -> dict[str, str]:
    if not cookie_header:
        return {}
    jar = http.cookies.SimpleCookie()
    try:
        jar.load(cookie_header)
        out = {k: m.value for k, m in jar.items()}
        if out:
            return out
    except http.cookies.CookieError:
        pass
    out = {}
    for part in cookie_header.split(";"):
        if "=" not in part:
            continue
        key, val = part.split("=", 1)
        key = key.strip()
        if key:
            out[key] = val.strip()
    return out


def is_https_request(headers: Mapping[str, str]) -> bool:
    proto = str(headers.get("X-Forwarded-Proto") or "").split(",", 1)[0].strip().lower()
    return proto == "https"


def build_session_cookie(token: str, *, secure: bool = False) -> str:
    parts = [
        f"{PAIRING_COOKIE}={session_cookie_value(token)}",
        "HttpOnly",
        "SameSite=Strict",
        "Path=/",
    ]
    if secure:
        parts.append("Secure")
    return "; ".join(parts)


def build_snippets_cookie(show: bool, *, secure: bool = False) -> str:
    if show:
        parts = [f"{SNIPPETS_COOKIE}=1", "SameSite=Strict", "Path=/"]
    else:
        parts = [f"{SNIPPETS_COOKIE}=", "Max-Age=0", "SameSite=Strict", "Path=/"]
    if secure:
        parts.append("Secure")
    return "; ".join(parts)


def extract_bearer_token(headers: Mapping[str, str]) -> str:
    raw = str(headers.get("Authorization") or "").strip()
    if not raw:
        return ""
    parts = raw.split(None, 1)
    if len(parts) != 2 or parts[0].lower() != "bearer":
        return ""
    return parts[1].strip()


def client_ip(handler: Any) -> str:
    headers = getattr(handler, "headers", None) or {}
    cf_ip = str(headers.get("Cf-Connecting-Ip") or "").strip()
    if cf_ip:
        return cf_ip
    xff = str(headers.get("X-Forwarded-For") or "").split(",", 1)[0].strip()
    if xff:
        return xff
    addr = getattr(handler, "client_address", None)
    if isinstance(addr, tuple) and addr:
        return str(addr[0]).strip()
    return ""


def is_remote_request(handler: Any) -> bool:
    addr = getattr(handler, "client_address", None)
    peer_ip = str(addr[0]).strip() if isinstance(addr, tuple) and addr else ""
    if peer_ip and not is_loopback_ip(peer_ip):
        return True
    headers = getattr(handler, "headers", None) or {}
    for name in REMOTE_HEADERS:
        val = headers.get(name)
        if val is not None and str(val).strip():
            return True
    return False


def is_public_path(path: str) -> bool:
    if path in PUBLIC_EXACT_PATHS:
        return True
    return (
        path.startswith("/icons/")
        or path.startswith("/sfx/")
        or path.startswith("/favicon.")
    )


def _parse_host_port(raw: str) -> tuple[str, int | None] | None:
    s = (raw or "").strip().lower()
    if not s or any(ch.isspace() or ch in "/\\@?#\x00" for ch in s):
        return None
    if s.startswith("["):
        end = s.find("]")
        if end < 0:
            return None
        host = s[1:end]
        rest = s[end + 1 :]
        if not host:
            return None
        if not rest:
            return host, None
        if not rest.startswith(":"):
            return None
        port_s = rest[1:]
        if not port_s.isdigit():
            return None
        port = int(port_s)
        return (host, port) if 1 <= port <= 65535 else None
    if s.count(":") > 1:
        # Bare IPv6 without brackets.
        return None
    if ":" in s:
        host, port_s = s.rsplit(":", 1)
        if not host or not port_s.isdigit():
            return None
        port = int(port_s)
        return (host, port) if 1 <= port <= 65535 else None
    return s, None


def normalize_allowed_hosts(entries: Iterable[str]) -> frozenset[str]:
    out: set[str] = set()
    for entry in entries:
        for part in str(entry or "").split(","):
            s = part.strip().lower()
            if not s:
                continue
            parsed = _parse_host_port(s)
            if parsed is None:
                continue
            host, port = parsed
            if port is None:
                out.add(host)
            else:
                out.add(f"[{host}]:{port}" if ":" in host else f"{host}:{port}")
    return frozenset(out)


def is_allowed_host(
    raw_host: str,
    bind_host: str,
    bind_port: int,
    allowed_hosts: Iterable[str] = (),
) -> bool:
    parsed = _parse_host_port(raw_host)
    if parsed is None:
        return False
    req_host, req_port = parsed

    local_hosts = {"127.0.0.1", "localhost", "::1"}
    bind_clean = (bind_host or "").strip().lower().strip("[]")
    if bind_clean and bind_clean not in ("0.0.0.0", "::", "*"):
        local_hosts.add(bind_clean)

    if req_host in local_hosts and (req_port is None or req_port == bind_port):
        return True

    for entry in allowed_hosts:
        ep = _parse_host_port(entry)
        if ep is None:
            continue
        ahost, aport = ep
        if req_host == ahost and (aport is None or req_port == aport):
            return True
    return False


def is_same_origin(origin: str, request_host: str, *, is_https: bool = False) -> bool:
    raw = (origin or "").strip()
    if not raw or raw.lower() == "null":
        return False
    try:
        parsed = urllib.parse.urlsplit(raw)
    except ValueError:
        return False
    scheme = parsed.scheme.lower()
    if scheme not in ("http", "https"):
        return False
    if parsed.path not in ("", "/") or parsed.query or parsed.fragment:
        return False
    if parsed.username is not None or parsed.password is not None:
        return False
    expected_scheme = "https" if is_https else "http"
    if scheme != expected_scheme:
        return False

    orig_hp = _parse_host_port(parsed.netloc)
    req_hp = _parse_host_port(request_host)
    if orig_hp is None or req_hp is None:
        return False
    default_port = 443 if scheme == "https" else 80
    oh, op = orig_hp[0], orig_hp[1] if orig_hp[1] is not None else default_port
    rh, rp = req_hp[0], req_hp[1] if req_hp[1] is not None else default_port
    return oh == rh and op == rp


class PairRateLimiter:
    """Thread-safe per-IP failure tracker with 1s backoff after 5 failures."""

    def __init__(self, max_failures: int = MAX_PAIR_FAILURES, backoff_s: float = PAIR_BACKOFF_S) -> None:
        self._max_failures = max(1, int(max_failures))
        self._backoff_s = max(0.0, float(backoff_s))
        self._lock = threading.Lock()
        self._failures: dict[str, int] = {}
        self._blocked_until: dict[str, float] = {}

    def remaining_backoff(self, ip: str) -> float:
        key = ip or "unknown"
        now = time.monotonic()
        with self._lock:
            until = self._blocked_until.get(key, 0.0)
            return max(0.0, until - now)

    def record_failure(self, ip: str) -> float:
        key = ip or "unknown"
        now = time.monotonic()
        with self._lock:
            if len(self._failures) >= _MAX_TRACKED_IPS and key not in self._failures:
                oldest = next(iter(self._failures))
                self._failures.pop(oldest, None)
                self._blocked_until.pop(oldest, None)
            count = self._failures.get(key, 0) + 1
            self._failures[key] = count
            if count >= self._max_failures:
                self._blocked_until[key] = now + self._backoff_s
                return self._backoff_s
            return 0.0

    def reset(self, ip: str) -> None:
        key = ip or "unknown"
        with self._lock:
            self._failures.pop(key, None)
            self._blocked_until.pop(key, None)

    def failures(self, ip: str) -> int:
        key = ip or "unknown"
        with self._lock:
            return self._failures.get(key, 0)


def _redact_node(obj: Any, mark_root: bool = False) -> Any:
    if isinstance(obj, list):
        return [_redact_node(item, mark_root=False) for item in obj]
    if not isinstance(obj, dict):
        return obj

    cloned: dict[str, Any] = dict(obj)
    touched = False
    for key in _SNIPPET_KEYS:
        if key in cloned:
            cloned[key] = ""
            touched = True
    for key in _CONTAINER_KEYS:
        if key in cloned:
            cloned[key] = _redact_node(cloned[key], mark_root=False)
            touched = True
    if touched or mark_root:
        cloned["redacted"] = True
    return cloned


def redact_payload(payload: Any, remote: bool, show_snippets: bool) -> Any:
    """Redact task/prompt_snippet fields per connection without mutating input."""
    if not remote or show_snippets:
        return payload
    return _redact_node(payload, mark_root=True)
