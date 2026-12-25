---
name: flight-tracker
description: >-
  v2 Outcome-Weighted Efficiency Protocol for Flight Scoreboard forensics,
  task_flight telemetry audits (T_task, S_1, Delta_G), 100-point composite
  scoring, Anti-Cobra detection, and OPS_ARCHIVE graduation hygiene.
---

# Flight Tracker — v2 Outcome-Weighted Efficiency Protocol

## @L0 Contract
- Triggers: `scoreboard|bloat|telemetry|flight-tracker|archive`
- +Invariants: `task_flight; T_task+S_1+Delta_G; 85k/120k`
- !Anti-Patterns: `lean_call_rate; SALAMI_SLICE; STARVATION_LOOP`
- Refs: `ENTITY.md`, `audit_context_efficiency.py`

## 1. Primary Unit — The `task_flight`
Group consecutive invocations on the same task/branch until `VERIFIED_PASS` (tests/build/verification green or commit landed) or `ABORT_2_STRIKE`.
- **Deprecate `lean_call_rate` (`<= 80k` per call) as a primary grading metric:** `lean_call_rate` is deprecated as a primary KPI; demote per-call `<= 80k` histograms to a **secondary diagnostic footnote only**.
- **Retain Hard Circuit Breakers:** Keep per-call limits strictly as hard circuit breakers (`85k` standard / `120k` inline Gemini 4 Hydrogen, plus `110k` subagent cap). Never salami-slice a coherent `85k-115k` single-pass Hydrogen strike into smaller calls to game per-call averages.

## 2. Core v2 Metrics
1. **Tokens-per-Verified-Task (`T_task`):** Total tokens across all calls in a `task_flight`, graded by scope tier:
   - **Tier 1 (Patch / Config / Single-File):** Target `<= 65k` | Ceiling `90k`
   - **Tier 2 (Feature / Multi-File / Test-Coupled):** Target `<= 110k` | Ceiling `155k`
   - **Tier 3 (Architectural / Cross-System Refactor):** Target `<= 160k` | Ceiling `220k`
2. **First-Pass Survival Rate (`S_1`):** `Verified_Clean_On_Call_1 / Total_Verified_Tasks`
   - Target `>= 75%` | Warning `55%-74%` | Failure `< 55%`
   - Maximize `S_1` by bundling required interface headers and verification tests into the initial pass rather than under-reading.
3. **Weekly Reset Glide Path (`Delta_G`):** `Quota_Used_Pct - (Hours_Since_Reset / 168)` (expressed as fractional ratio, e.g. `+0.15` = 15 percentage points ahead of linear burn)
   - **`CRUISE` (`-0.15 <= Delta_G <= +0.15`):** Run planned builds inline; offload to external chat only for zero-repo-context research.
   - **`CONSERVE` (`Delta_G > +0.15` AND `Hours_To_Reset > 36`):** Pause speculative refactors and fan-out; restrict to scoped Tier 1-2 single-pass strikes; protect the final `10%` hotfix reserve.
   - **`AFTERBURNER` (`Hours_To_Reset <= 36` AND `Quota_Remaining_Pct >= 20%`):** Lift maintenance throttles; pull queued Tier 2-3 features, parity suites, and batch audits forward before quota expires.

## 3. 100-Point Composite Rubric (`40 + 30 + 20 + 10 = 100`)
- **Verified Task Economy (`T_task` vs Tier target):** `40` pts
- **First-Pass Survival (`S_1`):** `30` pts
- **Glide-Path Alignment (`Delta_G` utilization without early lockout or reset waste):** `20` pts
- **Telemetry & Shuttle Overhead (meta-audit + manual clipboard tax kept minimal):** `10` pts
- **Grade Bands:** `A (85-100)` | `B (70-84)` | `C (55-69)` | `D (< 55)`

## 4. Anti-Cobra Audit Flags (Mandatory in Every Report)
Every `flight-tracker` audit MUST check and flag:
- `STARVATION_LOOP`: Per-call tokens dropped while calls-per-task (`> 1.5`) or Strike-1 retries rose.
- `SALAMI_SLICE`: Sequential calls touching the same file set within 15 minutes with repeated cold-start context instead of one inline Hydrogen pass (`<= 120k`).
- `SHUTTLE_TAX`: Recommending manual external chat offloading requiring `> 2 min` of human context packaging while `Delta_G <= +0.15`.
- `THRUST_HOARDING`: Throttling frontline builds while `Delta_G < -0.10` or `< 36h` to weekly reset.
- **Cohort & Instrumentation Parity Check (Multi-Host Audits):**
  - Always split metrics into **Pre-Stack Vanilla**, **Transition/Bootstrap** (chats started pre-hook or running HostStack setup), and **Steady-State Post-Stack** so migration spikes do not mask steady-state `>120k` burn.
  - Flag any child subagent transcript missing `SessionStart` hook text or ledger entry (observed on Windows media-host `2026-12-23`: 3/3 child chats unlogged vs. Mac `32/32`).
  - Flag duplicate active `SKILL.md` packs between `~/.agents/skills/` and `~/.gemini/config/skills-disabled/` (catalog FM bloat).

## 5. Verification & Tooling
- Python scorer: `python3 Machine/Scripts/audit_context_efficiency.py [--days 7] [--json] [--top 5]`
- S.O.U.L sync & `OPS_ARCHIVE.md` hygiene: `python3 Machine/Souls/scripts/sync_agents.py --check && python3 Machine/Souls/scripts/log_ops.py --check`
- Sanity invariant: A single `98k` 1-call verified Tier 2 pass (`T_task=98k`, `S_1=100%`, `0` flags) MUST outscore a sliced `3 x 55k` (`165k`) multi-call sequence (`SALAMI_SLICE` + `STARVATION_LOOP`).
