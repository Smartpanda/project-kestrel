"""Shared pure policy gates and transcript telemetry libraries.

Acyclic 2-layer contract:
- policy_gates: base stdlib-only module (ZERO imports from transcript_telemetry).
- transcript_telemetry: may import from policy_gates only.

Submodules remain lazy here so callers importing hooks.lib.policy_gates do not
eagerly load transcript_telemetry.
"""

__all__ = ["policy_gates", "transcript_telemetry"]
