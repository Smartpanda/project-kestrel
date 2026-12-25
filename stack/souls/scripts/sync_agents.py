#!/usr/bin/env python3
"""Sync and validate portable S.O.U.L definitions into Antigravity agent wrappers."""

from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import os
import re
import subprocess
import sys
import tarfile
from dataclasses import dataclass
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from log_ops import validate_ops_log  # noqa: E402


def _to_posix(path_obj: str | Path) -> str:
    return str(path_obj).replace("\\", "/")


def _is_link(p: Path) -> bool:
    return p.is_symlink() or (hasattr(p, "is_junction") and p.is_junction())


def _remove_link(p: Path) -> None:
    if hasattr(p, "is_junction") and p.is_junction() and not p.is_symlink():
        os.rmdir(p)
    else:
        p.unlink()


def _create_link(link_path: Path, target_path: Path) -> None:
    try:
        link_path.symlink_to(target_path, target_is_directory=target_path.is_dir())
    except OSError:
        if os.name == "nt" and target_path.is_dir():
            subprocess.run(
                ["cmd", "/c", "mklink", "/J", str(link_path), str(target_path)],
                check=True,
                capture_output=True,
                text=True,
                encoding="utf-8",
            )
        else:
            raise


def _describe_link_target(p: Path) -> str:
    try:
        return os.readlink(p)
    except OSError:
        return str(p.resolve())


def _normalize_home_prefix(path: Path) -> Path:
    raw = str(path)
    for src, dst in (("/var/home/", "/home/"), ("/private/Users/", "/Users/")):
        if raw.startswith(src):
            cand = Path(dst + raw[len(src) :])
            if cand.exists():
                return cand
    return path


def _load_host_stack_env() -> dict[str, object]:
    raw_env_path = os.environ.get("AGY_HOST_STACK_ENV", "").strip()
    env_path = (
        Path(os.path.abspath(os.path.expanduser(raw_env_path)))
        if raw_env_path
        else Path(os.path.abspath(os.path.expanduser("~/.gemini/config/host_stack_env.json")))
    )
    if not env_path.is_file():
        return {}
    try:
        data = json.loads(env_path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _detect_vault_and_souls() -> tuple[Path, Path]:
    env_vault = (os.environ.get("KESTREL_VAULT_DIR", "").strip() or os.environ.get("AGY_VAULT_ROOT", "").strip())
    env_souls = os.environ.get("AGY_SOULS_DIR", "").strip()
    if env_vault:
        vault_root = Path(os.path.abspath(os.path.expanduser(env_vault)))
        souls_dir = (
            Path(os.path.abspath(os.path.expanduser(env_souls)))
            if env_souls
            else vault_root / "Machine" / "Souls"
        )
        if not souls_dir.is_dir():
            raise FileNotFoundError(
                f"KESTREL_VAULT_DIR/AGY_VAULT_ROOT={env_vault!r} is set, but souls directory does not exist: {souls_dir}"
            )
        return vault_root, souls_dir

    host_env = _load_host_stack_env()
    hs_vault = host_env.get("vault_root")
    hs_souls = host_env.get("souls_dir")
    if isinstance(hs_vault, str) and hs_vault.strip():
        vault_root = Path(os.path.abspath(os.path.expanduser(hs_vault.strip())))
        souls_dir = (
            Path(os.path.abspath(os.path.expanduser(env_souls)))
            if env_souls
            else Path(os.path.abspath(os.path.expanduser(hs_souls.strip())))
            if isinstance(hs_souls, str) and hs_souls.strip()
            else vault_root / "Machine" / "Souls"
        )
        if souls_dir.is_dir():
            return vault_root, souls_dir

    script_souls = Path(os.path.abspath(__file__)).parents[1]
    if not (script_souls / "REGISTRY.yaml").is_file():
        script_souls = Path(__file__).resolve().parents[1]
    if (script_souls / "REGISTRY.yaml").is_file():
        script_souls = _normalize_home_prefix(script_souls)
        if script_souls.parent.name == "Machine":
            vault_root = script_souls.parents[1]
        else:
            vault_root = Path(os.path.abspath(os.path.expanduser("~/.agents/vault")))
        return vault_root, script_souls
    vault_root = Path(os.path.abspath(os.path.expanduser("~/.agents/vault")))
    return vault_root, vault_root / "Machine/Souls"


VAULT_ROOT, SOULS_DIR = _detect_vault_and_souls()
REGISTRY_PATH = SOULS_DIR / "REGISTRY.yaml"
_HOME_DIR = _normalize_home_prefix(Path(os.path.abspath(os.path.expanduser("~"))))
CONFIG_DIR = _HOME_DIR / ".gemini/config"
AGENTS_DIR = CONFIG_DIR / "agents"
BACKUPS_DIR = _HOME_DIR / ".gemini/backups"

OPTIONAL_MARKETPLACE_PLUGINS: frozenset[str] = frozenset({
    "chrome-devtools-plugin",
    "firebase",
    "gcalendar",
    "gdrive",
    "gemini-api",
    "google-antigravity-sdk",
    "google-developer-knowledge",
    "modern-web-guidance-plugin",
})
OPTIONAL_MARKETPLACE_SKILL_ORDER_TOKENS: frozenset[str] = frozenset({
    "gemini-api-*",
    "gemini-api-dev",
    "gworkspace",
    "gcalendar",
    "gdrive",
    "firebase-*",
    "modern-web-guidance",
    "chrome-extensions",
    "chrome-devtools",
    "retrieving-developer-knowledge",
    "google-antigravity-sdk",
})
OPTIONAL_VAULT_SKILL_ORDER_TOKENS: frozenset[str] = frozenset({
})


def _is_optional_marketplace_skill_path(raw_path: str) -> bool:
    expanded = os.path.abspath(os.path.expanduser(raw_path))
    prefixes = (
        os.path.abspath(str(CONFIG_DIR / "plugins")),
        os.path.abspath(os.path.expanduser("~/.gemini/config/plugins")),
    )
    for prefix in prefixes:
        prefix_nc = os.path.normcase(prefix.rstrip("/\\") + os.sep)
        expanded_nc = os.path.normcase(expanded)
        if expanded_nc.startswith(prefix_nc):
            rel = expanded[len(prefix_nc):]
            plugin_name = rel.replace("\\", "/").split("/", 1)[0]
            if plugin_name in OPTIONAL_MARKETPLACE_PLUGINS:
                return True
    return False

VAULT_ED_SKILL = VAULT_ROOT / "Machine/Skills/execution-director/SKILL.md"
PLUGIN_ED_SKILL = CONFIG_DIR / "plugins/execution-director/skills/execution-director/SKILL.md"
VAULT_GB_SKILL = VAULT_ROOT / "Machine/Skills/goal-brief/SKILL.md"
PLUGIN_GB_SKILL = CONFIG_DIR / "plugins/execution-director/skills/goal-brief/SKILL.md"

MIRRORED_SKILLS = (
    (VAULT_ED_SKILL, PLUGIN_ED_SKILL),
    (VAULT_GB_SKILL, PLUGIN_GB_SKILL),
)

EXPECTED_SYMLINKS = (
    (CONFIG_DIR / "souls", SOULS_DIR),
    (CONFIG_DIR / "skills/architectural-longevity", VAULT_ROOT / "Machine/Skills/architectural-longevity"),
)

OPTIONAL_VAULT_SKILL_SYMLINKS: tuple[tuple[Path, Path], ...] = (
    (CONFIG_DIR / "skills/architectural-longevity", VAULT_ROOT / "Machine/Skills/architectural-longevity"),
    (CONFIG_DIR / "skills/codebase-health", VAULT_ROOT / "Machine/Skills/codebase-health"),
    (CONFIG_DIR / "skills/godot-ui-audit", VAULT_ROOT / "Machine/Skills/godot-ui-audit"),
                            )

RETIRED_SYMLINKS: tuple[Path, ...] = (
    CONFIG_DIR / "skills/goal-brief",
)

FORBIDDEN_SKILL_FRONTMATTER_KEYS = frozenset({
    "autotrigger",
    "auto_trigger",
    "auto-trigger",
    "alwaysapply",
    "always_apply",
    "always-apply",
})

SOUL_TOKEN_BOUNDS = (320, 800)
ENTITY_TOKEN_BOUNDS = (300, 800)
SKILL_ORDER_TOKEN_BOUNDS = (35, 85)
OPS_LOG_MAX_TOKENS = 600
OPS_LOG_MAX_RECENT = 5
OPTIONAL_SPEC_TOKEN_BOUNDS = (380, 550)
REGISTRY_MAX_TOKENS = 650
SKILL_ORDER_TOKEN_WARN_CAP = 25000
SOURCE_HASH_RE = re.compile(r"<!--\s*soul-source-sha256:\s*([0-9a-f]{64})\s*-->")


@dataclass(frozen=True)
class AgentSpec:
    name: str
    description: str
    main_agent: bool
    subagent: bool
    inherit_customizations: bool
    tools: tuple[str, ...]
    skills: tuple[str, ...] = ()
    hooks: tuple[str, ...] = ()
    agents: tuple[str, ...] = ()


def _resolve_generative_ui_skill() -> str:
    candidates = (
        "~/.gemini/antigravity/builtin/skills/generative_ui",
        "~/.gemini/antigravity/builtin/skills/generative_ui",
    )
    for raw in candidates:
        candidate = Path(raw).expanduser()
        if (candidate / "SKILL.md").is_file():
            return str(candidate)
    return str(Path(candidates[1]).expanduser())


EXECUTION_DIRECTOR_HOOKS: tuple[str, ...] = (
    "~/.gemini/config/plugins/execution-director/hooks.json",
)

LEAF_SUBAGENT_PATHS: tuple[str, ...] = tuple(
    _to_posix(CONFIG_DIR / rel)
    for rel in (
        "plugins/execution-director/agents/task-runner.md",
        "agents/verify-gate.md",
        "agents/edge-ops.md",
        "agents/etl-scribe.md",
        "agents/mesh-forge.md",
    )
)


AGENT_SPECS: tuple[AgentSpec, ...] = (
    AgentSpec(
        name="anansi",
        description="Flagship Steward-Craftsperson & Anansi generalist orchestrator.",
        main_agent=True,
        subagent=False,
        inherit_customizations=True,
        tools=(
            "read_file",
            "edit_file",
            "write_file",
            "run_command",
            "manage_task",
            "invoke_subagent",
            "send_message",
            "manage_subagents",
            "schedule",
            "search_web",
            "ask_question",
        ),
    ),
    AgentSpec(
        name="kestrel",
        description="Windhover-Steward field & studio generalist orchestrator for Apple Silicon (M5 16GB).",
        main_agent=True,
        subagent=False,
        inherit_customizations=True,
        tools=(
            "read_file",
            "edit_file",
            "write_file",
            "run_command",
            "manage_task",
            "invoke_subagent",
            "send_message",
            "manage_subagents",
            "schedule",
            "search_web",
            "ask_question",
        ),
    ),
    AgentSpec(
        name="game-modding",
        description="Cleanroom engine, binary, NIF/ESP/OAR, and sandbox-node modding specialist SOUL with isolated modding skills.",
        main_agent=True,
        subagent=True,
        inherit_customizations=False,
        tools=(
            "read_file",
            "edit_file",
            "write_file",
            "run_command",
            "manage_task",
            "invoke_subagent",
            "send_message",
            "manage_subagents",
            "schedule",
            "search_web",
        ),
        skills=(
                        "~/.gemini/config/plugins/execution-director/skills/expertise-gate",
            "~/.gemini/config/plugins/execution-director/skills/execution-director",
            "~/.gemini/config/skills/codebase-health",
                        "~/.gemini/config/optional-packs/game-modding/asset-pipeline",
            "~/.gemini/config/optional-packs/game-modding/fal-assets",
            "~/.gemini/config/optional-packs/game-modding/game-automation",
            "~/.gemini/config/optional-packs/game-modding/game-recon",
            "~/.gemini/config/optional-packs/game-modding/game-research-websearch",
            "~/.gemini/config/optional-packs/game-modding/mashup-mods",
            "~/.gemini/config/optional-packs/game-modding/mod-any-game",
            "~/.gemini/config/optional-packs/game-modding/port-a-mod",
            "~/.gemini/config/optional-packs/game-modding/publish-mod",
            "~/.gemini/config/optional-packs/game-modding/reverse-engineer-anything",
            "~/.gemini/config/optional-packs/game-modding/reverse-engineering",
            "~/.gemini/config/optional-packs/game-modding/share-field-notes",
            "~/.gemini/config/optional-packs/game-modding/showcase-video",
        ),
        hooks=EXECUTION_DIRECTOR_HOOKS,
        agents=LEAF_SUBAGENT_PATHS,
    ),
    AgentSpec(
        name="game-dev",
        description="Godot 4.7 and procedural Blender 3D specialist SOUL with isolated modeling, UI, and asset-pipeline skills.",
        main_agent=True,
        subagent=True,
        inherit_customizations=False,
        tools=(
            "read_file",
            "edit_file",
            "write_file",
            "run_command",
            "manage_task",
            "invoke_subagent",
            "send_message",
            "manage_subagents",
            "schedule",
            "search_web",
        ),
        skills=(
            "~/.gemini/config/skills/godot-ui-audit",
            "~/.gemini/config/skills/ground-floor-design",
            "~/.gemini/config/skills/kinetic-telemetry",
            "~/.gemini/config/skills/antialgorithm",
                        "~/.gemini/config/skills/codebase-health",
            "~/.gemini/config/plugins/execution-director/skills/execution-director",
            "~/.gemini/config/plugins/execution-director/skills/expertise-gate",
            "~/.gemini/config/optional-packs/game-dev/vehicle-modeling",
            "~/.gemini/config/optional-packs/game-dev/object-modeling",
            "~/.gemini/config/optional-packs/game-dev/vegetation-modeling",
            "~/.gemini/config/optional-packs/game-dev/level-design",
            "~/.gemini/config/optional-packs/game-modding/asset-pipeline",
            "~/.gemini/config/optional-packs/game-modding/fal-assets",
            "~/.gemini/config/optional-packs/game-dev/godot-gdscript",
            "~/.gemini/config/optional-packs/game-dev/godot-3d-essentials",
            "~/.gemini/config/optional-packs/game-dev/godot-nodes-scenes",
            "~/.gemini/config/optional-packs/game-dev/godot-physics",
            "~/.gemini/config/optional-packs/game-dev/godot-shaders",
            "~/.gemini/config/optional-packs/game-dev/godot-audio",
            "~/.gemini/config/optional-packs/game-dev/godot-resources",
            "~/.gemini/config/optional-packs/game-dev/godot-signals-groups",
            "~/.gemini/config/optional-packs/game-dev/godot-animation",
            "~/.gemini/config/optional-packs/game-dev/godot-ui-control",
            "~/.gemini/config/optional-packs/game-dev/godot-export",
            "~/.gemini/config/optional-packs/game-dev/godot-gdscript-headless-testing",
            "~/.gemini/config/optional-packs/game-dev/performance-optimization",
            "~/.gemini/config/optional-packs/game-dev/game-feel",
            "~/.gemini/config/optional-packs/game-dev/camera-systems",
            "~/.gemini/config/optional-packs/game-dev/game-ai",
            "~/.gemini/config/optional-packs/game-dev/input-systems",
            "~/.gemini/config/optional-packs/game-dev/save-systems",
            "~/.gemini/config/optional-packs/game-dev/tower-defense",
        ),
        hooks=EXECUTION_DIRECTOR_HOOKS,
        agents=LEAF_SUBAGENT_PATHS,
    ),
    AgentSpec(
        name="web-dev",
        description="Ground-floor editorial, Canvas/WebGL, extension, and edge/Firebase web architect SOUL with isolated web skills.",
        main_agent=True,
        subagent=True,
        inherit_customizations=False,
        tools=(
            "read_file",
            "edit_file",
            "write_file",
            "run_command",
            "manage_task",
            "invoke_subagent",
            "send_message",
            "manage_subagents",
            "schedule",
            "search_web",
        ),
        skills=(
            "~/.gemini/config/skills/ground-floor-design",
            "~/.gemini/config/skills/kinetic-telemetry",
            "~/.gemini/config/plugins/modern-web-guidance-plugin/skills/modern-web-guidance",
            "~/.gemini/config/plugins/modern-web-guidance-plugin/skills/chrome-extensions",
            "~/.gemini/config/skills/antialgorithm",
                                                "~/.gemini/config/skills/codebase-health",
            "~/.gemini/config/plugins/execution-director/skills/expertise-gate",
            "~/.gemini/config/plugins/execution-director/skills/execution-director",
            "~/.gemini/config/plugins/firebase/skills/firebase_hosting_basics",
            "~/.gemini/config/plugins/firebase/skills/firebase_app_hosting_basics",
            "~/.gemini/config/plugins/firebase/skills/firebase_auth_basics",
            "~/.gemini/config/plugins/firebase/skills/firebase_firestore",
            "~/.gemini/config/plugins/firebase/skills/firebase_ai_logic_basics",
            "~/.gemini/config/plugins/gemini-api/skills/gemini-api-dev",
            "~/.gemini/config/optional-packs/cloudflare-extras/workers-best-practices",
            "~/.gemini/config/optional-packs/cloudflare-extras/web-perf",
            "~/.gemini/config/optional-packs/cloudflare-extras/wrangler",
            "~/.gemini/config/optional-packs/web-dev/fixing-accessibility",
            "~/.gemini/config/optional-packs/web-dev/fixing-metadata",
            "~/.gemini/config/optional-packs/web-dev/fixing-motion-performance",
            _resolve_generative_ui_skill(),
        ),
        hooks=EXECUTION_DIRECTOR_HOOKS,
        agents=LEAF_SUBAGENT_PATHS,
    ),
)

TANDEM_SPECS: tuple[AgentSpec, ...] = (
    AgentSpec(
        name="flight-tracker",
        description="Orthogonal Tandem System Entity for Flight Scoreboard forensics, context-envelope audits, and OPS_ARCHIVE graduation hygiene.",
        main_agent=False,
        subagent=True,
        inherit_customizations=False,
        tools=(
            "read_file",
            "edit_file",
            "write_file",
            "run_command",
            "manage_task",
            "send_message",
        ),
        skills=(
            "~/.gemini/config/plugins/execution-director/skills/execution-director",
            "~/.gemini/config/plugins/execution-director/skills/expertise-gate",
            "~/.gemini/config/skills/codebase-health",
        ),
        hooks=EXECUTION_DIRECTOR_HOOKS,
    ),
    AgentSpec(
        name="edge-ops",
        description="Tandem infrastructure runner for Proxmox LXC lifecycle (edge-node/services-node), OpenResty reverse-proxy routing, Cloudflare Tunnel ingress, Git hygiene, and LAN-to-public release parity.",
        main_agent=False,
        subagent=True,
        inherit_customizations=False,
        tools=(
            "read_file",
            "edit_file",
            "write_file",
            "run_command",
            "manage_task",
            "send_message",
        ),
        skills=(
            "~/.gemini/config/plugins/execution-director/skills/execution-director",
            "~/.gemini/config/plugins/execution-director/skills/expertise-gate",
                                                "~/.gemini/config/skills/codebase-health",
        ),
        hooks=EXECUTION_DIRECTOR_HOOKS,
    ),
    AgentSpec(
        name="etl-scribe",
        description="Tandem zero-LLM offline parser and Obsidian Markdown dashboard/metrics runner with SHA-256 input verification and dry-run diff gates.",
        main_agent=False,
        subagent=True,
        inherit_customizations=False,
        tools=(
            "read_file",
            "edit_file",
            "write_file",
            "run_command",
            "manage_task",
            "send_message",
        ),
        skills=(
            "~/.gemini/config/plugins/execution-director/skills/execution-director",
            "~/.gemini/config/plugins/execution-director/skills/expertise-gate",
            "~/.gemini/config/skills/codebase-health",
        ),
        hooks=EXECUTION_DIRECTOR_HOOKS,
    ),
    AgentSpec(
        name="mesh-forge",
        description="Tandem headless Blender bpy and Godot 4.7 GLB pipeline runner enforcing chassis/superstructure splits, GTX 970 budgets, and clean .import smoke gates.",
        main_agent=False,
        subagent=True,
        inherit_customizations=False,
        tools=(
            "read_file",
            "edit_file",
            "write_file",
            "run_command",
            "manage_task",
            "send_message",
        ),
        skills=(
            "~/.gemini/config/plugins/execution-director/skills/execution-director",
            "~/.gemini/config/plugins/execution-director/skills/expertise-gate",
            "~/.gemini/config/optional-packs/game-dev/vehicle-modeling",
            "~/.gemini/config/optional-packs/game-dev/object-modeling",
            "~/.gemini/config/optional-packs/game-dev/vegetation-modeling",
            "~/.gemini/config/skills/codebase-health",
        ),
        hooks=EXECUTION_DIRECTOR_HOOKS,
    ),
    AgentSpec(
        name="verify-gate",
        description="Cross-project tandem QA runner for build.mjs bundlers, SHA-256 manifests, deterministic FNV-1a/mulberry32 PRNG suites, and headless Chromium DOM/console smoke assertions.",
        main_agent=False,
        subagent=True,
        inherit_customizations=False,
        tools=(
            "read_file",
            "edit_file",
            "write_file",
            "run_command",
            "manage_task",
            "send_message",
        ),
        skills=(
            "~/.gemini/config/plugins/execution-director/skills/execution-director",
            "~/.gemini/config/plugins/execution-director/skills/expertise-gate",
            "~/.gemini/config/skills/codebase-health",
            "~/.gemini/config/skills/ground-floor-design",
            "~/.gemini/config/skills/kinetic-telemetry",
            "~/.gemini/config/skills/godot-ui-audit",
                        "~/.gemini/config/optional-packs/game-dev/godot-gdscript-headless-testing",
        ),
        hooks=EXECUTION_DIRECTOR_HOOKS,
    ),
)

FRONTMATTER_RE = re.compile(r"\A---\n.*?\n---\n+", re.DOTALL)
SKILL_ORDER_RE = re.compile(r"## Skill Order\s*\n```yaml\n(.*?)\n```", re.DOTALL)


def est_tokens(text: str) -> int:
    return round(len(text) / 4.0)


def strip_frontmatter(text: str) -> str:
    match = FRONTMATTER_RE.match(text)
    if not match:
        raise ValueError("Missing leading YAML frontmatter")
    return text[match.end():].rstrip() + "\n"


def extract_skill_order_yaml(text: str) -> str:
    match = SKILL_ORDER_RE.search(text)
    if not match:
        raise ValueError("Missing ## Skill Order yaml fenced block")
    return match.group(1)


def compute_source_sha256(
    reg_entry: object,
    doc_text: str,
    ops_text: str,
) -> str:
    reg_canon = json.dumps(reg_entry if reg_entry is not None else {}, sort_keys=True)
    payload = f"registry:{reg_canon}\n---\ndoc:{doc_text}\n---\nops:{ops_text}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def extract_source_sha256(wrapper_text: str) -> str | None:
    match = SOURCE_HASH_RE.search(wrapper_text)
    return match.group(1) if match else None


def render_agent(
    spec: AgentSpec,
    soul_text: str,
    log_label: str = "Active User Log",
    source_hash: str | None = None,
) -> str:
    body = strip_frontmatter(soul_text)
    souls_cfg_dir = CONFIG_DIR / "souls"
    lines = [
        "---",
        f"name: {spec.name}",
        f'description: "{spec.description}"',
        f"mainAgent: {'true' if spec.main_agent else 'false'}",
        f"subagent: {'true' if spec.subagent else 'false'}",
        f"inheritCustomizations: {'true' if spec.inherit_customizations else 'false'}",
        f"tools: [{', '.join(spec.tools)}]",
    ]
    if spec.skills:
        rendered_skills: list[str] = []
        for raw_skill in spec.skills:
            skill_path = Path(raw_skill).expanduser()
            if (
                _is_optional_marketplace_skill_path(raw_skill)
                and not (skill_path / "SKILL.md").is_file()
            ):
                continue
            rendered_skills.append(_to_posix(skill_path))
        if rendered_skills:
            lines.append("skills:")
            for skill_str in rendered_skills:
                lines.append(f"  - {skill_str}")
    if spec.hooks:
        lines.append("hooks:")
        for raw_hook in spec.hooks:
            lines.append(f"  - {_to_posix(Path(raw_hook).expanduser())}")
    if spec.agents:
        lines.append("agents:")
        for raw_agent in spec.agents:
            lines.append(f"  - {_to_posix(Path(raw_agent).expanduser())}")
    lines.append("---")
    if source_hash:
        lines.append(f"<!-- soul-source-sha256: {source_hash} -->")
    lines.append("")
    pointer_lines = [
        f"{log_label}: {_to_posix(souls_cfg_dir / spec.name / 'OPS_LOG.md')}",
        f"Skill Order Index: {_to_posix(souls_cfg_dir / 'REGISTRY.yaml')}",
    ]
    if not spec.inherit_customizations:
        pointer_lines.append(
            "Standing Guardrails: Never write ideas/summaries to "
            f"{_to_posix(VAULT_ROOT)}/user-notes/ (use Machine/); "
            "halt mutations after 2 consecutive failures and read expertise-gate."
        )
    pointer = "\n" + "\n".join(pointer_lines) + "\n"
    return "\n".join(lines) + body + pointer


def _parse_skill_order_names(inner_yaml: str) -> tuple[list[str], list[str], list[str]]:
    core: list[str] = []
    affinities: list[str] = []
    delegate: list[str] = []
    for raw_line in inner_yaml.splitlines():
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#") or stripped == "skill_order:":
            continue
        if ":" not in stripped:
            continue
        key, val = stripped.split(":", 1)
        key = _unquote_yaml(key)
        val = val.strip()
        if key in ("core", "affinities") and val.startswith("[") and val.endswith("]"):
            items = [_unquote_yaml(x) for x in val[1:-1].split(",") if x.strip()]
            if key == "core":
                core.extend(items)
            else:
                affinities.extend(items)
        elif key == "delegate" and val.startswith("{") and val.endswith("}"):
            for item in val[1:-1].split(","):
                if ":" in item:
                    dk, _ = item.split(":", 1)
                    dname = _unquote_yaml(dk)
                    if dname:
                        delegate.append(dname)
    return core, affinities, delegate


def _discover_readable_skills() -> dict[str, Path]:
    """Map skill directory names to readable SKILL.md paths without calling .resolve()."""
    skill_roots: list[Path] = [
        CONFIG_DIR / "skills",
        Path.home() / ".agents/skills",
        VAULT_ROOT / ".agents/skills",
        Path.home() / ".gemini/antigravity/builtin/skills",
        Path.home() / ".gemini/antigravity/builtin/skills",
    ]
    plugins_dir = CONFIG_DIR / "plugins"
    if plugins_dir.is_dir():
        for plugin_dir in plugins_dir.iterdir():
            skills_sub = plugin_dir / "skills"
            if skills_sub.is_dir():
                skill_roots.append(skills_sub)
    disabled_dir = CONFIG_DIR / "optional-packs"
    if disabled_dir.is_dir():
        for group_dir in disabled_dir.iterdir():
            if group_dir.is_dir():
                skill_roots.append(group_dir)

    found: dict[str, Path] = {}
    for root in skill_roots:
        if not root.is_dir():
            continue
        for child in root.iterdir():
            if not child.is_dir():
                continue
            skill_md = child / "SKILL.md"
            if skill_md.is_file() and os.access(skill_md, os.R_OK):
                found.setdefault(child.name, skill_md)
    if "flight-tracker" not in found:
        fallback_at = VAULT_ROOT / "Machine" / "Skills" / "flight-tracker" / "SKILL.md"
        if fallback_at.is_file() and os.access(fallback_at, os.R_OK):
            found["flight-tracker"] = fallback_at
    return found


def _skill_name_readable(name: str, readable_skills: dict[str, Path]) -> bool:
    if name == "gworkspace":
        return any(k in readable_skills for k in ("gcalendar", "gdrive", "gdocs", "gsheets"))
    if name.endswith("*"):
        prefix = name[:-1]
        prefix_alt = prefix.replace("-", "_")
        return any(k.startswith((prefix, prefix_alt)) for k in readable_skills)
    return name in readable_skills or name.replace("-", "_") in readable_skills


def _validate_spec_group(
    specs: tuple[AgentSpec, ...],
    doc_filename: str,
    token_bounds: tuple[int, int],
    metrics: list[tuple[str, int, str]],
    errors: list[str],
    readable_skills: dict[str, Path] | None = None,
    warnings: list[str] | None = None,
) -> None:
    lo, hi = token_bounds
    slo, shi = SKILL_ORDER_TOKEN_BOUNDS
    if readable_skills is None:
        readable_skills = _discover_readable_skills()
    if warnings is None:
        warnings = []

    for spec in specs:
        soul_dir = SOULS_DIR / spec.name
        doc_path = soul_dir / doc_filename
        ops_path = soul_dir / "OPS_LOG.md"

        if not doc_path.is_file():
            errors.append(f"Missing {doc_filename}: {doc_path}")
        else:
            doc_text = doc_path.read_text(encoding="utf-8")
            tok = est_tokens(doc_text)
            ok = lo <= tok <= hi
            metrics.append((f"{spec.name}/{doc_filename}", tok, f"{lo}-{hi} ({'PASS' if ok else 'FAIL'})"))
            if not ok:
                errors.append(f"{spec.name}/{doc_filename} tokens {tok} outside {lo}-{hi}")

            try:
                inner_yaml = extract_skill_order_yaml(doc_text)
                so_tok = est_tokens(inner_yaml)
                sok = slo <= so_tok <= shi
                metrics.append((f"{spec.name}/SkillOrder", so_tok, f"{slo}-{shi} ({'PASS' if sok else 'FAIL'})"))
                if not sok:
                    errors.append(f"{spec.name} Skill Order tokens {so_tok} outside {slo}-{shi}")
                so_core, so_affinities, so_delegate = _parse_skill_order_names(inner_yaml)
                for skill_name in (*so_core, *so_affinities):
                    if not _skill_name_readable(skill_name, readable_skills):
                        msg = (
                            f"[{spec.name}] skill_order entry lacks readable SKILL.md: {skill_name}"
                        )
                        if skill_name in OPTIONAL_MARKETPLACE_SKILL_ORDER_TOKENS:
                            warnings.append(f"Optional Marketplace {msg}")
                        elif skill_name in OPTIONAL_VAULT_SKILL_ORDER_TOKENS:
                            warnings.append(f"Optional Vault .agents/skills {msg}")
                        else:
                            errors.append(msg)
                for del_name in so_delegate:
                    del_soul = SOULS_DIR / del_name / "SOUL.md"
                    del_entity = SOULS_DIR / del_name / "ENTITY.md"
                    has_agent = (del_soul.is_file() and os.access(del_soul, os.R_OK)) or (
                        del_entity.is_file() and os.access(del_entity, os.R_OK)
                    )
                    if not has_agent and not _skill_name_readable(del_name, readable_skills):
                        errors.append(
                            f"[{spec.name}] skill_order delegate target unreadable: {del_name}"
                        )
            except ValueError as exc:
                errors.append(f"{spec.name}/{doc_filename}: {exc}")

        if not ops_path.is_file():
            errors.append(f"Missing OPS_LOG.md: {ops_path}")
        else:
            ops_text = ops_path.read_text(encoding="utf-8")
            ops_tok = est_tokens(ops_text)
            _, ops_errors = validate_ops_log(
                ops_text,
                expected_soul=spec.name,
                expected_max_recent=OPS_LOG_MAX_RECENT,
                expected_token_cap=OPS_LOG_MAX_TOKENS,
            )
            ok = ops_tok <= OPS_LOG_MAX_TOKENS and not ops_errors
            metrics.append((f"{spec.name}/OPS_LOG.md", ops_tok, f"<={OPS_LOG_MAX_TOKENS} ({'PASS' if ok else 'FAIL'})"))
            for err in ops_errors:
                errors.append(f"{spec.name}/OPS_LOG.md: {err}")

        if spec.name == "anansi":
            avatar_path = soul_dir / "OPTIONAL_SPEC.md"
            if not avatar_path.is_file():
                errors.append(f"Missing OPTIONAL_SPEC.md: {avatar_path}")
            else:
                av_tok = est_tokens(avatar_path.read_text(encoding="utf-8"))
                alo, ahi = OPTIONAL_SPEC_TOKEN_BOUNDS
                ok = alo <= av_tok <= ahi
                metrics.append(("anansi/OPTIONAL_SPEC.md", av_tok, f"{alo}-{ahi} ({'PASS' if ok else 'FAIL'})"))
                if not ok:
                    errors.append(f"anansi/OPTIONAL_SPEC.md tokens {av_tok} outside {alo}-{ahi}")

        for raw_skill in spec.skills:
            skill_dir = Path(raw_skill).expanduser()
            if not skill_dir.is_dir() or not (skill_dir / "SKILL.md").is_file():
                msg = f"[{spec.name}] Missing skill dir or SKILL.md: {raw_skill}"
                if _is_optional_marketplace_skill_path(raw_skill):
                    warnings.append(f"Optional Marketplace {msg}")
                else:
                    errors.append(msg)

        for raw_hook in spec.hooks:
            hook_path = Path(raw_hook).expanduser()
            if not hook_path.is_file():
                errors.append(f"[{spec.name}] Missing hook config: {raw_hook}")


def _unquote_yaml(raw: str) -> str:
    val = raw.strip()
    if len(val) >= 2 and val[0] == val[-1] and val[0] in ('"', "'"):
        return val[1:-1]
    return val


def parse_registry_yaml(text: str) -> dict[str, object]:
    """Parse the 3-level indentation YAML structure used by REGISTRY.yaml."""
    root: dict[str, object] = {}
    stack: list[tuple[int, object]] = [(-1, root)]
    pending_key: tuple[int, dict[str, object], str] | None = None

    for lineno, raw_line in enumerate(text.splitlines(), start=1):
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        indent = len(raw_line) - len(raw_line.lstrip(" "))
        if "\t" in raw_line[:indent]:
            raise ValueError(f"Line {lineno}: tabs are not allowed in indentation")

        if pending_key is not None:
            p_indent, p_dict, p_key = pending_key
            if indent > p_indent:
                child: object = [] if stripped.startswith("- ") else {}
                p_dict[p_key] = child
                stack.append((indent, child))
            else:
                p_dict[p_key] = {}
            pending_key = None

        while len(stack) > 1 and stack[-1][0] > indent:
            stack.pop()
        if len(stack) > 1 and stack[-1][0] != indent:
            raise ValueError(f"Line {lineno}: unexpected indentation {indent} (expected {stack[-1][0]})")

        container = stack[-1][1]
        if stripped.startswith("- "):
            if not isinstance(container, list):
                raise ValueError(f"Line {lineno}: list item outside list context")
            container.append(_unquote_yaml(stripped[2:]))
            continue

        if not isinstance(container, dict):
            raise ValueError(f"Line {lineno}: mapping entry inside list context")
        if ":" not in stripped:
            raise ValueError(f"Line {lineno}: expected 'key: value'")
        key_raw, val_raw = stripped.split(":", 1)
        key = _unquote_yaml(key_raw)
        if not key:
            raise ValueError(f"Line {lineno}: empty mapping key")
        if key in container:
            raise ValueError(f"Line {lineno}: duplicate key {key!r}")

        val = val_raw.strip()
        if val == "":
            pending_key = (indent, container, key)
        elif val.startswith("["):
            if not val.endswith("]"):
                raise ValueError(f"Line {lineno}: unclosed inline list")
            inner = val[1:-1].strip()
            container[key] = (
                [_unquote_yaml(item) for item in inner.split(",") if item.strip()]
                if inner
                else []
            )
        else:
            container[key] = _unquote_yaml(val)

    if pending_key is not None:
        _, p_dict, p_key = pending_key
        p_dict[p_key] = {}
    return root


def parse_triggers(raw: object) -> list[str]:
    """Parse pipe-delimited string or sequence into stripped non-empty trigger stems."""
    if isinstance(raw, str):
        return [part.strip() for part in raw.split("|") if part.strip()]
    if isinstance(raw, (list, tuple)):
        stems: list[str] = []
        for item in raw:
            if item is None:
                continue
            stem = str(item).strip()
            if stem:
                stems.append(stem)
        return stems
    return []


def find_duplicate_triggers(reg: dict[str, object]) -> dict[str, list[str]]:
    """Return {stem: [entry_names...]} for trigger stems mapped to >1 soul/tandem entry."""
    owners: dict[str, list[str]] = {}
    for section_name in ("souls", "tandem"):
        section = reg.get(section_name)
        if not isinstance(section, dict):
            continue
        for entry_name, entry in section.items():
            if not isinstance(entry, dict):
                continue
            for stem in parse_triggers(entry.get("triggers")):
                entry_list = owners.setdefault(stem, [])
                if entry_name not in entry_list:
                    entry_list.append(entry_name)
    return {stem: names for stem, names in owners.items() if len(names) > 1}


def _normalize_abs_skill_path(path_str: str) -> str:
    norm = _to_posix(path_str)
    if norm.startswith("/var/home/"):
        return "/home/" + norm[len("/var/home/"):]
    return norm


def resolve_skill_alias(alias: str, readable_skills: dict[str, Path] | None = None) -> str:
    """Resolve compact skill alias (`domain/slug` or `slug`) to an absolute ~/.gemini path."""
    raw = alias.strip()
    if not raw:
        raise ValueError("Empty skill alias")
    if raw.startswith("~/"):
        return _normalize_abs_skill_path(str(Path.home() / raw[2:]))
    if raw.startswith("/") or os.path.isabs(raw):
        return _normalize_abs_skill_path(raw)
    if "/" in raw:
        domain, slug = raw.split("/", 1)
        disabled_dir = CONFIG_DIR / "optional-packs" / domain / slug
        if (disabled_dir / "SKILL.md").is_file() or disabled_dir.is_dir():
            return _normalize_abs_skill_path(str(disabled_dir))
        if readable_skills is not None and slug in readable_skills:
            return _normalize_abs_skill_path(str(readable_skills[slug].parent))
        return _normalize_abs_skill_path(str(disabled_dir))

    active_dir = CONFIG_DIR / "skills" / raw
    if (active_dir / "SKILL.md").is_file() or active_dir.is_dir():
        return _normalize_abs_skill_path(str(active_dir))
    if readable_skills is not None and raw in readable_skills:
        return _normalize_abs_skill_path(str(readable_skills[raw].parent))
    return _normalize_abs_skill_path(str(active_dir))


def validate_registry_text(reg_text: str, souls_dir: Path, errors: list[str]) -> None:
    try:
        reg = parse_registry_yaml(reg_text)
    except ValueError as exc:
        errors.append(f"REGISTRY.yaml parse error: {exc}")
        return

    top_agent_dir = reg.get("agent_dir")
    agent_dir_prefix: str | None = None
    if top_agent_dir is not None:
        if not isinstance(top_agent_dir, str) or not top_agent_dir.strip():
            errors.append("REGISTRY.yaml 'agent_dir' must be a non-empty string")
        else:
            agent_dir_prefix = top_agent_dir.strip().rstrip("/")

    expected_groups = (
        ("souls", {s.name for s in AGENT_SPECS}),
        ("tandem", {s.name for s in TANDEM_SPECS}),
    )
    resolved_souls_dir = souls_dir.resolve()

    for section_name, expected_names in expected_groups:
        section = reg.get(section_name)
        if not isinstance(section, dict):
            errors.append(f"REGISTRY.yaml missing '{section_name}:' mapping")
            continue

        actual_names = set(section.keys())
        missing = sorted(expected_names - actual_names)
        extra = sorted(actual_names - expected_names)
        if missing:
            errors.append(f"REGISTRY.yaml '{section_name}' missing keys: {', '.join(missing)}")
        if extra:
            errors.append(f"REGISTRY.yaml '{section_name}' unexpected keys: {', '.join(extra)}")

        for entry_name, entry in section.items():
            if not isinstance(entry, dict):
                errors.append(f"REGISTRY.yaml '{section_name}.{entry_name}' must be a mapping")
                continue
            files_val = entry.get("files")
            if not isinstance(files_val, list) or not files_val:
                errors.append(
                    f"REGISTRY.yaml '{section_name}.{entry_name}' missing non-empty 'files' list"
                )
            else:
                for rel_file in files_val:
                    if not isinstance(rel_file, str) or not rel_file:
                        errors.append(
                            f"REGISTRY.yaml '{section_name}.{entry_name}' invalid file path: {rel_file!r}"
                        )
                        continue
                    rel_path = Path(rel_file)
                    target_path = (souls_dir / rel_path).resolve()
                    if rel_path.is_absolute() or not target_path.is_relative_to(resolved_souls_dir):
                        errors.append(
                            f"REGISTRY.yaml '{section_name}.{entry_name}' file outside SOULS_DIR: {rel_file}"
                        )
                    elif not target_path.is_file():
                        errors.append(
                            f"REGISTRY.yaml '{section_name}.{entry_name}' missing file: {souls_dir / rel_path}"
                        )

            expected_agent = f"~/.gemini/config/agents/{entry_name}.md"
            actual_agent = entry.get("agent")
            if actual_agent is None and agent_dir_prefix is not None:
                actual_agent = f"{agent_dir_prefix}/{entry_name}.md"
            if actual_agent != expected_agent:
                errors.append(
                    f"REGISTRY.yaml '{section_name}.{entry_name}' agent {actual_agent!r} != {expected_agent!r}"
                )


def _extract_skill_frontmatter(text: str) -> dict[str, str]:
    """Parse top-level YAML frontmatter key/value pairs from a SKILL.md string."""
    normalized = text.replace("\r\n", "\n")
    match = re.match(r"\A---\n(.*?)\n---(?:\n|\Z)", normalized, flags=re.DOTALL)
    if not match:
        return {}
    lines = match.group(1).splitlines()
    data: dict[str, str] = {}
    idx = 0
    while idx < len(lines):
        line = lines[idx]
        idx += 1
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or line[:1].isspace() or ":" not in line:
            continue
        key, raw_val = line.split(":", 1)
        key = key.strip()
        if not key:
            continue
        val = raw_val.strip()
        if val in (">-", ">", "|-", "|", ">+", "|+") or not val:
            chunks: list[str] = []
            while idx < len(lines):
                cont = lines[idx]
                if not cont.strip():
                    idx += 1
                    continue
                if cont[:1].isspace():
                    chunks.append(cont.strip())
                    idx += 1
                else:
                    break
            data[key] = " ".join(chunks)
        else:
            is_quoted = len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"')
            if not is_quoted:
                val = re.sub(r"\s+#.*$", "", val).strip()
            if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
                val = val[1:-1]
            data[key] = val
    return data


def _is_builtin_skill_path(p: Path) -> bool:
    """Return True when ('builtin', 'skills') appears consecutively in p.parts."""
    parts = p.parts
    return any(parts[i : i + 2] == ("builtin", "skills") for i in range(len(parts) - 1))


def lint_skills(
    errors: list[str],
    warnings: list[str] | None = None,
    *,
    active_roots: list[Path] | None = None,
    lint_roots: list[Path] | None = None,
    builtin_roots: set[Path] | None = None,
) -> None:
    """Detect duplicate active skills, forbidden eager frontmatter keys, and incomplete user-owned skills."""
    del warnings

    def is_builtin(path: Path) -> bool:
        if builtin_roots is not None:
            return any(path.is_relative_to(r) for r in builtin_roots) or _is_builtin_skill_path(path)
        return _is_builtin_skill_path(path)
    plugin_skill_roots: list[Path] = []
    plugins_dir = CONFIG_DIR / "plugins"
    if plugins_dir.is_dir():
        for plugin_dir in sorted(plugins_dir.iterdir()):
            skills_sub = plugin_dir / "skills"
            if plugin_dir.is_dir() and skills_sub.is_dir():
                plugin_skill_roots.append(skills_sub)

    disabled_group_roots: list[Path] = []
    disabled_dir = CONFIG_DIR / "optional-packs"
    if disabled_dir.is_dir():
        for group_dir in sorted(disabled_dir.iterdir()):
            if group_dir.is_dir():
                disabled_group_roots.append(group_dir)

    if active_roots is None:
        active_roots = [
            CONFIG_DIR / "skills",
            *plugin_skill_roots,
            Path.home() / ".agents/skills",
            VAULT_ROOT / ".agents/skills",
            Path.home() / ".gemini/antigravity/builtin/skills",
        ]

    if lint_roots is None:
        lint_roots = [
            VAULT_ROOT / "Machine/Skills",
            CONFIG_DIR / "skills",
            *plugin_skill_roots,
            *disabled_group_roots,
        ]

    seen_active_by_id: dict[str, list[Path]] = {}
    seen_active_paths: dict[str, set[str]] = {}
    for root in active_roots:
        if not root.is_dir():
            continue
        for child in sorted(root.iterdir()):
            if not child.is_dir():
                continue
            skill_md = child / "SKILL.md"
            if not skill_md.is_file():
                continue
            try:
                text = skill_md.read_text(encoding="utf-8")
            except OSError as exc:
                errors.append(f"Unreadable skill file {skill_md}: {exc}")
                continue
            fm = _extract_skill_frontmatter(text)
            canonical_id = fm.get("name") or child.name
            path_key = str(skill_md)
            if path_key in seen_active_paths.setdefault(canonical_id, set()):
                continue
            seen_active_paths[canonical_id].add(path_key)
            seen_active_by_id.setdefault(canonical_id, []).append(skill_md)

    for skill_id, paths in sorted(seen_active_by_id.items()):
        if len(paths) >= 2 and any(not is_builtin(p) for p in paths):
            errors.append(
                f"Duplicate active skill '{skill_id}' loaded from multiple roots: "
                f"{', '.join(str(p) for p in paths)}"
            )

    user_owned_roots = {
        VAULT_ROOT / "Machine/Skills",
        CONFIG_DIR / "plugins/execution-director/skills",
    }
    seen_lint_paths: set[str] = set()
    for root in lint_roots:
        if not root.is_dir():
            continue
        for child in sorted(root.iterdir()):
            if not child.is_dir():
                continue
            skill_md = child / "SKILL.md"
            if not skill_md.is_file():
                continue
            path_key = str(skill_md)
            if path_key in seen_lint_paths:
                continue
            seen_lint_paths.add(path_key)
            try:
                text = skill_md.read_text(encoding="utf-8")
            except OSError as exc:
                errors.append(f"Unreadable skill file {skill_md}: {exc}")
                continue
            fm = _extract_skill_frontmatter(text)
            for raw_key in fm:
                if raw_key.lower() in FORBIDDEN_SKILL_FRONTMATTER_KEYS:
                    errors.append(
                        f"Forbidden eager frontmatter key '{raw_key}' in {skill_md} "
                        "(skills must lazy-load via description triggers)"
                    )
            if skill_md.parent.parent in user_owned_roots:
                if not fm:
                    errors.append(f"Missing YAML frontmatter in user-owned skill: {skill_md}")
                else:
                    if not fm.get("name", "").strip():
                        errors.append(f"Missing non-empty 'name' in frontmatter: {skill_md}")
                    if not fm.get("description", "").strip():
                        errors.append(f"Missing non-empty 'description' in frontmatter: {skill_md}")


def sync_mirrors_and_symlinks() -> None:
    for retired_path in RETIRED_SYMLINKS:
        if _is_link(retired_path):
            _remove_link(retired_path)

    seen_links: set[Path] = set()
    for link_path, target_path in (*EXPECTED_SYMLINKS, *OPTIONAL_VAULT_SKILL_SYMLINKS):
        if link_path in seen_links:
            continue
        seen_links.add(link_path)
        if target_path.exists():
            link_path.parent.mkdir(parents=True, exist_ok=True)
            if _is_link(link_path):
                if link_path.resolve() != target_path.resolve():
                    _remove_link(link_path)
                    _create_link(link_path, target_path)
            elif not link_path.exists():
                _create_link(link_path, target_path)

    for vault_skill, plugin_skill in MIRRORED_SKILLS:
        if vault_skill.is_file():
            plugin_skill.parent.mkdir(parents=True, exist_ok=True)
            data = vault_skill.read_bytes()
            if not plugin_skill.is_file() or plugin_skill.read_bytes() != data:
                plugin_skill.write_bytes(data)


def _check_registry_est_tokens(reg: dict[str, object], warnings: list[str]) -> None:
    for section_name in ("souls", "tandem"):
        section = reg.get(section_name)
        if not isinstance(section, dict):
            continue
        for entry_name, entry in section.items():
            if not isinstance(entry, dict):
                continue
            est_meta = entry.get("est_tokens")
            if isinstance(est_meta, dict):
                core_tok = int(est_meta.get("core", 0) or 0)
                aff_tok = int(est_meta.get("affinities", 0) or 0)
                total = core_tok + aff_tok
            elif isinstance(est_meta, (int, str)) and str(est_meta).isdigit():
                total = int(est_meta)
            else:
                continue
            if total > SKILL_ORDER_TOKEN_WARN_CAP:
                warnings.append(
                    f"[{entry_name}] core+affinities est_tokens ({total}) exceeds {SKILL_ORDER_TOKEN_WARN_CAP}"
                )


def validate_inputs(errors: list[str], warnings: list[str] | None = None) -> list[tuple[str, int, str]]:
    metrics: list[tuple[str, int, str]] = []
    if warnings is None:
        warnings = []

    if SOULS_DIR.is_dir():
        conflicts = sorted(SOULS_DIR.rglob("*.sync-conflict-*"))
        for conflict in conflicts:
            errors.append(f"Syncthing conflict file present: {conflict}")

    if not REGISTRY_PATH.is_file():
        errors.append(f"Missing registry: {REGISTRY_PATH}")
    else:
        reg_text = REGISTRY_PATH.read_text(encoding="utf-8")
        reg_tok = est_tokens(reg_text)
        ok = reg_tok <= REGISTRY_MAX_TOKENS
        metrics.append(("REGISTRY.yaml", reg_tok, f"<={REGISTRY_MAX_TOKENS} ({'PASS' if ok else 'FAIL'})"))
        if not ok:
            errors.append(f"REGISTRY.yaml tokens {reg_tok} > {REGISTRY_MAX_TOKENS}")
        validate_registry_text(reg_text, SOULS_DIR, errors)
        try:
            reg = parse_registry_yaml(reg_text)
            _check_registry_est_tokens(reg, warnings)
            dups = find_duplicate_triggers(reg)
            for stem, owners in sorted(dups.items()):
                warnings.append(
                    f"Duplicate REGISTRY trigger '{stem}' mapped to multiple entries: {', '.join(owners)}"
                )
        except ValueError:
            pass

    for retired_path in RETIRED_SYMLINKS:
        if retired_path.exists() or _is_link(retired_path):
            errors.append(f"Retired duplicate skill symlink still present: {retired_path}")

    expected_link_paths = {link_path for link_path, _ in EXPECTED_SYMLINKS}
    for link_path, target_path in EXPECTED_SYMLINKS:
        if not _is_link(link_path):
            errors.append(f"Not a symlink: {link_path}")
        elif not target_path.exists() or link_path.resolve() != target_path.resolve():
            errors.append(
                f"Symlink mismatch: {link_path} -> {_describe_link_target(link_path)} (expected {target_path})"
            )

    for link_path, target_path in OPTIONAL_VAULT_SKILL_SYMLINKS:
        if link_path in expected_link_paths or not target_path.exists():
            continue
        if not _is_link(link_path):
            errors.append(f"Not a symlink: {link_path}")
        elif link_path.resolve() != target_path.resolve():
            errors.append(
                f"Symlink mismatch: {link_path} -> {_describe_link_target(link_path)} (expected {target_path})"
            )

    for vault_skill, plugin_skill in MIRRORED_SKILLS:
        if not vault_skill.is_file() or not plugin_skill.is_file():
            errors.append(f"Missing mirrored SKILL.md for parity check: {vault_skill} <-> {plugin_skill}")
        elif vault_skill.read_bytes() != plugin_skill.read_bytes():
            errors.append(f"Byte-parity mismatch: {vault_skill} != {plugin_skill}")

    readable_skills = _discover_readable_skills()
    lint_skills(errors, warnings)
    _validate_spec_group(AGENT_SPECS, "SOUL.md", SOUL_TOKEN_BOUNDS, metrics, errors, readable_skills, warnings)
    _validate_spec_group(TANDEM_SPECS, "ENTITY.md", ENTITY_TOKEN_BOUNDS, metrics, errors, readable_skills, warnings)

    return metrics


def _load_registry_entries() -> dict[str, object]:
    if not REGISTRY_PATH.is_file():
        return {}
    try:
        reg = parse_registry_yaml(REGISTRY_PATH.read_text(encoding="utf-8"))
    except ValueError:
        return {}
    entries: dict[str, object] = {}
    for section_name in ("souls", "tandem"):
        section = reg.get(section_name)
        if isinstance(section, dict):
            for k, v in section.items():
                entries[k] = v
    return entries


def _sync_file(
    out_path: Path,
    expected: str,
    expected_hash: str,
    label: str,
    skill_count: int,
    check_only: bool,
    errors: list[str],
    drift_prefix: str,
) -> tuple[int, str]:
    existing = out_path.read_text(encoding="utf-8") if out_path.is_file() else None
    if existing == expected:
        return 0, f"{label}: unchanged (skills={skill_count})"
    if check_only:
        existing_hash = extract_source_sha256(existing) if existing is not None else None
        if existing is not None and existing_hash != expected_hash:
            errors.append(
                f"Source hash mismatch in {out_path} (got {existing_hash or 'missing'}, expected {expected_hash})"
            )
        else:
            errors.append(f"{drift_prefix}: {out_path}")
        return 1, f"{label}: DRIFT (skills={skill_count})"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(expected, encoding="utf-8")
    return 1, f"{label}: updated (skills={skill_count})"


def sync_wrappers(check_only: bool, errors: list[str]) -> tuple[int, list[str]]:
    if not check_only:
        AGENTS_DIR.mkdir(parents=True, exist_ok=True)

    changed = 0
    statuses: list[str] = []
    reg_entries = _load_registry_entries()

    targets = (
        *((spec, "SOUL.md", "Active User Log") for spec in AGENT_SPECS),
        *((spec, "ENTITY.md", "Active Operations Log") for spec in TANDEM_SPECS),
    )
    for spec, doc_filename, log_label in targets:
        doc_path = SOULS_DIR / spec.name / doc_filename
        if not doc_path.is_file():
            continue
        doc_text = doc_path.read_text(encoding="utf-8")
        ops_path = SOULS_DIR / spec.name / "OPS_LOG.md"
        ops_text = ops_path.read_text(encoding="utf-8") if ops_path.is_file() else ""
        source_hash = compute_source_sha256(reg_entries.get(spec.name), doc_text, ops_text)
        rendered = render_agent(spec, doc_text, log_label=log_label, source_hash=source_hash)
        delta, status = _sync_file(
            AGENTS_DIR / f"{spec.name}.md",
            rendered,
            source_hash,
            f"{spec.name}.md",
            len(spec.skills),
            check_only,
            errors,
            "Out of date or missing wrapper",
        )
        changed += delta
        statuses.append(status)

    return changed, statuses


def create_snapshot() -> Path:
    BACKUPS_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    archive_path = BACKUPS_DIR / f"souls-snapshot-{stamp}.tar.gz"
    with tarfile.open(archive_path, "w:gz") as tar:
        if SOULS_DIR.is_dir():
            tar.add(SOULS_DIR, arcname="souls")
        if AGENTS_DIR.is_dir():
            tar.add(AGENTS_DIR, arcname="agents")
    if not archive_path.is_file() or archive_path.stat().st_size == 0:
        raise RuntimeError(f"Snapshot archive is empty or missing: {archive_path}")
    return archive_path


def _safe_extract_into(tar: tarfile.TarFile, member: tarfile.TarInfo, dest_root: Path, rel_parts: tuple[str, ...]) -> None:
    if any(p in ("", ".", "..") for p in rel_parts):
        raise ValueError(f"Unsafe archive member path: {member.name}")
    target = dest_root.joinpath(*rel_parts)
    if member.issym() or member.islnk():
        raise ValueError(f"Refusing symlink/hardlink in archive: {member.name}")
    if member.isdir():
        target.mkdir(parents=True, exist_ok=True)
    elif member.isfile():
        target.parent.mkdir(parents=True, exist_ok=True)
        src = tar.extractfile(member)
        if src is None:
            return
        with src, open(target, "wb") as dst:
            dst.write(src.read())


def _snapshot_prefix_mappings() -> list[tuple[tuple[str, ...], Path]]:
    home_parts = Path(os.path.abspath(os.path.expanduser("~"))).parts[1:]
    cfg_parts = CONFIG_DIR.parts[1:]
    souls_parts = SOULS_DIR.parts[1:]
    agents_parts = AGENTS_DIR.parts[1:]
    mappings: list[tuple[tuple[str, ...], Path]] = [
        (("souls",), SOULS_DIR),
        (("agents",), AGENTS_DIR),
    ]
    if souls_parts:
        mappings.append((souls_parts, SOULS_DIR))
    if agents_parts:
        mappings.append((agents_parts, AGENTS_DIR))
    if home_parts:
        mappings.append(((*home_parts, "Documents", "Vault", "Machine", "Souls"), SOULS_DIR))
        mappings.append(((*home_parts, ".gemini", "config", "agents"), AGENTS_DIR))
    if cfg_parts:
        mappings.append(((*cfg_parts, "agents"), AGENTS_DIR))
    legacy_home = ("home", "user")
    mappings.append(((*legacy_home, "Documents", "Vault", "Machine", "Souls"), SOULS_DIR))
    mappings.append(((*legacy_home, ".gemini", "config", "agents"), AGENTS_DIR))
    # Deduplicate preserving longest-prefix-first specificity.
    seen: set[tuple[str, ...]] = set()
    unique: list[tuple[tuple[str, ...], Path]] = []
    for prefix, dest in sorted(mappings, key=lambda item: len(item[0]), reverse=True):
        if prefix not in seen:
            seen.add(prefix)
            unique.append((prefix, dest))
    return unique


def restore_snapshot(archive_path: Path) -> int:
    if not archive_path.is_file():
        print(f"ERROR: Snapshot archive not found: {archive_path}", file=sys.stderr)
        return 2
    prefix_mappings = _snapshot_prefix_mappings()
    restored_files = 0
    with tarfile.open(archive_path, "r:gz") as tar:
        for member in tar.getmembers():
            parts = Path(member.name.lstrip("/")).parts
            if not parts:
                continue
            dest_root: Path | None = None
            rel_parts: tuple[str, ...] = ()
            for prefix, root in prefix_mappings:
                if parts[: len(prefix)] == prefix:
                    dest_root = root
                    rel_parts = parts[len(prefix) :]
                    break
            if dest_root is None:
                continue
            if not rel_parts:
                dest_root.mkdir(parents=True, exist_ok=True)
                continue
            _safe_extract_into(tar, member, dest_root, rel_parts)
            if member.isfile():
                restored_files += 1
    print(f"RESTORED: {restored_files} file(s) from {archive_path}")
    return 0


def ensure_fresh() -> int:
    reg_entries = _load_registry_entries()
    targets = (
        *((spec, "SOUL.md") for spec in AGENT_SPECS),
        *((spec, "ENTITY.md") for spec in TANDEM_SPECS),
    )
    stale = False
    for spec, doc_filename in targets:
        doc_path = SOULS_DIR / spec.name / doc_filename
        wrapper_path = AGENTS_DIR / f"{spec.name}.md"
        if not doc_path.is_file() or not wrapper_path.is_file():
            stale = True
            break
        doc_text = doc_path.read_text(encoding="utf-8")
        ops_path = SOULS_DIR / spec.name / "OPS_LOG.md"
        ops_text = ops_path.read_text(encoding="utf-8") if ops_path.is_file() else ""
        expected_hash = compute_source_sha256(reg_entries.get(spec.name), doc_text, ops_text)
        existing_hash = extract_source_sha256(wrapper_path.read_text(encoding="utf-8"))
        if existing_hash != expected_hash:
            stale = True
            break

    if not stale:
        return 0

    sync_mirrors_and_symlinks()
    errors: list[str] = []
    sync_wrappers(check_only=False, errors=errors)
    if errors:
        for err in errors:
            print(f"ERROR: {err}", file=sys.stderr)
        return 1
    return 0


RECENT_OPS_HEADING_RE = re.compile(r"^##\s+Recent Operations\s*$")
ARCHIVE_ENTRIES_HEADING_RE = re.compile(r"^##\s+Archived Entries\s*$")
OPS_SECTION_STOP_RE = re.compile(r"^#{1,2}\s+")
ACTIVE_OPS_BULLET_RE = re.compile(r"^- (?:\*\*|\d{4}-\d{2}-\d{2}\s*\|\s*@)")


def _count_section_bullets(text: str, heading_re: re.Pattern[str], bullet_re: re.Pattern[str]) -> int:
    in_section = False
    count = 0
    for line in text.splitlines():
        if not in_section:
            if heading_re.match(line.strip()):
                in_section = True
            continue
        if OPS_SECTION_STOP_RE.match(line):
            break
        if bullet_re.match(line):
            count += 1
    return count


def _count_active_ops_entries(ops_text: str) -> int:
    return _count_section_bullets(ops_text, RECENT_OPS_HEADING_RE, ACTIVE_OPS_BULLET_RE)


def _count_archived_ops_entries(archive_text: str) -> int:
    return _count_section_bullets(archive_text, ARCHIVE_ENTRIES_HEADING_RE, re.compile(r"^\s*- "))


def print_stats() -> int:
    reg_tok = 0
    reg: dict[str, object] = {}
    if REGISTRY_PATH.is_file():
        reg_text = REGISTRY_PATH.read_text(encoding="utf-8")
        reg_tok = est_tokens(reg_text)
        try:
            reg = parse_registry_yaml(reg_text)
        except ValueError:
            reg = {}

    dups = find_duplicate_triggers(reg)
    targets = (
        *((spec, "soul", "SOUL.md", 1400) for spec in AGENT_SPECS),
        *((spec, "tandem", "ENTITY.md", 1100) for spec in TANDEM_SPECS),
    )

    print("NAME | KIND | DOC_TOK | OPS_TOK | COLD_TOTAL | CAP | UTIL% | WRAPPER_TOK | OPS_PER_100T")
    total_soul_entity_tok = 0
    total_ops_tok = 0
    total_cold_tok = 0
    total_wrapper_tok = 0
    all_ops_entries = 0
    tandem_ops_entries = 0

    for spec, kind, doc_filename, default_cap in targets:
        section_name = "souls" if kind == "soul" else "tandem"
        section = reg.get(section_name)
        entry = section.get(spec.name) if isinstance(section, dict) else None
        raw_cap = entry.get("token_budget_cap") if isinstance(entry, dict) else None
        cap = int(raw_cap) if isinstance(raw_cap, (int, str)) and str(raw_cap).isdigit() else default_cap

        soul_dir = SOULS_DIR / spec.name
        doc_path = soul_dir / doc_filename
        ops_path = soul_dir / "OPS_LOG.md"
        archive_path = soul_dir / "OPS_ARCHIVE.md"
        wrapper_path = AGENTS_DIR / f"{spec.name}.md"

        doc_text = doc_path.read_text(encoding="utf-8") if doc_path.is_file() else ""
        ops_text = ops_path.read_text(encoding="utf-8") if ops_path.is_file() else ""
        archive_text = archive_path.read_text(encoding="utf-8") if archive_path.is_file() else ""

        doc_tok = est_tokens(doc_text) if doc_text else 0
        ops_tok = est_tokens(ops_text) if ops_text else 0
        cold_total = doc_tok + ops_tok
        util_pct = (cold_total / cap * 100.0) if cap > 0 else 0.0
        wrapper_tok = est_tokens(wrapper_path.read_text(encoding="utf-8")) if wrapper_path.is_file() else 0

        active_entries = _count_active_ops_entries(ops_text)
        archived_entries = _count_archived_ops_entries(archive_text)
        ops_per_100t = round(active_entries / max(ops_tok / 100.0, 0.01), 2)

        total_soul_entity_tok += doc_tok
        total_ops_tok += ops_tok
        total_cold_tok += cold_total
        total_wrapper_tok += wrapper_tok
        all_ops_entries += active_entries + archived_entries
        if kind == "tandem":
            tandem_ops_entries += active_entries + archived_entries

        print(
            f"{spec.name} | {kind} | {doc_tok} | {ops_tok} | {cold_total} | "
            f"{cap} | {util_pct:.1f}% | {wrapper_tok} | {ops_per_100t:.2f}"
        )

    offload_rate = (tandem_ops_entries / all_ops_entries) if all_ops_entries > 0 else 0.0
    print("")
    print(f"REGISTRY_TOK: {reg_tok}")
    print(f"TOTAL_SOUL_ENTITY_TOK: {total_soul_entity_tok}")
    print(f"TOTAL_OPS_TOK: {total_ops_tok}")
    print(f"TOTAL_COLD_TOK: {total_cold_tok}")
    print(f"TOTAL_WRAPPER_TOK: {total_wrapper_tok}")
    print(f"DUPLICATE_TRIGGERS: {len(dups)}")
    print(f"TANDEM_OFFLOAD_RATE: {offload_rate:.3f} ({tandem_ops_entries}/{all_ops_entries})")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Sync S.O.U.L wrappers to ~/.gemini/config/agents/")
    parser.add_argument("--check", action="store_true", help="Validate without modifying files")
    parser.add_argument("--stats", action="store_true", help="Print token, density, and tandem offload statistics")
    parser.add_argument("--ensure-fresh", action="store_true", help="Silently recompile wrappers only if hashes mismatch or missing")
    parser.add_argument("--snapshot", action="store_true", help="Create a backup tarball in ~/.gemini/backups/")
    parser.add_argument("--restore", help="Restore Machine/Souls and ~/.gemini/config/agents from a backup tarball")
    args = parser.parse_args(argv)

    if args.snapshot:
        archive = create_snapshot()
        print(f"SNAPSHOT: {archive}")
        return 0

    if args.restore:
        return restore_snapshot(Path(args.restore).expanduser())

    if args.ensure_fresh:
        return ensure_fresh()

    if args.stats:
        return print_stats()

    if not args.check:
        sync_mirrors_and_symlinks()
    errors: list[str] = []
    warnings: list[str] = []
    metrics = validate_inputs(errors, warnings=warnings)
    changed, statuses = sync_wrappers(args.check, errors)

    print("FILE | EST_TOKENS | CAP")
    for label, tok, cap in metrics:
        print(f"{label} | {tok} | {cap}")
    print(f"WRAPPERS ({'CHECK' if args.check else 'SYNC'}): changed={changed}")
    for line in statuses:
        print(f"  {line}")

    if warnings:
        print("WARNINGS:")
        for warn in warnings:
            print(f"  - {warn}")

    if errors:
        print("ERRORS:")
        for err in errors:
            print(f"  - {err}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
