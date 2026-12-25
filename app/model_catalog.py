#!/usr/bin/env python3
"""Single-source-of-truth model family catalog loader and classifier (stdlib-only)."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

SCHEMA_VERSION = "kestrel.models/1"
REQUIRED_GATE_KEYS = ("approach", "lock", "subagent_cap")


def _default_catalog_path() -> Path:
    env_path = os.environ.get("KESTREL_MODEL_CATALOG", "").strip()
    if env_path:
        return Path(env_path)
    return Path(__file__).resolve().parent / "model_catalog.json"


def _is_pos_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def load_catalog(path: Path | None = None) -> dict[str, Any]:
    """Load and strictly validate a kestrel.models/1 JSON catalog.

    Raises ValueError on missing, unreadable, malformed, or schema-invalid files.
    """
    target = Path(path) if path is not None else _default_catalog_path()
    try:
        raw_text = target.read_text(encoding="utf-8")
    except OSError as exc:
        raise ValueError(f"Cannot read model catalog {target}: {exc}") from exc

    try:
        data = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        raise ValueError(f"Invalid JSON in model catalog {target}: {exc}") from exc

    if not isinstance(data, dict):
        raise ValueError(f"Model catalog {target} must be a JSON object.")
    if data.get("schema") != SCHEMA_VERSION:
        raise ValueError(
            f"Model catalog schema must be {SCHEMA_VERSION!r}, got {data.get('schema')!r}."
        )

    gates_raw = data.get("gates")
    if not isinstance(gates_raw, dict):
        raise ValueError("Model catalog 'gates' must be an object.")
    gates: dict[str, int] = {}
    for key in REQUIRED_GATE_KEYS:
        val = gates_raw.get(key)
        if not _is_pos_int(val):
            raise ValueError(f"Model catalog gate {key!r} must be a positive integer.")
        gates[key] = int(val)
    if not (gates["approach"] < gates["lock"] <= gates["subagent_cap"]):
        raise ValueError(
            "Model catalog gates must satisfy approach < lock <= subagent_cap."
        )

    fams_raw = data.get("families")
    if not isinstance(fams_raw, list) or not fams_raw:
        raise ValueError("Model catalog 'families' must be a non-empty list.")

    seen_ids: set[str] = set()
    families: list[dict[str, Any]] = []
    for idx, entry in enumerate(fams_raw):
        if not isinstance(entry, dict):
            raise ValueError(f"Model catalog family[{idx}] must be an object.")
        fam_id = entry.get("id")
        if not isinstance(fam_id, str) or not fam_id.strip() or fam_id != fam_id.strip().upper():
            raise ValueError(f"Model catalog family[{idx}].id must be a non-empty uppercase string.")
        if fam_id in seen_ids:
            raise ValueError(f"Duplicate model catalog family id: {fam_id!r}.")
        seen_ids.add(fam_id)

        match_raw = entry.get("match")
        if not isinstance(match_raw, list) or not all(isinstance(tok, str) and tok for tok in match_raw):
            raise ValueError(f"Model catalog family {fam_id!r} 'match' must be a list of non-empty strings.")

        ctx_win = entry.get("context_window")
        if ctx_win is not None and not _is_pos_int(ctx_win):
            raise ValueError(f"Model catalog family {fam_id!r} 'context_window' must be a positive integer or null.")

        lock_val = entry.get("lock")
        if not _is_pos_int(lock_val):
            raise ValueError(f"Model catalog family {fam_id!r} 'lock' must be a positive integer.")

        fam_out: dict[str, Any] = {
            "id": fam_id,
            "match": [tok.lower() for tok in match_raw],
            "context_window": int(ctx_win) if ctx_win is not None else None,
            "lock": int(lock_val),
        }
        if isinstance(entry.get("short"), str) and entry["short"]:
            fam_out["short"] = entry["short"]
        if isinstance(entry.get("color"), str) and entry["color"]:
            fam_out["color"] = entry["color"]
        families.append(fam_out)

    last = families[-1]
    if last["id"] != "OTHER" or last["match"] != []:
        raise ValueError("Model catalog last family must be id='OTHER' with match=[].")

    return {
        "schema": SCHEMA_VERSION,
        "gates": gates,
        "families": families,
    }


CATALOG: dict[str, Any] = load_catalog()
FAMILY_IDS: tuple[str, ...] = tuple(f["id"] for f in CATALOG["families"])
_FAMILY_BY_ID: dict[str, dict[str, Any]] = {f["id"]: f for f in CATALOG["families"]}
_MATCH_RULES: tuple[tuple[str, tuple[str, ...]], ...] = tuple(
    (f["id"], tuple(f["match"])) for f in CATALOG["families"] if f["match"]
)
GATES: dict[str, int] = dict(CATALOG["gates"])
MAX_LOCK: int = max(f["lock"] for f in CATALOG["families"])


def classify(
    name: str,
    fallback: str = "OTHER",
    *,
    preserve_empty_fallback: bool = False,
) -> str:
    """Classify a model name by first case-insensitive substring match."""
    low = str(name or "").strip().lower()
    if not low:
        if preserve_empty_fallback:
            return fallback
        return fallback if fallback in _FAMILY_BY_ID else "OTHER"
    for fam_id, tokens in _MATCH_RULES:
        if any(tok in low for tok in tokens):
            return fam_id
    return "OTHER"


def lock_for(family: str, is_subagent: bool = False) -> int:
    """Return the token lock limit for a family (or subagent cap when is_subagent)."""
    if is_subagent:
        return GATES["subagent_cap"]
    fam = _FAMILY_BY_ID.get(str(family or "").strip().upper())
    if fam is not None:
        return int(fam["lock"])
    return GATES["lock"]


def window_for(family: str) -> int | None:
    """Return the advertised context window for a family, or None if unknown."""
    fam = _FAMILY_BY_ID.get(str(family or "").strip().upper())
    if fam is not None:
        return fam["context_window"]
    return None


def as_public_dict() -> dict[str, Any]:
    """Return a JSON-safe copy of the loaded model catalog for API/HTML injection."""
    return {
        "schema": CATALOG["schema"],
        "gates": dict(GATES),
        "max_lock": MAX_LOCK,
        "families": [
            {
                **{k: v for k, v in fam.items() if k != "match"},
                "match": list(fam["match"]),
            }
            for fam in CATALOG["families"]
        ],
    }
