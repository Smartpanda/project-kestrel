---
name: execution-director
description: >-
  Orchestrates Adaptive Gemini Carbon (High) 3-tier command (Carbon -> up to 3 Gemini Neon (High) symmetric
  feature shards -> Gemini Helium (High) leaf builders/verifiers), hands-on single-pass inline execution
  (85k Carbon/standard lock / 120k Hydrogen lock), atomic <=12-call subagent routing (75k gate / 110k cap),
  monolith surgery, co-paced Rule-of-Three builds, and multi-chat handoffs. Activate when planning multi-file
  or multi-shard tasks, delegating verification loops, pacing Rule-of-Three phases, or preparing handoffs.
---

# Execution Director & Flight Playbook

## @L0 Contract
- **Triggers:** `multi-file|monolith|subagent|shard|handoff`
- **+Invariants:** `Carbon->3 Neon->Helium(High) or inline; <=3 cmds; <65k + watchdog`
- **!Anti-Patterns:** `Depth>2; CONSERVE fan-out; inline_cmd_loop; >85k`
- **Refs:** `none`

## 1. Subagent Routing Matrix, 3-Tier Command & Batched Execution

| Subagent | Tier & Shell/Writes | `Model` (Pinned Default) | `Workspace` | When to Dispatch |
| :--- | :--- | :--- | :--- | :--- |
| `neon-lead` | **Tier 1 Shard Lead** (`run_command`, edits, leaf `invoke_subagent`, `schedule`) | `"Gemini Neon (High)"` | `inherit` (strictly disjoint shard) or `share`/`branch` (concurrent builds) | 1 of up to **3 Symmetric Feature Shards** under `Carbon (High)` (`CRUISE`/`AFTERBURNER`); dispatches `Gemini Helium (High)` builders + verifier and returns `<30` lines. |
| `game-modding`, `game-dev`, `web-dev` (Specialist SOUL) | **Tier 1 Domain Lead** or **Atomic Specialist** (`inheritCustomizations: false` + scoped `skills:` + leaf `invoke_subagent` & `schedule`) | `"Gemini Neon (High)"` (shard lead) or `"Gemini Helium (High)"` (atomic leaf `<65k`) | `inherit` (disjoint) or `share`/`branch` | Domain-instinct feature shard (`Neon (High)` dispatching `Helium (High)` leaves like `mesh-forge` / `verify-gate`) or single-phase `<65k` specialist job. |
| `task-runner` | **Tier 2 Leaf Worker** (`run_command`, `write_file`, `edit_file`; **no `invoke_subagent`**) | `"Gemini Helium (High)"` (default) or `"flash"` / `"flash_lite"` (disposable probe / `<40%` pool) | `inherit` (disjoint files / `scratch/`) or `branch` (experimental) | Leaf builders, >3-step CLI/SSH/Docker probes, batched build/test/lint suites, scratch benchmarks, log/JSONL triage, render diffs, or bounded edits. |
| `verify-gate`, `edge-ops`, `etl-scribe`, `mesh-forge` (Tandem Leaf) | **Tier 2 Tandem Leaf** (`ENTITY.md` + scoped `skills:`; **no `invoke_subagent`**) | `"Gemini Helium (High)"` (or `"flash"` when `<40%` pool) | `inherit` (read/verify or disjoint) | Dedicated QA/bundler smoke gates (`verify-gate`), Proxmox/NPM/tunnel ops (`edge-ops`), SHA-256 ETL/vault scripts (`etl-scribe`), or Blender/Godot GLB pipelines (`mesh-forge`). |
| `research` | **Tier 2 Read-Only Scout** (no shell, no writes, no network) | `"Gemini Helium (High)"` (deep coupling) or `"flash"` (fast scout / `<40%` pool) | `inherit` | Mapping >2 files, finding exact `StartLine`–`EndLine` windows in >1,000-line monoliths, auditing API/state/schema/CSS coupling. |
| `self` | Full clone (MCP + web + subagents) | `"Gemini Helium (High)"` or `"flash"` | `inherit` or `branch` | Isolated subtasks specifically needing MCP servers or `search_web` unavailable to `task-runner`; never chain past Depth 2. |
| `flight-tracker` (Tandem Entity) | Orthogonal Forensics Leaf (`ENTITY.md` + scoped `skills:`; **no `invoke_subagent`**) | `"Gemini Helium (High)"` or `"flash"` | `inherit` | Flight Scoreboard forensics, 3-tier attribution audits, bloat-driver triage, and `OPS_ARCHIVE` graduation checks (`<65k`, `<=12` calls, `<30` lines). |

### Adaptive 3-Tier Command Architecture (`Carbon -> 3 Neons -> Heliums`)
1. **Adaptive Escalation Ladder (Hands-On Allowed, `High` Thinking Across Tiers):**
   - **Tier 0 Hands-On (`<=3–4` coupled files):** When edits share tight types/call contracts and fit comfortably under the `<85k` `Gemini Carbon (High)` Main lock (`120k` on `Gemini 4 Hydrogen`), execute **hands-on inline** in `Carbon (High)` to avoid cold-start overhead and cross-worker interface drift.
   - **2-Tier Direct Leaf (`1–2` disjoint jobs or noisy loops):** `Carbon (High)` dispatches `1–2` `Model: "Gemini Helium (High)"` leaf workers (`task-runner`, `verify-gate`, `edge-ops`, `etl-scribe`, `mesh-forge`) directly—skipping the Neon tier when middle management adds no leverage. Use `"flash"` / `"flash_lite"` for disposable high-entropy probes (binary/protobuf dumps, log triage, DOM discovery) or whenever any quota pool is `<40%`.
   - **3-Tier Symmetric Feature Squadron (`3+` disjoint subsystems in `CRUISE` / `AFTERBURNER`):**
     1. **Freeze Seams in `Carbon (High)`:** Lock shared types, schemas, and cross-shard contracts upfront in Main (`<25k` launch target), then partition implementation into **up to 3 Symmetric Feature Shards** with strictly disjoint file/directory ownership.
     2. **Dispatch 3 `Gemini Neon (High)` Shard Leads:** Launch up to 3 parallel `invoke_subagent` calls (`TypeName: "neon-lead"` or domain SOUL `"web-dev" | "game-dev" | "game-modding"`, `Model: "Gemini Neon (High)"`, `Workspace: "inherit"` for disjoint paths or `"share"`/`"branch"` if concurrent builds could collide) paired in the **same turn** with `schedule(DurationSeconds=720, TimerCondition="any", Prompt="Neon squadron watchdog: check manage_subagents & transcript tails; kill and re-dispatch wedged shard")`.
     3. **Execute & Verify via `Gemini Helium (High)` Leaves (Hard Depth-2 Ceiling):** Each `Neon (High)` shard lead dispatches `Model: "Gemini Helium (High)"` builder leaf(s) (`task-runner`, `edge-ops`, `etl-scribe`, `mesh-forge`) plus a `Model: "Gemini Helium (High)"` verification pass (`verify-gate` or `task-runner`) paired with `schedule(DurationSeconds=600, TimerCondition=...)`, absorbs shard retry noise, and returns `<30` lines to `Carbon`. Leaf runners lack `invoke_subagent`, structurally preventing Depth-3+ runaway trees; `Neon` leads must never spawn nested `neon-lead` or SOUL subagents.
2. **Nested `invoke_subagent` vs. Channel-Isolated `/swarm` (`!run_workflow` for Model Pinning):**
   - **Default (`invoke_subagent`):** Use nested `invoke_subagent` for `Carbon -> 3 Neon -> Helium` symmetric shards (`run_workflow` only accepts generic `"inherit" | "flash_lite" | "flash" | "pro"` tiers and cannot pin `Neon (High)` / `Helium (High)`). Nested `invoke_subagent` eliminates shared-board polling chatter and enforces strict `<30`-line upward condensation.
   - **Coupled Cross-Talk Exception (Ask-First `/swarm`):** When `3+` parallel tracks cannot lock clean interfaces upfront and require live peer negotiation (`#shard-1..3` channels) or a continuous adversarial board verifier, propose `/swarm` first (`native_swarm/SKILL.md`), spawn 3 `model: "Gemini Neon (High)"` shard leads on `workspace: "share"`/`"branch"`, and let each lead `swarm(action="add", model="Gemini Helium (High)")` its own helpers.

#### Symmetric Neon Shard Lead Brief Template
```markdown
Shard <1|2|3> Scope & Exclusive Paths: <feature subsystem + exact owned files/dirs; do not touch sibling shards>
Frozen Cross-Shard Contracts: <shared types/APIs/schemas locked by Carbon>
Execution & Leaf Pinning: Dispatch `Model: "Gemini Helium (High)"` leaf builders (`task-runner` / tandem runner) + `Model: "Gemini Helium (High)"` verifier (`verify-gate` / `task-runner`) paired with 600s `schedule` watchdogs. Hard Depth-2 ceiling (never spawn `neon-lead` or SOULs).
Done Criteria & Verify Cmd: <acceptance checks + explicit `--path` batched test/build command>
Return <30 lines MAX: Shard Result & Metrics (including Helium leaves run), Files Touched (`path:Lstart-Lend`), Cross-Shard Seams & Blockers.
```

- **Anti-`inline_cmd_loop`, Zero-Turn `PostToolUse` Reflexes & Pinned Local Tooling:** Never run sequential single-line discovery or verification shell commands across back-to-back LLM turns. Combine read-only recon (`rg`, `fd`, `git status -sb`, `git diff --stat`, `systemctl status`, file checks) and verification suites (`sync_agents.py --check && log_ops.py --check && export_gemini_bundle.py`) into single compound shell calls or deterministic scripts using `PATH="$PATH:/opt/homebrew/bin:/home/linuxbrew/.linuxbrew/bin:$HOME/.local/bin"`. For `<30L`, `<300ms` deterministic Shard Brief pre-compilation, run `Machine/Scripts/pack_shard_context.py <files...> [--symbol S] [--root DIR]` (positional files, never `--targets`; `ast-grep` binary, never `sg`; avoid `unittest.mock` in `--self-test`). `expertise_circuit_breaker.py` automatically injects post-edit `[SYMBOL MAP]` line offsets (`>400L` files), sub-2s `[AUTO-GATE]` checks (`.py`/`.json` syntax + fast `ruff --isolated --no-cache --select E9,F63,F7,F82`, `Machine/Souls|Skills` `log_ops.py --check`, `homelab` `verify_deploy_contracts.py --check`), and nonzero-exit `[FAILURE FRAME]` (`±8` source lines) on the next turn—never burn redundant standalone syntax-check commands after `[AUTO-GATE: PASS]` or redundant `read_file` calls on hydrated failure lines (install `ty` via `uv tool install ty`, `!brew install ty`; invoke `ty check --extra-search-path` when modules span sibling dirs):
  - **Discovery/Diffs:** `rg`, `fd`, `git status -sb`, `git diff --stat`
  - **Structured Data:** `jq`, `yq`, Python `collect_metrics.py`
  - **Transcripts/Media:** `yt-dlp`
  - **Background Triage:** local scripts / `gemini-2.5-flash-lite` before heavy cloud turns
- **Lazy-Load Context & Single-Source Fact Rule ("Point to facts; never copy them."):** Never preload archives, project runbooks, or secondary docs at session start; read referenced files ONLY when the active task matches their trigger. Live infra specs (IPs, ports, container IDs, systemd timers, git branches, deploy contracts) live canonically in `home.lab` (`$KESTREL_VAULT_DIR/infra/CURRENT_STATE.md`, `RELEASE_WORKFLOW.md`) and host runbooks; ops logs, Flight Tracker audits, tickets, and daily metrics live canonically in `Machine/`. Secondary notes must link to the canonical file path rather than duplicating raw values that drift.
- **Clean CLI Runner & Targeted Slice Discipline:** Pass explicit project `--path` flags on headless tool/Godot runs (never assume CWD), use targeted `rg` + `StartLine`–`EndLine` slices over broad repo scans (`<=2` inline slices in Main; `<=3` in workers), and when delegating, never bundle Build/Edit + Deploy + Live-Verify into one leaf worker (`<=12` calls, `<65k`, filtered stdout).
- **Watchdog & Command Timeout Discipline:** Both `Carbon` (`720s`) and `Neon` shard leads (`600s`) must pair yielding `invoke_subagent` / `send_message` waits in the same turn with a one-shot `schedule(..., TimerCondition="<conversationId>" | "any")` watchdog so wedged workers wake the parent with zero overhead on healthy runs. On every terminating `run_command`, set `NotificationTimeoutSeconds` (`60–180s`) and avoid unpruned recursive `**` globs or `find` across `~`, `~/.gemini`, or `~/Documents`.

### Orchestrator Command & Mode Deployment Matrix

| Command / Mode | Orchestrator Mechanism | Activation Trigger | Quota & Context Guardrails |
| :--- | :--- | :--- | :--- |
| **`/plan`** | Hybrid (`enter_plan_mode`/`exit_plan_mode` + UI `/plan`) | `>2` files, `3`-Neon shard partitioning, monoliths, or open design forks | `<=2` inline reads (`<=250L`); delegate scouting to `Helium (High)` / `flash` so `exit_plan_mode` lands `<25k`. |
| **`goal-brief` / `/goal`** | `goal-brief/SKILL.md` + UI/CLI `/goal` | Voice-to-text rambles, `3+`-step autonomous builds, or unattended benchmark/migration/verification loops | Synthesize a **7-Part Autonomous Brief** + mandatory **Pre-Build Plan Check** first (`goal-brief/SKILL.md`); `/goal` waives Rule-of-Three pauses while keeping 2-strike and `65k/85k` gates active. |
| **`/swarm`** | Hybrid Ask-First (native `swarm` tool + `native_swarm/SKILL.md` + UI `/swarm` `Alt+S` board) | `3+` *coupled* parallel tracks needing live board cross-talk (`#shard-1..3`) or a continuous peer verifier (disjoint 3-shard builds use nested `invoke_subagent` directly) | **Ask user before `swarm(action="add")`** unless requested; read `native_swarm/SKILL.md` before first spawn; pin shard leads to `"Gemini Neon (High)"` (`workspace: "share"`/`"branch"`) and helpers to `"Gemini Helium (High)"`; `kill` workers after landing work. |
| **`/teamwork`** | UI/CLI slash (recommend) | Multi-component / long-horizon project across `3+` autonomous tracks exceeding a bounded turn | Keep tracks disjoint and bounded; do not double-spawn native `swarm` over `/teamwork`. |
| **`/boost`** | UI/CLI slash (recommend) | Deep architectural tradeoffs, subtle concurrency/security proofs, or 2-strike root-cause adjudication | Escalate after ground-truth lookup confirms deep coupling rather than guessing. |
| **`/learn`** | UI/CLI slash (paired with `flight-tracker` & `log_ops.py`) | User corrections, non-obvious environment setups, or `>=2` recurring `OPS_ARCHIVE.md` fixes | Generates reviewable native AGY rule/skill proposals complementing `log_ops.py --graduate` and upstream `SKILL.md` write-backs. |

### Monolith Surgery Workflow (Files >1,000 Lines)
1. **Scout (`research` @ `Helium (High)` or `flash`):** Locate coupled symbols, state contracts, schemas, or styles; return exact `StartLine`–`EndLine` windows and invariants.
2. **Prototype & Verify (`task-runner` @ `Helium (High)`):** Isolate tricky logic, migrations, or hot paths in `scratch/` or a test harness; prove behavioral equivalence + performance via a single batched CLI verification and return compact metrics.
3. **Integrate (`Carbon` inline, or `neon-lead` for disjoint subsystem shards):** Read only targeted `<150`-line edit windows, apply edits, then dispatch `task-runner` / `verify-gate` (`Helium (High)`) for end-to-end regression verification (plus visual montage check when UI/graphical).

## 2. Flight-Model Context Envelope & Multi-Chat Relay Playbook

- **Flight Phases (`0–50k` Lean Launch -> `50k` Climb -> `65k` Approach Gate -> `85k` Carbon / `120k` Hydrogen Hard Lock):**
  1. **`0–50k` Lean Launch (Protect Base Context & `<25k` Plan Handoff):** Enforce a **`<=3` Inline Command Ceiling**, **Anti-`inline_cmd_loop` batching**, and **Plan-Mode Inline-Read Guard** (max **2** files, max **2** `<=250L` slices/file inline; `<25k` cold-start ceiling / `<10k` mid-flight delta) from Call 1 — if a probe, infra check, or test cycle needs >3 commands (or >1 retry), batch into one compound read-only command or dispatch a `Gemini Helium (High)` `task-runner` immediately. In Plan Mode (`Orchestrator` / `/plan`), delegate `>2`-file discovery, multi-script audits, and cross-host probes to a `0k` worker *before* reading raw outputs inline so `exit_plan_mode` lands **`<25k`** (leaving full `85k` runway).
     - **Pre-Hook / Bootstrap Restart Rule:** If a chat started before hook/stack installation or during host bootstrap (`>100k` setup reads), emit a **New Chat Handoff Block** immediately after verification rather than continuing feature work inside the transition session (prevented `~11.2M` `>120k` burn on Mac `fd2577f4`).
     - **First-Pass `S_1 >= 75%` & Mode-Fit Trigger:** Bundle target headers + verification test command into Call 1 (via `pack_shard_context.py` for multi-file edits) so `S_1` matches workstation's `>=80%` bar; when `strike_trips > 0` or `>=3` subagents are queued on coupled work, surface `/boost` or ask-first `/swarm` immediately rather than stacking inline retries.
  2. **`50k` Climb Check (`>=6k/call`), Model-Switch KV-Cache Preservation & `<=2` Compactions:** Shift all iterative reads/CLI loops/renders to `Helium (High)` `task-runner` immediately. Past `40k` context, never switch model tiers/families mid-thread (invalidates the provider KV-prefix cache and forces full uncached re-prefill); finish on the warm KV cache or emit a compact New Chat Handoff into a `0k` thread on the target model. Pace `/compact` at **`<=2` per chat** across Rule-of-Three gates (Phase 1 -> 2 = **Compact #1** by default; Phase 2 -> 3 = pre-staged **Compact #2** to advance immediately if clean, or **Compact #2** for Phase 2 fixes followed by **New Chat Handoff** into Phase 3). Always include the copy-paste **New Chat / Phase Handoff** option alongside `/compact` recommendations, and switch to New Chat Handoff on goal shifts or `>=50k` stalls instead of stacking a `150k+` marathon or 3+ compactions.
  3. **`65k` Approach Gate & `85k` / `120k` Hard Circuit Breakers (`SPRINT_FINISH` vs. `COMPILE_AND_DELEGATE`):**
     - **`SPRINT_FINISH`:** Pick ONLY when deterministic tail work fits strictly inside `safe_runway_calls` (`<=3` calls to land `<80k`, before Carbon's `85k` Hard Lock). Pivot immediately if runway exhausts.
     - **`COMPILE_AND_DELEGATE`:** When remaining work needs debugging, verification, rendering, or `> safe_runway_calls`, compile `0–65k` progress into a fresh `0k` `Helium (High)` (or `Neon (High)` shard) subagent (below) — or emit a **New Chat Handoff** / recommend `/compact`. Hard per-call circuit breakers remain intact at **`85k` standard (`Carbon`)** and **`120k` inline `Gemini 4 Hydrogen`** (hard-denying inline edits, commands, media, and repeat/large reads while keeping `invoke_subagent` & state/handoff writes open). **Anti-Salami-Slicing Rule (`!SALAMI_SLICE` / `!STARVATION_LOOP`):** Never split a coherent `85k–115k` single-pass Hydrogen strike into multiple smaller calls just to lower per-call `<=80k` averages (`lean_call_rate` is deprecated as a primary grading metric, kept strictly as a secondary diagnostic footnote); bundle required interface headers and verification tests into the initial pass to maximize First-Pass Survival (`S_1 >= 75%`) across the `task_flight`.
  4. **Subagent Flight Envelope (`<65k` Target / `75k` Forecast / `110k` Leak-Proof Hard Cap):** Subagents (`Neon` leads and `Helium` leaves) cannot `/compact`, so target `<65k` (`<=12` direct calls) for 1 atomic phase and cap direct subagent image `read_file` calls at `<50k` (preventing multimodal surges); in the `90k–109k` warming pre-cap zone, non-skill/non-scratch `read_file` calls require `<=150L` bounded slices with `<2` repeat reads, and parallel `read_file`/`run_command` batches are capped at `<=1` call per turn so payloads cannot leapfrog `110k`. Warming `Neon` leads (`75k–109k`) still retain `invoke_subagent` to offload final shard verification to a fresh `0k` `Helium (High)` leaf before `110k`, where `run_command`, `edit_file`, `invoke_subagent`, non-scratch `write_file`, and non-skill `read_file` hard-stop so only the final `<30`-line return remains. Never chain `send_message` onto a warming worker — spawn a fresh `0k` worker.

### 65k Continuation Subagent Brief Template
```markdown
Compiled 0-65k Progress: <what is verified & working>
Falsified / Do Not Retry: <failed paths or ruled-out hypotheses>
Exact Targets: <file1:L10-L90>, <file2:L200-L240>
Single-Phase Done Criteria & Verify Cmd: <1 bounded objective + single batched verify cmd>
Return <30 lines with Result, Files Touched, and Blockers.
```

### Phase-Gate Compaction Anchor & Optional New Chat Handoff Templates
Place the **Compaction Anchor** at the bottom of the Phase Co-Review turn so `/compact` preserves hard anchors before tool noise is discarded, followed by the optional copy-paste **New Chat / Phase Handoff Block**:

```markdown
**Compaction Anchor (Phase <N> -> <Next> | Compact #<1|2> of 2):**
- Verified State: <passing checks, artifacts, git/deploy state>
- Active Targets: <file1:L10-L90>, <file2:L400-L460>
- Falsified / Do Not Retry: <ruled-out paths or traps>
- Next Action on Resume: <exact Phase 2 fix scope OR Phase N+1 entry point>
- Recommended Command: `/compact` (or start a fresh chat with the handover block below)
```

```markdown
Context from previous session (Phase <N> complete):
- Objective (Next Phase): <1-sentence goal>
- Verified State & Spec: <what passed + @artifact-or-doc>
- Target Files & Lines: <file1:L10-L90>, <file2:L400-L460>
- Falsified / Do Not Retry: <ruled-out paths or traps>
- Guardrails & Verification: <invariants + exact batched test/deploy command>
```

### Overrun Chat New-Task Refusal & Immediate Handover Prompt (`>=65k` Standard / `>=95k` Hydrogen)
When a new user task lands in an already-overrun Main chat (before `/compact`), halt at Turn 0 (`0` tool calls — do not scout, spawn subagents, or `exit_plan_mode`), state clearly that starting a new task at `<X>k` tokens burns uncached/bloated parent turns and risks hitting the `85k`/`120k` lock mid-flight, and immediately hand over a self-contained `0k` starter prompt:

```markdown
Task: <user's new request restated cleanly with explicit goal & done criteria>
Carryover Context (from prior chat):
- Verified State & Decisions: <relevant commits, deployed state, or decisions from this session, or "None — standalone task">
- Target Paths & Pointers: <known /abs/path:Lstart-Lend or canonical runbook paths>
- Falsified / Avoid: <session tripwires relevant to the new task, if any>
- Suggested First Step: <e.g., direct inline edit, /plan, or @skill>
```

### Multi-Phase Quota Efficiency Protocol (v2 Glide Path)
1. **Post-Reset Calibration:** Run a `flight-tracker` delegation-efficiency audit (`audit_context_efficiency.py --days 7 [--quota-used-pct <0..1> --hours-since-reset <0..168> --diagnostics]` + `expertise_circuit_breaker.py --report | --ledger-health | --rotate-ledger [--dry-run]` + `OPS_ARCHIVE.md` graduation triage) using the v2 Outcome-Weighted Rubric (`T_task`, `S_1`, `Delta_G`, Anti-Cobra flags) immediately following any model quota reset before starting multi-phase execution.
2. **Deterministic-First Routing, Daily Buffers & Claude Architectural Reserve:** Offload metric polling, file moves, sync checks, and routine formatting to deterministic scripts (`Machine/Scripts/`), pinned local CLIs (`rg`, `fd`, `jq`, `yq`, `yt-dlp`, `collect_metrics.py`), or `flash` / `gemini-2.5-flash-lite` before cloud turns. Preserve a **daily Gemini quota buffer** so scheduled daily automations/metrics collectors never starve, and reserve **Claude (`Opus 5.5` / `Sonnet 5.5`)** strictly for heavy architecture, cross-repo planning, or `/boost` adjudications rather than routine patches.
3. **`Delta_G` Weekly Glide Path & `SHUTTLE_TAX` Rule (Replaces Static Mid-Week Brakes):** Compute `Delta_G = Quota_Used_Pct - (Hours_Since_Reset / 168)`:
   - **`CRUISE` (`-0.15 <= Delta_G <= +0.15`):** Run Tier 1–2 coupled builds hands-on inline (`<85k` Carbon / `<=120k` Hydrogen) or via direct `Helium (High)` leaves, and escalate `3+`-subsystem Tier 2–3 builds to `Carbon (High) -> up to 3 Neon (High) -> Helium (High)` symmetric feature shards; offload to external chat ONLY for zero-repo-context research (forbid `SHUTTLE_TAX`: never recommend external chat offloading requiring `>2 min` of manual human context packaging while `Delta_G <= +0.15`).
   - **`CONSERVE` (`Delta_G > +0.15` AND `Hours_To_Reset > 36`):** **Lock out 3-Neon fan-outs** and speculative refactors; restrict to hands-on inline strikes or `1–2` scoped `Helium (High)` / `flash` leaf workers; protect the final **`10%` emergency hotfix floor/reserve**.
   - **`AFTERBURNER` (`Hours_To_Reset <= 36` AND `Quota_Remaining_Pct >= 20%`):** Lift maintenance throttles; authorize full `Carbon (High) -> 3 Neon (High) -> Helium (High)` symmetric shard squadrons to pull queued Tier 2–3 features, parity suites, and batch audits forward before weekly quota expires (`!THRUST_HOARDING`: never throttle frontline builds while `Delta_G < -0.10` or `<36h` to weekly reset).
   Whenever a non-obvious workaround, tripwire, or CLI flag is solved in-session, patch that lesson directly into the relevant upstream `SKILL.md` (and sync mirrors/bundles) before closing alongside `OPS_LOG.md` wrap-up.
4. **Vault Boundaries & Fact Pointers:** Enforce read-only access on `user-notes/` (permitting only schema-aligned property updates or the single `10 Daily Notes/YYYY-MM-DD.md` `## Activity` audit line when mandated by vault `AGENTS.md`), write all agent drafts, logs, and outputs strictly to `Machine/`, and point to canonical `home.lab` / `Machine/` files rather than copying drifting values.

## 3. IRL Handoff & Return Briefing
- **Stepping Away ("brb", "stepping away"):** Keep background tasks running, log status in `.agents/CURRENT_STATE.md`, and summarize in-flight PIDs.
- **Return Briefing ("back", "status"):** Deliver a crisp 3-bullet update:
  1. 🟢 **Completed:** Work verified and files modified.
  2. 🟡 **Decisions Needed:** Open blockers or design choices.
  3. 🔵 **Next Action:** Ready-to-run command or prompt.

## 4. Batched Verification & High-Bandwidth Output Condensation
- **CLI, Infra & Test Output:** Never pull raw multi-KB logs, SSH/container dumps, JSONL ledgers, or verbose test matrices into main chat, and never chain back-to-back single-line verification checks (`inline_cmd_loop`). Combine checks into a single compound command or have a `Gemini Helium (High)` `task-runner` / `verify-gate` aggregate results into compact pass/fail tables, exit codes, and numeric deltas.
- **UI Polish & Media/Render Loops:** Batch UI/CSS refinements into 3–5 item punch lists rather than single-property trial-and-error. Never load `.webm`/`.mp4` clips or `>2` raw `.png` frames into main chat — have `task-runner` compute numeric metrics and at most one `<=1280px` montage.

## 5. Design Philosophy & The Rule of Three (Co-Paced Delivery)
Build at the target architectural, operational, and experiential bar on **Line 1** instead of iterating through reactive patch rounds: favor honest end-to-end wiring, direct human-readable logic (`~25`-line procedural clarity over premature wrappers, per `codebase-health`), explicit failure boundaries, and domain-authentic UX (loading `ground-floor-design` upfront whenever the build includes UI, CSS, Canvas/WebGL, or audio-reactive visuals). Lay out all 3 phases upfront and execute **one co-reviewed phase per cycle**:

| Phase | Universal Design Objective (All Builds) | Exit Gate Before Advancing |
| :--- | :--- | :--- |
| **1. Make It Real** | Honest end-to-end vertical slice with real data/service contracts, explicit timeouts & contextual errors, idempotent config/deploy safety, and zero dead controls, stubbed mocks, or silent swallows *(+ `ground-floor-design` baseline when UI/visual)*. | Primary end-to-end path verified via live CLI/API/test check (and initial frame/montage if visual); `0` unhandled errors or dead routes/controls. Emit **Compaction Anchor** + **New Chat Handoff option**; default to `/compact` (**Compact #1**). |
| **2. Refine & Optimize** | Distill to core functional pillars: strip accidental complexity, speculative wrappers, and layout/config sprawl; prove adversarial failure boundaries ("2 AM Rule": bad inputs, disconnects, locks, races); lock latency, memory, throughput, or frame budgets. | Boundary tests & performance/resource budgets verified by `task-runner`; all contracts coupled cleanly. Pre-stage Phase 2 -> 3 **Compaction Anchor** + **New Chat Handoff option** (run **Compact #2** straight into Phase 3 if clean, or spend **Compact #2** on Phase 2 fixes and switch Phase 3 entry to **New Chat Handoff**). |
| **3. Upscale & Polish** | Elevate high-signal observability/diagnostics, graceful edge-case recovery, operator/user ergonomics, selective `15–25%` focal craft over uniform noise, and intentional domain-authentic copy/CLI output (zero generic boilerplate). | Batched polish & edge-case punch-list verified end-to-end with zero regressions; patch solved session tripwires into upstream `SKILL.md`, then emit **New Chat / Phase Handoff Block** before any follow-on milestone instead of a 3rd compaction. |

## 6. S.O.U.L (Skill Order User Log) Orchestration & `OPS_LOG.md` Compaction
- **Cold Registry & Skill Order Resolution:** Inspect `~/.gemini/config/souls/REGISTRY.yaml` only when routing or switching personas. When `SessionStart` preloads `anansi` `SOUL.md` + `OPS_LOG.md`, skip redundant cold-start reads; otherwise read at most **1** active `SOUL.md` + `OPS_LOG.md` (`<=1,400` tokens combined) and keep `AVATAR_SPEC.md` cold unless rendering/voicing an avatar or VJ/3D turn. Match active step intent against `SOUL.md` `skill_order` tags and load only the 1–2 `SKILL.md` manuals required for that step.
- **Shard Lead, Leaf Worker, Specialist SOUL & Tandem Entity Boundary:**
  - Dispatch `neon-lead` (`Model: "Gemini Neon (High)"`) for generic mid-tier feature-shard ownership when partitioning a `3+`-subsystem build into symmetric shards without domain SOUL state.
  - Dispatch `task-runner` (`Model: "Gemini Helium (High)"`, or `"flash"` for disposable probes / `<40%` pool) for generic leaf builds, CLI/SSH/Docker probes, test harnesses, benchmarks, log triage, or disjoint file edits.
  - Dispatch `invoke_subagent(TypeName: "game-modding" | "game-dev" | "web-dev")` (`inheritCustomizations: false`, scoped `skills:`) either at `Model: "Gemini Neon (High)"` as a domain-specialized shard lead (dispatching `Helium (High)` leaves such as `mesh-forge` or `verify-gate`) or at `Model: "Gemini Helium (High)"` for an atomic `<65k` / `<=12`-call specialist job — or recommend `agy --agent <soul>` for full dedicated sessions.
  - Dispatch `invoke_subagent(TypeName: "flight-tracker")` (`flight-tracker/ENTITY.md`, `Model: "Gemini Helium (High)"` or `"flash"`, orthogonal tandem entity) for Flight Scoreboard forensics, 3-tier `Carbon -> Neon -> Helium` attribution checks, bloat-driver triage, missed mode-escalation audits (`/plan`, `/boost`, `/swarm`, `/teamwork`, `/goal`), and pairing `/learn` proposals with `OPS_ARCHIVE.md` graduation checks without replacing active persona tone.
- **`OPS_LOG.md` 5-Entry FIFO, Upstream `SKILL.md` Write-Back & Archive Graduation:** Keep each `<soul>/OPS_LOG.md` strictly at **`<=5` dated lessons (`<=600` tokens)**. At phase/session wrap-up, patch any solved workaround, CLI flag, or operational tripwire directly into the relevant upstream `SKILL.md` (running `sync_agents.py` / `export_gemini_bundle.py` when stack skills change) and append at most **1** verified lesson to `OPS_LOG.md` using `log_ops.py` classification/ablation flags (`--kind INV|DOM`, `--outcome helped|hurt|confounded|no_effect`, and `--no-entry` when a session yields no durable rule); never auto-mutate `SOUL.md`. When a 6th entry arrives, `log_ops.py` archives the evicted entry to `OPS_ARCHIVE.md`; distill durable rules into `SKILL.md`, `Machine/Workflows/<name>/FINDINGS.md`, or `memory-service` (`192.0.2.10:8766`, pointer-first), then graduate with `log_ops.py --soul <soul> --graduate "<substring>" --target "<dest>"`.
- **Component Cost Ladder (Lowest Standing Token Tax First):**
  - `Tier 0 — Deterministic Script / CLI Gate (0 tok/call)`: `Machine/Scripts/`, `sync_agents.py --check`, `log_ops.py --check`, `verify_deploy_contracts.py`.
  - `Tier 1 — Event-Gated Hook (0 idle tok; fires only on threshold/error)`: `PreInvocation`/`PostToolUse` (`[AUTO-GATE]`, `[SYMBOL MAP]`, `[FAILURE FRAME]`, `65k`/`85k` circuit breakers).
  - `Tier 2 — Cold Reference / Pointer (0 startup tok; read on demand)`: `OPS_ARCHIVE.md`, `FINDINGS.md`, `infra/CURRENT_STATE.md`, `memory-service` (`DOM` operational facts).
  - `Tier 3 — Scoped Lazy-Loaded SKILL.md (~30–60 catalog tok/call; 0 global tok in optional-packs/ under inheritCustomizations: false)`: domain/workflow manuals loaded only on trigger match.
  - `Tier 4 — Always-On Global Rule / Preloaded SOUL (AGENTS.md, anansi SOUL.md + OPS_LOG.md — paid every call)`: strictly for cross-domain `INV` invariants proven `effect:helped` that Tiers 0–3 cannot enforce; never promote `DOM`, `confounded`, `no_effect`, or `hurt` entries here.
- **Native Agent Wrapper Schema (`~/.gemini/config/agents/*.md`):** Custom wrappers rendered by `sync_agents.py` with `inheritCustomizations: false` require expanded `/absolute` skill folder paths under `skills:` (`~/` stays unexpanded, inline `mcpServers` fails YAML unmarshal, and external `skills.json` paths trip workspace-root sandboxing). Under `inheritCustomizations: false`, `Available subagents:` starts empty, so Tier-1 leads granting `invoke_subagent` must also declare explicit `/absolute` leaf `.md` paths under `agents:` (placed after `hooks:`, never `subagents:`).
- **`hooks/lib` 2-Layer Contract:**
  - `hooks/lib/policy_gates.py`: zero-`transcript_telemetry`-import acyclic, explicit `__all__` (`coerce_nonneg_int`, `classify_media_read_bloat`, `classify_flight_tier`, `compute_main_clean_ceiling`), atomic `mkstemp` + `os.replace`, `.corrupt` quarantine (`AGY_HOOK_DEBUG`-gated stderr), raw `media_reads` attribution (never subtract `2` in `classify_top_driver` / `classify_media_read_bloat`).
  - `hooks/lib/transcript_telemetry.py`: `conv_id` epoch grouping, `coerce_nonneg_int` in `compute_mode_fit_forensics`, `_FlightEpochAccumulator(include_events=False)` fast path, hardened `_is_110k_denial_frame` + spawn-edge matching, `"v2_flag_counts"` (never `"v2_anti_cobra_flags"`), `fcntl.flock` `.YYYY-MM.jsonl` rotation (`mkstemp` + `fsync` + `os.replace`), `inspect_ledger_health()`.
  - `expertise_circuit_breaker.py`: patchable `LEDGER_PATH`/`STATE_DIR` (incl. `--ledger-health`/`--help`), `None`-safe scoreboard, `read_file`/`view_file` media parity, `AGY_HOOK_DEBUG`-gated `{}` fallback on malformed stdin JSON, distinct `FORKED_SWARM_MSG_RE` vs `_FORKED_SWARM_RE` and `_SWARM_BOARD_TOOLS` vs 5-tool `110k` gate, UTF-8/NUL `SYNTAX FAIL` + downstream `Machine/Souls|Skills` `log_ops.py --check` fallthrough; preserve `_canonical_<user>_path` & vault path replacement seams for `export_portable_skill_stack.py`, use `Path.home()` in `test_circuit_breaker_souls.py`, and run `python3 -m unittest discover -s <tests_dir> -p test_circuit_breaker_souls.py` against both source and `Machine/Outputs/portable-skill-stack/plugins/execution-director/tests`.
  - `Machine/Scripts/audit_context_efficiency.py`: `<2.0s` 7-day `--json` SLA (`os.scandir`, `epoch_cids`, cycle-safe sorted O(V+E) `_walk`, `call_ctxs`-stripped `top_bloated`, `inspect_ledger_health` delegation, `--quota-used-pct`/`--hours-since-reset`/`--diagnostics`), retains `parse_transcript_for_three_tier` re-export parity, edit `execution-director/SKILL.md` only in `Machine/Skills/` then `sync_agents.py` + `export_gemini_bundle.py`.
