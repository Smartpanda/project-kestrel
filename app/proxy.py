#!/usr/bin/env python3
"""Opt-in OpenAI-compatible HTTP(S) logging proxy for Project Kestrel.

Forwards `/v1/*` requests verbatim to an upstream OpenAI-compatible API,
captures token usage from JSON and SSE responses into `proxy_events.jsonl`
as normalized `UsageEvent(source="proxy")` lines, and NEVER logs
`Authorization` headers or prompt/message content.
"""

from __future__ import annotations

import argparse
import datetime as dt
import http.client
import json
import os
import pathlib
import re
import socket
import ssl
import sys
import threading
import time
import urllib.parse
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

APP_DIR = pathlib.Path(__file__).resolve().parent
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from adapters.schema import SCHEMA, UsageEvent
from security import is_loopback_host

DEFAULT_LISTEN = "127.0.0.1:4243"
DEFAULT_UPSTREAM = "https://api.openai.com"
DEFAULT_TIMEOUT_S = 600.0
MAX_LOG_BYTES = 10 * 1024 * 1024
SSE_READ_SIZE = 8192
MAX_SESSION_LEN = 128

USAGE_ENDPOINTS = frozenset({
    "/v1/chat/completions",
    "/v1/completions",
    "/v1/responses",
    "/v1/embeddings",
})

INJECT_USAGE_ENDPOINTS = frozenset({
    "/v1/chat/completions",
    "/v1/completions",
})

HOP_BY_HOP_HEADERS = frozenset({
    "connection",
    "keep-alive",
    "proxy-authenticate",
    "proxy-authorization",
    "te",
    "trailers",
    "transfer-encoding",
    "upgrade",
})

_SESSION_SAFE_RE = re.compile(r"[^A-Za-z0-9._:@-]+")


def default_log_path() -> pathlib.Path:
    """Resolve default proxy JSONL event log path."""
    env_log = os.environ.get("KESTREL_PROXY_LOG", "").strip()
    if env_log:
        return pathlib.Path(env_log).expanduser()
    env_run = os.environ.get("KESTREL_RUN_DIR", "").strip()
    run_dir = pathlib.Path(env_run).expanduser() if env_run else (APP_DIR / ".run")
    return run_dir / "proxy_events.jsonl"


def _default_host_name() -> str:
    env_name = os.environ.get("KESTREL_MACHINE_NAME", "").strip()
    if env_name:
        return env_name
    try:
        return socket.gethostname().split(".")[0] or "local"
    except OSError:
        return "local"


def _strict_nonneg_int(val: Any) -> int | None:
    if isinstance(val, bool) or not isinstance(val, int) or val < 0:
        return None
    return val


def sanitize_session_id(raw: str | None, model: str, ts: float) -> str:
    """Sanitize X-Kestrel-Session header or build deterministic fallback ID."""
    if raw:
        cleaned = _SESSION_SAFE_RE.sub("-", raw.strip()).strip("-")
        if cleaned:
            return cleaned[:MAX_SESSION_LEN]
    date_utc = dt.datetime.fromtimestamp(ts, tz=dt.timezone.utc).strftime("%Y-%m-%d")
    safe_model = _SESSION_SAFE_RE.sub("-", (model or "unknown").strip()).strip("-") or "unknown"
    return f"proxy:{safe_model}:{date_utc}"[:MAX_SESSION_LEN]


def parse_listen(listen: str) -> tuple[str, int]:
    """Parse `host:port` or `[ipv6]:port` listen address."""
    raw = (listen or "").strip()
    if not raw:
        raise ValueError("listen address must not be empty")
    if raw.startswith("["):
        end = raw.find("]")
        if end == -1:
            raise ValueError(f"invalid IPv6 listen address: {listen!r}")
        host = raw[1:end]
        rest = raw[end + 1 :]
        if not rest.startswith(":"):
            raise ValueError(f"listen address missing port: {listen!r}")
        port_str = rest[1:]
    else:
        if ":" not in raw:
            raise ValueError(f"listen address missing port: {listen!r}")
        host, port_str = raw.rsplit(":", 1)
    host = host.strip()
    if not host:
        raise ValueError(f"listen address missing host: {listen!r}")
    try:
        port = int(port_str)
    except ValueError as exc:
        raise ValueError(f"invalid port in listen address: {listen!r}") from exc
    if port < 0 or port > 65535:
        raise ValueError(f"port out of range (0-65535): {port}")
    return host, port


def parse_upstream(upstream: str) -> tuple[str, str, int, str]:
    """Parse upstream HTTP(S) base URL into (scheme, host, port, base_path)."""
    parsed = urllib.parse.urlsplit((upstream or "").strip())
    scheme = parsed.scheme.lower()
    if scheme not in ("http", "https"):
        raise ValueError(f"upstream must use http:// or https://, got {upstream!r}")
    if not parsed.hostname:
        raise ValueError(f"upstream missing host: {upstream!r}")
    port = parsed.port
    if port is None:
        port = 443 if scheme == "https" else 80
    base_path = parsed.path.rstrip("/")
    return scheme, parsed.hostname, port, base_path


def _default_port(scheme: str) -> int:
    return 443 if scheme == "https" else 80


def _hop_by_hop_names(headers: list[tuple[str, str]]) -> set[str]:
    names = set(HOP_BY_HOP_HEADERS)
    for k, v in headers:
        if k.lower() == "connection":
            for part in v.split(","):
                tok = part.strip().lower()
                if tok:
                    names.add(tok)
    return names


def extract_usage_from_dict(payload: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
    """Extract (usage_dict, model) from Chat/Completions/Embeddings/Responses JSON."""
    if not isinstance(payload, dict):
        return None, ""
    model_raw = payload.get("model")
    model = model_raw.strip() if isinstance(model_raw, str) and model_raw.strip() else ""

    usage = payload.get("usage")
    if isinstance(usage, dict):
        return usage, model

    # Responses API SSE terminal event carries usage under response.usage.
    resp_obj = payload.get("response")
    if isinstance(resp_obj, dict):
        resp_model_raw = resp_obj.get("model")
        if not model and isinstance(resp_model_raw, str) and resp_model_raw.strip():
            model = resp_model_raw.strip()
        resp_usage = resp_obj.get("usage")
        if isinstance(resp_usage, dict):
            return resp_usage, model

    return None, model


def parse_token_counts(usage: dict[str, Any]) -> tuple[int, int, int, int, int] | None:
    """Return (input, cached_input, output, reasoning, context) or None if empty."""
    if not isinstance(usage, dict):
        return None

    in_raw = usage.get("prompt_tokens")
    if in_raw is None:
        in_raw = usage.get("input_tokens")
    in_tok = _strict_nonneg_int(in_raw) or 0

    out_raw = usage.get("completion_tokens")
    if out_raw is None:
        out_raw = usage.get("output_tokens")
    out_tok = _strict_nonneg_int(out_raw) or 0

    cached_tok = 0
    for details_key in ("prompt_tokens_details", "input_tokens_details"):
        details = usage.get(details_key)
        if isinstance(details, dict):
            c = _strict_nonneg_int(details.get("cached_tokens"))
            if c is not None:
                cached_tok = c
                break

    reasoning_tok = 0
    for details_key in ("completion_tokens_details", "output_tokens_details"):
        details = usage.get(details_key)
        if isinstance(details, dict):
            r = _strict_nonneg_int(details.get("reasoning_tokens"))
            if r is not None:
                reasoning_tok = r
                break

    if in_tok == 0 and out_tok == 0 and cached_tok == 0 and reasoning_tok == 0:
        return None

    # OpenAI usage already includes cached tokens inside prompt_tokens/input_tokens.
    ctx_tok = in_tok
    return in_tok, cached_tok, out_tok, reasoning_tok, ctx_tok


class _SSEUsageExtractor:
    """Incrementally parses SSE `data:` frames without buffering the stream."""

    def __init__(self) -> None:
        self._buf = b""
        self.usage: dict[str, Any] | None = None
        self.model: str = ""

    def feed(self, chunk: bytes) -> None:
        self._buf += chunk
        while True:
            idx = self._buf.find(b"\n")
            if idx == -1:
                break
            line = self._buf[:idx].rstrip(b"\r")
            self._buf = self._buf[idx + 1 :]
            self._handle_line(line)

    def finish(self) -> None:
        if self._buf:
            self._handle_line(self._buf.rstrip(b"\r"))
            self._buf = b""

    def _handle_line(self, raw_line: bytes) -> None:
        if not raw_line.startswith(b"data:"):
            return
        data_bytes = raw_line[5:].strip()
        if not data_bytes or data_bytes == b"[DONE]":
            return
        try:
            obj = json.loads(data_bytes.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return
        if not isinstance(obj, dict):
            return
        usage, model = extract_usage_from_dict(obj)
        if model:
            self.model = model
        if usage is not None:
            self.usage = usage


class ProxyEventLogger:
    """Thread-safe JSONL writer with 10 MB rotation and 0600 permissions."""

    def __init__(
        self,
        log_path: pathlib.Path,
        *,
        host_name: str = "",
        max_bytes: int = MAX_LOG_BYTES,
    ) -> None:
        self.log_path = pathlib.Path(log_path).expanduser()
        self.host_name = host_name or _default_host_name()
        self.max_bytes = max_bytes
        self._lock = threading.Lock()

    def record(
        self,
        *,
        endpoint: str,
        model: str,
        usage: dict[str, Any],
        session_header: str | None = None,
        ts: float | None = None,
    ) -> UsageEvent | None:
        counts = parse_token_counts(usage)
        if counts is None:
            return None
        in_tok, cached_tok, out_tok, reasoning_tok, ctx_tok = counts
        now_ts = time.time() if ts is None else float(ts)
        final_model = (model or "unknown").strip() or "unknown"
        session_id = sanitize_session_id(session_header, final_model, now_ts)

        ev = UsageEvent(
            schema=SCHEMA,
            source="proxy",
            host=self.host_name,
            session_id=session_id,
            parent_session_id="",
            is_subagent=False,
            title=f"proxy:{final_model}",
            ts=now_ts,
            turn=0,
            model=final_model,
            input_tokens=in_tok,
            cached_input_tokens=cached_tok,
            cache_write_tokens=0,
            output_tokens=out_tok,
            reasoning_tokens=reasoning_tok,
            context_tokens=ctx_tok,
            context_limit=None,
            tool_name=endpoint,
            prompt_snippet="",
            dedupe_key=f"proxy:{uuid.uuid4().hex}",
        )
        ev.validate()
        line = (json.dumps(ev.to_dict(), ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")

        with self._lock:
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
            try:
                if self.log_path.exists() and self.log_path.stat().st_size >= self.max_bytes:
                    rotated = self.log_path.with_name(self.log_path.name + ".1")
                    os.replace(self.log_path, rotated)
            except OSError:
                pass
            fd = os.open(
                str(self.log_path),
                os.O_WRONLY | os.O_CREAT | os.O_APPEND,
                0o600,
            )
            try:
                os.write(fd, line)
            finally:
                os.close(fd)
        return ev


def _maybe_prepare_request_body(
    body_bytes: bytes,
    req_path: str,
    *,
    no_inject_usage: bool,
) -> tuple[bytes, bool, str]:
    """Inspect JSON request body; inject stream_options.include_usage if needed."""
    if not body_bytes or req_path not in USAGE_ENDPOINTS:
        return body_bytes, False, ""
    try:
        obj = json.loads(body_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return body_bytes, False, ""
    if not isinstance(obj, dict):
        return body_bytes, False, ""

    req_model = obj.get("model")
    model = req_model.strip() if isinstance(req_model, str) and req_model.strip() else ""
    is_stream = obj.get("stream") is True

    if is_stream and not no_inject_usage and req_path in INJECT_USAGE_ENDPOINTS:
        opts = obj.get("stream_options")
        if not isinstance(opts, dict):
            obj["stream_options"] = {"include_usage": True}
            body_bytes = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        elif "include_usage" not in opts:
            opts["include_usage"] = True
            body_bytes = json.dumps(obj, ensure_ascii=False).encode("utf-8")

    return body_bytes, is_stream, model


def _read_request_body(handler: BaseHTTPRequestHandler) -> bytes:
    te = handler.headers.get("Transfer-Encoding", "").lower()
    if "chunked" in te:
        chunks: list[bytes] = []
        while True:
            size_line = handler.rfile.readline()
            if not size_line:
                break
            size_str = size_line.split(b";", 1)[0].strip()
            if not size_str:
                continue
            size = int(size_str, 16)
            if size == 0:
                while True:
                    trailer = handler.rfile.readline()
                    if not trailer or trailer in (b"\r\n", b"\n"):
                        break
                break
            chunks.append(handler.rfile.read(size))
            handler.rfile.readline()
        return b"".join(chunks)

    raw_len = handler.headers.get("Content-Length")
    if not raw_len:
        return b""
    try:
        length = int(raw_len.strip())
    except ValueError:
        return b""
    if length <= 0:
        return b""
    return handler.rfile.read(length)


class KestrelProxyServer(ThreadingHTTPServer):
    """Threaded OpenAI-compatible logging proxy server."""

    daemon_threads = True
    allow_reuse_address = True

    def __init__(
        self,
        server_address: tuple[str, int],
        *,
        upstream: str = DEFAULT_UPSTREAM,
        log_path: pathlib.Path | None = None,
        allow_remote: bool = False,
        no_inject_usage: bool = False,
        timeout: float = DEFAULT_TIMEOUT_S,
        host_name: str = "",
        max_log_bytes: int = MAX_LOG_BYTES,
        quiet: bool = False,
    ) -> None:
        host = server_address[0]
        if not is_loopback_host(host) and not allow_remote:
            raise ValueError(
                f"refusing non-loopback bind {host!r} without --allow-remote"
            )
        scheme, up_host, up_port, up_base_path = parse_upstream(upstream)
        self.upstream_scheme = scheme
        self.upstream_host = up_host
        self.upstream_port = up_port
        self.upstream_base_path = up_base_path
        self.no_inject_usage = bool(no_inject_usage)
        self.upstream_timeout = float(timeout)
        self.quiet = bool(quiet)
        self.event_logger = ProxyEventLogger(
            log_path or default_log_path(),
            host_name=host_name,
            max_bytes=max_log_bytes,
        )
        super().__init__(server_address, ProxyHandler)


class ProxyHandler(BaseHTTPRequestHandler):
    """Forwards /v1/* verbatim and captures normalized usage events."""

    protocol_version = "HTTP/1.1"

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        srv = self.server
        if isinstance(srv, KestrelProxyServer) and srv.quiet:
            return
        # Never log headers, Authorization, or query strings.
        sys.stderr.write(f"[kestrel-proxy] {self.command} {urllib.parse.urlsplit(self.path).path}\n")

    def _send_json_error(self, status: int, message: str) -> None:
        payload = json.dumps({"error": message}).encode("utf-8")
        try:
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(payload)
            self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass

    def _open_upstream(self, srv: KestrelProxyServer) -> http.client.HTTPConnection:
        if srv.upstream_scheme == "https":
            return http.client.HTTPSConnection(
                srv.upstream_host,
                srv.upstream_port,
                timeout=srv.upstream_timeout,
                context=ssl.create_default_context(),
            )
        return http.client.HTTPConnection(
            srv.upstream_host,
            srv.upstream_port,
            timeout=srv.upstream_timeout,
        )

    def _forward(self) -> None:
        srv = self.server
        assert isinstance(srv, KestrelProxyServer)
        self.close_connection = True

        parts = urllib.parse.urlsplit(self.path)
        req_path = parts.path
        if not req_path.startswith("/v1/"):
            self._send_json_error(404, "not found")
            return

        target_path = f"{srv.upstream_base_path}{req_path}"
        if parts.query:
            target_path = f"{target_path}?{parts.query}"

        session_header = self.headers.get("X-Kestrel-Session")
        raw_body = _read_request_body(self)
        body_bytes, is_stream_req, req_model = _maybe_prepare_request_body(
            raw_body,
            req_path,
            no_inject_usage=srv.no_inject_usage,
        )

        req_header_pairs = list(self.headers.items())
        drop_req = _hop_by_hop_names(req_header_pairs)
        drop_req.update({"host", "content-length", "accept-encoding", "x-kestrel-session"})

        fwd_headers: dict[str, str] = {}
        for k, v in req_header_pairs:
            if k.lower() in drop_req:
                continue
            fwd_headers[k] = v

        default_p = _default_port(srv.upstream_scheme)
        fwd_headers["Host"] = (
            srv.upstream_host
            if srv.upstream_port == default_p
            else f"{srv.upstream_host}:{srv.upstream_port}"
        )
        # Force identity encoding so JSON/SSE parsing never hits gzip payloads.
        fwd_headers["Accept-Encoding"] = "identity"
        if body_bytes or self.command in ("POST", "PUT", "PATCH"):
            fwd_headers["Content-Length"] = str(len(body_bytes))

        conn: http.client.HTTPConnection | None = None
        try:
            conn = self._open_upstream(srv)
            conn.request(
                self.command,
                target_path,
                body=body_bytes if body_bytes else None,
                headers=fwd_headers,
            )
            resp = conn.getresponse()
        except (OSError, http.client.HTTPException):
            if conn is not None:
                conn.close()
            self._send_json_error(502, "upstream connection failed")
            return

        try:
            resp_headers = resp.getheaders()
            drop_resp = _hop_by_hop_names(resp_headers)
            content_type = (resp.getheader("Content-Type") or "").lower()
            is_sse = "text/event-stream" in content_type or is_stream_req
            is_usage_endpoint = req_path in USAGE_ENDPOINTS
            is_ok = 200 <= resp.status < 300

            if is_usage_endpoint and is_ok and not is_sse:
                resp_body = resp.read()
                self._record_json_usage(
                    srv,
                    endpoint=req_path,
                    req_model=req_model,
                    session_header=session_header,
                    resp_body=resp_body,
                )
                self._send_upstream_buffered(resp.status, resp.reason, resp_headers, drop_resp, resp_body)
            else:
                self._stream_upstream_response(
                    srv,
                    resp=resp,
                    resp_headers=resp_headers,
                    drop_resp=drop_resp,
                    endpoint=req_path,
                    req_model=req_model,
                    session_header=session_header,
                    parse_sse=(is_usage_endpoint and is_ok and is_sse),
                )
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        finally:
            conn.close()

    def _send_upstream_buffered(
        self,
        status: int,
        reason: str,
        resp_headers: list[tuple[str, str]],
        drop_resp: set[str],
        body: bytes,
    ) -> None:
        self.send_response(status, reason)
        for k, v in resp_headers:
            kl = k.lower()
            if kl in drop_resp or kl == "content-length":
                continue
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        if self.command != "HEAD" and body:
            self.wfile.write(body)
        self.wfile.flush()

    def _stream_upstream_response(
        self,
        srv: KestrelProxyServer,
        *,
        resp: http.client.HTTPResponse,
        resp_headers: list[tuple[str, str]],
        drop_resp: set[str],
        endpoint: str,
        req_model: str,
        session_header: str | None,
        parse_sse: bool,
    ) -> None:
        self.send_response(resp.status, resp.reason)
        for k, v in resp_headers:
            kl = k.lower()
            if kl in drop_resp or kl == "content-length":
                continue
            self.send_header(k, v)
        self.send_header("Connection", "close")
        self.end_headers()

        if self.command == "HEAD":
            self.wfile.flush()
            return

        extractor = _SSEUsageExtractor() if parse_sse else None
        while True:
            chunk = resp.read1(SSE_READ_SIZE)
            if not chunk:
                break
            if extractor is not None:
                extractor.feed(chunk)
            self.wfile.write(chunk)
            self.wfile.flush()

        if extractor is not None:
            extractor.finish()
            if extractor.usage is not None:
                srv.event_logger.record(
                    endpoint=endpoint,
                    model=extractor.model or req_model,
                    usage=extractor.usage,
                    session_header=session_header,
                )

    def _record_json_usage(
        self,
        srv: KestrelProxyServer,
        *,
        endpoint: str,
        req_model: str,
        session_header: str | None,
        resp_body: bytes,
    ) -> None:
        if not resp_body:
            return
        try:
            payload = json.loads(resp_body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return
        if not isinstance(payload, dict):
            return
        usage, model = extract_usage_from_dict(payload)
        if usage is None:
            return
        srv.event_logger.record(
            endpoint=endpoint,
            model=model or req_model,
            usage=usage,
            session_header=session_header,
        )

    def do_GET(self) -> None:  # noqa: N802
        self._forward()

    def do_POST(self) -> None:  # noqa: N802
        self._forward()

    def do_PUT(self) -> None:  # noqa: N802
        self._forward()

    def do_PATCH(self) -> None:  # noqa: N802
        self._forward()

    def do_DELETE(self) -> None:  # noqa: N802
        self._forward()

    def do_HEAD(self) -> None:  # noqa: N802
        self._forward()

    def do_OPTIONS(self) -> None:  # noqa: N802
        self._forward()


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="kestrel-proxy",
        description="Opt-in OpenAI-compatible logging proxy for Project Kestrel.",
    )
    parser.add_argument(
        "--listen",
        default=DEFAULT_LISTEN,
        help=f"Listen address host:port (default: {DEFAULT_LISTEN})",
    )
    parser.add_argument(
        "--upstream",
        default=DEFAULT_UPSTREAM,
        help=f"Upstream OpenAI-compatible base URL (default: {DEFAULT_UPSTREAM})",
    )
    parser.add_argument(
        "--log-path",
        default="",
        help="Path to proxy_events.jsonl (default: $KESTREL_PROXY_LOG or <run_dir>/proxy_events.jsonl)",
    )
    parser.add_argument(
        "--allow-remote",
        action="store_true",
        default=False,
        help="Allow binding to a non-loopback address (refused by default).",
    )
    parser.add_argument(
        "--no-inject-usage",
        action="store_true",
        default=False,
        help="Do not inject stream_options.include_usage=true on streaming requests.",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=DEFAULT_TIMEOUT_S,
        help=f"Upstream request timeout in seconds (default: {int(DEFAULT_TIMEOUT_S)})",
    )
    parser.add_argument(
        "--host-name",
        default="",
        help="Override recorded host name (default: $KESTREL_MACHINE_NAME or hostname).",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)

    try:
        host, port = parse_listen(args.listen)
        log_path = pathlib.Path(args.log_path).expanduser() if args.log_path else default_log_path()
        server = KestrelProxyServer(
            (host, port),
            upstream=args.upstream,
            log_path=log_path,
            allow_remote=bool(args.allow_remote),
            no_inject_usage=bool(args.no_inject_usage),
            timeout=args.timeout,
            host_name=args.host_name,
        )
    except ValueError as exc:
        sys.stderr.write(f"kestrel-proxy: {exc}\n")
        return 2

    actual_host, actual_port = server.server_address[0], server.server_address[1]
    print(
        f"kestrel-proxy listening on http://{actual_host}:{actual_port} "
        f"-> {args.upstream} (log: {log_path})",
        flush=True,
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
