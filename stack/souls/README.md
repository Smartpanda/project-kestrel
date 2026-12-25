# S.O.U.L — Skill Order User Log

Portable persona, skill routing, and bounded operational memory for Antigravity, local Python SDK agents, and downstream voice/avatar runtimes. The Obsidian Vault owns the canonical files; file-sync replicates them across nodes while runtime-specific loaders read via symlinks or generated wrappers.

## Architecture

| Component | Purpose | Cap / Budget |
|---|---|---|
| `REGISTRY.yaml` | Index of personas (`souls:`) and orthogonal tandem entities (`tandem:`), triggers, and wrapper targets | `<= 320` est. tokens |
| `<soul>/SOUL.md` | Persona identity, posture, guardrails, and `## Skill Order` block | `500–800` est. tokens (`45–85` for `Skill Order`) |
| `<entity>/ENTITY.md` | Orthogonal Tandem System Entity posture, boundaries, and `## Skill Order` block | `450–800` est. tokens (`45–85` for `Skill Order`) |
| `<soul\|entity>/OPS_LOG.md` | **User Log** — calibrations, active anchors, FIFO lessons | `<= 5` entries under `## Recent Operations`, `<= 600` est. tokens |
| `<soul\|entity>/OPS_ARCHIVE.md` | Cold FIFO eviction archive with `--graduate` lineage tags | `0` runtime preload tokens (ungraduated count surfaced in `SessionStart` / `--report`) |
| `anansi/OPTIONAL_SPEC.md` | Orthogonal avatar Ant embodiment cues & sensory invariants | `380–550` est. tokens (`0` on standard ops turns) |
| `avatar-skill` skill | Bridges `OPTIONAL_SPEC.md` semantics to `ant-rigged.glb` rig bindings | Separate skill under `Machine/Skills/avatar-skill/` |

Token estimates use `round(len(text) / 4.0)`.

### Personas (`SOUL.md`) vs. Orthogonal Tandem Entities (`ENTITY.md`)

- **Personas (`souls:` -> `<soul>/SOUL.md`, `mainAgent: true`):** Own session voice, domain craft, and top-level steering (`anansi`, `game-modding`, `game-dev`, `web-dev`). Default orchestrator sessions preload `anansi/SOUL.md` and `anansi/OPS_LOG.md` at `SessionStart`.
- **Orthogonal Tandem System Entities (`tandem:` -> `<entity>/ENTITY.md`, `mainAgent: false`, `subagent: true`, `inheritCustomizations: false`):** Run alongside any active persona or worker subagent on diagnostics and operational hygiene without overriding persona tone or mutating `SOUL.md` / `ENTITY.md`.
- **`flight-tracker` (`Machine/Souls/flight-tracker/`):** Monitors Flight Scoreboard forensics (`expertise_circuit_breaker.py --report`), `<65k`/`85k` Main and `<65k`/`110k` subagent context envelopes, `plan_spikes` diagnostics, and `OPS_ARCHIVE.md` graduation curation. It adds `0` `SessionStart` preload tokens on normal turns and operates within a `<65k` / `<=12`-call / `<30`-line output contract.

### `## Skill Order` vs. `OPS_LOG.md` vs. `OPTIONAL_SPEC.md`

- **`## Skill Order`** sits inside each `SOUL.md` or `ENTITY.md` as a YAML block (`core`, `affinities`, `delegate`) telling the agent when to apply skills directly, keep heavy `SKILL.md` references cold until needed, or delegate to a specialist subagent.
- **`OPS_LOG.md` (User Log)** holds durable field lessons instead of bloating `SOUL.md` or `ENTITY.md`. It enforces three headings (`## Standing Calibrations`, `## Active Anchors`, `## Recent Operations`), prunes FIFO past 5 recent entries (or `token_cap`), and cold-archives evicted bullets into `<soul|entity>/OPS_ARCHIVE.md`.
- **`OPTIONAL_SPEC.md` + `avatar-skill` separation:** `anansi/OPTIONAL_SPEC.md` stays engine-agnostic (semantic channels `stance`, `antenna`, `silk`, `bass_substrate`, `visor_voice`, `stage_mood`, `[soul-cue: ...]` inline tags, JSON frame schema, and `1.6s`/`1.9s` viscous inertia). Concrete Three.js / `kinetic-telemetry` / `ant-rigged.glb` bone and clip bindings live in `Machine/Skills/avatar-skill/SKILL.md` so standard engineering turns pay zero embodiment token tax.

## Directory Layout & file-sync Topology

```text
$KESTREL_VAULT_DIR/Machine/Souls/
├── README.md
├── REGISTRY.yaml
├── anansi/
│   ├── SOUL.md
│   ├── OPS_LOG.md
│   └── OPTIONAL_SPEC.md
├── flight-tracker/
│   ├── ENTITY.md
│   └── OPS_LOG.md
├── game-modding/
│   ├── SOUL.md
│   └── OPS_LOG.md
├── game-dev/
│   ├── SOUL.md
│   └── OPS_LOG.md
├── web-dev/
│   ├── SOUL.md
│   └── OPS_LOG.md
├── scripts/
│   ├── sync_agents.py
│   ├── log_ops.py
│   └── export_soul_prompt.py
└── tests/
    └── test_souls_tooling.py
```

Note: `<soul|entity>/OPS_ARCHIVE.md` is created automatically on demand when `log_ops.py` FIFO-evicts older `## Recent Operations` bullets.

- **Vault as source of truth:** All `SOUL.md`, `ENTITY.md`, `OPS_LOG.md`, `OPS_ARCHIVE.md`, `OPTIONAL_SPEC.md`, `REGISTRY.yaml`, and tooling scripts reside inside `$KESTREL_VAULT_DIR/Machine/Souls/`. Zero outward symlinks live inside `Machine/Souls/` so file-sync syncs cleanly across nodes.
- **Inbound config symlinks (per host):**
  - `~/.gemini/config/souls` -> `$KESTREL_VAULT_DIR/Machine/Souls`
  - `~/.gemini/config/skills/avatar-skill` -> `$KESTREL_VAULT_DIR/Machine/Skills/avatar-skill`
- **Byte-identical `execution-director` mirror:** `sync_agents.py --check` enforces byte parity between `$KESTREL_VAULT_DIR/Machine/Skills/execution-director/SKILL.md` and `~/.gemini/config/plugins/execution-director/skills/execution-director/SKILL.md`.

## Antigravity Custom Agent Wrappers (`sync_agents.py`)

`sync_agents.py` compiles each persona (`souls:`) and tandem entity (`tandem:`) into a standalone wrapper file under `~/.gemini/config/agents/<name>.md`:

- `anansi.md`: `mainAgent: true`, `subagent: false`, `inheritCustomizations: true`, 10 core orchestration tools.
- `flight-tracker.md` (`3` explicit expanded skills: `execution-director`, `expertise-gate`, `codebase-health`): `mainAgent: false`, `subagent: true`, `inheritCustomizations: false`, plus `Active Operations Log:` pointer (`~/.gemini/config/souls/flight-tracker/OPS_LOG.md`).
- `game-modding.md` (`18` explicit skills), `game-dev.md` (`12` explicit skills), and `web-dev.md` (`23` explicit skills): `mainAgent: true`, `subagent: true`, `inheritCustomizations: false`, plus injected `Standing Guardrails` pointers.

### Wrapper Schema Invariants

- **Expanded paths without `.resolve()`:** `sync_agents.py` uses `Path(raw_skill).expanduser()` to emit literal `~/.gemini/...` paths. It avoids `.resolve()` so symlinked skills remain addressed via `~/.gemini/config/skills/...` rather than machine-specific canonical targets.
- **No raw `~/` in generated frontmatter or pointers:** All rendered `skills:` entries and `Active User Log:` / `Active Operations Log:` / `Skill Order Index:` paths are expanded.
- **Minimal wrapper frontmatter only:** Generated `.md` wrappers contain `name`, `description`, `mainAgent`, `subagent`, `inheritCustomizations`, `tools`, and (when `skills` is non-empty) `skills`. Never inject inline `mcpServers:` blocks or external `skills.json` references into these wrappers.

### Launching & Subagents

```bash
agy --agent anansi
agy --agent game-modding
agy --agent game-dev
agy --agent web-dev
```

Inside orchestrator sessions, delegate specialist work with `invoke_subagent(TypeName: "game-modding")`, `invoke_subagent(TypeName: "game-dev")`, or `invoke_subagent(TypeName: "web-dev")`, and delegate telemetry or archive-graduation audits with `invoke_subagent(TypeName: "flight-tracker")` (`anansi` is `subagent: false`; `flight-tracker` is subagent-only with `mainAgent: false` and is not launched via `agy --agent`).

## CLI Recipes

### 1. Validate and Sync Wrappers (`sync_agents.py`)

```bash
# Dry check: validates token budgets, structured REGISTRY.yaml (souls: + tandem:), symlinks, ED mirror byte-parity, skill_order readability, conflict files, and wrapper drift/hashes
python3 $KESTREL_VAULT_DIR/Machine/Souls/scripts/sync_agents.py --check

# Regenerate ~/.gemini/config/agents/{anansi,flight-tracker,game-modding,game-dev,web-dev}.md (stamps soul-source-sha256)
python3 $KESTREL_VAULT_DIR/Machine/Souls/scripts/sync_agents.py

# Fast SessionStart check: silently recompile wrappers only if hashes mismatch or missing (0 stdout when clean)
python3 $KESTREL_VAULT_DIR/Machine/Souls/scripts/sync_agents.py --ensure-fresh

# Snapshot and restore Souls + compiled agents outside file-sync (~/.gemini/backups/)
python3 $KESTREL_VAULT_DIR/Machine/Souls/scripts/sync_agents.py --snapshot
python3 $KESTREL_VAULT_DIR/Machine/Souls/scripts/sync_agents.py --restore ~/.gemini/backups/souls-snapshot-YYYYMMDD-HHMMSS.tar.gz
```

### 2. Append & Graduate FIFO Operations Lessons (`log_ops.py`)

```bash
# Append a single-line lesson (auto-trims ## Recent Operations to 5 FIFO entries and archives evictions to <soul|entity>/OPS_ARCHIVE.md)
python3 $KESTREL_VAULT_DIR/Machine/Souls/scripts/log_ops.py \
  --soul anansi \
  --scope sandbox-node \
  --lesson "Verify symlink parity before restarting remote daemons."

# Preview without writing, override date, or run OPS_LOG.md + OPS_ARCHIVE.md schema checks
python3 $KESTREL_VAULT_DIR/Machine/Souls/scripts/log_ops.py \
  --soul web-dev --scope ui --lesson "Lock 60fps canvas resize guards." --date 2026-11-23 --dry-run
python3 $KESTREL_VAULT_DIR/Machine/Souls/scripts/log_ops.py --check
python3 $KESTREL_VAULT_DIR/Machine/Souls/scripts/log_ops.py --check --soul anansi --root $KESTREL_VAULT_DIR/Machine/Souls

# Graduate or dismiss evicted OPS_ARCHIVE.md entries (- [evicted:<reason>] [graduated:<target>@YYYY-MM-DD] or [wont-graduate:<reason>@YYYY-MM-DD] <body>)
# Exits 2 on missing archive, zero/malformed target matches, or ambiguous multi-line matches unless --all-matches is passed
python3 $KESTREL_VAULT_DIR/Machine/Souls/scripts/log_ops.py \
  --soul anansi --graduate "symlink parity" --target "execution-director/SKILL.md" --dry-run
python3 $KESTREL_VAULT_DIR/Machine/Souls/scripts/log_ops.py \
  --soul anansi --graduate "symlink parity" --target "execution-director/SKILL.md"
python3 $KESTREL_VAULT_DIR/Machine/Souls/scripts/log_ops.py \
  --soul anansi --graduate "sandbox-node" --target "Machine/Skills/game-modding-sandbox/SKILL.md" --all-matches
python3 $KESTREL_VAULT_DIR/Machine/Souls/scripts/log_ops.py \
  --soul anansi --dismiss "one-off" --reason "obsolete"

# Pin/unpin OPS_LOG.md entries (max 2 [pinned] slots; pinned entries survive 6th-entry FIFO eviction; >110 est. tokens/entry requires --force)
python3 $KESTREL_VAULT_DIR/Machine/Souls/scripts/log_ops.py \
  --soul anansi --scope core --lesson "Keep critical invariant." --pin
python3 $KESTREL_VAULT_DIR/Machine/Souls/scripts/log_ops.py \
  --soul anansi --unpin "critical invariant"
```

### 3. Export Portable Prompts (`export_soul_prompt.py`)

```bash
# List discovered personas (--include-tandem adds tandem entities from REGISTRY.yaml)
python3 $KESTREL_VAULT_DIR/Machine/Souls/scripts/export_soul_prompt.py --list
python3 $KESTREL_VAULT_DIR/Machine/Souls/scripts/export_soul_prompt.py --list --include-tandem

# Text export (SOUL.md or ENTITY.md + OPS_LOG.md by default)
python3 $KESTREL_VAULT_DIR/Machine/Souls/scripts/export_soul_prompt.py --soul game-modding

# Tandem entity JSON export (note: --with-avatar exits 2 for tandem entities)
python3 $KESTREL_VAULT_DIR/Machine/Souls/scripts/export_soul_prompt.py --soul flight-tracker --format json

# Raw LLM / voice prompt without ## Skill Order routing YAML, excluding OPS_LOG.md
python3 $KESTREL_VAULT_DIR/Machine/Souls/scripts/export_soul_prompt.py \
  --soul anansi --with-avatar --no-ops --strip-skill-order --format text

# Full structured JSON bundle written atomically to file
python3 $KESTREL_VAULT_DIR/Machine/Souls/scripts/export_soul_prompt.py \
  --soul anansi --with-avatar --format json --out /tmp/anansi-bundle.json

# Custom souls root
python3 $KESTREL_VAULT_DIR/Machine/Souls/scripts/export_soul_prompt.py \
  --root $KESTREL_VAULT_DIR/Machine/Souls --soul web-dev --format json
```

JSON output keys: `acronym` (`"Skill Order User Log"`), `kind` (`"soul"` or `"tandem"`), `soul`, `version`, `role`, `components`, `est_tokens` (`soul`, `ops_log`, `avatar_spec`, `total`), `skill_order`, `skills_paths`, `cue_stripper`, and `system_prompt`.

For streaming TTS/UI runtimes, `Machine/Souls/soul_cue_parser.py` provides `CueStreamStripper` (`feed(chunk) -> (clean_text, extracted_cues)` + `flush()`) to buffer `[soul-cue: ...]` tags across chunk boundaries (`export_soul_prompt.py --test-strip`).

## Google Antigravity SDK & avatar Ant Integration

Feed `export_soul_prompt.py --format json` directly into `google.antigravity.LocalAgentConfig`:

```python
import asyncio
import json
import subprocess
from google.antigravity import Agent, LocalAgentConfig
from google.antigravity.types import TemplatedSystemInstructions

raw = subprocess.check_output(
    [
        "python3",
        "$KESTREL_VAULT_DIR/Machine/Souls/scripts/export_soul_prompt.py",
        "--soul",
        "web-dev",
        "--strip-skill-order",
        "--format",
        "json",
    ],
    text=True,
)
bundle = json.loads(raw)

config = LocalAgentConfig(
    system_instructions=TemplatedSystemInstructions(identity=bundle["system_prompt"]),
    skills_paths=bundle["skills_paths"],
)

async def main() -> None:
    async with Agent(config) as agent:
        response = await agent.chat("Audit this page's layout budget.")
        print(await response.text())

asyncio.run(main())
```

For avatar Ant stage/live-avatar runs in `~/Projects/avatar-rig` (`AntCharacter.tsx`, `AudioReactive.ts`, `media/ant-rigged.glb`), export `anansi` with `--with-avatar` and include `~/.gemini/config/skills/avatar-skill` in `skills_paths` when wiring embodiment code. (For `anansi`, `skills_paths` in the export JSON is `[]` because its wrapper sets `inheritCustomizations: true`; specialist souls `game-modding` and `web-dev` emit their explicit expanded skill directories.)

## Circuit Breaker Guardrails & Telemetry Integration

`~/.gemini/config/plugins/execution-director/hooks/expertise_circuit_breaker.py` pairs with `flight-tracker` to enforce lean context envelopes across Planning, Execution, and Wrap-Up:

- **Plan-Mode Inline-Read Guard:** While Planning (`<25k` handoff ceiling; `_is_true_plan_spike` flags epochs that enter `<25k` and spike `>=25k`, or enter `>=25k` and climb `>=10k`), Main inline reads are gated to `<= 2` distinct non-exempt files, `<= 2` bounded slices per file, and `<= 250` lines per slice on `> 250`-line files. S.O.U.L docs (`SOUL.md`, `ENTITY.md`, `OPS_LOG.md`, `OPS_ARCHIVE.md`, `README.md` under `/souls/`) and `SKILL.md` are allowlisted; broader codebase surveys must be delegated to `research`.
- **OPS Archive Debt Telemetry:** `SessionStart` surfaces ungraduated archive counts (`| archive N ungrad` + an `OPS Archive Debt` pointer inside its single `injectSteps` payload) whenever any `<soul|entity>/OPS_ARCHIVE.md` has ungraduated evictions. Inspect the breakdown and Flight Scoreboard anytime via:

```bash
python3 ~/.gemini/config/plugins/execution-director/hooks/expertise_circuit_breaker.py --report
```

## Verification Suite

```bash
python3 -m unittest discover -s $KESTREL_VAULT_DIR/Machine/Souls/tests -v
python3 -m unittest discover -s ~/.gemini/config/plugins/execution-director/tests -v
```
