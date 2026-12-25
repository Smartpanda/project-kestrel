---
name: codebase-health
description: >-
  Enforces anti-fragile software engineering, behavioral testing over shallow coverage,
  readable architecture, and high-signal observability. Activate when writing or refactoring
  production code, designing failure-boundary tests, auditing accidental complexity, or
  running Rule-of-Three Phase 2 hardening.
---

# Codebase Health & Anti-Fragile Engineering

## @L0 Contract
- **Triggers:** `refactor|failure-test|phase-2|audit`
- **+Invariants:** `Test failure bounds (2AM rule); direct code; explicit timeouts`
- **!Anti-Patterns:** `Shallow mock tests; premature wrappers; silent catches`
- **Refs:** `none`

Establishes engineering discipline to prevent AI-generated software fragility and cognitive overload.

## 1. Deep Behavioral & Adversarial Testing
- **Ban Shallow Tests:** Never write trivial tests that mirror implementations or mock every dependency.
- **Test Real Failure Boundaries:** Corrupt inputs, timeouts, socket disconnects, locks, and race conditions.
- **The 2 AM Incident Rule:** If a production outage occurs, would this test suite fail loudly and pinpoint the exact issue?

## 2. Directness & Human Comprehension
- **Pragmatic DRY:** Duplication is far cheaper than the wrong abstraction. Avoid multi-layer helper wrappers when a direct 25-line procedural function solves the problem.
- **Domain Naming:** Use exact, unambiguous domain terminology (e.g. `reconcileSubscriptionBillingState`, not `processData`).
- **Human Ergonomics:** Write code for the engineer debugging without AI assistance under pressure.

## 3. Observability & Bound Handlers
- **No Silent Swallows:** Never catch an error to print `"An error occurred"` or return `null` without context. Include parameters, identifiers, and recovery hints.
- **Defensive Boundaries:** Enforce explicit timeouts and retry backoffs on all network or async calls.

### Godot 4 GPU Render & Pool Verification
- **Benchmark Non-Headless on GPU:** Measure render regressions with `VSYNC_DISABLED`, `--gpu-index 0`, and `>=1.15s` warmup past `Main::iteration` 1s `process_max` latches; `--headless` masks `>16.67ms` `max_physics_steps_per_frame=8` catch-up spirals and Maxwell `P0 -> P5/P8` downclocking.
- **In-Tree Object Pools:** Park pooled nodes under in-tree `PROCESS_MODE_DISABLED` pool roots instead of `remove_child`, avoiding `OBJECT_ORPHAN_NODE_COUNT` inflation.
- **Safe Metadata Guards:** Check `has_meta(k)` before reading instead of calling `Object::get_meta(k, null)`, which triggers C++ `ERR_FAIL_V_MSG`.

## 4. Pre-Flight Checklist
Before declaring a milestone complete, verify:
1. [ ] **Clarity:** Can a human engineer read and understand this top-to-bottom?
2. [ ] **Adversarial Tests:** Are edge cases and failure paths challenged?
3. [ ] **Simplicity:** Is every added abstraction strictly necessary today?
4. [ ] **Observability:** Will logs immediately diagnose production failures?
