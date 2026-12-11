#!/usr/bin/env python3
"""Offline unit tests for report-friction."""

from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from typing import Any

_SCRIPT_DIR = Path(__file__).resolve().parent
SCRIPT_PATH = _SCRIPT_DIR / "report-friction"

_LOADER = importlib.machinery.SourceFileLoader("report_friction", str(SCRIPT_PATH))
_SPEC = importlib.util.spec_from_loader("report_friction", _LOADER)
assert _SPEC is not None and _SPEC.loader is not None
report_friction: Any = importlib.util.module_from_spec(_SPEC)
sys.modules["report_friction"] = report_friction
_SPEC.loader.exec_module(report_friction)

EXPECTED_KEYS = {
    "ts",
    "host",
    "container",
    "cwd",
    "repo",
    "category",
    "summary",
    "details",
}


class ReportFrictionTests(unittest.TestCase):
    """Verify report-friction CLI behavior, schema, and edge cases."""

    def _run_cli(
        self,
        args: list[str],
        *,
        env: dict[str, str] | None = None,
        cwd: Path | None = None,
    ) -> subprocess.CompletedProcess[str]:
        run_env = os.environ.copy()
        if env:
            run_env.update(env)
        return subprocess.run(
            [sys.executable, str(SCRIPT_PATH), *args],
            text=True,
            capture_output=True,
            env=run_env,
            cwd=str(cwd) if cwd else None,
            check=False,
        )

    def test_append_creates_parent_dirs_and_writes_compact_jsonl_schema(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            log_file = Path(tmp) / "nested" / "logs" / "harness-friction.jsonl"
            proc1 = self._run_cli(
                [
                    "--category",
                    "tool",
                    "--summary",
                    "Missing rg binary",
                    "--details",
                    "Fell back to grep",
                    "--repo",
                    "adri4nlm/dotagents",
                    "--log-file",
                    str(log_file),
                ]
            )
            self.assertEqual(proc1.returncode, 0, proc1.stderr)
            self.assertTrue(log_file.is_file())

            proc2 = self._run_cli(
                [
                    "--category",
                    "hook",
                    "--summary",
                    "PreToolUse rejected valid edit",
                    "--log-file",
                    str(log_file),
                ]
            )
            self.assertEqual(proc2.returncode, 0, proc2.stderr)

            lines = log_file.read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(lines), 2)
            # Compact JSONL has no spaces after separators
            self.assertNotIn(": ", lines[0])

            first = json.loads(lines[0])
            self.assertEqual(set(first.keys()), EXPECTED_KEYS)
            self.assertEqual(first["category"], "tool")
            self.assertEqual(first["summary"], "Missing rg binary")
            self.assertEqual(first["details"], "Fell back to grep")
            self.assertEqual(first["repo"], "adri4nlm/dotagents")
            self.assertIsInstance(first["container"], bool)
            self.assertIsInstance(first["host"], str)
            self.assertTrue(first["host"])
            self.assertIsInstance(first["cwd"], str)
            self.assertTrue(first["ts"].endswith("Z"))
            datetime.fromisoformat(first["ts"])

            second = json.loads(lines[1])
            self.assertEqual(set(second.keys()), EXPECTED_KEYS)
            self.assertIsNone(second["details"])
            self.assertIsNone(second["repo"])
            self.assertEqual(second["category"], "hook")

    def test_json_output_on_append_and_list_with_limit(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            log_file = Path(tmp) / "friction.jsonl"
            for idx in range(5):
                proc = self._run_cli(
                    [
                        "--category",
                        "env",
                        "--summary",
                        f"Issue {idx}",
                        "--log-file",
                        str(log_file),
                        "--json",
                    ]
                )
                self.assertEqual(proc.returncode, 0, proc.stderr)
                payload = json.loads(proc.stdout.strip())
                self.assertEqual(set(payload.keys()), EXPECTED_KEYS)
                self.assertEqual(payload["summary"], f"Issue {idx}")

            list_proc = self._run_cli(
                [
                    "--list",
                    "--limit",
                    "2",
                    "--json",
                    "--log-file",
                    str(log_file),
                ]
            )
            self.assertEqual(list_proc.returncode, 0, list_proc.stderr)
            listed = json.loads(list_proc.stdout.strip())
            self.assertEqual(len(listed), 2)
            self.assertEqual([e["summary"] for e in listed], ["Issue 3", "Issue 4"])

            human_proc = self._run_cli(
                [
                    "--list",
                    "--limit",
                    "2",
                    "--log-file",
                    str(log_file),
                ]
            )
            self.assertEqual(human_proc.returncode, 0, human_proc.stderr)
            self.assertIn("Issue 3", human_proc.stdout)
            self.assertIn("Issue 4", human_proc.stdout)
            self.assertNotIn("Issue 0", human_proc.stdout)

    def test_invalid_category_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            log_file = Path(tmp) / "friction.jsonl"
            proc = self._run_cli(
                [
                    "--category",
                    "bogus",
                    "--summary",
                    "Should fail",
                    "--log-file",
                    str(log_file),
                ]
            )
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn("invalid choice", proc.stderr)
            self.assertFalse(log_file.exists())

    def test_missing_required_args_and_empty_list(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            log_file = Path(tmp) / "missing.jsonl"
            proc_missing = self._run_cli(["--category", "other"])
            self.assertNotEqual(proc_missing.returncode, 0)

            proc_empty = self._run_cli(
                ["--list", "--json", "--log-file", str(log_file)]
            )
            self.assertEqual(proc_empty.returncode, 0, proc_empty.stderr)
            self.assertEqual(json.loads(proc_empty.stdout.strip()), [])

    def test_default_log_file_uses_home_and_container_detection(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            proc = self._run_cli(
                [
                    "--category",
                    "credential",
                    "--summary",
                    "Token expired",
                    "--json",
                ],
                env={"HOME": tmp, "DOTAGENTS_AGENT_HOME": "/sandbox/agent-home"},
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            expected_path = Path(tmp) / ".agents" / "logs" / "harness-friction.jsonl"
            self.assertTrue(expected_path.is_file())
            record = json.loads(proc.stdout.strip())
            self.assertTrue(record["container"])

            non_existent = Path(tmp) / "no-dockerenv"
            self.assertFalse(
                report_friction.detect_container(env={}, dockerenv_path=non_existent)
            )
            self.assertTrue(
                report_friction.detect_container(
                    env={"DEVCONTAINER": "true"}, dockerenv_path=non_existent
                )
            )
            self.assertTrue(
                report_friction.detect_container(
                    env={"REMOTE_CONTAINERS": "1"}, dockerenv_path=non_existent
                )
            )
            dockerenv = Path(tmp) / ".dockerenv"
            dockerenv.write_text("", encoding="utf-8")
            self.assertTrue(
                report_friction.detect_container(env={}, dockerenv_path=dockerenv)
            )


if __name__ == "__main__":
    unittest.main()
