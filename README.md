# Project Kestrel

> MIT License · Python 3.10+ Stdlib · Zero Runtime NPM Deps · macOS AppKit/WKWebView + Browser

Project Kestrel is a local-first telemetry cockpit and deterministic hook-enforced context stack for agentic coding workflows. It pairs a zero-dependency HTTP/SSE HUD (`app/`) with a portable efficiency skill stack (`stack/`) so runaway context bloat is caught at the tool boundary instead of paid for on every subsequent turn.

Most multi-turn agent waste is structural: unguarded conversations accumulate tool output past `120k` tokens, forcing every follow-up call to re-read stale context while degrading reasoning precision. Kestrel solves that with two coupled mechanisms — hard context-envelope circuit breakers (`65k / 85k / 110k / 120k`) and a real-time HUD that renders live flight state, subagent leaf isolation, and token economics without adding an npm runtime, cloud account, or background daemon.

---

## Interface Previews

| Live Telemetry HUD (`/` — `HELIOS`) | Helios Token Lab (`[02 // TOKEN LAB]`) |
| :---: | :---: |
| ![Project Kestrel Live Telemetry HUD](docs/assets/hud-telemetry.png) | ![Project Kestrel Helios Token Lab](docs/assets/token-lab-helios.png) |
| Live SSE flight deck tracking active model tier, context-envelope gauge (`65k / 85k / 110k / 120k`), pinned chat routing, and subagent leaf state. | Multi-node token analytics (`workstation-linux` & `laptop-macos-m5`), model-family distribution, Anti-Cobra v2 rubric grade, and `Delta_G` glide-path telemetry. |

| Bay-05 Kinetic Instrument (`/toys/merkaba-chladni.html`) |
| :---: |
| ![Bay-05 Merkaba Chladni Kinetic Instrument](docs/assets/bay05-merkaba-chladni.png) |
| Offline `local_fallback` mathematical instrument (`merkaba-chladni.js`) with occlusion-aware pause scheduling and zero external asset dependencies. |

---

## Measured Impact — Vanilla vs. Stacked

Full cohort tables, JSONL provenance, and reproducible scripts live in [`benchmarks/VANILLA_VS_STACKED.md`](benchmarks/VANILLA_VS_STACKED.md).

### Anti-Cobra Rubric Calibration (`v1 -> v2`)

Naive call-depth metrics (`lean_call_rate <= 80k`) reward *salami-slicing* — splitting one healthy `98k` edit/verify loop into three cold-start `55k` subagents that lower per-call depth while inflating total billed tokens and latency. Flight Tracker v2 grades completed `task_flight` units on a `40 / 30 / 20 / 10` outcome rubric and enforces four Anti-Cobra detectors (`STARVATION_LOOP`, `SALAMI_SLICE`, `SHUTTLE_TAX`, `THRUST_HOARDING`):

- **Single-pass verified flight (`1 x 98k`):** **`100.0 / 100` (Grade `A`)**, `S_1 = True`, `flags = []`.
- **Salami-sliced sequence (`3 x 55k` = `165k` total):** **`48.0 / 100` (Grade `D`)**, `S_1 = False`, `flags = ['STARVATION_LOOP', 'SALAMI_SLICE']`.

### Longitudinal Cohort Comparison

| Cohort / Snapshot | Date Window | Host | Sessions / Flights | Calls | Total / Med Tokens | Mean Tok / Call | Lean (`<=80k`) | Bloat (`>120k`) | Tokens `>120k` | High-Cost Bloat | Grade / Score |
| :--- | :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | :--- |
| **Vanilla Pre-Stack (7d)** | `2026-11-03 -> 2026-11-10` | `workstation-linux` | `80` sess | `11,601` | `1.41B` | `121,309` | `33.9%` | `46.1%` | `978.6M` | `886` | `D` / `40` |
| **Post-FT-v1 Stack (7d)** | `2026-11-24 -> 2026-12-01` | `workstation-linux` | `831` sess | `10,543` | `683.3M` (`-51.4%`) | `64,806` (`-46.6%`) | `74.0%` (`+40.1 pp`) | `6.0%` (`-40.1 pp`) | `114.4M` (`-88.3%`) | `142` (`-84.0%`) | `B` / `80` |
| **Hydrogen Lock Audit (7d)** | `2026-11-27 -> 2026-12-04` | `workstation-linux` | `468` sess | `6,399` | `386.8M` | `60,447` (`-50.2%`) | `77.1%` (`+43.2 pp`) | `3.8%` | `34.4M` (`-96.5%`) | `131` (`-85.2%`) | `B` / `83` |
| **v2 Steady State (14d)** | `2026-12-11 -> 2026-12-25` | `workstation-linux` | `1,232` flights | — | med `T_task` `65,850` | — | — | `5.0%` calls | — | `S_1` `81.0%` | `A` / `95.2` (v2) |
| **v2 Steady State (14d)** | `2026-12-22 -> 2026-12-25` | `laptop-macos-m5` | `130` post-hook | — | med `T_task` `59,196` | — | — | `0.9%` post-hook | — | `S_1` `80.8%` | `A` / `95.4` (v2) |

*Caveat:* On `laptop-macos-m5`, the local `pre_hook_vanilla` bootstrap split has `n = 2` flights; treat that local before/after ratio as directional only (see Section 5 of [`benchmarks/VANILLA_VS_STACKED.md`](benchmarks/VANILLA_VS_STACKED.md)).

### Case Study: `0 -> Playable` 3D Eco-Sim Build

- **Wall-clock:** `26m 27s` (`1,587.0s` total; `21m 58s` active execution + `4m 29s` human deliberation).
- **Token footprint:** `92` calls, `4.41M` total `T_task` (`4,412,224`), **`83.8%` KV-cache hit rate** (`3,509,603` cached / `4,187,012` input).
- **Leaf isolation:** **`51.7%` of all tokens** (`2.28M`) and `73.9%` of calls (`68 / 92`) executed inside 6 fresh `task-runner` leaves (`68,026` max peak ctx), keeping `266,552` summed peak context off Main.
- **Parallel wave speedup:** Running Waves 2–4 concurrently compressed `428.43s` of sequential work into `151.00s` wall-clock (**`2.84x` speedup**).

### Reproduce Benchmarks Locally

```bash
python3 benchmarks/audit_context_efficiency.py --days 7 --diagnostics
python3 benchmarks/audit_context_efficiency.py --days 7 --json
```

---

## Architecture & Repository Layout

```mermaid
flowchart LR
    H["Hook Events (Pre/Post Tool)"] --> ED["execution-director (65k / 85k / 110k / 120k)"]
    H --> HB["app/hook_bridge.py (<150ms fail-open)"]
    ED --> HB
    HB -->|"POST /event"| SRV["app/server.py (EventHub SSE + TokenLabEngine + Bay-05 local_fallback)"]
    PC["app/push_client.py (remote node)"] -->|"POST /api/push"| SRV
    SRV -->|"GET /stream + /api/*"| APP["Project Kestrel.app (WKWebView occlusion-aware) / Browser HUD"]
```

- **Fail-open telemetry boundary:** `app/hook_bridge.py` enforces a tight `<150ms` timeout so a stopped HUD never blocks or stalls an active coding session.
- **Occlusion-aware rendering:** `Project Kestrel.app` pushes `NSWindow.occlusionState` and key-window focus changes into `window.__setKestrelHostVisibility(...)`, smoothly easing into a low-power unfocused LOD when blurred and engaging a quiet spin-down freeze (`0Hz`) when hidden, occluded, or idle.
- **Zero runtime NPM dependencies:** The entire server, telemetry engine, push client, and test suite run on Python 3.10+ stdlib only.

| Path | Purpose |
| :--- | :--- |
| [`app/`](app/) | `server.py` (HTTP/SSE hub), `token_lab_engine.py`, `hook_bridge.py`, `push_client.py`, `index.html` + `token-lab-ui.{js,css}`, `ctl.sh`, `hype.sh`, `build-app.sh`, and `toys/` (Bay-05). |
| [`stack/`](stack/) | Portable efficiency skill stack (`plugins/execution-director`, 7 Core + Craft skills, 10 SOUL/ENTITY profiles, `audit_context_efficiency.py`) with `install.sh` and `install.ps1`. |
| [`benchmarks/`](benchmarks/) | [`VANILLA_VS_STACKED.md`](benchmarks/VANILLA_VS_STACKED.md), `audit_context_efficiency.py`, and sanitized cohort JSON snapshots. |
| [`tests/`](tests/) | Stdlib `unittest` suites (`test_phase2_adversarial.py`, `test_phase3_release.py`). |
| [`tools/`](tools/) | Maintainer build helper (`build-toys.mjs`) for regenerating Bay-05 bundles. |
| [`docs/assets/`](docs/assets/) | Sanitized, metadata-stripped PNG interface previews referenced by this README. |
| [`LICENSE`](LICENSE) | MIT License. |

---

## Quick Start — Telemetry HUD & Native macOS Wrapper

All commands run from `app/` (no `npm install`, no virtual environment required):

```bash
cd app

# 1. Inspect planned hook merge without modifying ~/.gemini/config/hooks.json
./ctl.sh install-hooks --dry-run

# 2. Back up and merge Kestrel hooks, then verify syntax and wiring
./ctl.sh install-hooks
./ctl.sh --check

# 3. Start server and launch HUD (auto-selects native app, Chrome --app, or browser)
./ctl.sh launch
```

### Operator Controls (`app/ctl.sh`, `app/build-app.sh`, `app/hype.sh`, `app/push_client.py`)

```bash
# Lifecycle & views
./ctl.sh start                     # Start server if not already healthy
./ctl.sh open --browser            # Force default browser tab
./ctl.sh open --compact            # Launch compact floating HUD window
./ctl.sh status                    # Check health and ownership (exit 1 if stopped)
./ctl.sh chats                     # List tracked/discovered chats and pin state
./ctl.sh link <auto|latest|id-prefix>  # Pin HUD to a specific chat or return to auto
./ctl.sh stop                      # Stop owned server (--all stops external server.py)

# Native macOS AppKit / WKWebView wrapper (Swift, zero Electron)
./build-app.sh                     # Build & install Project Kestrel.app
./build-app.sh --local-only        # Build ./Project Kestrel.app inside app/ only
./build-app.sh --uninstall         # Stop server and remove .app bundles + .run/

# Manual event injection & multi-node push
./hype.sh EXECUTING "Running test suite" 42000 verify-gate 31.4
python3 push_client.py --once      # Package local TokenLabEngine stats & POST /api/push
```

---

## Portable Efficiency Skill Stack

The [`stack/`](stack/) directory ships the standalone governance and telemetry pack used in the benchmarks:

- **`plugins/execution-director`** — deterministic `PreToolUse` / `PostToolUse` context-envelope locks (`65k / 85k / 110k / 120k`) and subagent delegation rules.
- **7 Core + Craft skills** — `execution-director`, `expertise-gate`, `codebase-health`, `antialgorithm`, `ground-floor-design`, and supporting packs (plus optional domain packs).
- **10 SOUL / ENTITY profiles** — including `kestrel`, loaded selectively without mutating your host default.
- **`audit_context_efficiency.py`** — local v2 cohort and 3-tier hierarchy auditor.

### Safe Install Examples

```bash
# Preview every planned copy without writing files
./stack/install.sh --dry-run --antigravity

# Install into ~/.gemini/ (backs up overwritten files to ~/.gemini/backups/portable-stack-<ts>/,
# resolves __HOME__ placeholders to $HOME, and preserves existing symlinks)
./stack/install.sh --antigravity

# Export portable skills only to another agent directory (e.g. Claude Code)
./stack/install.sh --skills-only "$HOME/.claude/skills"
./stack/install.sh --skills-only "$HOME/.claude/skills" --with-domain-packs
```

On Windows PowerShell:

```powershell
.\stack\install.ps1 --dry-run --antigravity
.\stack\install.ps1 --antigravity
```

---

## HTTP + SSE Routes, Environment Variables & Diagnostics

### HTTP + SSE Routes (`app/server.py`)

| Method | Route | Purpose |
| :--- | :--- | :--- |
| `GET` | `/health` | Server health, uptime, version, and connected SSE client count. |
| `GET` | `/chats` | Tracked and discovered conversations with current pin metadata. |
| `GET` | `/stream` | Server-Sent Events (SSE) live telemetry stream (`text/event-stream`). |
| `POST` | `/event` | Ingest a live hook or CLI state event (`state`, `tool`, `task`, `tokens`, `quota_pct`, `conversation_id`). |
| `POST` | `/pin` | Set chat routing (`{"mode": "auto"}` or `{"mode": "pinned", "conversation_id": "..."}`). |
| `GET` | `/api/usage` | Aggregated local + pushed node usage, model-family totals, and `rubric_v2` metrics. |
| `GET` | `/api/quota` | Flight pool utilization, reset countdowns, and `glide_path` mode summary. |
| `GET` | `/api/toys` | Bay-05 kinetic toy catalog (`local_fallback` manifest or optional remote feed). |
| `POST` | `/api/push` | Multi-node telemetry ingestion endpoint (optional Bearer token via `KESTREL_PUSH_TOKEN`). |

### Environment Variables

| Variable | Default / Effect |
| :--- | :--- |
| `KESTREL_HYPE_HOST` | Bind address for `server.py` (default `127.0.0.1`). |
| `KESTREL_HYPE_PORT` | Listen port for `server.py` (default `4242`). |
| `KESTREL_HYPE_URL` | Base URL targeted by `hook_bridge.py`, `ctl.sh`, and `hype.sh`. |
| `KESTREL_RUN_DIR` | Override PID, log, and runtime state directory (defaults to `app/.run`). |
| `KESTREL_HOOKS_FILE` | Override hook configuration path (defaults to `~/.gemini/config/hooks.json`). |
| `KESTREL_GEMINI_DIR` | Override local telemetry/ledger directory scanned by `TokenLabEngine`. |
| `KESTREL_TOY_FEED_URL` | Optional remote Bay-05 catalog URL; set `off` for strict offline `local_fallback`. |
| `KESTREL_PUSH_TOKEN` | Shared Bearer secret required on `POST /api/push` when non-empty. |
| `KESTREL_TOKEN_LAB_URL` | Optional upstream Token Lab URL merged into `/api/usage`. |

### Verification & Diagnostics

Run checks with `PYTHONDONTWRITEBYTECODE=1` to keep the working tree free of `__pycache__`:

```bash
PYTHONDONTWRITEBYTECODE=1 python3 app/server.py --self-test
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest tests/test_phase2_adversarial.py tests/test_phase3_release.py -v
bash -n app/build-app.sh app/ctl.sh app/hype.sh stack/install.sh
```

---

## Credits, Acknowledgements, AI Disclosure & License

- **Creator & Labs:** Built by **Bass Weaver** — [sundogsyndicate.com](https://www.sundogsyndicate.com) & [peakproductionsllc.com](https://www.peakproductionsllc.com).
- **Base UI Ingredients & Theme Credits:** Special thanks to **Evangelion UI** ([https://www.ff.bio/ui/evangelion](https://www.ff.bio/ui/evangelion), MIT) for the tactical NERV/MAGI FUI geometry, `0px` hairline architecture, and multi-theme foundation, and to **Hype UI / HYPE Framework** ([https://hypeframework.org](https://hypeframework.org)) for the kinetic mathematical field vocabulary fused with Sun Dog Helios.
- **AI Disclosure:** Project Kestrel and its bundled Efficiency Skill Stack were architected and directed by Bass Weaver and co-developed with agentic AI systems (Google Antigravity, Gemini, Claude) governed by deterministic circuit-breaker hooks, context-envelope locks (`65k` / `85k` / `110k` / `120k`), and human-verified Rule-of-Three release gates.
- **License:** Released under the [MIT License](LICENSE).
