#!/usr/bin/env python3
"""Unit tests for sync_agents.py skill linting (duplicates, forbidden eager keys, frontmatter)."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import sync_agents  # noqa: E402


def _write_skill(root: Path, dirname: str, content: str) -> Path:
    skill_md = root / dirname / "SKILL.md"
    skill_md.parent.mkdir(parents=True, exist_ok=True)
    skill_md.write_text(content, encoding="utf-8")
    return skill_md


class TestSyncSkillLint(unittest.TestCase):
    def test_duplicate_active_skill_detected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            root_a = tmp_path / "skills"
            root_b = tmp_path / "plugins" / "demo" / "skills"
            _write_skill(
                root_a,
                "goal-brief",
                "---\nname: goal-brief\ndescription: Brief goals.\n---\nBody A\n",
            )
            _write_skill(
                root_b,
                "goal-brief",
                "---\nname: goal-brief\ndescription: Brief goals.\n---\nBody B\n",
            )
            errors: list[str] = []
            sync_agents.lint_skills(errors, active_roots=[root_a, root_b], lint_roots=[root_a, root_b])
            self.assertEqual(len(errors), 1)
            self.assertIn("Duplicate active skill 'goal-brief'", errors[0])
            self.assertIn(str(root_a / "goal-brief" / "SKILL.md"), errors[0])
            self.assertIn(str(root_b / "goal-brief" / "SKILL.md"), errors[0])

    def test_forbidden_eager_frontmatter_rejected(self) -> None:
        for bad_line in ("autotrigger: true", "autoTrigger: yes", "alwaysApply: true"):
            with self.subTest(bad_line=bad_line):
                with tempfile.TemporaryDirectory() as tmp:
                    root = Path(tmp) / "skills"
                    skill_md = _write_skill(
                        root,
                        "eager-skill",
                        f"---\nname: eager-skill\ndescription: Test.\n{bad_line}\n---\nBody\n",
                    )
                    errors: list[str] = []
                    sync_agents.lint_skills(errors, active_roots=[root], lint_roots=[root])
                    bad_key = bad_line.split(":", 1)[0]
                    self.assertTrue(
                        any(
                            f"Forbidden eager frontmatter key '{bad_key}'" in err and str(skill_md) in err
                            for err in errors
                        ),
                        errors,
                    )

    def test_clean_pass_with_folded_description_and_source_mirror(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            fake_vault = tmp_path / "vault"
            fake_config = tmp_path / "config"
            source_root = fake_vault / "Machine/Skills"
            mirror_root = fake_config / "plugins/execution-director/skills"

            skill_text = (
                "---\n"
                "name: goal-brief\n"
                "description: >-\n"
                "  Produce a concise goal brief before executing\n"
                "  complex multi-step tasks.\n"
                "---\n"
                "Body\n"
            )
            _write_skill(source_root, "goal-brief", skill_text)
            _write_skill(mirror_root, "goal-brief", skill_text)

            with (
                mock.patch.object(sync_agents, "VAULT_ROOT", fake_vault),
                mock.patch.object(sync_agents, "CONFIG_DIR", fake_config),
            ):
                errors: list[str] = []
                sync_agents.lint_skills(
                    errors,
                    active_roots=[mirror_root],
                    lint_roots=[source_root, mirror_root],
                )
            self.assertEqual(errors, [])

            fm = sync_agents._extract_skill_frontmatter(skill_text)
            self.assertEqual(fm["name"], "goal-brief")
            self.assertEqual(
                fm["description"],
                "Produce a concise goal brief before executing complex multi-step tasks.",
            )

    def test_duplicate_builtin_only_skill_ignored(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            builtin_root = Path(tmp) / "builtin" / "skills"
            _write_skill(
                builtin_root,
                "native_swarm_a",
                "---\nname: swarm\ndescription: Internal swarm A.\n---\nBody A\n",
            )
            _write_skill(
                builtin_root,
                "native_swarm_b",
                "---\nname: swarm\ndescription: Internal swarm B.\n---\nBody B\n",
            )
            errors: list[str] = []
            sync_agents.lint_skills(errors, active_roots=[builtin_root], lint_roots=[])
            self.assertEqual(errors, [])

    def test_duplicate_user_vs_builtin_skill_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            builtin_root = tmp_path / "builtin" / "skills"
            user_root = tmp_path / "skills"
            builtin_md = _write_skill(
                builtin_root,
                "native_swarm",
                "---\nname: swarm\ndescription: Builtin swarm.\n---\nBody A\n",
            )
            user_md = _write_skill(
                user_root,
                "swarm",
                "---\nname: swarm\ndescription: User swarm.\n---\nBody B\n",
            )
            errors: list[str] = []
            sync_agents.lint_skills(
                errors,
                active_roots=[builtin_root, user_root],
                lint_roots=[],
                builtin_roots={builtin_root},
            )
            self.assertEqual(len(errors), 1)
            self.assertIn("Duplicate active skill 'swarm'", errors[0])
            self.assertIn(str(builtin_md), errors[0])
            self.assertIn(str(user_md), errors[0])


if __name__ == "__main__":
    unittest.main()
