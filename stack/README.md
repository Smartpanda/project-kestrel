# Portable Skill Stack

A sanitized, self-contained export of the **Execution Director** plugin, **7 Core + Craft skills**, **10 SOUL/ENTITY definitions** (including `kestrel`) with clean starter logs, **10 Antigravity agent manifests**, and the `audit_context_efficiency.py` telemetry script. Optional domain packs (`game-dev`, `web-dev`) are omitted by default and can be included with `--include-domain-packs`.

## Layout
- `plugins/execution-director/` — Hooks (`expertise_circuit_breaker.py` + `hooks/lib/`), `hooks.json`, `rules/AGENTS.md`, `agents/{neon-lead,task-runner}.md`, core skills (`execution-director`, `expertise-gate`, `goal-brief`), unit tests, and empty `data/.gitkeep`.
- `skills/` — Portable Core + Craft skills (`antialgorithm`, `architectural-longevity`, `codebase-health`, `flight-tracker`, `godot-ui-audit`, `ground-floor-design`, `kinetic-telemetry`).
- `skills-disabled/` — Opt-in domain packs (`game-dev/`, `web-dev/`), exported only when `--include-domain-packs` is passed.
- `souls/` — `README.md`, `REGISTRY.yaml`, 10 SOUL/ENTITY definitions (`anansi`, `kestrel`, `game-dev`, `game-modding`, `web-dev`, `flight-tracker`, `edge-ops`, `etl-scribe`, `mesh-forge`, `verify-gate`), clean starter `OPS_LOG.md` & `OPS_ARCHIVE.md` templates, `scripts/{sync_agents.py,log_ops.py}`, and `tests/test_sync_skill_lint.py`.
- `agents/` — Ready-to-install agent profiles (all 10) with `__HOME__` placeholders and optional external packs commented out.
- `scripts/audit_context_efficiency.py` — Standalone transcript & context-efficiency auditor.
- `install.sh` — Cross-machine installer supporting `--dry-run`, `--antigravity`, and `--skills-only`.

## Quick Install

### Antigravity (`~/.gemini/config/`)
```bash
./install.sh --dry-run
./install.sh --antigravity
```
Existing targets are backed up to `~/.gemini/backups/portable-stack-<timestamp>/`, and `__HOME__` placeholders in `hooks.json`, `agents/*.md`, and `souls/REGISTRY.yaml` are expanded to `$HOME`.

### Claude Code / Cursor / Codex (Skills Only)
```bash
# Core + Craft skills only
./install.sh --skills-only ~/.claude/skills

# Include optional game-dev and web-dev domain packs (if exported with --include-domain-packs)
./install.sh --skills-only ~/.claude/skills --with-domain-packs
```

## Validation
```bash
python3 souls/scripts/log_ops.py --root souls --check
python3 -m unittest discover -s plugins/execution-director/tests
```
