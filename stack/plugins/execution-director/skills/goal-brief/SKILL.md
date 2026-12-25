---
name: goal-brief
description: Converts raw voice-to-text rambles or 3+ step build requests into a locked 7-Part Autonomous Brief with a mandatory Pre-Build Plan Check before unattended execution. Activate when receiving voice-dictated rambles, `/goal` prompts, or multi-step autonomous build, migration, or verification requests.
---

# Goal Brief — 7-Part Autonomous Execution Contract

## @L0 Contract
- **Triggers:** `voice-ramble|goal|3+-step-build`
- **+Invariants:** `1 recon->7-Part Brief (<=25L); Pre-Build Check; 3x batched verify`
- **!Anti-Patterns:** `Shell loops pre-brief; editing Human-Notes/; --force/sleep`
- **Refs:** `none`

Turn unstructured voice-to-text rambles or `3+`-step build requests into a deterministic contract before burning tokens or mutating files.

## Mandatory Pre-Build Plan Check
1. **Synthesize First:** Do not run exploratory shell loops or edit files directly from an ambiguous ramble. Perform at most **one** batched read-only recon call if needed to verify paths, then emit the **7-Part Autonomous Brief** (`<=25` lines).
2. **Confirm Before Unattended Execution:** Pause for a one-turn **Pre-Build Plan Check** (`Proceed` or scope tweak) whenever requirements, destructive edges, or target paths were inferred. If `/goal` is invoked with explicit acceptance criteria and safe boundaries already locked, print the 7-part brief at the top of the run and execute immediately.

## The 7-Part Autonomous Brief

1. **Deliverable & Metric:** Exact artifact(s), end-to-end behavior, and quantitative pass/fail command or exit-code threshold.
2. **Quality Bar & Reference:** Concrete codebase exemplar (`path:line`) plus active craft invariants (`codebase-health` "2 AM Rule", `ground-floor-design` when UI/visual).
3. **Pinned Tools & Routing:** Default to `Gemini 4 Hydrogen (Medium)` single-pass inline execution (avoiding speculative multi-worker fan-outs), deterministic local CLIs (`PATH="$PATH:/opt/homebrew/bin:/home/linuxbrew/.linuxbrew/bin:$HOME/.local/bin"`: `rg`, `fd`, `jq`, `yq`, `yt-dlp`), `Machine/Scripts/` helpers, preserve a **daily Gemini automation quota buffer**, reserve **Claude (`Opus 5.5` / `Sonnet 5.5`)** strictly for heavy architecture/cross-repo planning, and route any needed subagents to `flash` / `gemini-2.5-flash-lite` over blind `inherit`.
4. **Creative Freedom vs. Hard Boundaries:** Decisions owned autonomously vs. untouchable walls (`Human-Notes/` strictly read-only, `home.lab` `1.4-dev`-only / prod deploy freeze, zero neighbor refactoring, no `--force`/sleep/silent-catch patches).
5. **3x Batched Self-Check:** Single compound verification command (zero `inline_cmd_loop`) passing explicit project `--path` flags on headless tool/Godot checks and using targeted `file:line` reads over broad repo scans, asserting:
   - **Check 1 (Build/Syntax):** Clean parse, typecheck, or script `--check`.
   - **Check 2 (Behavior/Parity):** Functional assertions, edge boundaries, and mirror byte-parity (`cmp -s`).
   - **Check 3 (Hygiene/Scope):** Untouched neighbor repos (`git status -sb` / SHA-256) and token/size caps.
6. **Delivery Path & Fact Pointers:** Exact output path(s) in `Machine/` or target repo, honoring *"Point to facts; never copy them"* — link canonical `home.lab` (`CURRENT_STATE.md`, `RELEASE_WORKFLOW.md`) or `Machine/` sources instead of duplicating drifting values.
7. **Autonomous Execution Envelope:** Single-pass Hydrogen inline execution (`<=120k` Hydrogen Main lock / `85k` standard lock; atomic `<=12`-call `<65k` subagents only when warranted, `600–900s` `schedule` watchdog, `NotificationTimeoutSeconds: 60–180`), 2-Strike `expertise-gate` halt, and post-session upstream `SKILL.md` + `OPS_LOG.md` write-back for any solved tripwire.
