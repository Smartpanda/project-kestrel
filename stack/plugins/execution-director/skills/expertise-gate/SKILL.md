---
name: expertise-gate
description: >-
  Stop-gate and diagnostic recovery protocol anchored on the principle "Enthusiasm is a poor substitute for expertise." Activate IMMEDIATELY when 2 consecutive commands/tests fail, before a 3rd edit cycle to the same file, when tempted to guess an unfamiliar API/CLI flag/config schema, when tempted to patch a symptom (sleep, silent catch, force flag, type-cast), or when scope starts creeping beyond the user's request.
---

# Expertise Over Enthusiasm — Stop-Gate & Recovery Protocol

> **"Enthusiasm is a poor substitute for expertise."**
> High token velocity in the wrong direction is negative progress. When a mental model fails, stop mutating files and upgrade your ground truth.

## 1. The Four Tripwires (When to Halt Immediately)

1. **The 2-Strike Thrash Loop:**
   - 2 consecutive failed build/test/CLI commands, OR 2 failed `edit_file` -> verify cycles on the same file.
   - *Diagnosis:* Two failed hypotheses prove a missing mental model, not a syntax typo.
2. **Guessing Over Lookup:**
   - Writing CLI flags, SDK methods, CSS properties, or config keys from training-weight memory when an authoritative source exists.
   - *Diagnosis:* Never guess what you can inspect in <10 seconds.
3. **Symptom-Patching:**
   - Adding `sleep()` / `setTimeout()`, empty `try/catch` blocks, `@ts-ignore` / `any`, `--force` / `--no-verify`, or fallback defaults to silence an error you cannot explain from first principles.
   - *Diagnosis:* Hiding a failure signature destroys observability and compounds debt.
4. **Enthusiastic Scope Creep:**
   - Refactoring untouched neighbor functions, inventing multi-layer helper abstractions for a one-off task, or changing schemas/templates nobody asked to touch.
   - *Diagnosis:* Unrequested changes multiply regression surface area.

---

## 2. Mandatory 4-Step Recovery Protocol

When any tripwire fires (or the `expertise-circuit-breaker` hook warns you), execute these steps **in order** before making another `edit_file` or `write_file` call:

### Step 1: Freeze Mutations & Confess the Gap
Write a 3-bullet internal or visible checkpoint:
- **Proven Facts:** What did the exact error output, stack trace, or state inspection actually confirm?
- **Falsified Assumption:** Which assumption in your previous attempt was proven false?
- **Missing Expertise:** What specific contract, schema, lifecycle rule, or state transition do you not yet know?

### Step 2: Switch from Mutation to Ground-Truth Lookup
Consult the authoritative source for the missing fact instead of guessing:

| Domain | Mandatory Ground-Truth Action |
| :--- | :--- |
| **CLI / System Tools** | Run `<binary> --help` or inspect `man` / version output before inventing flags, and pass explicit project `--path` flags on headless CLI/Godot/tool invocations (never assume CWD). |
| **Web / HTML / CSS / DOM** | Activate `modern-web-guidance` skill first. |
| **Google Cloud / Firebase / Gemini** | Query `retrieving-developer-knowledge` or `gemini-api-docs` MCP tools (`gemini_search_docs`). |
| **Antigravity Customizations** | Read `agy-customizations` docs (`rules.md`, `skills.md`, `hooks.md`, `plugins.md`). |
| **Local Codebase / Monoliths** | Use targeted `rg` + bounded `StartLine`–`EndLine` slices over broad repo scans (or dispatch `research` for `>2`-file monoliths) to trace exact callers, types, and invariants (`file:start-end`). |

### Step 3: Isolate or Escalate
- **Minimal Repro (`task-runner`):** If a bug or performance issue is tangled in a large file, dispatch `task-runner` to reproduce the exact input/output in a 20-line script inside `scratch/` before touching production files.
- **Model / Planning Escalation:**
  - **`/plan`:** When ground-truth lookup shows a `>2`-file structural redesign, stop and enter/recommend `/plan` with a `<25k` scout handoff.
  - **`/boost`:** When competing hypotheses or subtle cross-layer invariants remain after lookup, escalate to `/boost` for multi-perspective deep reasoning.
  - **Ask-First `/swarm`:** When recovery needs an independent verifier alongside an implementer across `3+` coupled tracks, propose `/swarm` first and spawn only after user confirmation.
  - If the conversation trajectory exceeds ~25 steps of debugging noise, emit a **New Chat Handoff Block** (Goal, Falsified Approaches, Exact `file:line` Targets, Verification Command) so implementation resumes in a clean context window.

### Step 4: Ask the Owner with Concrete Tradeoffs
If ground-truth lookup reveals a genuine product, design, or environment ambiguity:
- Stop immediately.
- Present **what failed**, **why**, and **2–3 concrete options** (with a `(Recommended)` choice) instead of guessing what the owner wants.

### Post-Recovery Capture
After resolving a 2-strike trap or user correction from ground truth, record `<=1` verified FIFO entry via `log_ops.py` and recommend `/learn` if the lesson should persist as a native AGY rule or skill.
