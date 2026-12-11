#!/usr/bin/env python3
"""Offline unit tests for ci-watch."""

from __future__ import annotations

import importlib.machinery
import importlib.util
import io
import json
import re
import subprocess
import sys
import tempfile
import unittest
from collections.abc import Callable
from pathlib import Path
from typing import Any

_SCRIPT_DIR = Path(__file__).resolve().parent
SCRIPT_PATH = (
    _SCRIPT_DIR / "ci-watch.py"
    if (_SCRIPT_DIR / "ci-watch.py").is_file()
    else _SCRIPT_DIR / "ci-watch"
)
LOADER = importlib.machinery.SourceFileLoader("ci_watch", str(SCRIPT_PATH))
SPEC = importlib.util.spec_from_loader("ci_watch", LOADER)
assert SPEC is not None and SPEC.loader is not None
ci_watch = importlib.util.module_from_spec(SPEC)
sys.modules["ci_watch"] = ci_watch
SPEC.loader.exec_module(ci_watch)

FULL_SHA = "a" * 40
NEW_SHA = "b" * 40


class FakeClock:
    """Deterministic monotonic clock advanced by fake sleep."""

    def __init__(self, start: float = 0.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


class RouteRunner:
    """Mock subprocess runner dispatching ``gh`` calls to endpoint handlers."""

    def __init__(
        self,
        handlers: dict[str, Callable[[], subprocess.CompletedProcess[str]] | Any],
    ) -> None:
        self.handlers = handlers
        self.calls: list[list[str]] = []

    def __call__(
        self,
        cmd: list[str],
        *,
        check: bool = False,
        capture_output: bool = True,
        text: bool = True,
    ) -> subprocess.CompletedProcess[str]:
        self.calls.append(list(cmd))
        key = " ".join(cmd)
        if key in self.handlers:
            return self._materialize(cmd, self.handlers[key])
        if len(cmd) >= 3 and cmd[0] == "gh" and cmd[1] == "api":
            endpoint = cmd[-1]
            if endpoint in self.handlers:
                return self._materialize(cmd, self.handlers[endpoint])
        return subprocess.CompletedProcess(
            cmd, 1, stdout="", stderr=f"HTTP 404 Not Found: {key}"
        )

    @staticmethod
    def _materialize(
        cmd: list[str],
        val: Any,
    ) -> subprocess.CompletedProcess[str]:
        if callable(val):
            val = val()
        if isinstance(val, subprocess.CompletedProcess):
            return val
        if isinstance(val, str):
            return subprocess.CompletedProcess(cmd, 0, stdout=val, stderr="")
        return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(val), stderr="")


def _ok_status() -> dict[str, Any]:
    return {"state": "pending", "statuses": []}


class CiWatchTests(unittest.TestCase):
    """Verify early-alert detection, cursor resumption, and edge cases."""

    def test_resolve_target_for_pr_run_branch_and_short_sha(self) -> None:
        runner = RouteRunner(
            {
                "repos/example/backend/pulls/42": {
                    "head": {"sha": FULL_SHA},
                    "html_url": "https://github.com/example/backend/pull/42",
                },
                "repos/example/backend/actions/runs/9001": {
                    "head_sha": FULL_SHA,
                    "html_url": "https://github.com/example/backend/actions/runs/9001",
                },
                "repos/example/backend/commits/dev": {
                    "sha": FULL_SHA,
                    "html_url": f"https://github.com/example/backend/commit/{FULL_SHA}",
                },
                "repos/example/backend/commits/aaaaaaa": {
                    "sha": FULL_SHA,
                    "html_url": f"https://github.com/example/backend/commit/{FULL_SHA}",
                },
            }
        )

        pr_target = ci_watch.resolve_target(
            repo="example/backend",
            pr=42,
            run_id=None,
            branch=None,
            sha=None,
            runner=runner,
        )
        self.assertEqual(pr_target.kind, "pr")
        self.assertEqual(pr_target.sha, FULL_SHA)
        self.assertEqual(pr_target.pr_number, 42)

        run_target = ci_watch.resolve_target(
            repo="example/backend",
            pr=None,
            run_id=9001,
            branch=None,
            sha=None,
            runner=runner,
        )
        self.assertEqual(run_target.kind, "run")
        self.assertEqual(run_target.run_id, 9001)
        self.assertEqual(run_target.sha, FULL_SHA)

        branch_target = ci_watch.resolve_target(
            repo="example/backend",
            pr=None,
            run_id=None,
            branch="dev",
            sha=None,
            runner=runner,
        )
        self.assertEqual(branch_target.kind, "branch")
        self.assertEqual(branch_target.sha, FULL_SHA)

        sha_target = ci_watch.resolve_target(
            repo="example/backend",
            pr=None,
            run_id=None,
            branch=None,
            sha="aaaaaaa",
            runner=runner,
        )
        self.assertEqual(sha_target.kind, "sha")
        self.assertEqual(sha_target.sha, FULL_SHA)

    def test_live_annotation_failure_groups_into_single_alert(self) -> None:
        target = ci_watch.WatchTarget(repo="example/backend", kind="sha", sha=FULL_SHA)
        runner = RouteRunner(
            {
                f"repos/example/backend/commits/{FULL_SHA}/check-runs?per_page=100&page=1": {
                    "total_count": 1,
                    "check_runs": [
                        {
                            "id": 101,
                            "name": "Go Test",
                            "status": "in_progress",
                            "conclusion": None,
                            "app": {"slug": "github-actions"},
                            "output": {"annotations_count": 3},
                            "details_url": "https://github.com/example/backend/runs/101",
                        }
                    ],
                },
                f"repos/example/backend/actions/runs?head_sha={FULL_SHA}&per_page=100&page=1": {
                    "total_count": 1,
                    "workflow_runs": [
                        {"id": 500, "name": "CI", "status": "in_progress"}
                    ],
                },
                "repos/example/backend/actions/runs/500/jobs?per_page=100&page=1": {
                    "total_count": 1,
                    "jobs": [
                        {
                            "id": 101,
                            "name": "Go Test",
                            "status": "in_progress",
                            "conclusion": None,
                            "steps": [
                                {
                                    "number": 3,
                                    "name": "Run go test",
                                    "status": "in_progress",
                                    "conclusion": None,
                                }
                            ],
                        }
                    ],
                },
                "repos/example/backend/check-runs/101/annotations?per_page=50": [
                    {
                        "annotation_level": "warning",
                        "path": "pkg/a.go",
                        "start_line": 10,
                        "title": "unused",
                        "message": "ignore warning",
                    },
                    {
                        "annotation_level": "failure",
                        "path": "pkg/b.go",
                        "start_line": 22,
                        "title": "TestFail",
                        "message": "expected 1, got 2",
                    },
                    {
                        "annotation_level": "failure",
                        "path": "pkg/c.go",
                        "start_line": 44,
                        "title": "TestPanic",
                        "message": "nil dereference",
                    },
                ],
                f"repos/example/backend/commits/{FULL_SHA}/status": _ok_status(),
            }
        )
        out = io.StringIO()
        clock = FakeClock()
        rc, events = ci_watch.watch_ci(
            target,
            ci_watch.WatchConfig(json_output=True),
            runner=runner,
            clock=clock,
            sleep_fn=clock.sleep,
            out=out,
        )
        self.assertEqual(rc, ci_watch.EXIT_FAILURE)
        self.assertEqual(len(events), 1)
        alert = events[0]["failures"][0]
        self.assertEqual(alert["kind"], "annotation_failure")
        self.assertEqual(len(alert["annotations"]), 2)
        self.assertTrue(events[0]["still_running"])

    def test_step_failure_in_running_job_fires_before_job_finishes(self) -> None:
        target = ci_watch.WatchTarget(repo="example/web", kind="sha", sha=FULL_SHA)
        runner = RouteRunner(
            {
                f"repos/example/web/commits/{FULL_SHA}/check-runs?per_page=100&page=1": {
                    "total_count": 1,
                    "check_runs": [
                        {
                            "id": 201,
                            "name": "suites (1/4)",
                            "status": "in_progress",
                            "app": {"slug": "github-actions"},
                            "output": {"annotations_count": 1},
                        }
                    ],
                },
                f"repos/example/web/actions/runs?head_sha={FULL_SHA}&per_page=100&page=1": {
                    "total_count": 1,
                    "workflow_runs": [
                        {"id": 600, "name": "CI", "status": "in_progress"}
                    ],
                },
                "repos/example/web/actions/runs/600/jobs?per_page=100&page=1": {
                    "total_count": 1,
                    "jobs": [
                        {
                            "id": 201,
                            "name": "suites (1/4)",
                            "status": "in_progress",
                            "conclusion": None,
                            "html_url": "https://github.com/example/web/actions/runs/600/job/201",
                            "steps": [
                                {
                                    "number": 2,
                                    "name": "Browser and unit suites",
                                    "status": "completed",
                                    "conclusion": "failure",
                                },
                                {
                                    "number": 3,
                                    "name": "Upload failure screenshots",
                                    "status": "in_progress",
                                    "conclusion": None,
                                },
                            ],
                        }
                    ],
                },
                "repos/example/web/check-runs/201/annotations?per_page=50": [
                    {
                        "annotation_level": "failure",
                        "path": "frontend/tests/canvas.spec.ts",
                        "start_line": 88,
                        "title": "AssertionError",
                        "message": "Canvas node missing",
                    }
                ],
                f"repos/example/web/commits/{FULL_SHA}/status": _ok_status(),
            }
        )
        clock = FakeClock()
        rc, events = ci_watch.watch_ci(
            target,
            ci_watch.WatchConfig(json_output=True),
            runner=runner,
            clock=clock,
            sleep_fn=clock.sleep,
            out=io.StringIO(),
        )
        self.assertEqual(rc, ci_watch.EXIT_FAILURE)
        alert = events[0]["failures"][0]
        self.assertEqual(alert["kind"], "step_failure")
        self.assertEqual(alert["step_name"], "Browser and unit suites")
        self.assertEqual(alert["step_number"], 2)
        self.assertEqual(len(alert["annotations"]), 1)

    def test_completed_job_failure_cleans_logs_and_handles_missing_logs(self) -> None:
        raw_log = (
            "2026-12-10T10:00:01.123456Z \x1b[31m##[error]Process completed with exit code 1.\x1b[0m\n"
            "2026-12-10T10:00:02.000000Z FAIL\tinternal/auth\t0.12s\n"
        )
        cleaned = ci_watch.clean_log_tail(raw_log, max_lines=10)
        self.assertNotIn("\x1b[", cleaned)
        self.assertNotIn("2026-12-10T10:00:01", cleaned)
        self.assertIn("##[error]Process completed with exit code 1.", cleaned)

        target = ci_watch.WatchTarget(
            repo="example/backend", kind="run", sha=FULL_SHA, run_id=700
        )
        runner = RouteRunner(
            {
                f"repos/example/backend/commits/{FULL_SHA}/check-runs?per_page=100&page=1": {
                    "total_count": 1,
                    "check_runs": [
                        {
                            "id": 301,
                            "name": "Lint",
                            "status": "completed",
                            "conclusion": "failure",
                            "output": {"annotations_count": 0},
                        }
                    ],
                },
                "repos/example/backend/actions/runs/700": {
                    "id": 700,
                    "name": "CI",
                    "status": "completed",
                    "conclusion": "failure",
                },
                "repos/example/backend/actions/runs/700/jobs?per_page=100&page=1": {
                    "total_count": 1,
                    "jobs": [
                        {
                            "id": 301,
                            "name": "Lint",
                            "status": "completed",
                            "conclusion": "failure",
                            "steps": [
                                {
                                    "number": 4,
                                    "name": "golangci-lint",
                                    "status": "completed",
                                    "conclusion": "failure",
                                }
                            ],
                        }
                    ],
                },
                "gh api --allow-escape-sequences repos/example/backend/actions/jobs/301/logs": subprocess.CompletedProcess(
                    [
                        "gh",
                        "api",
                        "--allow-escape-sequences",
                        "repos/example/backend/actions/jobs/301/logs",
                    ],
                    1,
                    stdout="",
                    stderr="HTTP 404 Not Found",
                ),
                "gh run view 700 --job 301 --log-failed --repo example/backend": subprocess.CompletedProcess(
                    [
                        "gh",
                        "run",
                        "view",
                        "700",
                        "--job",
                        "301",
                        "--log-failed",
                        "--repo",
                        "example/backend",
                    ],
                    1,
                    stdout="",
                    stderr="HTTP 404 Not Found",
                ),
            }
        )
        clock = FakeClock()
        rc, events = ci_watch.watch_ci(
            target,
            ci_watch.WatchConfig(json_output=True, settle_seconds=0),
            runner=runner,
            clock=clock,
            sleep_fn=clock.sleep,
            out=io.StringIO(),
        )
        self.assertEqual(rc, ci_watch.EXIT_FAILURE)
        alert = events[0]["failures"][0]
        self.assertEqual(alert["kind"], "job_failure")
        self.assertEqual(alert["log_tail"], "")
        self.assertIn("gh run view 700 --job 301 --log-failed", alert["log_note"])

    def test_log_fetch_uses_allow_escape_sequences_and_fallbacks(self) -> None:
        runner_ok = RouteRunner(
            {
                "gh api --allow-escape-sequences repos/example/web/actions/jobs/10/logs": (
                    "2026-12-10T01:01:56.013Z \x1b[31mFAIL suite assistant-automate-domains\x1b[0m\n"
                )
            }
        )
        tail, note = ci_watch._fetch_job_log_tail(
            "example/web", 50, 10, max_lines=10, runner=runner_ok
        )
        self.assertEqual(note, "")
        self.assertEqual(tail, "FAIL suite assistant-automate-domains")
        self.assertEqual(len(runner_ok.calls), 1)

        runner_old_gh = RouteRunner(
            {
                "gh api --allow-escape-sequences repos/example/web/actions/jobs/11/logs": subprocess.CompletedProcess(
                    ["gh", "api"],
                    1,
                    stdout="",
                    stderr="unknown flag: --allow-escape-sequences",
                ),
                "gh api repos/example/web/actions/jobs/11/logs": (
                    "2026-12-10T01:01:56.013Z Error: boom\n"
                ),
            }
        )
        tail2, note2 = ci_watch._fetch_job_log_tail(
            "example/web", 50, 11, max_lines=10, runner=runner_old_gh
        )
        self.assertEqual(note2, "")
        self.assertEqual(tail2, "Error: boom")

        runner_fallback = RouteRunner(
            {
                "gh api --allow-escape-sequences repos/example/web/actions/jobs/12/logs": subprocess.CompletedProcess(
                    ["gh", "api"], 1, stdout="", stderr="HTTP 422 error"
                ),
                "gh run view 50 --job 12 --log-failed --repo example/web": (
                    "suites (4/4)\tBrowser suites\t2026-12-10T01:01:56.013Z FAIL suite auth\n"
                    "suites (4/4)\tPost job\t2026-12-10T01:02:06.000Z Post job cleanup.\n"
                    "suites (4/4)\tPost job\t2026-12-10T01:02:07.000Z Cleaning up orphan processes\n"
                ),
            }
        )
        tail3, note3 = ci_watch._fetch_job_log_tail(
            "example/web", 50, 12, max_lines=10, runner=runner_fallback
        )
        self.assertEqual(note3, "")
        self.assertEqual(tail3, "FAIL suite auth")

    def test_clean_log_tail_strips_post_job_cleanup_and_keeps_error_context(
        self,
    ) -> None:
        lines = [f"2026-12-10T01:00:{i:02d}.0Z setup line {i}" for i in range(10)]
        lines.extend(
            [
                "2026-12-10T01:01:01.0Z AssertionError: expected button visible",
                "2026-12-10T01:01:02.0Z   at canvas.spec.ts:88:5",
                "2026-12-10T01:01:03.0Z FAIL suite assistant-automate-domains (6.1s, exit 1)",
                "2026-12-10T01:01:04.0Z ##[error]assistant-automate-domains",
                "2026-12-10T01:01:05.0Z PASS suite other-1",
            ]
        )
        lines.extend(
            [f"2026-12-10T01:02:{i:02d}.0Z PASS suite ok-{i}" for i in range(25)]
        )
        lines.extend(
            [
                "2026-12-10T01:03:00.0Z ##[error]Process completed with exit code 1.",
                "2026-12-10T01:03:01.0Z Post job cleanup.",
                "2026-12-10T01:03:02.0Z [command]/usr/bin/git version",
                "2026-12-10T01:03:03.0Z Cleaning up orphan processes",
            ]
        )
        cleaned = ci_watch.clean_log_tail("\n".join(lines), max_lines=15)
        self.assertNotIn("Post job cleanup", cleaned)
        self.assertNotIn("Cleaning up orphan processes", cleaned)
        self.assertIn("AssertionError: expected button visible", cleaned)
        self.assertIn("##[error]assistant-automate-domains", cleaned)
        self.assertIn("##[error]Process completed with exit code 1.", cleaned)

    def test_multi_annotation_live_alerts_and_generic_exit_noise_filtered(
        self,
    ) -> None:
        target = ci_watch.WatchTarget(repo="example/web", kind="sha", sha=FULL_SHA)
        with tempfile.TemporaryDirectory() as tmpdir:
            state_path = Path(tmpdir) / "state.json"
            phase = {"step": 1}

            def check_runs_handler() -> dict[str, Any]:
                if phase["step"] <= 2:
                    return {
                        "total_count": 1,
                        "check_runs": [
                            {
                                "id": 201,
                                "name": "suites (4/4)",
                                "status": "in_progress",
                                "app": {"slug": "github-actions"},
                                "output": {"annotations_count": 2},
                            }
                        ],
                    }
                return {
                    "total_count": 1,
                    "check_runs": [
                        {
                            "id": 201,
                            "name": "suites (4/4)",
                            "status": "completed",
                            "conclusion": "failure",
                            "app": {"slug": "github-actions"},
                            "output": {"annotations_count": 3},
                        }
                    ],
                }

            def jobs_handler() -> dict[str, Any]:
                if phase["step"] <= 2:
                    return {
                        "total_count": 1,
                        "jobs": [
                            {
                                "id": 201,
                                "name": "suites (4/4)",
                                "status": "in_progress",
                                "steps": [
                                    {
                                        "number": 5,
                                        "name": "Browser and unit suites",
                                        "status": "in_progress",
                                    }
                                ],
                            }
                        ],
                    }
                return {
                    "total_count": 1,
                    "jobs": [
                        {
                            "id": 201,
                            "name": "suites (4/4)",
                            "status": "completed",
                            "conclusion": "failure",
                            "steps": [
                                {
                                    "number": 5,
                                    "name": "Browser and unit suites",
                                    "status": "completed",
                                    "conclusion": "failure",
                                }
                            ],
                        }
                    ],
                }

            def annotations_handler() -> list[dict[str, Any]]:
                if phase["step"] == 0:
                    return [
                        {
                            "annotation_level": "failure",
                            "path": ".github",
                            "start_line": 100,
                            "title": "",
                            "message": "Process completed with exit code 1.",
                        }
                    ]
                anns = [
                    {
                        "annotation_level": "failure",
                        "path": ".github",
                        "start_line": 248,
                        "title": "Suite failed",
                        "message": "suite-one",
                    }
                ]
                if phase["step"] >= 2:
                    anns.append(
                        {
                            "annotation_level": "failure",
                            "path": ".github",
                            "start_line": 260,
                            "title": "Suite failed",
                            "message": "suite-two",
                        }
                    )
                if phase["step"] >= 3:
                    anns.append(
                        {
                            "annotation_level": "failure",
                            "path": ".github",
                            "start_line": 344,
                            "title": "",
                            "message": "Process completed with exit code 1.",
                        }
                    )
                return anns

            runner = RouteRunner(
                {
                    f"repos/example/web/commits/{FULL_SHA}/check-runs?per_page=100&page=1": check_runs_handler,
                    f"repos/example/web/actions/runs?head_sha={FULL_SHA}&per_page=100&page=1": {
                        "total_count": 1,
                        "workflow_runs": [
                            {"id": 600, "name": "CI", "status": "in_progress"}
                        ],
                    },
                    "repos/example/web/actions/runs/600/jobs?per_page=100&page=1": jobs_handler,
                    "repos/example/web/check-runs/201/annotations?per_page=50": annotations_handler,
                    f"repos/example/web/commits/{FULL_SHA}/status": _ok_status(),
                }
            )
            cfg = ci_watch.WatchConfig(
                state_file=state_path,
                json_output=True,
                settle_seconds=0,
            )

            phase["step"] = 0
            alerts0, _, _ = ci_watch.collect_snapshot(
                target, cfg, set(), {}, runner=runner
            )
            self.assertEqual(alerts0, [])

            phase["step"] = 1
            rc1, ev1 = ci_watch.watch_ci(
                target,
                cfg,
                runner=runner,
                clock=FakeClock(),
                sleep_fn=lambda _: None,
                out=io.StringIO(),
            )
            self.assertEqual(rc1, ci_watch.EXIT_FAILURE)
            self.assertEqual(
                [a["message"] for a in ev1[0]["failures"][0]["annotations"]],
                ["suite-one"],
            )

            phase["step"] = 2
            rc2, ev2 = ci_watch.watch_ci(
                target,
                cfg,
                runner=runner,
                clock=FakeClock(),
                sleep_fn=lambda _: None,
                out=io.StringIO(),
            )
            self.assertEqual(rc2, ci_watch.EXIT_FAILURE)
            self.assertEqual(
                [a["message"] for a in ev2[0]["failures"][0]["annotations"]],
                ["suite-two"],
            )

            phase["step"] = 3
            rc3, ev3 = ci_watch.watch_ci(
                target,
                cfg,
                runner=runner,
                clock=FakeClock(),
                sleep_fn=lambda _: None,
                out=io.StringIO(),
            )
            self.assertEqual(rc3, ci_watch.EXIT_FAILURE)
            self.assertEqual([e["event"] for e in ev3], ["completed_with_failures"])

    def test_legacy_status_failure_and_empty_pending_status_ignored(self) -> None:
        target = ci_watch.WatchTarget(repo="example/.github", kind="sha", sha=FULL_SHA)
        runner_pass = RouteRunner(
            {
                f"repos/example/.github/commits/{FULL_SHA}/check-runs?per_page=100&page=1": {
                    "total_count": 1,
                    "check_runs": [
                        {
                            "id": 11,
                            "name": "Validate Repo & Standards",
                            "status": "completed",
                            "conclusion": "success",
                            "app": {"slug": "github-actions"},
                            "output": {"annotations_count": 0},
                        }
                    ],
                },
                f"repos/example/.github/actions/runs?head_sha={FULL_SHA}&per_page=100&page=1": {
                    "total_count": 1,
                    "workflow_runs": [
                        {
                            "id": 22,
                            "name": "Validate Repository",
                            "status": "completed",
                            "conclusion": "success",
                        }
                    ],
                },
                "repos/example/.github/actions/runs/22/jobs?per_page=100&page=1": {
                    "total_count": 1,
                    "jobs": [
                        {
                            "id": 11,
                            "name": "Validate Repo & Standards",
                            "status": "completed",
                            "conclusion": "success",
                            "steps": [],
                        }
                    ],
                },
                f"repos/example/.github/commits/{FULL_SHA}/status": _ok_status(),
            }
        )
        clock = FakeClock()
        rc, events = ci_watch.watch_ci(
            target,
            ci_watch.WatchConfig(json_output=True, settle_seconds=0),
            runner=runner_pass,
            clock=clock,
            sleep_fn=clock.sleep,
            out=io.StringIO(),
        )
        self.assertEqual(rc, ci_watch.EXIT_ALL_PASSED)
        self.assertEqual(events[-1]["event"], "all_passed")

        runner_fail = RouteRunner(
            {
                f"repos/example/.github/commits/{FULL_SHA}/check-runs?per_page=100&page=1": {
                    "total_count": 0,
                    "check_runs": [],
                },
                f"repos/example/.github/actions/runs?head_sha={FULL_SHA}&per_page=100&page=1": {
                    "total_count": 1,
                    "workflow_runs": [
                        {"id": 23, "name": "CI", "status": "in_progress"}
                    ],
                },
                "repos/example/.github/actions/runs/23/jobs?per_page=100&page=1": {
                    "total_count": 1,
                    "jobs": [
                        {
                            "id": 12,
                            "name": "Test",
                            "status": "in_progress",
                            "steps": [],
                        }
                    ],
                },
                f"repos/example/.github/commits/{FULL_SHA}/status": {
                    "state": "failure",
                    "statuses": [
                        {
                            "id": 999,
                            "context": "Merge Readiness Gate",
                            "state": "failure",
                            "description": "Blocked by ai:draft",
                            "target_url": "https://github.com/example/.github/pull/1",
                        }
                    ],
                },
            }
        )
        rc_fail, events_fail = ci_watch.watch_ci(
            target,
            ci_watch.WatchConfig(json_output=True),
            runner=runner_fail,
            clock=FakeClock(),
            sleep_fn=lambda _: None,
            out=io.StringIO(),
        )
        self.assertEqual(rc_fail, ci_watch.EXIT_FAILURE)
        self.assertEqual(events_fail[0]["failures"][0]["kind"], "status_failure")
        self.assertEqual(events_fail[0]["failures"][0]["name"], "Merge Readiness Gate")

    def test_state_file_resume_dedup_completion_failure_and_sha_reset(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            state_path = Path(tmpdir) / "watch-state.json"
            target = ci_watch.WatchTarget(repo="example/backend", kind="sha", sha=FULL_SHA)

            phase = {"step": 1}

            def jobs_handler() -> dict[str, Any]:
                if phase["step"] == 1:
                    return {
                        "total_count": 2,
                        "jobs": [
                            {
                                "id": 101,
                                "name": "Unit",
                                "status": "in_progress",
                                "steps": [
                                    {
                                        "number": 2,
                                        "name": "go test",
                                        "status": "completed",
                                        "conclusion": "failure",
                                    }
                                ],
                            },
                            {
                                "id": 102,
                                "name": "Integration",
                                "status": "in_progress",
                                "steps": [],
                            },
                        ],
                    }
                if phase["step"] == 2:
                    return {
                        "total_count": 2,
                        "jobs": [
                            {
                                "id": 101,
                                "name": "Unit",
                                "status": "completed",
                                "conclusion": "failure",
                                "steps": [
                                    {
                                        "number": 2,
                                        "name": "go test",
                                        "status": "completed",
                                        "conclusion": "failure",
                                    }
                                ],
                            },
                            {
                                "id": 102,
                                "name": "Integration",
                                "status": "in_progress",
                                "steps": [
                                    {
                                        "number": 3,
                                        "name": "docker test",
                                        "status": "completed",
                                        "conclusion": "failure",
                                    }
                                ],
                            },
                        ],
                    }
                return {
                    "total_count": 2,
                    "jobs": [
                        {
                            "id": 101,
                            "name": "Unit",
                            "status": "completed",
                            "conclusion": "failure",
                            "steps": [],
                        },
                        {
                            "id": 102,
                            "name": "Integration",
                            "status": "completed",
                            "conclusion": "success",
                            "steps": [],
                        },
                    ],
                }

            runner = RouteRunner(
                {
                    f"repos/example/backend/commits/{FULL_SHA}/check-runs?per_page=100&page=1": {
                        "total_count": 0,
                        "check_runs": [],
                    },
                    f"repos/example/backend/actions/runs?head_sha={FULL_SHA}&per_page=100&page=1": {
                        "total_count": 1,
                        "workflow_runs": [
                            {"id": 800, "name": "CI", "status": "in_progress"}
                        ],
                    },
                    "repos/example/backend/actions/runs/800/jobs?per_page=100&page=1": jobs_handler,
                    f"repos/example/backend/commits/{FULL_SHA}/status": _ok_status(),
                }
            )
            cfg = ci_watch.WatchConfig(
                state_file=state_path,
                json_output=True,
                settle_seconds=0,
            )

            rc1, ev1 = ci_watch.watch_ci(
                target,
                cfg,
                runner=runner,
                clock=FakeClock(),
                sleep_fn=lambda _: None,
                out=io.StringIO(),
            )
            self.assertEqual(rc1, ci_watch.EXIT_FAILURE)
            self.assertEqual([f["entity_key"] for f in ev1[0]["failures"]], ["job:101"])

            phase["step"] = 2
            rc2, ev2 = ci_watch.watch_ci(
                target,
                cfg,
                runner=runner,
                clock=FakeClock(),
                sleep_fn=lambda _: None,
                out=io.StringIO(),
            )
            self.assertEqual(rc2, ci_watch.EXIT_FAILURE)
            self.assertEqual([f["entity_key"] for f in ev2[0]["failures"]], ["job:102"])

            phase["step"] = 3
            rc3, ev3 = ci_watch.watch_ci(
                target,
                cfg,
                runner=runner,
                clock=FakeClock(),
                sleep_fn=lambda _: None,
                out=io.StringIO(),
            )
            self.assertEqual(rc3, ci_watch.EXIT_FAILURE)
            self.assertEqual(ev3[-1]["event"], "completed_with_failures")

            self.assertEqual(
                ci_watch.load_state_file(state_path, "example/backend", NEW_SHA),
                (set(), set()),
            )
            seen_entities, _ = ci_watch.load_state_file(
                state_path, "example/backend", FULL_SHA
            )
            self.assertEqual(seen_entities, {"job:101", "job:102"})

    def test_pr_superseded_mid_watch_returns_exit_4(self) -> None:
        target = ci_watch.WatchTarget(
            repo="example/backend", kind="pr", sha=FULL_SHA, pr_number=19
        )
        poll = {"count": 0}

        def pr_handler() -> dict[str, Any]:
            poll["count"] += 1
            sha_val = FULL_SHA if poll["count"] == 1 else NEW_SHA
            return {"head": {"sha": sha_val}}

        runner = RouteRunner(
            {
                "repos/example/backend/pulls/19": pr_handler,
                f"repos/example/backend/commits/{FULL_SHA}/check-runs?per_page=100&page=1": {
                    "total_count": 0,
                    "check_runs": [],
                },
                f"repos/example/backend/actions/runs?head_sha={FULL_SHA}&per_page=100&page=1": {
                    "total_count": 1,
                    "workflow_runs": [{"id": 900, "name": "CI", "status": "queued"}],
                },
                f"repos/example/backend/commits/{FULL_SHA}/status": _ok_status(),
            }
        )
        clock = FakeClock()
        rc, events = ci_watch.watch_ci(
            target,
            ci_watch.WatchConfig(interval=5.0, json_output=True),
            runner=runner,
            clock=clock,
            sleep_fn=clock.sleep,
            out=io.StringIO(),
        )
        self.assertEqual(rc, ci_watch.EXIT_SUPERSEDED)
        self.assertEqual(events[-1]["event"], "superseded")
        self.assertEqual(events[-1]["new_sha"], NEW_SHA)

    def test_startup_grace_waits_then_times_out_when_no_checks(self) -> None:
        target = ci_watch.WatchTarget(repo="example/backend", kind="sha", sha=FULL_SHA)
        runner = RouteRunner(
            {
                f"repos/example/backend/commits/{FULL_SHA}/check-runs?per_page=100&page=1": {
                    "total_count": 0,
                    "check_runs": [],
                },
                f"repos/example/backend/actions/runs?head_sha={FULL_SHA}&per_page=100&page=1": {
                    "total_count": 0,
                    "workflow_runs": [],
                },
                f"repos/example/backend/commits/{FULL_SHA}/status": _ok_status(),
            }
        )
        clock = FakeClock()
        rc, events = ci_watch.watch_ci(
            target,
            ci_watch.WatchConfig(
                interval=10.0,
                startup_grace=25.0,
                timeout=100.0,
                json_output=True,
            ),
            runner=runner,
            clock=clock,
            sleep_fn=clock.sleep,
            out=io.StringIO(),
        )
        self.assertEqual(rc, ci_watch.EXIT_TIMEOUT)
        self.assertEqual(events[-1]["event"], "no_checks_appeared")
        self.assertGreaterEqual(clock.now, 25.0)

    def test_stream_mode_emits_ndjson_for_multiple_polls_until_done(self) -> None:
        target = ci_watch.WatchTarget(repo="example/backend", kind="sha", sha=FULL_SHA)
        poll = {"n": 0}

        def jobs_handler() -> dict[str, Any]:
            poll["n"] += 1
            if poll["n"] == 1:
                return {
                    "total_count": 2,
                    "jobs": [
                        {
                            "id": 101,
                            "name": "Lint",
                            "status": "in_progress",
                            "steps": [
                                {
                                    "number": 2,
                                    "name": "ruff",
                                    "status": "completed",
                                    "conclusion": "failure",
                                }
                            ],
                        },
                        {
                            "id": 102,
                            "name": "Test",
                            "status": "in_progress",
                            "steps": [],
                        },
                    ],
                }
            if poll["n"] == 2:
                return {
                    "total_count": 2,
                    "jobs": [
                        {
                            "id": 101,
                            "name": "Lint",
                            "status": "completed",
                            "conclusion": "failure",
                            "steps": [],
                        },
                        {
                            "id": 102,
                            "name": "Test",
                            "status": "in_progress",
                            "steps": [
                                {
                                    "number": 3,
                                    "name": "pytest",
                                    "status": "completed",
                                    "conclusion": "failure",
                                }
                            ],
                        },
                    ],
                }
            return {
                "total_count": 2,
                "jobs": [
                    {
                        "id": 101,
                        "name": "Lint",
                        "status": "completed",
                        "conclusion": "failure",
                        "steps": [],
                    },
                    {
                        "id": 102,
                        "name": "Test",
                        "status": "completed",
                        "conclusion": "failure",
                        "steps": [],
                    },
                ],
            }

        runner = RouteRunner(
            {
                f"repos/example/backend/commits/{FULL_SHA}/check-runs?per_page=100&page=1": {
                    "total_count": 0,
                    "check_runs": [],
                },
                f"repos/example/backend/actions/runs?head_sha={FULL_SHA}&per_page=100&page=1": {
                    "total_count": 1,
                    "workflow_runs": [
                        {"id": 910, "name": "CI", "status": "in_progress"}
                    ],
                },
                "repos/example/backend/actions/runs/910/jobs?per_page=100&page=1": jobs_handler,
                f"repos/example/backend/commits/{FULL_SHA}/status": _ok_status(),
            }
        )
        out = io.StringIO()
        clock = FakeClock()
        rc, _ = ci_watch.watch_ci(
            target,
            ci_watch.WatchConfig(
                mode="stream",
                interval=5.0,
                settle_seconds=0,
                json_output=True,
            ),
            runner=runner,
            clock=clock,
            sleep_fn=clock.sleep,
            out=out,
        )
        self.assertEqual(rc, ci_watch.EXIT_FAILURE)
        lines = [json.loads(line) for line in out.getvalue().strip().splitlines()]
        self.assertEqual(
            [line["event"] for line in lines],
            [
                "watch_started",
                "early_failure",
                "early_failure",
                "completed_with_failures",
            ],
        )

    def test_filters_strict_job_only_and_ignore_cancelled(self) -> None:
        target = ci_watch.WatchTarget(repo="example/backend", kind="sha", sha=FULL_SHA)
        runner = RouteRunner(
            {
                f"repos/example/backend/commits/{FULL_SHA}/check-runs?per_page=100&page=1": {
                    "total_count": 1,
                    "check_runs": [
                        {
                            "id": 401,
                            "name": "Lint",
                            "status": "in_progress",
                            "app": {"slug": "github-actions"},
                            "output": {"annotations_count": 1},
                        }
                    ],
                },
                f"repos/example/backend/actions/runs?head_sha={FULL_SHA}&per_page=100&page=1": {
                    "total_count": 1,
                    "workflow_runs": [
                        {"id": 920, "name": "CI", "status": "in_progress"}
                    ],
                },
                "repos/example/backend/actions/runs/920/jobs?per_page=100&page=1": {
                    "total_count": 3,
                    "jobs": [
                        {
                            "id": 401,
                            "name": "Lint",
                            "status": "in_progress",
                            "steps": [
                                {
                                    "number": 1,
                                    "name": "Optional warning",
                                    "status": "completed",
                                    "conclusion": "failure",
                                }
                            ],
                        },
                        {
                            "id": 402,
                            "name": "Flaky Preview",
                            "status": "completed",
                            "conclusion": "failure",
                            "steps": [],
                        },
                        {
                            "id": 403,
                            "name": "Superseded Job",
                            "status": "completed",
                            "conclusion": "cancelled",
                            "steps": [],
                        },
                    ],
                },
                f"repos/example/backend/commits/{FULL_SHA}/status": _ok_status(),
            }
        )
        alerts, failed, summary = ci_watch.collect_snapshot(
            target,
            ci_watch.WatchConfig(
                ignore_checks=(re.compile(r"Flaky"),),
                ignore_steps=(re.compile(r"Optional"),),
                strict_job_only=True,
                ignore_cancelled=True,
            ),
            seen_entities=set(),
            completed_ok_runs={},
            runner=runner,
        )
        self.assertEqual(alerts, [])
        self.assertEqual(failed, set())
        self.assertEqual(summary["total"], 2)
        self.assertEqual(summary["pending"], 1)
        self.assertEqual(summary["passed"], 1)

    def test_concurrency_superseded_cancelled_runs_auto_ignored_while_sole_cancel_alerts(
        self,
    ) -> None:
        target = ci_watch.WatchTarget(
            repo="example/.github", kind="pr", sha=FULL_SHA, pr_number=68
        )

        # Case A: older run id=10 cancelled by concurrency while newer run id=20 succeeded.
        runner_superseded = RouteRunner(
            {
                "repos/example/.github/pulls/68": {"head": {"sha": FULL_SHA}},
                f"repos/example/.github/commits/{FULL_SHA}/check-runs?per_page=100&page=1": {
                    "total_count": 2,
                    "check_runs": [
                        {
                            "id": 100,
                            "name": "PR Standards (base-trusted)",
                            "status": "completed",
                            "conclusion": "cancelled",
                            "app": {"slug": "github-actions"},
                            "details_url": "https://github.com/example/.github/actions/runs/10/job/100",
                            "output": {"annotations_count": 0},
                        },
                        {
                            "id": 200,
                            "name": "PR Standards (base-trusted)",
                            "status": "completed",
                            "conclusion": "success",
                            "app": {"slug": "github-actions"},
                            "details_url": "https://github.com/example/.github/actions/runs/20/job/200",
                            "output": {"annotations_count": 0},
                        },
                    ],
                },
                f"repos/example/.github/actions/runs?head_sha={FULL_SHA}&per_page=100&page=1": {
                    "total_count": 2,
                    "workflow_runs": [
                        {
                            "id": 10,
                            "workflow_id": 442870160,
                            "name": "Hub PR Standards",
                            "event": "pull_request_target",
                            "status": "completed",
                            "conclusion": "cancelled",
                        },
                        {
                            "id": 20,
                            "workflow_id": 442870160,
                            "name": "Hub PR Standards",
                            "event": "pull_request_target",
                            "status": "completed",
                            "conclusion": "success",
                        },
                    ],
                },
                "repos/example/.github/actions/runs/20/jobs?per_page=100&page=1": {
                    "total_count": 1,
                    "jobs": [
                        {
                            "id": 200,
                            "name": "PR Standards (base-trusted)",
                            "status": "completed",
                            "conclusion": "success",
                            "steps": [],
                        }
                    ],
                },
                f"repos/example/.github/commits/{FULL_SHA}/status": _ok_status(),
            }
        )
        rc, events = ci_watch.watch_ci(
            target,
            ci_watch.WatchConfig(json_output=True, settle_seconds=0),
            runner=runner_superseded,
            clock=FakeClock(),
            sleep_fn=lambda _: None,
            out=io.StringIO(),
        )
        self.assertEqual(rc, ci_watch.EXIT_ALL_PASSED)
        self.assertEqual(events[-1]["event"], "all_passed")
        self.assertFalse(
            any("runs/10/jobs" in " ".join(c) for c in runner_superseded.calls)
        )

        # Case B: sole run id=30 of a workflow is cancelled -> must still alert.
        runner_sole_cancel = RouteRunner(
            {
                "repos/example/.github/pulls/68": {"head": {"sha": FULL_SHA}},
                f"repos/example/.github/commits/{FULL_SHA}/check-runs?per_page=100&page=1": {
                    "total_count": 1,
                    "check_runs": [
                        {
                            "id": 300,
                            "name": "Validate Repo & Standards",
                            "status": "completed",
                            "conclusion": "cancelled",
                            "app": {"slug": "github-actions"},
                            "details_url": "https://github.com/example/.github/actions/runs/30/job/300",
                            "output": {"annotations_count": 0},
                        }
                    ],
                },
                f"repos/example/.github/actions/runs?head_sha={FULL_SHA}&per_page=100&page=1": {
                    "total_count": 1,
                    "workflow_runs": [
                        {
                            "id": 30,
                            "workflow_id": 430638770,
                            "name": "Validate Repository",
                            "event": "pull_request",
                            "status": "completed",
                            "conclusion": "cancelled",
                        }
                    ],
                },
                "repos/example/.github/actions/runs/30/jobs?per_page=100&page=1": {
                    "total_count": 1,
                    "jobs": [
                        {
                            "id": 300,
                            "name": "Validate Repo & Standards",
                            "status": "completed",
                            "conclusion": "cancelled",
                            "steps": [],
                        }
                    ],
                },
                f"repos/example/.github/commits/{FULL_SHA}/status": _ok_status(),
            }
        )
        rc_sole, ev_sole = ci_watch.watch_ci(
            target,
            ci_watch.WatchConfig(json_output=True, settle_seconds=0),
            runner=runner_sole_cancel,
            clock=FakeClock(),
            sleep_fn=lambda _: None,
            out=io.StringIO(),
        )
        self.assertEqual(rc_sole, ci_watch.EXIT_FAILURE)
        self.assertEqual(ev_sole[0]["failures"][0]["conclusion"], "cancelled")

    def test_concurrency_cancel_annotation_ignored_immediately(self) -> None:
        target = ci_watch.WatchTarget(
            repo="example/app", kind="pr", sha=FULL_SHA, pr_number=25
        )
        runner = RouteRunner(
            {
                "repos/example/app/pulls/25": {"head": {"sha": FULL_SHA}},
                f"repos/example/app/commits/{FULL_SHA}/check-runs?per_page=100&page=1": {
                    "total_count": 2,
                    "check_runs": [
                        {
                            "id": 100,
                            "name": "PR Standards Guard (enforce)",
                            "status": "completed",
                            "conclusion": "cancelled",
                            "app": {"slug": "github-actions"},
                            "details_url": "https://github.com/example/app/actions/runs/10/job/100",
                            "output": {"annotations_count": 1},
                        },
                        {
                            "id": 200,
                            "name": "Runner image contracts",
                            "status": "completed",
                            "conclusion": "success",
                            "app": {"slug": "github-actions"},
                            "details_url": "https://github.com/example/app/actions/runs/15/job/200",
                            "output": {"annotations_count": 0},
                        },
                    ],
                },
                f"repos/example/app/actions/runs?head_sha={FULL_SHA}&per_page=100&page=1": {
                    "total_count": 2,
                    "workflow_runs": [
                        {
                            "id": 10,
                            "workflow_id": 431083493,
                            "name": "CI Standards",
                            "event": "pull_request",
                            "status": "completed",
                            "conclusion": "cancelled",
                        },
                        {
                            "id": 15,
                            "workflow_id": 394653978,
                            "name": "Runner image contracts",
                            "event": "pull_request",
                            "status": "completed",
                            "conclusion": "success",
                        },
                    ],
                },
                "repos/example/app/actions/runs/10/jobs?per_page=100&page=1": {
                    "total_count": 1,
                    "jobs": [
                        {
                            "id": 100,
                            "name": "PR Standards Guard (enforce)",
                            "status": "completed",
                            "conclusion": "cancelled",
                            "steps": [],
                        }
                    ],
                },
                "repos/example/app/actions/runs/15/jobs?per_page=100&page=1": {
                    "total_count": 1,
                    "jobs": [
                        {
                            "id": 200,
                            "name": "test",
                            "status": "completed",
                            "conclusion": "success",
                            "steps": [],
                        }
                    ],
                },
                "repos/example/app/check-runs/100/annotations?per_page=50": [
                    {
                        "annotation_level": "failure",
                        "path": ".github",
                        "start_line": 1,
                        "title": "",
                        "message": "Canceling since a higher priority waiting request for ci-standards-example/app-25 exists",
                    }
                ],
                f"repos/example/app/commits/{FULL_SHA}/status": _ok_status(),
            }
        )
        rc, events = ci_watch.watch_ci(
            target,
            ci_watch.WatchConfig(json_output=True, settle_seconds=0),
            runner=runner,
            clock=FakeClock(),
            sleep_fn=lambda _: None,
            out=io.StringIO(),
        )
        self.assertEqual(rc, ci_watch.EXIT_ALL_PASSED)
        self.assertEqual(events[-1]["event"], "all_passed")

    def test_cancelled_only_deferred_until_superseding_run_appears_or_confirmed(
        self,
    ) -> None:
        target = ci_watch.WatchTarget(
            repo="example/app", kind="pr", sha=FULL_SHA, pr_number=25
        )
        # Sub-case A: Poll 1 has cancelled run 10 with no superseding run yet; Poll 2 sees run 20.
        poll_a = {"n": 0}

        def runs_a() -> dict[str, Any]:
            poll_a["n"] += 1
            if poll_a["n"] == 1:
                return {
                    "total_count": 1,
                    "workflow_runs": [
                        {
                            "id": 10,
                            "workflow_id": 431086719,
                            "name": "Sync Project",
                            "event": "pull_request_target",
                            "status": "completed",
                            "conclusion": "cancelled",
                        }
                    ],
                }
            return {
                "total_count": 2,
                "workflow_runs": [
                    {
                        "id": 10,
                        "workflow_id": 431086719,
                        "name": "Sync Project",
                        "event": "pull_request_target",
                        "status": "completed",
                        "conclusion": "cancelled",
                    },
                    {
                        "id": 20,
                        "workflow_id": 431086719,
                        "name": "Sync Project",
                        "event": "pull_request_target",
                        "status": "completed",
                        "conclusion": "success",
                    },
                ],
            }

        runner_a = RouteRunner(
            {
                "repos/example/app/pulls/25": {"head": {"sha": FULL_SHA}},
                f"repos/example/app/commits/{FULL_SHA}/check-runs?per_page=100&page=1": {
                    "total_count": 0,
                    "check_runs": [],
                },
                f"repos/example/app/actions/runs?head_sha={FULL_SHA}&per_page=100&page=1": runs_a,
                "repos/example/app/actions/runs/10/jobs?per_page=100&page=1": {
                    "total_count": 1,
                    "jobs": [
                        {
                            "id": 100,
                            "name": "sync-project",
                            "status": "completed",
                            "conclusion": "cancelled",
                            "steps": [],
                        }
                    ],
                },
                "repos/example/app/actions/runs/20/jobs?per_page=100&page=1": {
                    "total_count": 1,
                    "jobs": [
                        {
                            "id": 200,
                            "name": "sync-project",
                            "status": "completed",
                            "conclusion": "success",
                            "steps": [],
                        }
                    ],
                },
                f"repos/example/app/commits/{FULL_SHA}/status": _ok_status(),
            }
        )
        clock_a = FakeClock()
        rc_a, ev_a = ci_watch.watch_ci(
            target,
            ci_watch.WatchConfig(
                interval=10.0, settle_seconds=5.0, startup_grace=0, json_output=True
            ),
            runner=runner_a,
            clock=clock_a,
            sleep_fn=clock_a.sleep,
            out=io.StringIO(),
        )
        self.assertEqual(rc_a, ci_watch.EXIT_ALL_PASSED)
        self.assertEqual(ev_a[-1]["event"], "all_passed")
        self.assertEqual(clock_a.now, 5.0)

        # Sub-case B: genuine solo cancellation confirmed after settle_seconds=5.0.
        runner_b = RouteRunner(
            {
                "repos/example/app/pulls/25": {"head": {"sha": FULL_SHA}},
                f"repos/example/app/commits/{FULL_SHA}/check-runs?per_page=100&page=1": {
                    "total_count": 0,
                    "check_runs": [],
                },
                f"repos/example/app/actions/runs?head_sha={FULL_SHA}&per_page=100&page=1": {
                    "total_count": 1,
                    "workflow_runs": [
                        {
                            "id": 30,
                            "workflow_id": 431086719,
                            "name": "Sync Project",
                            "event": "pull_request_target",
                            "status": "completed",
                            "conclusion": "cancelled",
                        }
                    ],
                },
                "repos/example/app/actions/runs/30/jobs?per_page=100&page=1": {
                    "total_count": 1,
                    "jobs": [
                        {
                            "id": 300,
                            "name": "sync-project",
                            "status": "completed",
                            "conclusion": "cancelled",
                            "steps": [],
                        }
                    ],
                },
                f"repos/example/app/commits/{FULL_SHA}/status": _ok_status(),
            }
        )
        clock_b = FakeClock()
        rc_b, ev_b = ci_watch.watch_ci(
            target,
            ci_watch.WatchConfig(
                interval=10.0, settle_seconds=5.0, startup_grace=0, json_output=True
            ),
            runner=runner_b,
            clock=clock_b,
            sleep_fn=clock_b.sleep,
            out=io.StringIO(),
        )
        self.assertEqual(rc_b, ci_watch.EXIT_FAILURE)
        self.assertEqual(ev_b[0]["failures"][0]["conclusion"], "cancelled")
        self.assertEqual(clock_b.now, 5.0)

    def test_queued_workflow_run_not_double_counted_with_check_run(self) -> None:
        target = ci_watch.WatchTarget(
            repo="example/app", kind="sha", sha=FULL_SHA
        )
        runner = RouteRunner(
            {
                f"repos/example/app/commits/{FULL_SHA}/check-runs?per_page=100&page=1": {
                    "total_count": 1,
                    "check_runs": [
                        {
                            "id": 999,
                            "name": "sync-project / Sync to GitHub Project",
                            "status": "queued",
                            "app": {"slug": "github-actions"},
                            "details_url": "https://github.com/example/app/actions/runs/4855/job/999",
                        }
                    ],
                },
                f"repos/example/app/actions/runs?head_sha={FULL_SHA}&per_page=100&page=1": {
                    "total_count": 1,
                    "workflow_runs": [
                        {
                            "id": 4855,
                            "workflow_id": 431086719,
                            "name": "Sync Project",
                            "event": "pull_request_target",
                            "status": "queued",
                        }
                    ],
                },
                f"repos/example/app/commits/{FULL_SHA}/status": _ok_status(),
            }
        )
        alerts, failed, summary = ci_watch.collect_snapshot(
            target,
            ci_watch.WatchConfig(),
            seen_entities=set(),
            completed_ok_runs={},
            runner=runner,
        )
        self.assertEqual(alerts, [])
        self.assertEqual(failed, set())
        self.assertEqual(summary["total"], 1)
        self.assertEqual(summary["pending"], 1)


if __name__ == "__main__":
    unittest.main()
