---
name: architectural-longevity
description: >-
  Enforces the Blueprint Walkways principle so inspection hooks, rollback paths,
  and isolation boundaries are drawn into v1 designs rather than bolted on
  post-deploy. Activate before designing new services, tools, Godot systems, or
  game mods across Tiers 1-3 without 4GB VRAM or ceremony bloat.
---

# Architectural Longevity — Blueprint Walkways

## @L0 Contract
- **Triggers:** `blueprint|architecture|isolation|walkways|longevity`
- **+Invariants:** `3Q Gate; Tier 1-3 bounds; v1 inspect+rollback`
- **!Anti-Patterns:** `Post-deploy bolt-on; tier mismatch; 4GB bloat`
- **Refs:** `codebase-health`

**The "Blueprint Walkways" Principle:** *Maintenance access, inspection routes, and isolation boundaries are drawn into the initial blueprint—not bolted on after deployment.* Like catwalks and shutoff valves in a physical plant, diagnostics and rollback seams cost almost nothing when framed into v1, and cost cascading outages or multi-commit retrofits when added after assets, proxies, or live state couple around them.

## 1. The Blueprint Gate (3 Pre-Build Questions)
Answer all three questions **before** committing new service topology, app schemas, or subsystem architecture:
1. **Isolated Inspection:** *How do we inspect or test this component in isolation when something breaks?* (If the only way to test a subsystem is booting the full live stack or a 13k-line monolith runner, redraw the seam.)
2. **Blast-Radius Rollback:** *Can we update or roll back this piece without taking down neighboring layers?* (State migrations, proxy configs, cache/Service Worker versions, and asset swaps need an explicit revert path.)
3. **Tier-Matched Ceremony:** *Does the maintenance overhead match the tier (1, 2, or 3), or are we over-engineering?* (Never impose enterprise daemons on a local prototype, and never ship a live edge service on prototype trust assumptions.)

## 2. Environment-Aware Tiers (4GB GTX 970 VRAM / Local SSD Calibrated)
Match every build's walkways to its operating blast radius and local hardware budget (Maxwell GTX 970 4GB VRAM ceiling, local SSD headroom, zero idle background telemetry bloat):

### Tier 1 — Production Infrastructure & Live Web Services
*Scope:* Proxmox LXC/Docker (`CT-EDGE`, `CT-SERVICES`), LiveKit, video-ingest, OpenResty/NPM reverse proxies, Cloudflare Tunnel edges, public web apps (`example-appsyndicate`, `example-app-tools`).
- **Isolation & Explicit Contracts:** Enforce container/network boundaries (`lab-net` vs. public tunnel) and declare upstream contracts in v1: `TOOLS_TRUSTED_PROXIES`, CORS/Range/timeout headers, Service Worker cache-version keys, and globally unique nginx `map` variable names across sibling `*.conf` files.
- **v1 Inspection Walkways:** Ship loopback `/__health` or `/healthz` endpoints, frozen-prod preview routes (`./deploy.sh dev` / `?preview=dev`), deterministic `--dry-run`/`--check` CLI flags, and `nginx -t` + live parity checks from day one.
- **Pre-Flight Rollback & Canonical State:** Capture pre-mutation tarball/DB snapshots before state changes, enforce SQLite/FTS5 sync invariants via triggers, and commit declarative configs + canonical `CURRENT_STATE.md` updates alongside code.

### Tier 2 — Standalone Applications, Internal Tools & Game Systems
*Scope:* Godot 4.7 projects (`children-of-anansi`), `/tools/` utilities, `Machine/Scripts/` & `Machine/Souls/` tooling, local Python/CLI apps.
- **Layer Decoupling:** Separate data (`Resource`, SQLite schema, declarative configs), domain logic, and presentation/UI so each layer can be tested, swapped, or profiled without booting unrelated systems.
- **Modular Verification & Hardware-Honest Gates:** Prefer small per-subsystem isolated test scenes (`godot --path <dir>` smoke gates) and non-headless GPU frame/draw-call/VRAM census harnesses over `>10,000L` monolithic verification scripts (`--headless` masks Maxwell GTX 970 `P0->P5/P8` GPU starvation and shader/draw-call spikes) or resident telemetry daemons.
- **Resource Discipline:** Budget draw calls, texture/VRAM residency (4GB ceiling), tick rates, and package dependencies upfront—zero bloated runtimes or duplicate sync writers (`!concurrent` multi-host edits to the same output file).

### Tier 3 — Engine-Coupled Modding & Rapid Prototypes
*Scope:* Skyrim SE `CT-SANDBOX` / SKSE / OAR / NIF mods, game mods, `scratch/` experiments, one-off asset/shader spikes.
- **Thin Adapter Seams:** Wrap unavoidable global engine hooks, form IDs, or singleton state behind a thin adapter module so core rules, math, and state machines stay readable and portable across engines or future projects.
- **Fast Reproducible Harnesses:** Verify via lightweight `lab` test scenes, scripted CLI smoke probes, or binary/JSON round-trip parity checks—keeping documentation and abstraction ceremony near zero until a prototype earns promotion.

## 3. Tier Graduation Rule
Walkways upgrade **at the promotion boundary**, never after first failure:
- **`scratch/` / Tier 3 -> Tier 2:** Before merging an experiment or mod prototype into a shared toolset or game main branch, extract hard-coded paths/globals behind a clean data/logic seam and add an isolated CLI `--check` or subsystem scene + GPU budget check.
- **Tier 2 -> Tier 1:** Before binding a local script or app to a network port, systemd timer, or reverse proxy, add loopback `/__health`, explicit proxy/CORS/timeout contracts, pre-flight snapshot rollback, and canonical state registration.
