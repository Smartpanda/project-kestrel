#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DRY_RUN=0
MODE=""
DEST_DIR=""
WITH_DOMAIN_PACKS=0
PRESERVE_SOULS=1

usage() {
  cat <<'EOF'
Usage:
  ./install.sh --dry-run [--antigravity | --skills-only <DEST_DIR>] [--with-domain-packs]
  ./install.sh --antigravity [--dry-run] [--force-replace-souls]
  ./install.sh --skills-only <DEST_DIR> [--with-domain-packs] [--dry-run]

Modes:
  --antigravity          Install plugin, core skills, domain packs, souls (preserving live
                         symlinks unless --force-replace-souls), agents, and audit script into ~/.gemini/config/.
                         Backs up existing targets to ~/.gemini/backups/portable-stack-<timestamp>/.
                         Resolves __HOME__ placeholders to $HOME in hooks.json, agents/*.md,
                         plugins/execution-director/agents/*.md, and souls/REGISTRY.yaml.
  --force-replace-souls  Replace an existing symlinked ~/.gemini/config/souls instead of preserving it.
  --skills-only <DIR>    Copy portable core skills (and optional domain packs with --with-domain-packs) to <DIR>.
  --with-domain-packs    Include skills-disabled/{game-dev,web-dev}/* when using --skills-only.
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
    --with-domain-packs)
      WITH_DOMAIN_PACKS=1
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
  if [[ "$DRY_RUN" -eq 1 ]]; then
    MODE="antigravity"
  else
    usage >&2
    exit 2
  fi
fi

replace_home_token() {
  local target="$1"
  python3 - "$target" "$HOME" <<'PY'
import sys
from pathlib import Path
p = Path(sys.argv[1])
home = sys.argv[2]
txt = p.read_text(encoding="utf-8")
if "__HOME__" in txt:
    p.write_text(txt.replace("__HOME__", home), encoding="utf-8")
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
    if [[ "$WITH_DOMAIN_PACKS" -eq 1 ]]; then
      echo "[dry-run] copy $SCRIPT_DIR/skills-disabled/{game-dev,web-dev}/* -> $DEST_DIR/"
    fi
    exit 0
  fi
  mkdir -p "$DEST_DIR"
  cp -a "$SCRIPT_DIR/skills/." "$DEST_DIR/"
  if [[ "$WITH_DOMAIN_PACKS" -eq 1 ]]; then
    for pack in game-dev web-dev; do
      if [[ -d "$SCRIPT_DIR/skills-disabled/$pack" ]]; then
        cp -a "$SCRIPT_DIR/skills-disabled/$pack/." "$DEST_DIR/"
      fi
    done
  fi
  echo "Installed skills to $DEST_DIR"
  exit 0
fi

# --antigravity mode
CFG_DIR="$HOME/.gemini/config"
TS="$(date -u +%Y%m%dT%H%M%SZ)"
BACKUP_DIR="$HOME/.gemini/backups/portable-stack-$TS"

if [[ "$DRY_RUN" -eq 1 ]]; then
  echo "[dry-run] target config root: $CFG_DIR"
  echo "[dry-run] backup root (if conflicts exist): $BACKUP_DIR"
  echo "[dry-run] install plugins/execution-director -> $CFG_DIR/plugins/execution-director"
  echo "[dry-run] install skills/* -> $CFG_DIR/skills/"
  if [[ -d "$SCRIPT_DIR/skills-disabled" ]]; then
    echo "[dry-run] install skills-disabled/{game-dev,web-dev} -> $CFG_DIR/skills-disabled/"
  fi
  echo "[dry-run] install souls -> $CFG_DIR/souls"
  echo "[dry-run] install agents/*.md -> $CFG_DIR/agents/"
  echo "[dry-run] install scripts/audit_context_efficiency.py -> $CFG_DIR/scripts/audit_context_efficiency.py"
  echo "[dry-run] expand __HOME__ -> $HOME in hooks.json, agents/*.md, plugins/execution-director/agents/*.md, souls/REGISTRY.yaml"
  exit 0
fi

mkdir -p "$CFG_DIR/plugins" "$CFG_DIR/skills" "$CFG_DIR/agents" "$CFG_DIR/scripts"
if [[ -d "$SCRIPT_DIR/skills-disabled" ]]; then
  mkdir -p "$CFG_DIR/skills-disabled"
fi

backup_if_exists "$CFG_DIR/plugins/execution-director" "$BACKUP_DIR" "plugins/execution-director"
rm -rf "$CFG_DIR/plugins/execution-director"
cp -a "$SCRIPT_DIR/plugins/execution-director" "$CFG_DIR/plugins/execution-director"

for sdir in "$SCRIPT_DIR/skills"/*; do
  sname="$(basename "$sdir")"
  backup_if_exists "$CFG_DIR/skills/$sname" "$BACKUP_DIR" "skills/$sname"
  rm -rf "$CFG_DIR/skills/$sname"
  cp -a "$sdir" "$CFG_DIR/skills/$sname"
done

if [[ -d "$SCRIPT_DIR/skills-disabled" ]]; then
  for pack in game-dev web-dev; do
    if [[ -d "$SCRIPT_DIR/skills-disabled/$pack" ]]; then
      backup_if_exists "$CFG_DIR/skills-disabled/$pack" "$BACKUP_DIR" "skills-disabled/$pack"
      rm -rf "$CFG_DIR/skills-disabled/$pack"
      cp -a "$SCRIPT_DIR/skills-disabled/$pack" "$CFG_DIR/skills-disabled/$pack"
    fi
  done
fi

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
fi

for afile in "$SCRIPT_DIR/agents"/*.md; do
  aname="$(basename "$afile")"
  backup_if_exists "$CFG_DIR/agents/$aname" "$BACKUP_DIR" "agents/$aname"
  cp -a "$afile" "$CFG_DIR/agents/$aname"
done

backup_if_exists "$CFG_DIR/scripts/audit_context_efficiency.py" "$BACKUP_DIR" "scripts/audit_context_efficiency.py"
cp -a "$SCRIPT_DIR/scripts/audit_context_efficiency.py" "$CFG_DIR/scripts/audit_context_efficiency.py"

replace_home_token "$CFG_DIR/plugins/execution-director/hooks.json"
for afile in "$CFG_DIR/plugins/execution-director/agents"/*.md; do
  [[ -f "$afile" ]] && replace_home_token "$afile"
done
for afile in "$CFG_DIR/agents"/*.md; do
  replace_home_token "$afile"
done

echo "Installed portable skill stack to $CFG_DIR"
if [[ -d "$BACKUP_DIR" ]]; then
  echo "Backup saved to $BACKUP_DIR"
fi
