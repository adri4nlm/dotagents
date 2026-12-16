#!/usr/bin/env python3
"""Offline unit tests for scripts/dotagents-profile."""

from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT_PATH = Path(__file__).resolve().parent / "dotagents-profile"
LOADER = importlib.machinery.SourceFileLoader("dotagents_profile", str(SCRIPT_PATH))
SPEC = importlib.util.spec_from_loader("dotagents_profile", LOADER)
assert SPEC is not None
dotagents_profile = importlib.util.module_from_spec(SPEC)
sys.modules["dotagents_profile"] = dotagents_profile
LOADER.exec_module(dotagents_profile)


def write_skill(base: Path, name: str) -> Path:
    sdir = base / name
    sdir.mkdir(parents=True, exist_ok=True)
    (sdir / "SKILL.md").write_text(
        f"---\nname: {name}\ndescription: Test skill {name}\n---\n\n# {name}\n",
        encoding="utf-8",
    )
    return sdir


class DotagentsProfileTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.dotagents = self.root / "dotagents"
        (self.dotagents / "profiles/rust").mkdir(parents=True)
        (self.dotagents / "profiles/python").mkdir(parents=True)
        (self.dotagents / "profiles/frontend").mkdir(parents=True)
        (self.dotagents / "external/cc-skills-golang/skills").mkdir(parents=True)

        write_skill(self.dotagents / "profiles/rust", "rust-best-practices")
        write_skill(self.dotagents / "profiles/rust", "competitive-rust")
        write_skill(self.dotagents / "profiles/python", "ruff")
        write_skill(self.dotagents / "profiles/python", "uv")
        write_skill(self.dotagents / "profiles/frontend", "impeccable")
        write_skill(
            self.dotagents / "external/cc-skills-golang/skills", "golang-how-to"
        )

        manifest = {
            "version": 1,
            "external": {
                "cc-skills-golang": {
                    "path": "external/cc-skills-golang",
                    "url": "https://github.com/samber/cc-skills-golang.git",
                    "pinned_commit": "a" * 40,
                    "skills_subdir": "skills",
                }
            },
            "profiles": {
                "go": {
                    "description": "Go suite",
                    "sources": [{"type": "external", "external": "cc-skills-golang"}],
                },
                "rust": {
                    "description": "Rust suite",
                    "sources": [{"type": "local", "path": "profiles/rust"}],
                },
                "python": {
                    "description": "Python suite",
                    "sources": [{"type": "local", "path": "profiles/python"}],
                },
                "frontend": {
                    "description": "Frontend suite",
                    "sources": [{"type": "local", "path": "profiles/frontend"}],
                },
            },
        }
        (self.dotagents / "profiles.json").write_text(
            json.dumps(manifest, indent=2) + "\n", encoding="utf-8"
        )

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _init_git(self, repo: Path) -> None:
        subprocess.run(["git", "init"], cwd=repo, check=True, capture_output=True)
        subprocess.run(
            ["git", "config", "user.email", "test@example.com"],
            cwd=repo,
            check=True,
        )
        subprocess.run(["git", "config", "user.name", "Test"], cwd=repo, check=True)

    def test_apply_in_repo_and_bare_worktree_keeps_git_status_clean(self) -> None:
        repo = self.root / "repo"
        repo.mkdir()
        self._init_git(repo)
        (repo / "README.md").write_text("# hi\n", encoding="utf-8")
        subprocess.run(["git", "add", "README.md"], cwd=repo, check=True)
        subprocess.run(
            ["git", "commit", "-m", "init"], cwd=repo, check=True, capture_output=True
        )

        res = dotagents_profile.cmd_apply(self.dotagents, repo, "rust")
        self.assertEqual(res["profiles"], ["rust"])
        self.assertEqual(res["codex_symlinks_count"], 2)
        self.assertTrue((repo / ".agents/skills.json").is_file())
        self.assertTrue(
            (repo / ".claude/skills/rust-best-practices/SKILL.md").is_file()
        )
        self.assertTrue((repo / ".codex/skills/rust-best-practices/SKILL.md").is_file())
        status = subprocess.check_output(
            ["git", "-C", str(repo), "status", "--porcelain"], text=True
        )
        self.assertEqual(status.strip(), "")

        # Now test real bare repo + git worktree
        bare = self.root / "bare.git"
        subprocess.run(
            ["git", "clone", "--bare", str(repo), str(bare)],
            check=True,
            capture_output=True,
        )
        wt = self.root / "wt-feat"
        subprocess.run(
            ["git", "-C", str(bare), "worktree", "add", "-b", "feat/x", str(wt)],
            check=True,
            capture_output=True,
        )
        wt_res = dotagents_profile.cmd_apply(self.dotagents, wt, "python")
        self.assertTrue(wt_res["git_excluded"])
        self.assertTrue((wt / ".agents/skills.json").is_file())
        self.assertTrue((wt / ".claude/skills/ruff/SKILL.md").is_file())
        self.assertTrue((wt / ".codex/skills/ruff/SKILL.md").is_file())
        wt_status = subprocess.check_output(
            ["git", "-C", str(wt), "status", "--porcelain"], text=True
        )
        self.assertEqual(wt_status.strip(), "")

    def test_switching_profiles_replaces_old_symlinks(self) -> None:
        ws = self.root / "ws"
        ws.mkdir()
        dotagents_profile.cmd_apply(self.dotagents, ws, "rust")
        self.assertTrue((ws / ".claude/skills/rust-best-practices").is_symlink())
        self.assertTrue((ws / ".codex/skills/rust-best-practices").is_symlink())

        dotagents_profile.cmd_apply(self.dotagents, ws, "python")
        self.assertFalse((ws / ".claude/skills/rust-best-practices").exists())
        self.assertFalse((ws / ".codex/skills/rust-best-practices").exists())
        self.assertTrue((ws / ".claude/skills/ruff").is_symlink())
        self.assertTrue((ws / ".codex/skills/ruff").is_symlink())
        agy = json.loads((ws / ".agents/skills.json").read_text(encoding="utf-8"))
        self.assertEqual(agy["profiles"], ["python"])

    def test_auto_detection_markers(self) -> None:
        for marker_setup, expected in [
            (
                lambda d: (d / "go.mod").write_text("module x\n", encoding="utf-8"),
                ["go"],
            ),
            (
                lambda d: (d / "Cargo.toml").write_text(
                    "[package]\n", encoding="utf-8"
                ),
                ["rust"],
            ),
            (
                lambda d: (d / "pyproject.toml").write_text(
                    "[project]\n", encoding="utf-8"
                ),
                ["python"],
            ),
            (
                lambda d: (d / "package.json").write_text(
                    json.dumps({"dependencies": {"react": "^19.0.0"}}), encoding="utf-8"
                ),
                ["frontend"],
            ),
        ]:
            d = self.root / f"auto_{expected[0]}"
            d.mkdir()
            marker_setup(d)
            res = dotagents_profile.cmd_auto(self.dotagents, d, allow_init=False)
            self.assertEqual(res["detected"], expected)
            self.assertEqual(res["profiles"], expected)

    def test_clear_preserves_custom_non_managed_skill(self) -> None:
        ws = self.root / "ws_clear"
        ws.mkdir()
        custom = ws / ".claude/skills/custom-local"
        custom.mkdir(parents=True)
        (custom / "SKILL.md").write_text("custom", encoding="utf-8")
        custom_codex = ws / ".codex/skills/custom-codex"
        custom_codex.mkdir(parents=True)
        (custom_codex / "SKILL.md").write_text("custom", encoding="utf-8")

        dotagents_profile.cmd_apply(self.dotagents, ws, "rust")
        self.assertTrue((ws / ".claude/skills/rust-best-practices").is_symlink())
        self.assertTrue((ws / ".codex/skills/rust-best-practices").is_symlink())

        dotagents_profile.cmd_clear(ws)
        self.assertFalse((ws / ".claude/skills/rust-best-practices").exists())
        self.assertFalse((ws / ".codex/skills/rust-best-practices").exists())
        self.assertFalse((ws / ".agents/skills.json").exists())
        self.assertTrue((custom / "SKILL.md").is_file())
        self.assertTrue((custom_codex / "SKILL.md").is_file())

    def test_tracked_skills_json_is_not_overwritten(self) -> None:
        repo = self.root / "tracked_repo"
        repo.mkdir()
        self._init_git(repo)
        (repo / ".agents").mkdir()
        tracked_cfg = {"entries": [{"path": "custom/skills"}]}
        (repo / ".agents/skills.json").write_text(
            json.dumps(tracked_cfg, indent=2) + "\n", encoding="utf-8"
        )
        subprocess.run(["git", "add", ".agents/skills.json"], cwd=repo, check=True)
        subprocess.run(
            ["git", "commit", "-m", "track skills.json"],
            cwd=repo,
            check=True,
            capture_output=True,
        )

        res = dotagents_profile.cmd_apply(self.dotagents, repo, "rust")
        self.assertFalse(res["managed_skills_json"])
        self.assertEqual(res["agents_symlinks_count"], 2)
        self.assertEqual(
            json.loads((repo / ".agents/skills.json").read_text(encoding="utf-8")),
            tracked_cfg,
        )
        self.assertTrue(
            (repo / ".agents/skills/rust-best-practices/SKILL.md").is_file()
        )

    def test_unknown_profile_exits_2_and_pinned_mismatch_exits_1(self) -> None:
        ws = self.root / "err_ws"
        ws.mkdir()
        rc_unknown = dotagents_profile.main(
            [
                "--dotagents",
                str(self.dotagents),
                "apply",
                "--dir",
                str(ws),
                "--profile",
                "bogus",
            ]
        )
        self.assertEqual(rc_unknown, 2)

        ext_repo = self.dotagents / "external/cc-skills-golang"
        self._init_git(ext_repo)
        subprocess.run(["git", "add", "."], cwd=ext_repo, check=True)
        subprocess.run(
            ["git", "commit", "-m", "ext"],
            cwd=ext_repo,
            check=True,
            capture_output=True,
        )
        rc_mismatch = dotagents_profile.main(
            [
                "--dotagents",
                str(self.dotagents),
                "apply",
                "--dir",
                str(ws),
                "--profile",
                "go",
            ]
        )
        self.assertEqual(rc_mismatch, 1)

    def test_layered_extra_catalog_via_cli_and_env(self) -> None:
        extra_dir = self.root / "extra-skills"
        write_skill(extra_dir / "profiles/custom-ops", "custom-ssh-ops")
        extra_catalog = extra_dir / "profiles.json"
        extra_catalog.write_text(
            json.dumps(
                {
                    "version": 1,
                    "profiles": {
                        "custom-ops": {
                            "description": "Custom ops skills",
                            "sources": [
                                {"type": "local", "path": "profiles/custom-ops"}
                            ],
                        }
                    },
                },
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )

        ws = self.root / "extra_ws"
        ws.mkdir()
        rc = dotagents_profile.main(
            [
                "--dotagents",
                str(self.dotagents),
                "--catalog",
                str(extra_catalog),
                "apply",
                "--dir",
                str(ws),
                "--profile",
                "python,custom-ops",
            ]
        )
        self.assertEqual(rc, 0)
        self.assertTrue((ws / ".claude/skills/ruff/SKILL.md").is_file())
        self.assertTrue((ws / ".claude/skills/custom-ssh-ops/SKILL.md").is_file())
        self.assertTrue((ws / ".codex/skills/ruff/SKILL.md").is_file())
        self.assertTrue((ws / ".codex/skills/custom-ssh-ops/SKILL.md").is_file())

        # Also verify DOTAGENTS_EXTRA_PROFILES_MANIFEST env discovery
        old_env = os.environ.get("DOTAGENTS_EXTRA_PROFILES_MANIFEST")
        os.environ["DOTAGENTS_EXTRA_PROFILES_MANIFEST"] = str(extra_catalog)
        try:
            listed = dotagents_profile.cmd_list(self.dotagents)
            self.assertIn("custom-ops", listed["profiles"])
        finally:
            if old_env is None:
                os.environ.pop("DOTAGENTS_EXTRA_PROFILES_MANIFEST", None)
            else:
                os.environ["DOTAGENTS_EXTRA_PROFILES_MANIFEST"] = old_env


if __name__ == "__main__":
    unittest.main()
