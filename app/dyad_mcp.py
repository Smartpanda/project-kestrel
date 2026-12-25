#!/usr/bin/env python3
"""Project Kestrel — JSON-RPC 2.0 MCP stdio transport & request router."""

from __future__ import annotations

import json
import math
import pathlib
import re
import sys
from typing import Any

_APP_DIR = pathlib.Path(__file__).resolve().parent
if str(_APP_DIR) not in sys.path:
    sys.path.insert(0, str(_APP_DIR))

import dyad  # noqa: E402

MCP_PROTOCOL_VERSION = "2024-11-05"
MCP_SERVER_INFO: dict[str, str] = {"name": "project-kestrel", "version": "1.0.0"}
MAX_MCP_BODY_BYTES = 1_048_576
MAX_MCP_HEADER_LINES = 32
MAX_MCP_LINE_BYTES = 1_048_576
MAX_MCP_BATCH_SIZE = 32

_HEADER_LINE_RE = re.compile(r"^[A-Za-z][A-Za-z0-9-]*\s*:")
_INVALID_FRAME = "__KESTREL_INVALID_MCP_FRAME__"


def _mcp_tools_list() -> list[dict[str, Any]]:
    return [
        {
            "name": "kestrel_pulse",
            "description": "Return current live-or-offline Kestrel flight pulse, dyad trim, and <120-token prescription.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "conversation_id": {"type": "string", "description": "Optional conversation ID override."},
                },
                "additionalProperties": False,
            },
        },
        {
            "name": "kestrel_fleet",
            "description": "Return fleet summary, hottest subagent vs catalog cap, and fan-out guidance.",
            "inputSchema": {
                "type": "object",
                "properties": {},
                "additionalProperties": False,
            },
        },
        {
            "name": "kestrel_grade",
            "description": "Return rubric v2 flight grade, S1 rate, lock adherence, and top flag.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "days": {"type": "integer", "minimum": 1, "maximum": 90, "default": 7},
                },
                "additionalProperties": False,
            },
        },
    ]


def _unwrap_read_stream(stream: Any) -> Any:
    buf = getattr(stream, "buffer", None)
    return buf if buf is not None else stream


def _to_text(val: bytes | bytearray | str) -> str:
    if isinstance(val, (bytes, bytearray)):
        return val.decode("utf-8", errors="replace")
    return val


def _line_too_long(raw: bytes | bytearray | str) -> bool:
    if isinstance(raw, (bytes, bytearray)):
        return len(raw) > MAX_MCP_LINE_BYTES and not raw.endswith(b"\n")
    return len(raw.encode("utf-8", errors="replace")) > MAX_MCP_LINE_BYTES or (
        len(raw) > MAX_MCP_LINE_BYTES and not raw.endswith("\n")
    )


def _read_exact_body(stream: Any, content_length: int, is_binary: bool) -> str | None:
    if is_binary:
        chunks: list[bytes] = []
        remaining = content_length
        while remaining > 0:
            chunk = stream.read(remaining)
            if not chunk:
                return None
            if not isinstance(chunk, (bytes, bytearray)):
                raw_chunk = str(chunk).encode("utf-8", errors="replace")
            else:
                raw_chunk = bytes(chunk)
            chunks.append(raw_chunk)
            remaining -= len(raw_chunk)
        return b"".join(chunks).decode("utf-8", errors="replace")

    acc: list[str] = []
    byte_count = 0
    while byte_count < content_length:
        need = content_length - byte_count
        chunk_chars = max(1, need // 4)
        chunk = stream.read(chunk_chars)
        if not chunk:
            return None
        text_chunk = _to_text(chunk)
        acc.append(text_chunk)
        byte_count += len(text_chunk.encode("utf-8"))
    return "".join(acc)


def _parse_content_length_header(
    first_line: str,
    stream: Any,
    is_binary: bool,
) -> tuple[int | None, str]:
    """Parse up to MAX_MCP_HEADER_LINES headers returning (content_length, err_code)."""
    content_length: int | None = None
    lines = [first_line]
    for idx in range(MAX_MCP_HEADER_LINES):
        if idx > 0:
            hdr_raw = stream.readline(MAX_MCP_LINE_BYTES + 1)
            if not hdr_raw:
                return None, "eof"
            if _line_too_long(hdr_raw):
                return None, "invalid"
            hdr_line = _to_text(hdr_raw).strip()
            if hdr_line == "":
                break
            lines.append(hdr_line)
    else:
        return None, "invalid"

    for line in lines:
        if ":" not in line:
            return None, "invalid"
        key, val = line.split(":", 1)
        if key.strip().lower() == "content-length":
            try:
                parsed = int(val.strip())
            except ValueError:
                return None, "invalid"
            if parsed <= 0 or parsed > MAX_MCP_BODY_BYTES:
                return None, "invalid"
            if content_length is not None and content_length != parsed:
                return None, "invalid"
            content_length = parsed

    if content_length is None:
        return None, "invalid"
    return content_length, ""


def _drain_oversized_line(stream: Any, max_chunks: int = 256, chunk_size: int = 4096) -> None:
    """Drain remainder of an oversized NDJSON line so the next frame stays aligned."""
    for _ in range(max_chunks):
        chunk = stream.readline(chunk_size)
        if not chunk:
            break
        if isinstance(chunk, (bytes, bytearray)):
            if chunk.endswith(b"\n"):
                break
        elif chunk.endswith("\n"):
            break


def _sanitize_error_detail(exc: BaseException, run_dir: pathlib.Path | None = None) -> str:
    """Redact local paths, strip ANSI/C0, and cap MCP error text at 200 chars."""
    detail = f"{type(exc).__name__}: {exc}"
    cleaned = dyad._collapse_ws(detail)
    if run_dir is not None:
        raw_rd = str(run_dir)
        if raw_rd:
            cleaned = cleaned.replace(raw_rd, "<run_dir>")
        try:
            resolved_rd = str(run_dir.expanduser().resolve())
            if resolved_rd:
                cleaned = cleaned.replace(resolved_rd, "<run_dir>")
        except OSError:
            pass
    try:
        home_str = str(pathlib.Path.home())
        if home_str:
            cleaned = cleaned.replace(home_str, "~")
    except (OSError, RuntimeError):
        pass
    return cleaned[:200]


def _read_mcp_message(stream: Any) -> tuple[str | None, str | None]:
    """Read one JSON-RPC message supporting Content-Length (any header order) and NDJSON.

    Returns (raw_json_body, framing) where framing is 'content_length', 'ndjson', or None on EOF.
    Returns (_INVALID_FRAME, framing) for invalid/oversized frames.
    """
    src = _unwrap_read_stream(stream)

    while True:
        line_raw = src.readline(MAX_MCP_LINE_BYTES + 1)
        if not line_raw:
            return None, None
        is_binary = isinstance(line_raw, (bytes, bytearray))
        if _line_too_long(line_raw):
            has_nl = line_raw.endswith(b"\n") if is_binary else line_raw.endswith("\n")
            if not has_nl:
                _drain_oversized_line(src)
            return _INVALID_FRAME, "ndjson"
        line = _to_text(line_raw)
        stripped = line.strip()
        if not stripped:
            continue
        if not stripped.startswith(("{", "[")) and _HEADER_LINE_RE.match(stripped):
            content_length, err = _parse_content_length_header(stripped, src, is_binary)
            if err == "eof":
                return _INVALID_FRAME, "content_length"
            if content_length is None:
                return _INVALID_FRAME, "content_length"
            body = _read_exact_body(src, content_length, is_binary)
            if body is None:
                return _INVALID_FRAME, "content_length"
            return body, "content_length"
        return stripped, "ndjson"


def _write_mcp_message(stream: Any, payload: dict[str, Any] | list[dict[str, Any]], framing: str) -> None:
    encoded = json.dumps(payload, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    if framing == "content_length":
        body_bytes = encoded.encode("utf-8")
        frame_bytes = f"Content-Length: {len(body_bytes)}\r\n\r\n".encode("ascii") + body_bytes
        buf = getattr(stream, "buffer", None)
        if buf is not None:
            buf.write(frame_bytes)
            buf.flush()
        else:
            try:
                stream.write(frame_bytes)
            except TypeError:
                stream.write(frame_bytes.decode("utf-8"))
            stream.flush()
    else:
        line = encoded + "\n"
        buf = getattr(stream, "buffer", None)
        if buf is not None:
            buf.write(line.encode("utf-8"))
            buf.flush()
        else:
            try:
                stream.write(line)
            except TypeError:
                stream.write(line.encode("utf-8"))
            stream.flush()


def _rpc_error(req_id: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}


def _is_valid_req_id(req_id: Any) -> bool:
    if isinstance(req_id, bool):
        return False
    if isinstance(req_id, float):
        return math.isfinite(req_id)
    return isinstance(req_id, (str, int))


def _validate_tool_args(name: str, args: dict[str, Any]) -> str | None:
    if name == "kestrel_pulse":
        extra = set(args.keys()) - {"conversation_id"}
        if extra:
            return f"Unexpected argument(s) for {name}: {', '.join(sorted(extra))}"
        if "conversation_id" in args and args["conversation_id"] is not None:
            if not isinstance(args["conversation_id"], str):
                return "conversation_id must be a string"
        return None
    if name == "kestrel_fleet":
        if args:
            return f"Unexpected argument(s) for {name}: {', '.join(sorted(args.keys()))}"
        return None
    if name == "kestrel_grade":
        extra = set(args.keys()) - {"days"}
        if extra:
            return f"Unexpected argument(s) for {name}: {', '.join(sorted(extra))}"
        if "days" in args and args["days"] is not None:
            days = args["days"]
            if isinstance(days, bool) or not isinstance(days, int) or not (1 <= days <= 90):
                return "days must be an integer between 1 and 90"
        return None
    return None


def _handle_single_mcp_request(
    msg: Any,
    run_dir: str | pathlib.Path,
    live_url: str | None,
    stats: dict[str, int] | None = None,
) -> dict[str, Any] | None:
    if not isinstance(msg, dict):
        return _rpc_error(None, -32600, "Invalid Request")

    has_id = "id" in msg
    req_id = msg.get("id")
    if has_id and not _is_valid_req_id(req_id):
        return _rpc_error(None, -32600, "Invalid Request id")

    method = msg.get("method")
    if not isinstance(method, str):
        if not has_id:
            return None
        return _rpc_error(req_id, -32600, "Invalid method")

    has_params = "params" in msg and msg["params"] is not None
    if has_params and not isinstance(msg["params"], dict):
        if not has_id:
            return None
        return _rpc_error(req_id, -32602, "Invalid params")
    params: dict[str, Any] = msg["params"] if has_params else {}

    if method.startswith("notifications/") or not has_id:
        return None

    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": MCP_PROTOCOL_VERSION,
                "capabilities": {"tools": {}},
                "serverInfo": dict(MCP_SERVER_INFO),
            },
        }

    if method == "ping":
        return {"jsonrpc": "2.0", "id": req_id, "result": {}}

    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": _mcp_tools_list()}}

    if method == "tools/call":
        name = params.get("name")
        if not isinstance(name, str) or not name.strip():
            return _rpc_error(req_id, -32602, "Missing tool name")
        raw_args = params.get("arguments")
        if raw_args is not None and not isinstance(raw_args, dict):
            return _rpc_error(req_id, -32602, "arguments must be an object")
        args: dict[str, Any] = raw_args if raw_args is not None else {}

        arg_err = _validate_tool_args(name, args)
        if arg_err is not None:
            return _rpc_error(req_id, -32602, arg_err)

        if stats is not None:
            stats["tool_calls"] = stats.get("tool_calls", 0) + 1
        try:
            if name == "kestrel_pulse":
                res = dyad.kestrel_pulse(
                    run_dir,
                    conversation_id=args.get("conversation_id"),
                    live_url=live_url,
                )
            elif name == "kestrel_fleet":
                res = dyad.kestrel_fleet(run_dir, live_url=live_url)
            elif name == "kestrel_grade":
                raw_days = args.get("days")
                res = dyad.kestrel_grade(
                    run_dir,
                    days=raw_days if raw_days is not None else 7,
                    live_url=live_url,
                )
            else:
                if stats is not None:
                    stats["tool_errors"] = stats.get("tool_errors", 0) + 1
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": [{"type": "text", "text": f"Unknown tool: {dyad._collapse_ws(name)[:64]}"}],
                        "isError": True,
                    },
                }
        except Exception as exc:
            if stats is not None:
                stats["tool_errors"] = stats.get("tool_errors", 0) + 1
            detail = _sanitize_error_detail(exc, pathlib.Path(run_dir).expanduser())
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": f"Tool error: {detail}"}],
                    "isError": True,
                },
            }

        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "content": [{"type": "text", "text": res["summary"]}],
                "structuredContent": res,
                "isError": False,
            },
        }

    return _rpc_error(req_id, -32601, f"Method not found: {method}")


def _handle_mcp_request(
    msg: Any,
    run_dir: str | pathlib.Path,
    live_url: str | None,
    stats: dict[str, int] | None = None,
) -> dict[str, Any] | list[dict[str, Any]] | None:
    if isinstance(msg, list):
        if not msg or len(msg) > MAX_MCP_BATCH_SIZE:
            return _rpc_error(None, -32600, "Invalid Request batch")
        replies: list[dict[str, Any]] = []
        for item in msg:
            reply = _handle_single_mcp_request(item, run_dir, live_url, stats=stats)
            if reply is not None:
                replies.append(reply)
        return replies if replies else None
    return _handle_single_mcp_request(msg, run_dir, live_url, stats=stats)


def run_mcp_stdio(
    run_dir: str | pathlib.Path,
    *,
    live_url: str | None = None,
    stdin: Any = None,
    stdout: Any = None,
    stats_out: dict[str, int] | None = None,
) -> int:
    """Run JSON-RPC 2.0 MCP server over stdio (supports ndjson and Content-Length framing)."""
    in_stream = stdin if stdin is not None else getattr(sys.stdin, "buffer", sys.stdin)
    out_stream = stdout if stdout is not None else getattr(sys.stdout, "buffer", sys.stdout)
    stats = stats_out if stats_out is not None else {}
    for key in ("frames_ok", "frame_errors", "tool_calls", "tool_errors"):
        stats.setdefault(key, 0)

    while True:
        raw_body, framing = _read_mcp_message(in_stream)
        if framing is None:
            break
        if raw_body == _INVALID_FRAME:
            stats["frame_errors"] += 1
            _write_mcp_message(out_stream, _rpc_error(None, -32600, "Invalid frame"), framing)
            continue
        if not raw_body:
            stats["frame_errors"] += 1
            _write_mcp_message(out_stream, _rpc_error(None, -32700, "Parse error"), framing)
            continue
        try:
            msg = json.loads(raw_body)
        except json.JSONDecodeError:
            stats["frame_errors"] += 1
            _write_mcp_message(out_stream, _rpc_error(None, -32700, "Parse error"), framing)
            continue

        stats["frames_ok"] += 1
        reply = _handle_mcp_request(msg, run_dir, live_url, stats=stats)
        if reply is not None:
            _write_mcp_message(out_stream, reply, framing)
    return 0
