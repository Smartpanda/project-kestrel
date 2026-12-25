# Portable Skill Stack (`Sun Dog Helios`)

A sanitized, self-contained export of the **Execution Director** plugin, **Core + Craft skills**, **10 SOUL/ENTITY definitions** (including `kestrel`) with clean starter logs, **10 agent manifests**, and the `audit_context_efficiency.py` telemetry script. Designed around the **Sun Dog Helios** FUI cockpit identity for deterministic, zero-daemon context efficiency.

---

## Architecture & Layout

| Path | Contents |
| :--- | :--- |
| `plugins/execution-director/` | Circuit-breaker hooks (`expertise_circuit_breaker.py` + `hooks/lib/`), `hooks.json`, `rules/AGENTS.md`, `agents/{neon-lead,task-runner}.md`, core skills (`execution-director`, `expertise-gate`, `goal-brief`), unit tests, and `data/.gitkeep`. |
| `skills/` | Portable Core + Craft skills (`antialgorithm`, `architectural-longevity`, `codebase-health`, `flight-tracker`, `godot-ui-audit`, `ground-floor-design`, `kinetic-telemetry`). |
| `souls/` | `README.md`, `REGISTRY.yaml`, 10 SOUL/ENTITY definitions (`anansi`, `kestrel`, `game-dev`, `game-modding`, `web-dev`, `flight-tracker`, `edge-ops`, `etl-scribe`, `mesh-forge`, `verify-gate`), starter `OPS_LOG.md` & `OPS_ARCHIVE.md` templates, `scripts/{sync_agents.py,log_ops.py}`, and `tests/test_sync_skill_lint.py`. |
| `agents/` | Ready-to-install agent profiles (all 10) with `__HOME__` and `__PYTHON__` placeholders. |
| `scripts/audit_context_efficiency.py` | Standalone transcript & context-efficiency auditor (v2 rubric & 3-tier hierarchy). |
| `install.sh` / `install.ps1` | Cross-platform installers for POSIX (macOS/Linux) and Windows PowerShell. |

### Vault & Workspace Defaults

Portable skill and soul tooling resolves paths without hardcoding user-specific directories:

- **`$KESTREL_VAULT_DIR`** — optional root for external knowledge/notes storage (defaults to a local workspace-relative path rather than a hardcoded personal home directory).
- **Workspace `.agents/`** — project-local override root when using skills or rules inside a single repository without touching global user configuration.

---

## 3-Tier Model Alias Key

All orchestration docs, soul specs, and agent manifests reference vendor-neutral element tiers so workflows transfer cleanly across model providers:

| Tier Alias | Role | Example Models |
| :--- | :--- | :--- |
| **`Carbon`** | Frontier Planner | Claude Opus / Gemini Pro / o3 |
| **`Neon`** | Shard Lead | Claude Sonnet / Gemini Pro-Flash / GPT-4.1 |
| **`Helium`** | Fast Leaf | Claude Haiku / Gemini Flash / mini |

---

## Cross-Platform Installation

Both installers enforce **Python `>= 3.9`**, resolve `__PYTHON__` and `__HOME__` template placeholders to your active interpreter and home directory, back up overwritten targets before replacement, and **preserve existing populated `OPS_LOG.md` files** on upgrade.

### POSIX (`install.sh` — macOS / Linux)

```bash
# Preview every planned action without writing files
./install.sh --dry-run

# Full install into ~/.gemini/config/ (default mode) and wire runtime hooks
./install.sh --wire-hooks

# Export portable skills only (e.g., Claude Code / Cursor / Codex)
./install.sh --skills-only "$HOME/.claude/skills"
```

### Windows PowerShell (`install.ps1`)

```powershell
# Preview planned actions without writing files
.\install.ps1 -DryRun

# Full install into %USERPROFILE%\.gemini\config\ (default mode) and wire runtime hooks
.\install.ps1 -WireHooks

# Export portable skills only
.\install.ps1 -SkillsOnly "$env:USERPROFILE\.claude\skills"
```

### Installer Behavior Summary

- `--dry-run` / `-DryRun`: prints every planned copy, backup, and placeholder substitution without modifying disk.
- `--wire-hooks` / `-WireHooks`: configures and activates circuit-breaker hook wiring during installation.
- **Python `>= 3.9` check**: resolves the active Python executable (ignoring WindowsApps stubs on Windows) and writes it into `__PYTHON__` placeholders.
- **`__HOME__` expansion**: replaces `__HOME__` with `$HOME` (POSIX-normalized) in `hooks.json`, `agents/*.md`, `plugins/execution-director/agents/*.md`, and `souls/REGISTRY.yaml`.
- **`OPS_LOG.md` preservation**: existing live `souls` symlinks/junctions or populated `OPS_LOG.md` files are preserved across upgrades (pass `--force-replace-souls` / `-ForceReplaceSouls` only if you intentionally want clean starter logs).

---

## Validation

```bash
python3 souls/scripts/log_ops.py --root souls --check
python3 -m unittest discover -s plugins/execution-director/tests
```

---

## Third-Party Notice

This stack bundles the **`antialgorithm`** skill (`stack/skills/antialgorithm/`), licensed under the MIT License (`MIT © 2026 mankidev`). See [`../THIRD_PARTY_NOTICES.md`](../THIRD_PARTY_NOTICES.md) for the full copyright notice and license text.
