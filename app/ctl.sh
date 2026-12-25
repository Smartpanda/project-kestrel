#!/usr/bin/env bash
set -euo pipefail

# Project Kestrel lifecycle controller (macOS, zero external deps).
# Usage:
#   ./ctl.sh start
#   ./ctl.sh open [--compact] [--browser|--chrome-app]
#   ./ctl.sh launch [--compact] [--browser|--chrome-app]
#   ./ctl.sh stop [--all]
#   ./ctl.sh status [--brief]
#   ./ctl.sh install-hooks [--dry-run]
#   ./ctl.sh --check

export PATH="${HOME}/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin:${PATH:-}"

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SERVER_PY="${PROJECT_DIR}/server.py"
HOOK_BRIDGE_PY="${PROJECT_DIR}/hook_bridge.py"
INDEX_HTML="${PROJECT_DIR}/index.html"
HOOKS_JSON="${KESTREL_HOOKS_FILE:-${HOME}/.gemini/config/hooks.json}"

PYTHON_BIN="$(command -v python3 || true)"
if [[ -z "$PYTHON_BIN" ]]; then
  printf '[ctl.sh] python3 not found in PATH\n' >&2
  exit 1
fi

HOST="${KESTREL_HYPE_HOST:-127.0.0.1}"
PORT="${KESTREL_HYPE_PORT:-4242}"
BASE_URL="http://${HOST}:${PORT}"
AEROSPACE_WS="${KESTREL_HYPE_AEROSPACE_WS:-2}"
HUD_WINDOW_TITLE="PROJECT KESTREL // TELEMETRY"

RUN_DIR="${KESTREL_RUN_DIR:-${PROJECT_DIR}/.run}"
PID_FILE="${RUN_DIR}/server.pid"
LOG_FILE="${RUN_DIR}/server.log"

usage() {
  cat >&2 <<'EOF'
Usage: ./ctl.sh <command> [options]
  start                         Start server if not already healthy (reuses existing)
  open [--compact] [--browser|--chrome-app]   Open dashboard in Project Kestrel.app (or browser / Chrome --app)
  launch [--compact] [--browser|--chrome-app] Start server and open dashboard
  stop [--all]                  Stop owned server (--all also stops external server.py)
  install-hooks [--dry-run]     Backup and merge Project Kestrel hooks into hooks.json
  status [--brief]              Report server health and ownership (exit 1 if stopped)
  chats                         List tracked/discovered chats and current pin state
  link <auto|latest|id-prefix>  Pin HUD telemetry to a chat ID/prefix or return to auto
  --check                       Verify server.py, hook_bridge.py, hooks.json, index.html, and syntax
EOF
}

ensure_run_dir() {
  mkdir -p "$RUN_DIR"
}

check_health_json() {
  "$PYTHON_BIN" - "$BASE_URL" <<'PY'
import json
import sys
import urllib.request

base_url = sys.argv[1]
try:
    with urllib.request.urlopen(f"{base_url}/health", timeout=1.0) as resp:
        if resp.status != 200:
            sys.exit(1)
        data = json.loads(resp.read().decode("utf-8"))
        if data.get("ok") is not True:
            sys.exit(1)
        print(json.dumps(data, separators=(",", ":")))
except Exception:
    sys.exit(1)
PY
}

read_pid_file() {
  if [[ -f "$PID_FILE" ]]; then
    local raw
    raw="$(tr -d '[:space:]' < "$PID_FILE" 2>/dev/null || true)"
    if [[ "$raw" =~ ^[0-9]+$ ]]; then
      printf '%s' "$raw"
      return 0
    fi
  fi
  return 1
}

is_owned_server_pid() {
  local pid="$1"
  [[ "$pid" =~ ^[0-9]+$ ]] || return 1
  kill -0 "$pid" 2>/dev/null || return 1
  local cmd
  cmd="$(ps -p "$pid" -o command= 2>/dev/null || true)"
  [[ -n "$cmd" ]] && printf '%s' "$cmd" | grep -F -- "$SERVER_PY" >/dev/null 2>&1
}

cmd_start() {
  ensure_run_dir

  if check_health_json >/dev/null 2>&1; then
    local existing_pid=""
    local mode="external"
    if existing_pid="$(read_pid_file)" && is_owned_server_pid "$existing_pid"; then
      mode="owned pid=${existing_pid}"
    fi
    printf '[ctl.sh] server already running (%s) on %s\n' "$mode" "$BASE_URL"
    return 0
  fi

  rm -f "$PID_FILE"

  local start_out
  if ! start_out="$("$PYTHON_BIN" - "$PYTHON_BIN" "$SERVER_PY" "$PROJECT_DIR" "$HOST" "$PORT" "$BASE_URL" "$PID_FILE" "$LOG_FILE" <<'PY'
import json
import os
import subprocess
import sys
import time
import urllib.request

python_bin, server_py, project_dir, host, port_str, base_url, pid_file, log_file = sys.argv[1:9]
port = int(port_str)

with open(log_file, "ab", buffering=0) as log_fh:
    proc = subprocess.Popen(
        [python_bin, server_py, "--host", host, "--port", str(port)],
        cwd=project_dir,
        stdin=subprocess.DEVNULL,
        stdout=log_fh,
        stderr=subprocess.STDOUT,
        close_fds=True,
        start_new_session=True,
    )

deadline = time.monotonic() + 3.0
healthy = False
while time.monotonic() < deadline:
    rc = proc.poll()
    if rc is not None:
        tail = ""
        try:
            with open(log_file, "r", encoding="utf-8", errors="replace") as fh:
                lines = fh.readlines()[-20:]
                tail = "".join(lines).strip()
        except OSError:
            pass
        msg = f"[ctl.sh] server exited early with code {rc}"
        if tail:
            msg = f"{msg}\n{tail}"
        print(msg, file=sys.stderr)
        sys.exit(1)

    try:
        with urllib.request.urlopen(f"{base_url}/health", timeout=0.5) as resp:
            if resp.status == 200:
                data = json.loads(resp.read().decode("utf-8"))
                if data.get("ok") is True:
                    healthy = True
                    break
    except Exception:
        pass
    time.sleep(0.05)

if not healthy:
    try:
        proc.terminate()
        proc.wait(timeout=1.5)
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass
    tail = ""
    try:
        with open(log_file, "r", encoding="utf-8", errors="replace") as fh:
            tail = "".join(fh.readlines()[-20:]).strip()
    except OSError:
        pass
    msg = f"[ctl.sh] server did not become healthy at {base_url}/health within 3.0s"
    if tail:
        msg = f"{msg}\n{tail}"
    print(msg, file=sys.stderr)
    sys.exit(1)

tmp_pid = f"{pid_file}.tmp.{os.getpid()}"
with open(tmp_pid, "w", encoding="utf-8") as fh:
    fh.write(f"{proc.pid}\n")
os.replace(tmp_pid, pid_file)
print(f"[ctl.sh] started server (pid={proc.pid}) on {base_url}")
PY
  )"; then
    return 1
  fi

  printf '%s\n' "$start_out"
}

cmd_open() {
  local compact=0
  local force_browser=0
  local force_chrome_app=0

  if [[ "${KESTREL_HYPE_OPEN_MODE:-}" == "compact" ]]; then
    compact=1
  elif [[ "${KESTREL_HYPE_OPEN_MODE:-}" == "browser" ]]; then
    force_browser=1
  elif [[ "${KESTREL_HYPE_OPEN_MODE:-}" == "chrome-app" ]]; then
    force_chrome_app=1
  fi

  while [[ $# -gt 0 ]]; do
    case "$1" in
      --compact) compact=1 ;;
      --browser) force_browser=1; force_chrome_app=0 ;;
      --chrome-app) force_chrome_app=1; force_browser=0 ;;
      *)
        printf '[ctl.sh] unknown open option: %s\n' "$1" >&2
        return 2
        ;;
    esac
    shift
  done

  if [[ "${KESTREL_HYPE_NO_OPEN:-0}" == "1" ]]; then
    printf '[ctl.sh] open skipped (KESTREL_HYPE_NO_OPEN=1)\n'
    return 0
  fi

  local target_url="${BASE_URL}/"
  if [[ "$compact" -eq 1 ]]; then
    target_url="${BASE_URL}/?compact=1"
  fi

  if [[ "$(uname -s)" != "Darwin" ]]; then
    local launch_args=(launch --no-start --url "$target_url")
    if [[ "$force_browser" -eq 1 ]]; then
      launch_args+=(--no-app)
    fi
    exec "$PYTHON_BIN" "${PROJECT_DIR}/kestrel.py" "${launch_args[@]}"
  fi

  local aerospace_bin=""
  if [[ -n "$AEROSPACE_WS" && "$AEROSPACE_WS" != "0" && "$AEROSPACE_WS" != "none" ]]; then
    if command -v aerospace >/dev/null 2>&1; then
      aerospace_bin="$(command -v aerospace)"
    fi
  fi

  if [[ "$force_browser" -eq 0 && "$force_chrome_app" -eq 0 ]]; then
    local hud_app=""
    if [[ -d "/Applications/Project Kestrel.app" ]]; then
      hud_app="/Applications/Project Kestrel.app"
    elif [[ -d "${PROJECT_DIR}/Project Kestrel.app" ]]; then
      hud_app="${PROJECT_DIR}/Project Kestrel.app"
    fi

    if [[ -n "$hud_app" ]]; then
      ensure_run_dir
      local tmp_url="${RUN_DIR}/target_url.tmp.$$"
      printf '%s\n' "$target_url" > "$tmp_url"
      mv -f "$tmp_url" "${RUN_DIR}/target_url"

      local app_running=0
      if pgrep -f "/Project Kestrel.app/Contents/MacOS/ProjectKestrel" >/dev/null 2>&1; then
        app_running=1
      fi

      "$PYTHON_BIN" - "$hud_app" "$compact" "$app_running" "$aerospace_bin" "$AEROSPACE_WS" <<'PY'
import json
import subprocess
import sys
import time

hud_app, compact_str, app_running_str, aerospace_bin, target_ws = sys.argv[1:6]
compact = compact_str == "1"
app_running = app_running_str == "1"

def run_aero(args, timeout=1.5):
    if not aerospace_bin:
        return None
    try:
        res = subprocess.run(
            [aerospace_bin, *args],
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        return res if res.returncode == 0 else None
    except Exception:
        return None

def list_hud_windows():
    res = run_aero([
        "list-windows",
        "--monitor", "all",
        "--app-bundle-id", "io.github.smartpanda.project-kestrel",
        "--format", "%{window-id}%{workspace}%{window-title}",
        "--json",
    ])
    if res is None:
        return None
    try:
        data = json.loads(res.stdout or "[]")
        return data if isinstance(data, list) else None
    except Exception:
        return None

def focused_workspace():
    res = run_aero(["list-workspaces", "--focused"])
    return res.stdout.strip() if res is not None else ""

initial_ws = focused_workspace()
aero_ready = bool(initial_ws) and bool(aerospace_bin)

open_cmd = ["/usr/bin/open", "-a", hud_app]
if compact and not app_running:
    open_cmd.extend(["--args", "--compact"])

subprocess.run(
    open_cmd,
    check=True,
    stdout=subprocess.DEVNULL,
    stderr=subprocess.DEVNULL,
)

if not aero_ready:
    sys.exit(0)

deadline = time.monotonic() + 5.0
while time.monotonic() < deadline:
    windows = list_hud_windows()
    if windows:
        target_wid = windows[-1].get("window-id")
        for w in windows:
            wid = w.get("window-id")
            ws = str(w.get("workspace", ""))
            if wid is not None and ws != target_ws:
                run_aero([
                    "move-node-to-workspace",
                    "--window-id", str(wid),
                    "--", target_ws,
                ])
        cur_ws = focused_workspace()
        if initial_ws == target_ws and target_wid is not None:
            run_aero(["focus", "--window-id", str(target_wid)])
        elif initial_ws and cur_ws and cur_ws != initial_ws:
            run_aero(["workspace", initial_ws])
        break
    time.sleep(0.05)
PY
      printf '[ctl.sh] opened native HUD app: %s -> %s (aerospace ws=%s)\n' "$hud_app" "$target_url" "$AEROSPACE_WS"
      return 0
    fi
  fi

  if [[ "$force_chrome_app" -eq 1 ]]; then
    local chrome_app=""
    if [[ -d "/Applications/Google Chrome.app" ]]; then
      chrome_app="/Applications/Google Chrome.app"
    elif [[ -d "${HOME}/Applications/Google Chrome.app" ]]; then
      chrome_app="${HOME}/Applications/Google Chrome.app"
    fi

    if [[ -n "$chrome_app" ]]; then
      # -n ensures macOS passes --args even when Chrome is already running;
      # Chrome hands --app= to its existing ProcessSingleton main instance.
      # Snapshot pre-existing Chrome window IDs so post-navigation title
      # population deterministically routes the HUD window to workspace 2 (2:AI)
      # without touching normal tabbed Chrome windows.
      "$PYTHON_BIN" - "$chrome_app" "$target_url" "$aerospace_bin" "$AEROSPACE_WS" "$HUD_WINDOW_TITLE" <<'PY'
import json
import subprocess
import sys
import time

chrome_app, target_url, aerospace_bin, target_ws, hud_title = sys.argv[1:6]

def run_aero(args, timeout=1.5):
    if not aerospace_bin:
        return None
    try:
        res = subprocess.run(
            [aerospace_bin, *args],
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        return res if res.returncode == 0 else None
    except Exception:
        return None

def list_chrome_windows():
    res = run_aero([
        "list-windows",
        "--monitor", "all",
        "--app-bundle-id", "com.google.Chrome",
        "--format", "%{window-id}%{workspace}%{window-title}",
        "--json",
    ])
    if res is None:
        return None
    try:
        data = json.loads(res.stdout or "[]")
        return data if isinstance(data, list) else None
    except Exception:
        return None

def focused_workspace():
    res = run_aero(["list-workspaces", "--focused"])
    return res.stdout.strip() if res is not None else ""

initial_ws = focused_workspace()
before_list = list_chrome_windows() if initial_ws else None
aero_ready = bool(initial_ws) and (before_list is not None)
before_ids = {
    w.get("window-id")
    for w in (before_list or [])
    if isinstance(w, dict) and w.get("window-id") is not None
}

subprocess.run(
    ["/usr/bin/open", "-na", chrome_app, "--args", f"--app={target_url}"],
    check=True,
    stdout=subprocess.DEVNULL,
    stderr=subprocess.DEVNULL,
)

if not aero_ready:
    sys.exit(0)

start_t = time.monotonic()
deadline = start_t + 5.0
target_wid = None

while time.monotonic() < deadline:
    windows = list_chrome_windows()
    if windows is not None:
        new_any = [
            w for w in windows
            if isinstance(w, dict) and w.get("window-id") not in before_ids
        ]
        new_hud = [w for w in new_any if w.get("window-title") == hud_title]
        existing_hud = [
            w for w in windows
            if isinstance(w, dict)
            and w.get("window-id") in before_ids
            and w.get("window-title") == hud_title
        ]

        matched = []
        if new_hud:
            matched = new_hud + existing_hud
            target_wid = new_hud[-1].get("window-id")
        elif (time.monotonic() - start_t) >= 0.6 and not new_any and existing_hud:
            matched = existing_hud
            target_wid = existing_hud[-1].get("window-id")

        if matched:
            for w in matched:
                wid = w.get("window-id")
                ws = str(w.get("workspace", ""))
                if wid is not None and ws != target_ws:
                    run_aero([
                        "move-node-to-workspace",
                        "--window-id", str(wid),
                        "--", target_ws,
                    ])

            cur_ws = focused_workspace()
            if initial_ws == target_ws and target_wid is not None:
                run_aero(["focus", "--window-id", str(target_wid)])
            elif initial_ws and cur_ws and cur_ws != initial_ws:
                run_aero(["workspace", initial_ws])
            break

    time.sleep(0.05)
PY
      printf '[ctl.sh] opened HUD window: %s (aerospace ws=%s)\n' "$target_url" "$AEROSPACE_WS"
      return 0
    fi
  fi

  open "$target_url" >/dev/null 2>&1
  printf '[ctl.sh] opened default browser: %s\n' "$target_url"
}

cmd_launch() {
  cmd_start
  cmd_open "$@"
}

cmd_stop() {
  local stop_all=0
  while [[ $# -gt 0 ]]; do
    case "$1" in
      --all) stop_all=1 ;;
      *)
        printf '[ctl.sh] unknown stop option: %s\n' "$1" >&2
        return 2
        ;;
    esac
    shift
  done

  local pid_from_file=""
  if pid_from_file="$(read_pid_file)"; then
    if ! is_owned_server_pid "$pid_from_file"; then
      pid_from_file=""
      rm -f "$PID_FILE"
    fi
  else
    pid_from_file=""
    rm -f "$PID_FILE"
  fi

  "$PYTHON_BIN" - "$SERVER_PY" "$pid_from_file" "$stop_all" <<'PY'
import os
import signal
import subprocess
import sys
import time

server_py, pid_str, stop_all_str = sys.argv[1:4]
stop_all = stop_all_str == "1"
self_pid = os.getpid()
ppid = os.getppid()

targets = set()
if pid_str.isdigit():
    targets.add(int(pid_str))

if stop_all:
    try:
        out = subprocess.check_output(
            ["ps", "-ax", "-o", "pid=,command="],
            text=True,
            stderr=subprocess.DEVNULL,
        )
        for line in out.splitlines():
            line = line.strip()
            if not line:
                continue
            parts = line.split(None, 1)
            if len(parts) != 2 or not parts[0].isdigit():
                continue
            pid = int(parts[0])
            cmd = parts[1]
            if pid in (self_pid, ppid):
                continue
            if server_py in cmd:
                targets.add(pid)
    except Exception:
        pass

def pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False

for pid in sorted(targets):
    try:
        os.kill(pid, signal.SIGTERM)
    except OSError:
        pass

deadline = time.monotonic() + 3.0
while time.monotonic() < deadline:
    alive = [pid for pid in targets if pid_alive(pid)]
    if not alive:
        break
    time.sleep(0.05)

for pid in sorted(targets):
    if pid_alive(pid):
        try:
            os.kill(pid, signal.SIGKILL)
        except OSError:
            pass

kill_deadline = time.monotonic() + 1.0
while time.monotonic() < kill_deadline:
    if not [pid for pid in targets if pid_alive(pid)]:
        break
    time.sleep(0.05)
PY

  rm -f "$PID_FILE"

  if [[ "$stop_all" -eq 1 ]] && check_health_json >/dev/null 2>&1; then
    printf '[ctl.sh] warning: %s/health is still responding\n' "$BASE_URL" >&2
    return 1
  fi

  printf '[ctl.sh] server stopped\n'
}

cmd_status() {
  local brief=0
  while [[ $# -gt 0 ]]; do
    case "$1" in
      --brief) brief=1 ;;
      *)
        printf '[ctl.sh] unknown status option: %s\n' "$1" >&2
        return 2
        ;;
    esac
    shift
  done

  local health_json=""
  if ! health_json="$(check_health_json 2>/dev/null)"; then
    rm -f "$PID_FILE"
    printf 'STOPPED (%s)\n' "$BASE_URL"
    return 1
  fi

  local ownership="external"
  local pid=""
  if pid="$(read_pid_file)" && is_owned_server_pid "$pid"; then
    ownership="owned pid=${pid}"
  fi

  "$PYTHON_BIN" - "$health_json" "$ownership" "$BASE_URL" "$brief" "$HOOKS_JSON" "$RUN_DIR/hook_tokens.json" <<'PY'
import json
import os
import sys
import time

data = json.loads(sys.argv[1])
ownership = sys.argv[2]
base_url = sys.argv[3]
brief = sys.argv[4] == "1"
hooks_json_path = sys.argv[5]
hook_tokens_path = sys.argv[6]

def fmt_age_s(age):
    if age is None:
        return "none"
    val = max(0.0, float(age))
    if val < 60:
        return f"{val:.1f}s"
    if val < 3600:
        m, s = divmod(int(val), 60)
        return f"{m}m{s:02d}s"
    h, rem = divmod(int(val), 3600)
    m = rem // 60
    return f"{h}h{m:02d}m"

def fmt_compact_age(age_s):
    if age_s < 60:
        return f"{int(age_s)}s"
    if age_s < 3600:
        return f"{int(age_s // 60)}m"
    if age_s < 86400:
        return f"{int(age_s // 3600)}h"
    return f"{int(age_s // 86400)}d"

state = data.get("state", "UNKNOWN")
clients = data.get("clients", 0)
events = data.get("events_received", 0)
uptime = data.get("uptime_s", 0)
last_event = fmt_age_s(data.get("last_event_age_s"))
if data.get("stalled"):
    last_event += "!STALLED"

pin_mode = data.get("pin_mode", "auto")
active_id = data.get("active_id") or ""
pin_label = f"{pin_mode}:{active_id[:8] if active_id else 'none'}"

hooks_armed = False
try:
    with open(hooks_json_path, "r", encoding="utf-8") as fh:
        hdata = json.load(fh)
    hooks_armed = isinstance(hdata, dict) and any(
        isinstance(v, dict)
        and v.get("enabled") is not False
        and (k == "project-kestrel-telemetry" or "hook_bridge.py" in json.dumps(v))
        for k, v in hdata.items()
    )
except Exception:
    hooks_armed = False

hooks_label = "armed" if hooks_armed else "unconfigured"
try:
    if os.path.isfile(hook_tokens_path):
        with open(hook_tokens_path, "r", encoding="utf-8") as fh:
            tdata = json.load(fh)
        if isinstance(tdata, dict):
            mtime_age = max(0.0, time.time() - os.path.getmtime(hook_tokens_path))
            hooks_label = f"live({len(tdata)},{fmt_compact_age(mtime_age)})"
except Exception:
    pass

if brief:
    print(
        f"RUNNING ({ownership}) | state={state} | last={last_event} | pin={pin_label} | "
        f"hooks={hooks_label} | clients={clients} | events={events} | up={uptime}s"
    )
else:
    print(
        f"RUNNING {base_url} ({ownership}) state={state} last_event={last_event} "
        f"pin={pin_label} hooks={hooks_label} clients={clients} events={events} uptime_s={uptime}"
    )
PY
}

cmd_chats() {
  "$PYTHON_BIN" - "$BASE_URL" <<'PY'
import json
import sys
import time
import urllib.error
import urllib.request

base_url = sys.argv[1]
try:
    with urllib.request.urlopen(f"{base_url}/chats", timeout=2.0) as resp:
        data = json.loads(resp.read().decode("utf-8"))
except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
    print(f"[ctl.sh] cannot fetch {base_url}/chats: {exc}", file=sys.stderr)
    sys.exit(1)

if data.get("ok") is not True:
    print(f"[ctl.sh] unexpected /chats response: {data}", file=sys.stderr)
    sys.exit(1)

now_ms = int(data.get("server_ts") or time.time() * 1000)
pin = data.get("pin") or {}
mode = pin.get("mode", "auto")
pinned_id = pin.get("pinned_id")
active_id = pin.get("active_id")
active_title = pin.get("active_title") or "-"
chats = data.get("chats") or []

print(f"PIN mode={mode} active={active_id or 'none'} ({active_title}) pinned={pinned_id or 'null'} chats={len(chats)}")
if not chats:
    print("  (no chats tracked)")
    sys.exit(0)

def fmt_age(updated_ts):
    if updated_ts <= 0:
        return None, "--"
    age_s = max(0.0, (now_ms - updated_ts) / 1000.0)
    if age_s < 60:
        return age_s, f"{int(age_s)}s"
    if age_s < 3600:
        return age_s, f"{int(age_s // 60)}m"
    if age_s < 86400:
        return age_s, f"{int(age_s // 3600)}h"
    return age_s, f"{int(age_s // 86400)}d"

print(f"{'':2} {'ID':10} {'STATE':10} {'CTX':8} {'EVT':4} {'AGE':6} {'TITLE'}")
for c in chats:
    cid = str(c.get("id") or "")
    mark = "*" if cid and cid == active_id else ("P" if cid and cid == pinned_id else " ")
    raw_state = str(c.get("state") or "IDLE").upper()
    updated_ts = int(c.get("updated_ts") or 0)
    age_s, age_str = fmt_age(updated_ts)
    if raw_state in ("THINKING", "EXECUTING") and age_s is not None and age_s >= 90.0:
        state = ("THINK!STL" if raw_state == "THINKING" else "EXEC!STL")
    else:
        state = raw_state[:10]
    ctx = int(c.get("context_tokens") or 0)
    ctx_s = f"{ctx/1000:.1f}k" if ctx >= 1000 else str(ctx)
    evts = int(c.get("events") or 0)
    title = str(c.get("title") or "")[:64]
    print(f"{mark:2} {cid[:8]:10} {state:10} {ctx_s:8} {evts:<4} {age_str:6} {title}")
PY
}

cmd_link() {
  if [[ $# -lt 1 || -z "${1:-}" ]]; then
    echo "Usage: ./ctl.sh link <auto|latest|conversation-id-or-prefix>" >&2
    return 2
  fi
  local target="$1"
  "$PYTHON_BIN" - "$BASE_URL" "$target" <<'PY'
import json
import sys
import urllib.error
import urllib.request

base_url, target = sys.argv[1], sys.argv[2].strip()
low = target.lower()

if low in ("auto", "latest"):
    body = {"mode": "auto"}
else:
    try:
        with urllib.request.urlopen(f"{base_url}/chats", timeout=2.0) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
        print(f"[ctl.sh] cannot fetch {base_url}/chats: {exc}", file=sys.stderr)
        sys.exit(1)

    chats = data.get("chats") or []
    exact = [c for c in chats if str(c.get("id") or "") == target]
    if exact:
        matches = exact
    else:
        matches = [c for c in chats if str(c.get("id") or "").lower().startswith(low)]

    if not matches:
        print(f"[ctl.sh] no chat matching '{target}' (run ./ctl.sh chats)", file=sys.stderr)
        sys.exit(1)
    if len(matches) > 1:
        ids = ", ".join(str(c.get("id") or "")[:12] for c in matches[:6])
        print(f"[ctl.sh] ambiguous prefix '{target}' matched {len(matches)} chats: {ids}", file=sys.stderr)
        sys.exit(1)
    body = {"mode": "pinned", "conversation_id": str(matches[0]["id"])}

req = urllib.request.Request(
    f"{base_url}/pin",
    data=json.dumps(body, separators=(",", ":")).encode("utf-8"),
    headers={"Content-Type": "application/json"},
    method="POST",
)
try:
    with urllib.request.urlopen(req, timeout=2.0) as resp:
        res = json.loads(resp.read().decode("utf-8"))
except urllib.error.HTTPError as exc:
    detail = exc.read().decode("utf-8", errors="replace").strip()
    print(f"[ctl.sh] POST /pin failed ({exc.code}): {detail}", file=sys.stderr)
    sys.exit(1)
except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
    print(f"[ctl.sh] POST /pin failed: {exc}", file=sys.stderr)
    sys.exit(1)

pin = res.get("pin") or {}
print(
    f"[ctl.sh] linked mode={pin.get('mode')} active={pin.get('active_id') or 'none'} "
    f"({pin.get('active_title') or '-'})"
)
PY
}

cmd_check() {
  local ok=1
  for req in "$SERVER_PY" "$HOOK_BRIDGE_PY" "$INDEX_HTML" "$HOOKS_JSON"; do
    if [[ ! -f "$req" ]]; then
      printf '[ctl.sh] missing required file: %s\n' "$req" >&2
      ok=0
    fi
  done
  if [[ ! -x "$PYTHON_BIN" ]]; then
    printf '[ctl.sh] python3 not executable: %s\n' "$PYTHON_BIN" >&2
    ok=0
  fi
  if ! bash -n "${BASH_SOURCE[0]}"; then
    printf '[ctl.sh] bash syntax check failed\n' >&2
    ok=0
  fi
  if [[ -f "$SERVER_PY" && -f "$HOOK_BRIDGE_PY" && -x "$PYTHON_BIN" ]]; then
    if ! "$PYTHON_BIN" -m py_compile "$SERVER_PY" "$HOOK_BRIDGE_PY"; then
      printf '[ctl.sh] py_compile failed\n' >&2
      ok=0
    fi
    if ! "$PYTHON_BIN" "$HOOK_BRIDGE_PY" --self-test; then
      printf '[ctl.sh] hook_bridge self-test failed\n' >&2
      ok=0
    fi
    if ! "$PYTHON_BIN" "$SERVER_PY" --self-test; then
      printf '[ctl.sh] server self-test failed\n' >&2
      ok=0
    fi
  fi
  if [[ -f "$HOOKS_JSON" && -x "$PYTHON_BIN" ]]; then
    if ! "$PYTHON_BIN" - "$HOOKS_JSON" <<'PY'
import json
import sys
path = sys.argv[1]
try:
    with open(path, "r", encoding="utf-8") as fh:
        data = json.load(fh)
    has_hook = isinstance(data, dict) and any(
        isinstance(v, dict)
        and v.get("enabled") is not False
        and (k == "project-kestrel-telemetry" or "hook_bridge.py" in json.dumps(v))
        for k, v in data.items()
    )
    if not has_hook:
        print(f"[ctl.sh] hooks.json missing 'project-kestrel-telemetry' (or active hook_bridge.py) entry: {path}", file=sys.stderr)
        sys.exit(1)
except Exception as exc:
    print(f"[ctl.sh] invalid hooks.json ({path}): {exc}", file=sys.stderr)
    sys.exit(1)
PY
    then
      ok=0
    fi
  fi
  if [[ "$ok" -ne 1 ]]; then
    return 1
  fi
  printf '[ctl.sh] check ok (python=%s, server=%s, hook_bridge=%s, hooks_json=%s)\n' "$PYTHON_BIN" "$SERVER_PY" "$HOOK_BRIDGE_PY" "$HOOKS_JSON"
}

cmd_install_hooks() {
  local dry_run=0
  while [[ $# -gt 0 ]]; do
    case "$1" in
      --dry-run) dry_run=1 ;;
      -h|--help)
        printf 'Usage: ./ctl.sh install-hooks [--dry-run]\n' >&2
        return 0
        ;;
      *)
        printf '[ctl.sh] unknown install-hooks option: %s\n' "$1" >&2
        return 2
        ;;
    esac
    shift
  done

  "$PYTHON_BIN" - "$HOOKS_JSON" "$HOOK_BRIDGE_PY" "$PYTHON_BIN" "$dry_run" <<'PY'
import datetime as dt
import difflib
import json
import os
import pathlib
import shutil
import sys
import tempfile

hooks_path = pathlib.Path(sys.argv[1]).expanduser()
bridge_path = pathlib.Path(sys.argv[2]).resolve()
python_bin = sys.argv[3]
dry_run = sys.argv[4] == "1"

existing_text = ""
data = {}
if hooks_path.is_file():
    existing_text = hooks_path.read_text(encoding="utf-8")
    loaded = json.loads(existing_text) if existing_text.strip() else {}
    if not isinstance(loaded, dict):
        print(f"[ctl.sh] hooks.json root must be a JSON object: {hooks_path}", file=sys.stderr)
        sys.exit(1)
    data = dict(loaded)

cmd = f'"{python_bin}" "{bridge_path}"'
entry = {
    "description": "Project Kestrel live telemetry hook bridge",
    "events": [
        "PreInvocation",
        "PreToolUse",
        "PostToolUse",
        "Stop",
    ],
    "command": cmd,
    "timeout_ms": 500,
}

updated = dict(data)
updated["project-kestrel-telemetry"] = entry
updated_text = json.dumps(updated, indent=2) + "\n"

diff = "".join(
    difflib.unified_diff(
        existing_text.splitlines(keepends=True),
        updated_text.splitlines(keepends=True),
        fromfile=str(hooks_path),
        tofile=f"{hooks_path} (planned)",
    )
)

if dry_run:
    print(f"[ctl.sh] dry-run plan for {hooks_path}")
    print(diff if diff else "[ctl.sh] no changes required (already installed)")
    sys.exit(0)

hooks_path.parent.mkdir(parents=True, exist_ok=True)
backup_path = None
if hooks_path.is_file():
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    backup_path = hooks_path.with_name(f"{hooks_path.name}.bak.{stamp}")
    shutil.copy2(hooks_path, backup_path)

fd, tmp_name = tempfile.mkstemp(prefix=f".{hooks_path.name}.", suffix=".tmp", dir=str(hooks_path.parent))
try:
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(updated_text)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp_name, hooks_path)
except Exception:
    try:
        os.unlink(tmp_name)
    except OSError:
        pass
    raise

print(f"[ctl.sh] installed project-kestrel-telemetry hook -> {hooks_path}")
if backup_path is not None:
    print(f"[ctl.sh] backup saved -> {backup_path}")
PY
}

main() {
  if [[ $# -lt 1 ]]; then
    usage
    exit 2
  fi

  local sub="$1"
  shift
  case "$sub" in
    start) cmd_start "$@" ;;
    open) cmd_open "$@" ;;
    launch) cmd_launch "$@" ;;
    stop) cmd_stop "$@" ;;
    status) cmd_status "$@" ;;
    chats) cmd_chats "$@" ;;
    link) cmd_link "$@" ;;
    install-hooks) cmd_install_hooks "$@" ;;
    --check|check) cmd_check ;;
    -h|--help|help) usage ;;
    *)
      printf '[ctl.sh] unknown command: %s\n' "$sub" >&2
      usage
      exit 2
      ;;
  esac
}

main "$@"
