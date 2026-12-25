#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DRY_RUN=0
MODE=""
DEST_DIR=""
PRESERVE_SOULS=1
WIRE_HOOKS=0

usage() {
  cat <<'EOF'
Usage:
  ./install.sh [--antigravity] [--dry-run] [--wire-hooks] [--force-replace-souls]
  ./install.sh --skills-only <DEST_DIR> [--dry-run]

Modes:
  --antigravity          (Default) Install plugin, core skills, souls (preserving live symlinks
                         and existing souls/*/OPS_LOG.md / OPS_ARCHIVE.md unless
                         --force-replace-souls), agents, and audit script into
                         ~/.gemini/config/. Backs up existing targets to
                         ~/.gemini/backups/portable-stack-<timestamp>/.
                         Resolves __PYTHON__ and __HOME__ placeholders in hooks.json,
                         and __HOME__ in agents/*.md, plugins/execution-director/agents/*.md,
                         and souls/REGISTRY.yaml.
  --wire-hooks           Back up any existing ~/.gemini/config/hooks.json (.bak.<timestamp>)
                         and idempotently merge installed execution-director hooks into it.
  --force-replace-souls  Replace an existing symlinked ~/.gemini/config/souls and overwrite
                         existing OPS_LOG.md / OPS_ARCHIVE.md files.
  --skills-only <DIR>    Copy portable core skills to <DIR>.
  --dry-run              Print planned actions without writing files.
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --dry-run)
      DRY_RUN=1
      shift
      ;;
    --antigravity)
      MODE="antigravity"
      shift
      ;;
    --skills-only)
      MODE="skills-only"
      shift
      if [[ $# -eq 0 ]]; then
        echo "ERROR: --skills-only requires a destination directory" >&2
        exit 2
      fi
      DEST_DIR="$1"
      shift
      ;;
    --wire-hooks)
      WIRE_HOOKS=1
      shift
      ;;
    --force-replace-souls)
      PRESERVE_SOULS=0
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "ERROR: unknown argument: $1" >&2
      usage >&2
      exit 2
      ;;
  esac
done

if [[ -z "$MODE" ]]; then
  MODE="antigravity"
fi

resolve_python() {
  local cand resolved
  for cand in python3 python; do
    if command -v "$cand" >/dev/null 2>&1; then
      if resolved="$("$cand" -c 'import sys; print(sys.executable) if sys.version_info >= (3, 9) else sys.exit(1)' 2>/dev/null)" && [[ -n "$resolved" ]]; then
        printf '%s\n' "$resolved"
        return 0
      fi
    fi
  done
  return 1
}

if [[ "$MODE" == "antigravity" ]]; then
  if ! PYTHON_EXE="$(resolve_python)"; then
    echo "ERROR: Python >= 3.9 is required (checked 'python3' and 'python' on PATH). Install Python 3.9+ and retry." >&2
    exit 1
  fi
fi

replace_home_token() {
  local target="$1"
  "$PYTHON_EXE" - "$target" "$HOME" <<'PY'
import sys
from pathlib import Path
p = Path(sys.argv[1])
home = sys.argv[2]
txt = p.read_text(encoding="utf-8")
if "__HOME__" in txt:
    p.write_text(txt.replace("__HOME__", home), encoding="utf-8")
PY
}

render_hooks_json() {
  local target="$1"
  "$PYTHON_EXE" - "$target" "$PYTHON_EXE" "$HOME" <<'PY'
import json, sys
from pathlib import Path

p = Path(sys.argv[1])
py_exe = sys.argv[2]
home = sys.argv[3]

def q(s: str) -> str:
    return f'"{s}"' if any(ch.isspace() for ch in s) else s

def rewrite(obj):
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            if k == "command" and isinstance(v, str) and ("__PYTHON__" in v or "__HOME__" in v):
                if v.startswith("__PYTHON__ ") and v.count(" ") == 1:
                    script = v[len("__PYTHON__ "):].replace("__HOME__", home)
                    out[k] = f"{q(py_exe)} {q(script)}"
                else:
                    out[k] = v.replace("__PYTHON__", q(py_exe)).replace("__HOME__", home)
            else:
                out[k] = rewrite(v)
        return out
    if isinstance(obj, list):
        return [rewrite(v) for v in obj]
    if isinstance(obj, str):
        return obj.replace("__PYTHON__", py_exe).replace("__HOME__", home)
    return obj

data = json.loads(p.read_text(encoding="utf-8"))
p.write_text(json.dumps(rewrite(data), indent=2) + "\n", encoding="utf-8")
PY
}

merge_hooks_json() {
  local src_hooks="$1"
  local dst_hooks="$2"
  local backup_file="$3"
  "$PYTHON_EXE" - "$src_hooks" "$dst_hooks" "$backup_file" <<'PY'
import json, shutil, sys
from pathlib import Path

src = Path(sys.argv[1])
dst = Path(sys.argv[2])
bak = Path(sys.argv[3])

incoming = json.loads(src.read_text(encoding="utf-8"))
if dst.is_file():
    existing_raw = dst.read_text(encoding="utf-8").strip()
    existing = json.loads(existing_raw) if existing_raw else {}
    if not isinstance(existing, dict):
        raise SystemExit(f"ERROR: Existing {dst} root must be a JSON object")
    shutil.copy2(dst, bak)
    merged = dict(existing)
    merged.update(incoming)
else:
    merged = incoming

dst.parent.mkdir(parents=True, exist_ok=True)
dst.write_text(json.dumps(merged, indent=2) + "\n", encoding="utf-8")
PY
}

backup_if_exists() {
  local target="$1"
  local backup_root="$2"
  local rel="$3"
  if [[ -e "$target" || -L "$target" ]]; then
    if [[ "$DRY_RUN" -eq 1 ]]; then
      echo "[dry-run] backup $target -> $backup_root/$rel"
    else
      mkdir -p "$(dirname "$backup_root/$rel")"
      cp -a "$target" "$backup_root/$rel"
    fi
  fi
}

if [[ "$MODE" == "skills-only" ]]; then
  if [[ "$DRY_RUN" -eq 1 ]]; then
    echo "[dry-run] mkdir -p $DEST_DIR"
    echo "[dry-run] copy $SCRIPT_DIR/skills/* -> $DEST_DIR/"
    exit 0
  fi
  mkdir -p "$DEST_DIR"
  cp -a "$SCRIPT_DIR/skills/." "$DEST_DIR/"
  echo "Installed skills to $DEST_DIR"
  exit 0
fi

# --antigravity mode
CFG_DIR="$HOME/.gemini/config"
TS="$(date -u +%Y%m%dT%H%M%SZ)"
BACKUP_DIR="$HOME/.gemini/backups/portable-stack-$TS"
GLOBAL_HOOKS="$CFG_DIR/hooks.json"

if [[ "$DRY_RUN" -eq 1 ]]; then
  echo "[dry-run] resolved python (>=3.9): $PYTHON_EXE"
  echo "[dry-run] target config root: $CFG_DIR"
  echo "[dry-run] backup root (if conflicts exist): $BACKUP_DIR"
  echo "[dry-run] install plugins/execution-director -> $CFG_DIR/plugins/execution-director"
  echo "[dry-run] install skills/* -> $CFG_DIR/skills/"
  if [[ "$PRESERVE_SOULS" -eq 1 ]]; then
    echo "[dry-run] install souls -> $CFG_DIR/souls (preserving live symlink or existing */OPS_LOG.md & */OPS_ARCHIVE.md)"
  else
    echo "[dry-run] install souls -> $CFG_DIR/souls (force-replace)"
  fi
  echo "[dry-run] install agents/*.md -> $CFG_DIR/agents/"
  echo "[dry-run] install scripts/audit_context_efficiency.py -> $CFG_DIR/scripts/audit_context_efficiency.py"
  echo "[dry-run] expand __PYTHON__ -> $PYTHON_EXE and __HOME__ -> $HOME in plugin hooks.json"
  echo "[dry-run] expand __HOME__ -> $HOME in agents/*.md, plugins/execution-director/agents/*.md, souls/REGISTRY.yaml"
  if [[ "$WIRE_HOOKS" -eq 1 ]]; then
    if [[ -f "$GLOBAL_HOOKS" ]]; then
      echo "[dry-run] backup $GLOBAL_HOOKS -> $GLOBAL_HOOKS.bak.$TS"
    fi
    echo "[dry-run] merge installed execution-director hooks into $GLOBAL_HOOKS"
  fi
  exit 0
fi

mkdir -p "$CFG_DIR/plugins" "$CFG_DIR/skills" "$CFG_DIR/agents" "$CFG_DIR/scripts"

backup_if_exists "$CFG_DIR/plugins/execution-director" "$BACKUP_DIR" "plugins/execution-director"
rm -rf "$CFG_DIR/plugins/execution-director"
cp -a "$SCRIPT_DIR/plugins/execution-director" "$CFG_DIR/plugins/execution-director"

for sdir in "$SCRIPT_DIR/skills"/*; do
  sname="$(basename "$sdir")"
  backup_if_exists "$CFG_DIR/skills/$sname" "$BACKUP_DIR" "skills/$sname"
  rm -rf "$CFG_DIR/skills/$sname"
  cp -a "$sdir" "$CFG_DIR/skills/$sname"
done

if [[ -L "$CFG_DIR/souls" && "$PRESERVE_SOULS" -eq 1 ]]; then
  echo "[preserve] Keeping existing live souls symlink at $CFG_DIR/souls"
else
  backup_if_exists "$CFG_DIR/souls" "$BACKUP_DIR" "souls"
  if [[ -L "$CFG_DIR/souls" ]]; then
    rm "$CFG_DIR/souls"
  else
    rm -rf "$CFG_DIR/souls"
  fi
  cp -a "$SCRIPT_DIR/souls" "$CFG_DIR/souls"
  replace_home_token "$CFG_DIR/souls/REGISTRY.yaml"
  if [[ "$PRESERVE_SOULS" -eq 1 && -d "$BACKUP_DIR/souls" ]]; then
    preserved_count=0
    for log_name in OPS_LOG.md OPS_ARCHIVE.md; do
      for existing_log in "$BACKUP_DIR/souls"/*/"$log_name"; do
        [[ -f "$existing_log" ]] || continue
        soul_name="$(basename "$(dirname "$existing_log")")"
        dst_dir="$CFG_DIR/souls/$soul_name"
        mkdir -p "$dst_dir"
        cp -a "$existing_log" "$dst_dir/$log_name"
        preserved_count=$((preserved_count + 1))
      done
    done
    if [[ "$preserved_count" -gt 0 ]]; then
      echo "[preserve] Restored $preserved_count existing soul log/archive file(s)"
    fi
  fi
fi

for afile in "$SCRIPT_DIR/agents"/*.md; do
  aname="$(basename "$afile")"
  backup_if_exists "$CFG_DIR/agents/$aname" "$BACKUP_DIR" "agents/$aname"
  cp -a "$afile" "$CFG_DIR/agents/$aname"
done

backup_if_exists "$CFG_DIR/scripts/audit_context_efficiency.py" "$BACKUP_DIR" "scripts/audit_context_efficiency.py"
cp -a "$SCRIPT_DIR/scripts/audit_context_efficiency.py" "$CFG_DIR/scripts/audit_context_efficiency.py"

for hfile in "$CFG_DIR/plugins/execution-director/hooks.json" "$CFG_DIR/plugins/execution-director"/*/hooks.json; do
  [[ -f "$hfile" ]] && render_hooks_json "$hfile"
done
for afile in "$CFG_DIR/plugins/execution-director/agents"/*.md; do
  [[ -f "$afile" ]] && replace_home_token "$afile"
done
for afile in "$CFG_DIR/agents"/*.md; do
  replace_home_token "$afile"
done

if [[ "$WIRE_HOOKS" -eq 1 ]]; then
  HOOKS_BAK="$GLOBAL_HOOKS.bak.$TS"
  merge_hooks_json "$CFG_DIR/plugins/execution-director/hooks.json" "$GLOBAL_HOOKS" "$HOOKS_BAK"
  echo "[hooks] Merged execution-director hooks into $GLOBAL_HOOKS"
  if [[ -f "$HOOKS_BAK" ]]; then
    echo "[hooks] Backup saved to $HOOKS_BAK"
  fi
fi

echo "Installed portable skill stack to $CFG_DIR"
echo "Python hook runtime: $PYTHON_EXE"
if [[ -d "$BACKUP_DIR" ]]; then
  echo "Backup saved to $BACKUP_DIR"
fi
