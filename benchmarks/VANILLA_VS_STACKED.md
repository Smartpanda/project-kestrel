# Vanilla vs. Stacked Agentic Execution: Context & Token Efficiency Benchmark

## 1. Executive Summary & Headline Cohort Comparison

Comparing unguarded ("vanilla") multi-turn agentic sessions against the `project-kestrel` hook-and-skill stack (`execution-director`, `expertise-gate`, `flight-tracker`, and tiered subagent delegation) across longitudinal workstation and laptop logs demonstrates a decisive shift from runaway context bloat toward bounded, single-pass task flights.

From the **7-day pre-stack baseline** ([`vanilla_pre_stack_7d.json`](vanilla_pre_stack_7d.json): `80` sessions, `11,601` calls, `1.41B` billed input tokens, Grade `D / 40`) to the **7-day post-FT-v1 stack** ([`stacked_post_v1_7d.json`](stacked_post_v1_7d.json): `831` sessions, `10,543` calls, `683.3M` tokens, Grade `B / 80`), total billed tokens fell **-51.4%**, mean tokens per call fell **-46.6%** (`121,309 -> 64,806`), tokens spent above `120k` context fell **-88.3%** (`978.6M -> 114.4M`), and high-cost reasoning calls inside bloated context (`>60k`) dropped **-84.0%** (`886 -> 142`). Following the `2026-12-04` Hydrogen inline lock calibration and `2026-12-12` Flight Tracker v2 outcome-based rubric, both active hosts (`workstation-linux` and `laptop-macos-m5`) hold **Grade `A`** steady-state efficiency ([`flight_summary_steady_state.json`](flight_summary_steady_state.json)).

### Headline Cohort Progression

| Cohort / Snapshot | Date Window | Host | Sessions / Flights | Calls | Total Tokens | Mean Tok / Call | Lean (`<=80k`) | Bloat (`>120k`) | Tokens `>120k` | High-Cost Bloat | Grade / Score |
| :--- | :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | :--- |
| **Vanilla Pre-Stack (7d)** | `2026-11-03 -> 2026-11-10` | `workstation-linux` | `80` sess | `11,601` | `1.41B` (`1,407,306,255`) | `121,309` | `33.9%` | `46.1%` (`5,350` calls) | `978.6M` | `886` | `D` / `40` |
| **Post-FT-v1 Stack (7d)** | `2026-11-24 -> 2026-12-01` | `workstation-linux` | `831` sess | `10,543` | `683.3M` (`683,253,313`) | `64,806` (`-46.6%`) | `74.0%` (`+40.1 pp`) | `6.0%` (`-40.1 pp`) | `114.4M` (`-88.3%`) | `142` (`-84.0%`) | `B` / `80` (`+40`) |
| **Hydrogen Lock Audit (7d)** | `2026-11-27 -> 2026-12-04` | `workstation-linux` | `468` sess | `6,399` | `386.8M` | `60,447` (`-50.2%`) | `77.1%` (`+43.2 pp`) | `3.8%` (`240` calls) | `34.4M` (`-96.5%`) | `131` (`-85.2%`) | `B` / `83` (`+43`) |
| **v2 Steady State (14d)** | `2026-12-11 -> 2026-12-25` | `workstation-linux` | `1,232` flights | — | med `T_task` `65,850` | — | — | `5.0%` calls | — | `S_1` `81.0%` | `A` / `95.2` (v2) |
| **v2 Steady State (14d)** | `2026-12-22 -> 2026-12-25` | `laptop-macos-m5` | `130` post-hook (`181` total) | — | med `T_task` `59,196` (`57,651` all) | — | — | `0.9%` post-hook (`12.4%` all) | — | `S_1` `80.8%` (`75.1%` all) | `A` / `95.4` (`93.6` all) |

*Note: All deltas in rows 2–3 are measured against the `2026-11-10` Vanilla Pre-Stack 7-day baseline. Rows 4–5 report the v2 outcome-based `task_flight` composite rubric (`40/30/20/10`), not the deprecated v1 call-distribution score.*

### Call-Depth Bucket Shift (Vanilla vs. Post-FT-v1, 7-Day)

| Context Bucket | Vanilla Calls (`n=11,601`) | Vanilla Share | FT v1 Calls (`n=10,543`) | FT v1 Share | Shift |
| :--- | ---: | ---: | ---: | ---: | ---: |
| `<40k` | `1,277` | `11.0%` | `3,448` | `32.7%` | `+21.7 pp` |
| `40k–80k` | `2,655` | `22.9%` | `4,357` | `41.3%` | `+18.4 pp` |
| `80k–120k` | `2,319` | `20.0%` | `2,104` | `20.0%` | `0.0 pp` |
| `>120k` | `5,350` | `46.1%` | `634` | `6.0%` | `-40.1 pp` (`-87.0%` rel) |

Tokens billed above `80k` fell from `1,211,381,034` (`1.21B`) to `320,805,845` (`320.8M`, **-73.5%**), and by the `2026-12-04` Hydrogen Lock audit dropped further to `153.3M` (**-87.3%** vs. vanilla). Mean tokens per session fell from `17,591,328` (`80` monolithic sessions, top peak `392,396` ctx) to `822,206` (`831` scoped sessions, **-95.3%**).

On `laptop-macos-m5`, the `2026-12-22 -> 2026-12-25` bootstrap ledger also captures a stark local cohort split (`pre_hook_vanilla` `n=2` vs. `post_hook_steady_state` `n=130`, with `transition` `n=49`): median `T_task` dropped from `2,665,982` to `59,196` (**-97.8%**), `calls_gt_120k_pct` from `66.2%` to `0.9%` (**-65.3 pp**), `S_1` from `0.0%` to `80.8%`, and mean v2 score from `42.0` to `95.4` (`+53.4` pts). See Section 5 for sample-size caveats on `n=2`.

### Active Host Steady-State Ledger Rollup (`2026-12-25`)

| Host Label | Ledger First Timestamp | Total Records | Corrupt / Errors | `v2` Flag Counts (`STARVATION_LOOP` / `SALAMI_SLICE` / `SHUTTLE_TAX` / `THRUST_HOARDING`) | Shards |
| :--- | :--- | ---: | ---: | :--- | :--- |
| `workstation-linux` | `2026-10-16T20:29:16Z` | `4,720` | `0` / `0` | `53` / `5` / `0` / `0` | `2026-10`, `2026-11` |
| `laptop-macos-m5` | `2026-12-22T21:21:20Z` | `184` | `0` / `0` | `15` / `2` / `0` / `0` | none |

---

## 2. 30-Day Longitudinal Era Analysis (`E1`–`E4`)

The 31-day dataset [`telemetry_30d_eras.json`](telemetry_30d_eras.json) (`2026-11-16` through `2026-12-16`, TZ `America/Los_Angeles`) covers **`2,625` total flights** (`281` main flights, `2,344` subagent flights), **`35,445` LLM calls**, **`2.28B` total tokens (`2,283.2M`)**, and **`401.36M` fresh (uncached) tokens** (`84.8%` overall KV-cache hit rate). Four protocol milestones partition the timeline into eras `E1`–`E4`:

- **`2026-11-23` (`FT v1`):** Flight Tracker tandem initialization.
- **`2026-12-04` (`120k H2`):** Main orchestrator inline lock raised to `120,000` tokens for Hydrogen models while preserving `85,000` tokens for non-Hydrogen orchestrators (`Carbon`, `Argon`, `Opus`, `Sonnet`, unspecified).
- **`2026-12-12` (`FT v2`):** Flight Tracker v2 outcome-based rubric replaces `lean_call_rate` (`<=80k`/call) as primary grading metric.
- **`2026-12-15` (`COBRA`):** Global `AGENTS.md` Anti-Cobra synchronization eliminating premature subagent splitting ("salami-slicing").

### Era-by-Era Telemetry (`telemetry_30d_eras.json`)

| Era | Label | Dates | Main / Sub (`Total`) | Sub / Main | Burn / Main Flight | Med Main Peak | Sess `>120k` | H2 Call Share | Cache Hit | Cold-Start Share | `v2` Score | `S_1` Clean | Cobra Flag % |
| :--- | :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **E1** | Pre-Lock Baseline | `11-16 -> 12-03` | `143 / 1,526` (`1,669`) | `10.67` | `9,575.2k` | `90.7k` | `8.5%` | `25.8%` | `83.3%` | `1.8%` | `95.3` | `78.6%` | `5.8%` |
| **E2** | v1 Locks & Tandem | `12-04 -> 12-11` | `90 / 508` (`598`) | `5.64` | `6,401.0k` | `97.8k` | `16.1%` | `44.3%` | `87.6%` | `1.6%` | `94.5` | `72.1%` | `3.5%` |
| **E3** | FT v2 Rollout | `12-12 -> 12-14` | `27 / 160` (`187`) | `5.93` | `6,725.4k` | `95.7k` | `8.0%` | `74.9%` | `87.3%` | `1.9%` | `97.1` | `86.1%` | `2.1%` |
| **E4** | v2 + Anti-Cobra | `12-15 -> 12-16` | `21 / 150` (`171`) | `7.14` | `7,441.8k` | `106.4k` | `6.4%` | `74.9%` | `85.2%` | `2.0%` | `96.7` | `88.3%` | `1.2%` |

**E1 -> E4 structural shifts:** Cobra flag rate fell **-79.3%** (`5.8% -> 1.2%`), `S_1` single-pass clean rate rose **+9.7 pp** (`78.6% -> 88.3%`), burn per main flight dropped **-22.3%** (`9,575.2k -> 7,441.8k`), sessions exceeding `120k` dropped **-24.7% rel** (`8.5% -> 6.4%`), subagents spawned per main flight tightened **-33.1%** (`10.67 -> 7.14`), and Hydrogen call share expanded from `25.8%` to `74.9%` (**+49.1 pp**).

### `pre_v2` vs. `post_v2` Aggregate Comparison

| Metric | `pre_v2` (`n=2,267` flights, `30,226` calls) | `post_v2` (`n=358` flights, `5,219` calls) | Delta |
| :--- | ---: | ---: | ---: |
| `v2_score_avg` | `95.1` | `96.9` | `+1.8` pts (`+1.9%`) |
| `s1_clean_pct` | `76.9%` | `87.2%` | `+10.3 pp` (`+13.4%` rel) |
| `cobra_flag_pct` | `5.2%` | `1.7%` | `-3.5 pp` (`-67.3%` rel) |
| `burn_per_main_flight_k` | `8,349.1k` | `7,038.8k` | `-1,310.3k` (`-15.7%`) |
| `subagents_per_main` | `8.73` | `6.46` | `-2.27` (`-26.0%`) |
| `waste_over_120k_pct` | `16.8%` | `13.7%` | `-3.1 pp` (`-18.5%` rel) |
| `sess_over_120k_pct` | `10.5%` | `7.3%` | `-3.2 pp` (`-30.5%` rel) |
| `hydrogen_call_share_pct` | `31.2%` | `74.9%` | `+43.7 pp` (`+140.1%` rel) |
| `cache_hit_pct` | `84.6%` | `86.3%` | `+1.7 pp` |
| `cold_start_share_pct` | `1.8%` | `2.0%` | `+0.2 pp` (negligible overhead) |

Notice an instructive Goodhart's Law effect: `lean_call_80k_pct` slightly *decreased* (`73.9% -> 71.8%`) and `med_main_peak_k` moved up (`91.9k -> 101.2k`) under `post_v2`, while **total burn per main flight dropped -15.7%**, `S_1` jumped **+10.3 pp**, and Cobra flags dropped **-67.3%**. That is the exact intended outcome of replacing per-call `<=80k` grading with `task_flight` outcome grading.

### Anti-Cobra v2 Rubric & Synthetic Sanity Check

Under v1, rewarding `lean_call_rate <= 80k` incentivized agents to chop a single `98k` edit/verify loop into three `55k` cold-start subagents—lowering per-call context while *increasing* total billed tokens and latency. Flight Tracker v2 (`2026-12-12`) demotes `lean_call_rate` to a diagnostic footnote, enforces `85k` standard / `120k` inline Hydrogen hard circuit breakers, grades completed `task_flight` units on a `40 / 30 / 20 / 10 = 100` composite rubric (`A/B/C/D`), tracks `Delta_G` glide-path states (`CRUISE`, `CONSERVE` at `10%` floor, `AFTERBURNER`), and flags four Anti-Cobra failure modes: `STARVATION_LOOP`, `SALAMI_SLICE`, `SHUTTLE_TAX`, and `THRUST_HOARDING`.

Deterministic Tier 2 verification (from the `2026-12-12` validation audit):

- **Single-pass `1 x 98k` verified `task_flight`:** **`100.0 / 100` (Grade `A`)**, `S_1 = True`, `flags = []`.
- **Salami-sliced `3 x 55k` (`165k` total) sequence:** **`48.0 / 100` (Grade `D`)**, `S_1 = False`, `flags = ['STARVATION_LOOP', 'SALAMI_SLICE']`.
- Invariant `score([98k]) > score([55k, 55k, 55k])` verified across Tiers 1, 2, and 3.

---

## 3. Subagent `110k` Hard-Cap & Depth-2 Isolation (`2026-12-18`)

The 1-day 3-tier hierarchy audit (`--days 1`, `138` sessions, `137.4M` tokens, `2,008` calls, `70.5%` lean) tested strict delegation boundaries after the v4.0.0 3-tier rollout (`Carbon -> Neon -> Helium`):

| Hierarchy Invariant | Observed Count | Status |
| :--- | ---: | :--- |
| `depth_gt2_violations` (`max_observed_depth = 2`) | `0` | PASS |
| `helium_nested_subagent_violations` | `0` | PASS |
| `neon_to_neon_or_carbon_violations` | `0` | PASS |
| `verified_3tier_chains` (`carbon_rooted = 1`) | `1` | PASS |
| `subagent_over_110k_violations` (pre-patch raw count) | `11` | Hardened (see split below) |

### Root-Cause Split of the 11 `>110k` Events

- **10 / 11 (pre-v4.0.0 `hydrogen-*` loops):** Occurred prior to the `2026-12-18T21:38Z` rollout with `0` circuit-breaker mentions in transcript; `7` of `10` read images (`img_refs = 1..33`, max `33` refs at `114,554` ctx; highest peak `136,994` ctx). One record (`116,798` ctx, `0` DB calls, `50` transcript lines) fell just outside the SQLite 24h mtime cutoff and was recovered solely via parent transcript BFS.
- **1 / 11 (post-v4.0.0 `gemini-helium` research leaf):** Triggered `cb_hits = 4` inside `31` transcript lines, confirming `PreToolUse` hooks fire even under `inheritCustomizations: false`. Because `PreToolUse` inspects context *before* tool output returns, a large read batch dispatched at `109,959` overshot to `112,764` in one terminal turn.

### Hardening & Signal Separation Implemented (`2026-12-18`)

1. Lowered the subagent image `read_file` guard from `80,000` to `50,000` tokens (`ctx >= 50_000`), matching Main.
2. Added a `90k–109k` warming pre-cap on subagents: `<=150L` bounded non-skill/non-scratch `read_file` slices, `<2` repeat reads, and `<=1` parallel read/command call per turn (state-reset on compaction/`PreInvocation`/`Stop`).
3. Split audit reporting into **`subagent_over_110k_violations = 9`** (true loop/pre-v4 breaches) vs. **`subagent_terminal_110k_overshoots = 2`** (single-turn return overshoot past `110k`), while keeping `compliant` gated on `subagent_over_110k_violations == 0`.

---

## 4. Real-World Build Case Study: `0 -> Playable` 3D Eco-Sim (`26m 27s`)

A complete greenfield 20Hz RTS/FPS vertical slice (`34` files: `21` text / `+6,446` LOC + `13` PNG binaries, `14/14` tests PASS, GPU `--quit-after 3` exit `0`) was audited end-to-end excluding the post-build audit prompt (`1` Carbon call, `139,207` tokens).

| Tier | Calls | Input Tok | Cached Tok | Cache % | Output Tok (Thought / Vis) | Total `T_task` | Share | Peak Ctx |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **Planner** (`gemini-4-carbon-high`) | `8` | `412,890` | `314,968` | `76.3%` | `61,154` (`45,846 / 15,308`) | `474,044` | `10.7%` | `78,403` |
| **Main Orchestrator** (`gemini-helium-high`) | `16` | `1,605,510` | `1,409,173` | `87.8%` | `53,306` (`9,534 / 43,772`) | `1,658,816` | `37.6%` | `115,033` |
| **6 Isolated Leaves** (`task-runner`, Helium) | `68` | `2,168,612` | `1,785,462` | `82.3%` | `110,752` (`30,075 / 80,677`) | `2,279,364` | `51.7%` | `68,026` max (`266,552` sum) |
| **Build Total (`0 -> Playable`)** | **`92`** | **`4,187,012`** | **`3,509,603`** | **`83.8%`** | **`225,212` (`85,455 / 139,757`)** | **`4,412,224`** | **`100.0%`** | **`115,033`** |

Key architectural levers measured in the forensic trace:

- **Wall-clock decomposition:** `1,587.0s` (`26m 27s`) total = `1,318.0s` (`21m 58s`) active execution + `269.0s` (`4m 29s`) human deliberation across 4 gaps (dominated by `184s` design Q&A).
- **`/compact` reset leverage:** A single manual `/compact` pre-execution dropped Main context from `78,403 -> 38,128` (**-40,275 tokens / -51.4%**).
- **Subagent leaf isolation:** **`51.7%` of all tokens (`2.28M`) and `73.9%` of calls (`68 / 92`)** executed inside 6 fresh `task-runner` leaves (`18,288` to `68,026` peak ctx), keeping `266,552` summed peak context completely off Main.
- **Parallel wave speedup:** Fanning out Waves 2–4 concurrently (rendering/PNG assets `151.9s`, RTS camera/UI `137.4s`, FPS body/visor `139.1s`) compressed **`428.43s` sequential work into `151.00s` wall-clock (`2.84x` speedup, `277.43s` saved)**.
- **KV-cache efficiency:** Stable prompt prefixes plus sequential leaf turns held uncached input to `677,409` tokens (`16.2%` of total input).

---

## 5. Methodology, Data Provenance & Sample-Size Caveats

- **Primary statistical anchors:** Structural claims in this report rely on large-sample operational datasets:
  - [`vanilla_pre_stack_7d.json`](vanilla_pre_stack_7d.json): `n = 80` sessions / `11,601` calls (`2026-11-03 -> 2026-11-10`, pre-stack baseline).
  - [`stacked_post_v1_7d.json`](stacked_post_v1_7d.json): `n = 831` sessions / `10,543` calls (`2026-11-24 -> 2026-12-01`, post-FT-v1).
  - [`telemetry_30d_eras.json`](telemetry_30d_eras.json): `n = 2,625` flights (`281` main, `2,344` subagent) / `35,445` calls (`2026-11-16 -> 2026-12-16`).
  - [`flight_summary_steady_state.json`](flight_summary_steady_state.json): `n = 1,232` steady-state flights on `workstation-linux` (`4,720` total ledger lines, rolling ledger began `2026-10-16T20:29:16Z`) and `n = 181` flights on `laptop-macos-m5` (`184` total ledger lines, begun `2026-12-22T21:21:20Z`).
- **Explicit sample-size caveats:**
  1. **`laptop-macos-m5` `pre_hook_vanilla` (`n = 2`):** The `2.67M -> 59.2k` median `T_task` drop (`-97.8%`) and `42.0 -> 95.4` score shift on `laptop-macos-m5` are **bootstrap contrast only** (too small for standalone statistical inference). Use `vanilla_pre_stack_7d.json` (`n = 80 / 11,601 calls`) for headline pre-stack claims.
  2. **`workstation-linux` rolling ledger window:** Because the structured JSONL ledger began on `2026-10-16` with hooks already active, `workstation-linux` reports **`0` rows** in `pre_hook_vanilla` and `transition`. Pre-stack comparisons are sourced from the raw SQLite session transcript audits (`vanilla_pre_stack_7d.json`).
  3. **Era `E3`/`E4` counts:** Post-v2 eras contain `n = 187` (`E3`, 3 days) and `n = 171` (`E4`, 2 days) flights—meaningfully powered for `cobra_flag_pct` and `S_1` trends, though shorter windows than `E1` (`18` days, `1,669` flights).
  4. **Metric comparability:** `v1` grades (`D / 40 -> B / 80 -> B / 83`) score call-context distribution (`lean_call_rate <= 80k`), whereas `v2` grades (`A / 95.2`, `A / 95.4`) score `task_flight` outcomes (`40/30/20/10` with Anti-Cobra penalties). They are not directly subtracted from each other.
  5. **Sanitization contract:** All session UUIDs, local filesystem paths, personal/project titles, and internal host identifiers were stripped or replaced with generic labels (`session-001..010`, `workstation-linux`, `laptop-macos-m5`, `~/.gemini/config/plugins/execution-director/data/context_calibration_ledger.jsonl`) while preserving every quantitative metric, timestamp, and model identifier verbatim.

---

## 6. Reproducible Self-Audit CLI & License

Reproduce 7-day context audits and 3-tier hierarchy diagnostics locally with the bundled auditor script ([`audit_context_efficiency.py`](audit_context_efficiency.py)):

```bash
# View CLI options
python3 benchmarks/audit_context_efficiency.py --help

# Run a 7-day efficiency and Anti-Cobra / hierarchy diagnostic audit
python3 benchmarks/audit_context_efficiency.py --days 7 --diagnostics

# Emit machine-readable JSON for trending or CI gates
python3 benchmarks/audit_context_efficiency.py --days 7 --json
```

**Dataset & Script Inventory:**
- [`audit_context_efficiency.py`](audit_context_efficiency.py) — v2 context & 3-tier hierarchy auditor (`1,099` lines).
- [`vanilla_pre_stack_7d.json`](vanilla_pre_stack_7d.json) — Sanitized 7-day pre-stack baseline (`2026-11-10`).
- [`stacked_post_v1_7d.json`](stacked_post_v1_7d.json) — Sanitized 7-day post-FT-v1 audit (`2026-12-01`).
- [`telemetry_30d_eras.json`](telemetry_30d_eras.json) — Sanitized 31-day era rollup (`E1`–`E4`, `2026-11-16 -> 2026-12-16`).
- [`flight_summary_steady_state.json`](flight_summary_steady_state.json) — Dual-host v2 steady-state summary (`2026-12-25`).

**Credits & License:** Published as part of **`project-kestrel`** under the **MIT License**.
