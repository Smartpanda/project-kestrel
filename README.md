# Project Kestrel

> **`v1.2.0`** · MIT License · Python 3.9+ Stdlib · Zero Runtime NPM Deps · macOS / Linux / Windows

Project Kestrel is a local-first telemetry cockpit and deterministic hook-enforced context stack for agentic coding workflows. It pairs a zero-dependency HTTP/SSE HUD (`app/`) with a portable efficiency skill stack (`stack/`) so runaway context bloat is caught at the tool boundary instead of paid for on every subsequent turn.

Most multi-turn agent waste is structural: unguarded conversations accumulate tool output past `120k` tokens, forcing every follow-up call to re-read stale context while degrading reasoning precision. Kestrel solves that with two coupled mechanisms — hard context-envelope circuit breakers (`65k / 85k / 110k / 120k`) and a real-time HUD that renders live flight state, subagent leaf isolation, and token economics without adding an npm runtime, cloud account, or background daemon.

---

## Interface Previews

| Standard Side-by-Side Workflow (Active Coding Agent + Live `Project Kestrel` Cockpit) |
| :---: |
| ![Project Kestrel Standard Side-by-Side Workflow](docs/assets/standard-workflow.png) |
| Standard operator layout: active coding session hitting the `67k` Flight Approach Gate (`SPRINT_FINISH` vs. `COMPILE_AND_DELEGATE`) alongside `Project Kestrel` tracking live `67.2K / 85K` context envelope, `CONSERVE` glide-path headroom, and real-time flight telemetry. |

| 30s 1080p60 Live Telemetry & Procedural Synth Showcase (`kestrel_hype_teaser.mp4`) |
| :---: |
| [![Project Kestrel 30s 1080p60 Showcase Teaser](docs/assets/kestrel-hype-teaser.png)](https://github.com/Smartpanda/project-kestrel/releases/download/v1.1.0/kestrel_hype_teaser.mp4) |
| **[Watch / Download 1080p60 Master MP4 (`46.8 MiB`)](https://github.com/Smartpanda/project-kestrel/releases/download/v1.1.0/kestrel_hype_teaser.mp4)** ([Release `v1.1.0`](https://github.com/Smartpanda/project-kestrel/releases/tag/v1.1.0)) — Deterministic 30-second capture (`1920x1080 @ 60 fps` Rec.709 + `48 kHz` AAC, `-1.83 dBFS` true-peak) driving a beat-quantized `108 BPM` D-quartal Web Audio synth and multi-tier `CARBON -> NEON -> 3 HELIUM` squadron flight across all four HUD themes. |

| Live Telemetry HUD (`/` — `HELIOS`) | Helios Token Lab (`[02 // TOKEN LAB]`) |
| :---: | :---: |
| ![Project Kestrel Live Telemetry HUD](docs/assets/hud-telemetry.png) | ![Project Kestrel Helios Token Lab](docs/assets/token-lab-helios.png) |
| Live SSE flight deck tracking active model tier, context-envelope gauge (`65k / 85k / 110k / 120k`), pinned chat routing, and subagent leaf state. | Multi-node token analytics (`workstation-linux` & `laptop-macos-m5`), model-family distribution, Anti-Cobra v2 rubric grade, and `Delta_G` glide-path telemetry. |

| Matrix & Flight Ledger (`02` / `03`) | Bay-05 Kinetic Instrument (`/toys/merkaba-chladni.html`) |
| :---: | :---: |
| ![Project Kestrel Token Lab Matrix and Ledger](docs/assets/token-lab-matrix.png) | ![Bay-05 Merkaba Chladni Kinetic Instrument](docs/assets/bay05-merkaba-chladni.png) |
| `LOCAL-TELEMETRY` 24h Token Burn / Share meters, 9-family distribution matrix, and per-flight context sparklines. | Offline `local_fallback` mathematical instrument (`merkaba-chladni.js`) with occlusion-aware pause scheduling and zero external asset dependencies. |

---

## What's New in `v1.2.0`

- **Checksummed GitHub Releases Self-Updater (`app/updater.py`, `GET`/`POST /api/update`, `kestrel.py update`):** Verifies release archives against `SHA256SUMS.txt` before applying updates, with strict loopback-only `POST /api/update` guards, dirty-git protection (`409 blocked_dirty_git`), CLI support (`kestrel.py update --check|--apply [--force] [--offline] [--json]`), and an inline Helios top-bar `#hudUpdateBadge` / `#hudUpdateApplyBtn` control (zero popups or modals).
- **Token Lab Cohort Window Analytics & `Delta_G` Glide-Path Parity (`app/token_lab_engine.py`, `app/token-lab-ui.js`, `app/dyad_prescriptions.py`):** Adds `24H | 7D | 30D | ALL` cohort window switching with a live post-hook cohort badge and normalizes `Delta_G` glide-path scoring (`50 + rb.deltaG * 50`, `CRUISE ±0.15`) across backend analytics, Token Lab HUD rendering, and `<120`-token dyad prescriptions.
- **Windows x64 Portable Packaging & Tag-Verified Release CI (`app/build-win.ps1`, `.github/workflows/release.yml`, `tools/make_icons.py`):** Ships single-file PyInstaller Windows packaging with procedural multi-size `app/icons/kestrel.ico` (`16/32/48/256px`), tag-matched GitHub Actions release automation, and published `SHA256SUMS.txt` verification.

## What's New in `v1.1.0`

- **Dual-Mode Human-AI Dyad (`app/dyad.py`, `/api/dyad`, `/api/dyad/trim`):** Shared human-operator and coding-agent flight trim (`glide_override`: `AUTO | CRUISE | CONSERVE | AFTERBURNER | STUDIO_16GB`, `gate_directive`: `RUN | WRAP_AT_GATE | EMIT_HANDOFF`, and one-shot `<=140`-char `whisper` notices) persisted atomically with file locking in `<run_dir>/dyad_state.json` (with automatic `.corrupt` quarantine recovery) and injected edge-triggered on `SessionStart` / `PreInvocation` hooks within the `<150ms` fail-open budget.
- **Compact `<120`-Token Prescriptions & Stdio MCP Server (`app/dyad_prescriptions.py`, `app/dyad_mcp.py`):** Live-or-offline CLI commands (`kestrel.py pulse`, `kestrel.py fleet`, `kestrel.py grade --window 24h|7d|30d`, `kestrel.py trim --diagnose`) and a zero-dependency JSON-RPC 2.0 MCP stdio server (`kestrel.py mcp`, supporting NDJSON and `Content-Length` framing) exposing `kestrel_pulse`, `kestrel_fleet`, and `kestrel_grade`.
- **Chladni Multi-Tier Sand Grain Latch (`app/index.html`):** Dynamically sized to `GRAIN_TIER_COUNT = TIER_KEYS.length` (`11` model families), holding the wave's peak multi-tier cymatic sand mix across staggered subagent teardowns, post-subagent synthesis, `COMPLETE`, and `IDLE` until the next active run or manual reset (`[R]` / Reset) without mutating live `store.agents` counters (exposed via `latchedMultiTier` and `latchedAwaitingNextRun` on `window.__kestrelMachineStats()`).

## What's New in `v1.0.1`

- **`LOCAL-TELEMETRY` 24h Token Burn / Share Meters:** Token Lab now displays per-family 24-hour token burn and percentage share meters (`telemetry_only: true`) whenever no external quota pool feed is attached, alongside refreshed `v1.0.1` Helios previews.

## What's New in `v1.0.0`

- **Cross-Platform One-Command Launch:** `python3 app/kestrel.py launch` starts the local telemetry server and opens the cockpit across macOS, Linux, and Windows (no shell wrapper or Electron runtime required).
- **Zero-Config Demo Telemetry (`SIMULATED PREVIEW`):** Launches cleanly on fresh machines with no agent logs yet — clearly badged `SIMULATED PREVIEW` until live telemetry arrives.
- **4-Tool Adapters + OpenAI-Compatible Proxy:** Built-in `kestrel.event/1` adapters for **Claude Code**, **Codex CLI**, **Gemini CLI**, and **Antigravity**, plus an opt-in local OpenAI-compatible logging proxy (`app/proxy.py`).
- **Mobile Glance PWA & `ntfy` Alerts:** Responsive phone/tablet cockpit backed by `/api/glance` and `/api/models`, installable as a PWA over HTTPS, with optional edge-triggered gate and subagent alerts via `ntfy`.
- **Single-Source Model Catalog:** Unified model family classification and gate thresholds served at `/api/models` (overridable via `KESTREL_MODEL_CATALOG`).
- **Conditioned Cockpit Audio Engine:** 10 conditioned UI/drone WAV assets plus a pure procedural completion chime, with independent SFX (`[M]`) and drone (`[D]`) mute controls.
- **Cross-Platform Agent Stack Installers:** `stack/install.sh` (POSIX) and `stack/install.ps1` (Windows) with `--dry-run` / `-DryRun`, `--wire-hooks` / `-WireHooks`, Python `>= 3.9` verification, `__PYTHON__` / `__HOME__` placeholder resolution, and `OPS_LOG.md` preservation on upgrade.

---

## Quick Start (macOS / Linux / Windows)

All commands run from the repository root with Python stdlib only — no `npm install` or virtual environment required:

```bash
# 1. Start the server and open the cockpit (auto-selects native app, Chrome --app, or browser)
python3 app/kestrel.py launch

# 2. Check which local agent telemetry logs are discovered
python3 app/kestrel.py adapters doctor
```

On Windows PowerShell, use `python` (or `py -3`) if `python3` is not on `PATH`:

```powershell
python app\kestrel.py launch
python app\kestrel.py adapters doctor
```

On a brand-new machine with no recorded agent sessions, the cockpit opens immediately with Demo Telemetry labeled **`SIMULATED PREVIEW`** so you can explore the HUD, Token Lab, Bay-05 kinetic instrument, and audio controls before wiring hooks.

### macOS Unsigned `.app` Gatekeeper Tip

If you install a locally built or unsigned `Project Kestrel.app` bundle on macOS and Gatekeeper blocks launch, clear the quarantine attribute:

```bash
xattr -cr "/Applications/Project Kestrel.app"
```

### Advanced Operator Controls (`app/ctl.sh`, `app/build-app.sh`, `app/hype.sh`, `app/push_client.py`)

```bash
cd app

# POSIX hook wiring & lifecycle helpers
./ctl.sh install-hooks --dry-run
./ctl.sh install-hooks
./ctl.sh --check
./ctl.sh open --compact            # Compact floating HUD window
./ctl.sh open --browser            # Force default browser tab
./ctl.sh status                    # Check health and ownership (exit 1 if stopped)
./ctl.sh chats                     # List tracked/discovered chats and pin state
./ctl.sh link <auto|latest|id-prefix>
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

## Adapters, OpenAI Proxy, Mobile Glance PWA & Alerts

Use the unified cross-platform CLI `app/kestrel.py` for launching, pairing, diagnostics, and the opt-in logging proxy:

```bash
kestrel.py serve [args...]           # Run the HTTP/SSE telemetry server (server.py)
kestrel.py launch [options]          # Ensure server is running and open the dashboard
kestrel.py stop [options]            # Stop the running local Kestrel telemetry server
kestrel.py update [--check|--apply] [--force] [--offline] [--json] [--run-dir ...]  # Check/apply checksummed release update
kestrel.py pair [options]            # Print pairing URL (and optional UTF-8 QR via qrencode)
kestrel.py adapters doctor [--json]  # Probe all registered telemetry adapters
kestrel.py mcp [--run-dir ...] [--url ...]          # Run JSON-RPC 2.0 MCP stdio server (kestrel_pulse/kestrel_fleet/kestrel_grade)
kestrel.py pulse [--json] [--offline]               # Print <120-token live-or-offline flight pulse prescription
kestrel.py fleet [--json] [--offline]               # Print <120-token fleet & subagent cap prescription
kestrel.py grade [--window 24h|7d|30d] [--json]     # Print <120-token rubric v2 flight grade prescription
kestrel.py trim [--glide ...] [--gate ...] [--whisper "..."] [--clear-whisper] [--diagnose] [--offline] [--json]
kestrel.py proxy [args...]           # Run the opt-in OpenAI-compatible logging proxy
```

### Dual-Mode Human-AI Dyad & MCP Stdio Tools (`app/dyad.py`, `app/dyad_mcp.py`)

- **MCP Stdio Server (`kestrel.py mcp`):** Zero-dependency JSON-RPC 2.0 server (`protocolVersion: "2024-11-05"`) supporting both NDJSON and `Content-Length` framing. Exposes three compact read-only tools — `kestrel_pulse`, `kestrel_fleet`, and `kestrel_grade` — capped strictly under `120` tokens per prescription.
- **Trim State & Diagnostics (`kestrel.py trim --diagnose`, `<run_dir>/dyad_state.json`):** Reads and updates `glide_override` (`AUTO | CRUISE | CONSERVE | AFTERBURNER | STUDIO_16GB`), `gate_directive` (`RUN | WRAP_AT_GATE | EMIT_HANDOFF`), and one-shot `whisper` notices (`<=140` chars) against the live HTTP endpoints (`/api/dyad`, `/api/dyad/trim`), falling back automatically to atomic file-locked `<run_dir>/dyad_state.json` when offline. Corrupt state files are quarantined to `dyad_state.json.corrupt` with lock/health diagnostics and recovery hints reported by `--diagnose`.

### 4-Tool Adapters + Proxy Log (`app/adapters/`)

Kestrel normalizes logs into `kestrel.event/1` events across five built-in adapters (`antigravity`, `claude_code`, `codex`, `gemini_cli`, `proxy`):

- **Claude Code** (`claude_code`)
- **Codex CLI** (`codex`)
- **Gemini CLI** (`gemini_cli`)
- **Antigravity** (`antigravity`)
- **OpenAI-Compatible Proxy Log** (`proxy`)

Filter active sources with `KESTREL_ADAPTERS` (comma-separated list) and probe discovery with:

```bash
python3 app/kestrel.py adapters doctor
python3 app/kestrel.py adapters doctor --json
```

### Opt-In OpenAI-Compatible Logging Proxy (`app/proxy.py`)

Off by default. Captures token usage from local OpenAI-compatible clients (Continue, Open WebUI, custom scripts) into `<run_dir>/proxy_events.jsonl` without logging `Authorization` headers or prompt content:

```bash
python3 app/kestrel.py proxy --listen 127.0.0.1:4243 --upstream https://api.openai.com
```

### Mobile Glance PWA & Remote Access

- **Mobile Glance View:** Backed by `GET /api/glance` (lightweight status snapshot of main flight state, context envelope, and active subagents) and `GET /api/models` (model family catalog and gate thresholds). Remote responses redact task/conversation titles unless the `show_snippets` preference cookie is enabled via `POST /api/prefs`.
- **Installable PWA:** Ships `app/manifest.webmanifest`, `app/sw.js` (network-first shell cache, never caching `/stream` or `/api/*`), and procedural icons in `app/icons/`. Requires HTTPS (e.g., `tailscale serve` or Cloudflare Tunnel) for service worker registration and Add to Home Screen.
- **Remote Pairing:** Pair phones or workstations over HTTPS via Tailscale (`tailscale serve`, primary) or Cloudflare Tunnel + Access. See [`docs/REMOTE_ACCESS.md`](docs/REMOTE_ACCESS.md) for setup, snippet redaction, and limitations.

### Edge-Triggered `ntfy` Alerts (`app/alerts.py`)

Set `KESTREL_NTFY_URL` to dispatch bounded asynchronous HTTP `POST` alerts on context-gate transitions (`approach`, `lock`, `subagent_cap`) and subagent completions. Alert payloads carry only approved telemetry metadata (family, token count, lock limit, duration, timestamp) — prompt, tool, and task text are never sent unless you explicitly opt into titles with `KESTREL_ALERT_TITLES=1`.

### Cockpit Audio Engine

The HUD pairs **10 conditioned UI/drone WAV assets** (`app/sfx/`) with a **pure procedural completion chime** (`playCompleteChime()`). Audio stays fail-open and supports independent master SFX (`[M]`) and ambient drone (`[D]`) toggles plus idle spin-down.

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

## Portable Efficiency Skill Stack (`stack/`)

The [`stack/`](stack/) directory ships the standalone governance and telemetry pack — `plugins/execution-director`, Core + Craft skills, SOUL/ENTITY profiles, and `audit_context_efficiency.py` — documented in full in [`stack/README.md`](stack/README.md).

Installers enforce Python `>= 3.9`, resolve `__PYTHON__` and `__HOME__` placeholders, back up overwritten targets, and preserve existing populated `OPS_LOG.md` logs on upgrade.

### POSIX (`stack/install.sh`)

```bash
# Preview planned actions without writing files
./stack/install.sh --dry-run

# Install into ~/.gemini/config/ and wire runtime hooks
./stack/install.sh --wire-hooks

# Export portable skills only to another agent directory (e.g., Claude Code)
./stack/install.sh --skills-only "$HOME/.claude/skills"
```

### Windows PowerShell (`stack/install.ps1`)

```powershell
# Preview planned actions without writing files
.\stack\install.ps1 -DryRun

# Install into %USERPROFILE%\.gemini\config\ and wire runtime hooks
.\stack\install.ps1 -WireHooks

# Export portable skills only
.\stack\install.ps1 -SkillsOnly "$env:USERPROFILE\.claude\skills"
```

---

## Architecture & Repository Layout

```mermaid
flowchart LR
    H["Hook Events (Pre/Post Tool)"] --> ED["execution-director (65k / 85k / 110k / 120k)"]
    H --> HB["app/hook_bridge.py (<150ms fail-open)"]
    ED --> HB
    HB -->|"POST /event"| SRV["app/server.py (EventHub SSE + TokenLabEngine + Alerts)"]
    HB -.->|"offline fallback"| DS["<run_dir>/dyad_state.json (atomic lock)"]
    SRV <-->|"GET /api/dyad & POST /api/dyad/trim"| DS
    MCP["app/dyad_mcp.py (MCP stdio: pulse / fleet / grade)"] -->|"live /api/dyad"| SRV
    MCP -.->|"offline fallback"| DS
    PC["app/push_client.py (remote node)"] -->|"POST /api/push"| SRV
    SRV -->|"GET /stream + /api/*"| APP["Project Kestrel.app / Browser / Mobile Glance PWA"]
```

- **Fail-open telemetry boundary:** `app/hook_bridge.py` enforces a tight `<150ms` timeout so a stopped HUD never blocks or stalls an active coding session.
- **Dual-mode live/offline Dyad parity:** `hook_bridge.py`, `kestrel.py pulse|fleet|grade|trim`, and `dyad_mcp.py` query the live server when reachable and fall back seamlessly to atomic file-locked `<run_dir>/dyad_state.json` when offline, capping every agent-facing prescription and notice strictly under `120` tokens.
- **Occlusion-aware rendering:** `Project Kestrel.app` pushes `NSWindow.occlusionState` and key-window focus changes into `window.__setKestrelHostVisibility(...)`, smoothly easing into a low-power unfocused LOD when blurred and engaging a quiet spin-down freeze (`0Hz`) when hidden, occluded, or idle.
- **Zero runtime NPM dependencies:** The entire server, telemetry engine, adapters, proxy, alert dispatcher, push client, and test suite run on Python stdlib only.

| Path | Purpose |
| :--- | :--- |
| [`app/`](app/) | `kestrel.py` (CLI), `server.py` (HTTP/SSE hub), `updater.py` (checksummed GitHub Releases updater), `dyad.py`, `dyad_mcp.py`, `dyad_prescriptions.py`, `token_lab_engine.py`, `model_catalog.py`, `alerts.py`, `security.py`, `proxy.py`, `build-app.sh` (macOS), `build-win.ps1` (Windows x64 portable), `adapters/`, `hook_bridge.py`, `push_client.py`, `index.html`, `token-lab-ui.{js,css}`, `manifest.webmanifest`, `sw.js`, `icons/` (`kestrel.ico`), `sfx/`, and `toys/` (Bay-05). |
| [`.github/`](.github/) | Tag-verified GitHub Actions release workflow (`release.yml`) packaging Windows x64 portable builds and `SHA256SUMS.txt`. |
| [`stack/`](stack/) | Portable efficiency skill stack (`plugins/execution-director`, Core + Craft skills, SOUL/ENTITY profiles, `audit_context_efficiency.py`) with `install.sh` and `install.ps1`. |
| [`benchmarks/`](benchmarks/) | [`VANILLA_VS_STACKED.md`](benchmarks/VANILLA_VS_STACKED.md), `audit_context_efficiency.py`, and sanitized cohort JSON snapshots. |
| [`tests/`](tests/) | Stdlib `unittest` suites covering server, dyad, security, adapters, alerts, proxy, and release checks. |
| [`tools/`](tools/) | Maintainer build helpers (`build-toys.mjs` for Bay-05 bundles, `make_icons.py` for procedural PWA PNGs and multi-size `app/icons/kestrel.ico`). |
| [`docs/assets/`](docs/assets/) | Sanitized, metadata-stripped PNG interface previews referenced by this README. |
| [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md) | Third-party licenses and design acknowledgements (including bundled `antialgorithm`, MIT). |
| [`LICENSE`](LICENSE) | MIT License. |

---

## HTTP + SSE Routes & Environment Variables

### HTTP + SSE Routes (`app/server.py`)

| Method | Route | Purpose |
| :--- | :--- | :--- |
| `GET` | `/health` | Server health, uptime, version, and connected SSE client count. |
| `GET` | `/chats` | Tracked and discovered conversations with current pin metadata. |
| `GET` | `/stream` | Server-Sent Events (SSE) live telemetry stream (`text/event-stream`). |
| `GET` | `/api/glance` | Lightweight mobile Glance status snapshot (title redacted remotely unless `show_snippets` is enabled). |
| `GET` | `/api/models` | Public model family catalog and context-gate thresholds (`kestrel.models/1`). |
| `GET` | `/api/usage` | Aggregated local + pushed node usage, model-family totals, and `rubric_v2` metrics. |
| `GET` | `/api/quota` | Flight pool utilization, reset countdowns, and `glide_path` mode summary. |
| `GET` | `/api/toys` | Bay-05 kinetic toy catalog (`local_fallback` manifest or optional remote feed). |
| `GET` | `/api/update` | Check for newer GitHub Releases (`?force=1` bypasses cache); returns `current_version`, `latest_version`, `update_available`, and `can_auto_apply`. |
| `GET` | `/api/dyad` | Authenticated dyad trim snapshot (`glide_override`, `gate_directive`, `whisper`), live `<120`-token pulse prescription, and `dyad_state.json` lock/health diagnostics (excluded from `PUBLIC_EXACT_PATHS`; title-redacted remotely unless `show_snippets` is enabled). |
| `POST` | `/event` | Ingest a live hook or CLI state event (`state`, `tool`, `task`, `tokens`, `quota_pct`, `conversation_id`) and evaluate edge-triggered `dyad` trim/whisper notices on `SessionStart` / `PreInvocation`. |
| `POST` | `/api/update` | Strict loopback-only updater trigger (`{"action": "check", "force": true\|false}` or `{"action": "apply", "tag_name": "..."}`); verifies `SHA256SUMS.txt` (`409` dirty git/busy, `422` verification/policy failure, `502` upstream error). |
| `POST` | `/api/dyad/trim` | Atomic file-locked update to `<run_dir>/dyad_state.json` (`glide_override`, `gate_directive`, `whisper` `<=140` chars, `clear_whisper`) with SSE `dyad` broadcast (`503 Retry-After: 1` on lock contention). |
| `POST` | `/pin` | Set chat routing (`{"mode": "auto"}` or `{"mode": "pinned", "conversation_id": "..."}`). |
| `POST` | `/api/prefs` | Update UI privacy cookie (`{"show_snippets": true\|false}`). |
| `POST` | `/api/push` | Multi-node telemetry ingestion endpoint (optional Bearer token via `KESTREL_PUSH_TOKEN`). |

### Complete `KESTREL_*` Environment Variable Reference

| Variable | Default | Purpose |
| :--- | :--- | :--- |
| `KESTREL_HYPE_HOST` | `127.0.0.1` | Bind address for `server.py`, `kestrel.py launch`, `ctl.sh`, and native `.app`. |
| `KESTREL_HYPE_PORT` | `4242` | Listen port for `server.py`, `kestrel.py launch`, `ctl.sh`, and native `.app`. |
| `KESTREL_HYPE_URL` | `http://127.0.0.1:4242` | Base server URL targeted by `hook_bridge.py` and `hype.sh`. |
| `KESTREL_HYPE_TOOL` | `cli` | Default tool identifier sent by `hype.sh`. |
| `KESTREL_HYPE_OPEN_MODE` | unset (auto) | Preferred window mode in `ctl.sh` (`compact`, `browser`, or `chrome-app`). |
| `KESTREL_HYPE_NO_OPEN` | `0` | Set `1` to skip auto-opening a browser/window from `ctl.sh`. |
| `KESTREL_HYPE_AEROSPACE_WS` | `2` | Optional workspace target used by `ctl.sh` window routing on macOS. |
| `KESTREL_HYPE_CTL` | unset | Override path to `ctl.sh` invoked by `Project Kestrel.app`. |
| `KESTREL_RUN_DIR` | `app/.run` | Directory for PID, logs, `pairing_token`, `dyad_state.json`, and `proxy_events.jsonl`. |
| `KESTREL_HOOKS_FILE` | `~/.gemini/config/hooks.json` | Hook configuration path managed by `ctl.sh install-hooks`. |
| `KESTREL_GEMINI_DIR` | `~/.gemini` | Override local telemetry/ledger directory scanned by `TokenLabEngine` and `antigravity` adapter. |
| `KESTREL_ADAPTERS` | all registered | Comma-separated filter of active adapters (`antigravity`, `claude_code`, `codex`, `gemini_cli`, `proxy`). |
| `KESTREL_MODEL_CATALOG` | bundled catalog | Path to a custom `kestrel.models/1` JSON model family & gate catalog. |
| `KESTREL_MACHINE_NAME` | system hostname | Override host label recorded by `TokenLabEngine`, `push_client.py`, and `proxy.py`. |
| `KESTREL_PROXY_LOG` | `<run_dir>/proxy_events.jsonl` | Path to JSONL log written by `proxy.py` and read by the `proxy` adapter. |
| `KESTREL_REMOTE` | `0` | Set `1` (`true`/`yes`) to force remote auth mode (auto-enabled on non-loopback `--host`). |
| `KESTREL_ALLOWED_HOSTS` | unset | Comma-separated extra allowed `Host` header values for DNS-rebinding defense. |
| `KESTREL_PAIRING_TOKEN` | `<run_dir>/pairing_token` | Override pairing token used by `kestrel.py pair`, `hype.sh`, and remote auth. |
| `KESTREL_SERVER_URL` | `http://127.0.0.1:4242` | Target server base URL for `push_client.py`. |
| `KESTREL_PUSH_TOKEN` | unset | Optional shared Bearer secret required on `POST /api/push` when non-empty. |
| `KESTREL_TOKEN_LAB_URL` | unset | Optional upstream Token Lab server URL merged into `/api/usage`. |
| `KESTREL_TOY_FEED_URL` | unset (`local_fallback`) | Optional remote Bay-05 catalog URL; set `off` for strict offline `local_fallback`. |
| `KESTREL_TOY_FEED_TOKEN` | unset | Optional Bearer token sent with requests to `KESTREL_TOY_FEED_URL`. |
| `KESTREL_NTFY_URL` | unset (disabled) | `ntfy` topic URL for edge-triggered context-gate and subagent completion alerts. |
| `KESTREL_NTFY_TOKEN` | unset | Optional Bearer token sent with `ntfy` alert requests. |
| `KESTREL_ALERT_TITLES` | `0` | Set `1` to include task/conversation titles in outbound `ntfy` alert payloads. |

---

## Verification & Diagnostics

Run checks with `PYTHONDONTWRITEBYTECODE=1` to keep the working tree free of `__pycache__`:

```bash
PYTHONDONTWRITEBYTECODE=1 python3 app/server.py --self-test
PYTHONDONTWRITEBYTECODE=1 python3 app/hook_bridge.py --self-test
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -v
PYTHONDONTWRITEBYTECODE=1 python3 app/kestrel.py adapters doctor
bash -n app/*.sh stack/install.sh
```

---

## Credits, Acknowledgements, AI Disclosure & License

- **Creator & Labs:** Built by **Bass Weaver** — **Sun Dog Syndicate** ([sundogsyndicate.com](https://www.sundogsyndicate.com)) & **Peak Productions** ([peakproductionsllc.com](https://www.peakproductionsllc.com)).
- **Third-Party Notices & Credits:** See [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md) for the full bundled MIT notice for `antialgorithm` (`MIT © 2026 mankidev`) and acknowledgements for **Evangelion UI** ([ff.bio/ui/evangelion](https://www.ff.bio/ui/evangelion), MIT) and **Hype Framework** ([hypeframework.org](https://hypeframework.org/)).
- **AI Disclosure:** Project Kestrel and its bundled Efficiency Skill Stack were architected and directed by Bass Weaver and co-developed in collaboration with agentic AI systems (Google Antigravity, Gemini, Claude, Codex), governed by deterministic circuit-breaker hooks, context-envelope locks (`65k` / `85k` / `110k` / `120k`), and human-verified Rule-of-Three release gates.
- **License:** Released under the [MIT License](LICENSE).
