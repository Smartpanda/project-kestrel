#!/usr/bin/env bash
set -euo pipefail

# Project Kestrel CLI trigger wrapper
# Usage:
#   ./hype.sh <STATE> [TASK] [TOKENS] [TOOL] [QUOTA_PCT]
# Example:
#   ./hype.sh EXECUTING "running verify_all.gd" 420
#   ./hype.sh COMPLETE "verify_all.gd passed" 420 godot 42.5

URL="${KESTREL_HYPE_URL:-http://127.0.0.1:4242}"
DEFAULT_TOOL="${KESTREL_HYPE_TOOL:-cli}"

usage() {
  cat >&2 <<'EOF'
Usage: ./hype.sh <STATE> [TASK] [TOKENS] [TOOL] [QUOTA_PCT]
  STATE      IDLE | THINKING | EXECUTING | SUBAGENT | COMPLETE
  TASK       Short description of active operation (optional)
  TOKENS     Non-negative integer token delta (default: 0)
  TOOL       Tool identifier (default: $KESTREL_HYPE_TOOL or "cli")
  QUOTA_PCT  Optional quota percentage 0.0-100.0 (preserves server value if omitted)

Env:
  KESTREL_HYPE_URL   Base URL (default: http://127.0.0.1:4242)
  KESTREL_HYPE_TOOL  Default tool name (default: cli)
EOF
}

if [[ $# -lt 1 || "${1:-}" == "-h" || "${1:-}" == "--help" ]]; then
  usage
  exit $([[ $# -lt 1 ]] && echo 2 || echo 0)
fi

STATE="$(printf '%s' "$1" | tr '[:lower:]' '[:upper:]')"
TASK="${2:-}"
TOKENS="${3:-0}"
TOOL="${4:-$DEFAULT_TOOL}"
QUOTA_PCT="${5:-}"

case "$STATE" in
  IDLE|THINKING|EXECUTING|SUBAGENT|COMPLETE) ;;
  *)
    printf '[hype.sh] invalid state: %s (expected IDLE|THINKING|EXECUTING|SUBAGENT|COMPLETE)\n' "$1" >&2
    exit 2
    ;;
esac

if ! [[ "$TOKENS" =~ ^[0-9]+$ ]]; then
  printf '[hype.sh] invalid tokens: %s (expected non-negative integer)\n' "$TOKENS" >&2
  exit 2
fi

if [[ -n "$QUOTA_PCT" ]] && ! [[ "$QUOTA_PCT" =~ ^[0-9]+([.][0-9]+)?$ ]]; then
  printf '[hype.sh] invalid quota_pct: %s (expected number 0-100)\n' "$QUOTA_PCT" >&2
  exit 2
fi

json_escape() {
  local s="$1"
  s="${s//\\/\\\\}"
  s="${s//\"/\\\"}"
  s="${s//$'\t'/\\t}"
  s="${s//$'\r'/\\r}"
  s="${s//$'\n'/\\n}"
  printf '%s' "$s"
}

ESC_TOOL="$(json_escape "$TOOL")"
ESC_TASK="$(json_escape "$TASK")"

if [[ -n "$QUOTA_PCT" ]]; then
  PAYLOAD="$(printf '{"state":"%s","tool":"%s","task":"%s","tokens":%s,"quota_pct":%s}' \
    "$STATE" "$ESC_TOOL" "$ESC_TASK" "$TOKENS" "$QUOTA_PCT")"
else
  PAYLOAD="$(printf '{"state":"%s","tool":"%s","task":"%s","tokens":%s}' \
    "$STATE" "$ESC_TOOL" "$ESC_TASK" "$TOKENS")"
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
RUN_DIR="${KESTREL_RUN_DIR:-${SCRIPT_DIR}/.run}"
PAIR_TOKEN="${KESTREL_PAIRING_TOKEN:-}"
if [[ -z "$PAIR_TOKEN" && -r "${RUN_DIR}/pairing_token" ]]; then
  PAIR_TOKEN="$(tr -d '[:space:]' < "${RUN_DIR}/pairing_token")"
fi

CURL_ARGS=(-fsS --max-time 2 -X POST -H "Content-Type: application/json")
if [[ -n "$PAIR_TOKEN" ]]; then
  CURL_ARGS+=(-H "Authorization: Bearer ${PAIR_TOKEN}")
fi

if ! RESPONSE="$(curl "${CURL_ARGS[@]}" \
  -d "$PAYLOAD" \
  "${URL%/}/event")"; then
  printf '[hype.sh] failed to post event to %s/event\n' "${URL%/}" >&2
  exit 1
fi

printf '%s\n' "$RESPONSE"
