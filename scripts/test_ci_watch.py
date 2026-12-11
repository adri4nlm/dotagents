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
        target = ci_watch.WatchTarget(repo="example/repo", kind="sha", sha=FULL_SHA)
        runner_pass = RouteRunner(
            {
                f"repos/example/repo/commits/{FULL_SHA}/check-runs?per_page=100&page=1": {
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
                f"repos/example/repo/actions/runs?head_sha={FULL_SHA}&per_page=100&page=1": {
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
                "repos/example/repo/actions/runs/22/jobs?per_page=100&page=1": {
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
                f"repos/example/repo/commits/{FULL_SHA}/status": _ok_status(),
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
                f"repos/example/repo/commits/{FULL_SHA}/check-runs?per_page=100&page=1": {
                    "total_count": 0,
                    "check_runs": [],
                },
                f"repos/example/repo/actions/runs?head_sha={FULL_SHA}&per_page=100&page=1": {
                    "total_count": 1,
                    "workflow_runs": [
                        {"id": 23, "name": "CI", "status": "in_progress"}
                    ],
                },
                "repos/example/repo/actions/runs/23/jobs?per_page=100&page=1": {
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
                f"repos/example/repo/commits/{FULL_SHA}/status": {
                    "state": "failure",
                    "statuses": [
                        {
                            "id": 999,
                            "context": "Merge Readiness Gate",
                            "state": "failure",
                            "description": "Blocked by ai:draft",
                            "target_url": "https://github.com/example/repo/pull/1",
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
            target = ci_watch.WatchTarget(
                repo="example/backend", kind="sha", sha=FULL_SHA
            )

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
            repo="example/repo", kind="pr", sha=FULL_SHA, pr_number=68
        )

        # Case A: older run id=10 cancelled by concurrency while newer run id=20 succeeded.
        runner_superseded = RouteRunner(
            {
                "repos/example/repo/pulls/68": {"head": {"sha": FULL_SHA}},
                f"repos/example/repo/commits/{FULL_SHA}/check-runs?per_page=100&page=1": {
                    "total_count": 2,
                    "check_runs": [
                        {
                            "id": 100,
                            "name": "PR Standards (base-trusted)",
                            "status": "completed",
                            "conclusion": "cancelled",
                            "app": {"slug": "github-actions"},
                            "details_url": "https://github.com/example/repo/actions/runs/10/job/100",
                            "output": {"annotations_count": 0},
                        },
                        {
                            "id": 200,
                            "name": "PR Standards (base-trusted)",
                            "status": "completed",
                            "conclusion": "success",
                            "app": {"slug": "github-actions"},
                            "details_url": "https://github.com/example/repo/actions/runs/20/job/200",
                            "output": {"annotations_count": 0},
                        },
                    ],
                },
                f"repos/example/repo/actions/runs?head_sha={FULL_SHA}&per_page=100&page=1": {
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
                "repos/example/repo/actions/runs/20/jobs?per_page=100&page=1": {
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
                f"repos/example/repo/commits/{FULL_SHA}/status": _ok_status(),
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
                "repos/example/repo/pulls/68": {"head": {"sha": FULL_SHA}},
                f"repos/example/repo/commits/{FULL_SHA}/check-runs?per_page=100&page=1": {
                    "total_count": 1,
                    "check_runs": [
                        {
                            "id": 300,
                            "name": "Validate Repo & Standards",
                            "status": "completed",
                            "conclusion": "cancelled",
                            "app": {"slug": "github-actions"},
                            "details_url": "https://github.com/example/repo/actions/runs/30/job/300",
                            "output": {"annotations_count": 0},
                        }
                    ],
                },
                f"repos/example/repo/actions/runs?head_sha={FULL_SHA}&per_page=100&page=1": {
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
                "repos/example/repo/actions/runs/30/jobs?per_page=100&page=1": {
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
                f"repos/example/repo/commits/{FULL_SHA}/status": _ok_status(),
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
        target = ci_watch.WatchTarget(repo="example/app", kind="sha", sha=FULL_SHA)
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

    def test_etag_if_none_match_and_304_cache_hit(self) -> None:
        target = ci_watch.WatchTarget(
            repo="example/backend", kind="pr", sha=FULL_SHA, pr_number=10
        )
        seen_if_none_match: list[str] = []
        poll_counts: dict[str, int] = {}

        def http_resp(
            cmd: list[str],
            status: str,
            headers: dict[str, str],
            body: Any,
            *,
            rc: int = 0,
            stderr: str = "",
        ) -> subprocess.CompletedProcess[str]:
            hdr_lines = [
                f"HTTP/2.0 {status}",
                *[f"{k}: {v}" for k, v in headers.items()],
            ]
            body_text = body if isinstance(body, str) else json.dumps(body)
            return subprocess.CompletedProcess(
                cmd,
                rc,
                stdout="\r\n".join(hdr_lines) + "\r\n\r\n" + body_text,
                stderr=stderr,
            )

        def runner(
            cmd: list[str],
            *,
            check: bool = False,
            capture_output: bool = True,
            text: bool = True,
        ) -> subprocess.CompletedProcess[str]:
            endpoint = cmd[-1]
            poll_counts[endpoint] = poll_counts.get(endpoint, 0) + 1
            for idx, arg in enumerate(cmd):
                if (
                    arg == "-H"
                    and idx + 1 < len(cmd)
                    and cmd[idx + 1].startswith("If-None-Match:")
                ):
                    seen_if_none_match.append(cmd[idx + 1])

            tick = poll_counts[endpoint]
            base_headers = {
                "X-Ratelimit-Remaining": "4990",
                "X-Ratelimit-Resource": "core",
            }
            if endpoint == "repos/example/backend/pulls/10":
                if tick == 2:
                    return http_resp(
                        cmd,
                        "304 Not Modified",
                        base_headers,
                        "",
                        rc=1,
                        stderr="gh: HTTP 304",
                    )
                return http_resp(
                    cmd,
                    "200 OK",
                    {**base_headers, "ETag": '"pr-etag-1"'},
                    {"head": {"sha": FULL_SHA}},
                )
            if (
                endpoint
                == f"repos/example/backend/commits/{FULL_SHA}/check-runs?per_page=100&page=1"
            ):
                if tick == 2:
                    return http_resp(
                        cmd,
                        "304 Not Modified",
                        base_headers,
                        "",
                        rc=1,
                        stderr="gh: HTTP 304",
                    )
                return http_resp(
                    cmd,
                    "200 OK",
                    {**base_headers, "ETag": 'W/"cr-etag-1"'},
                    {"total_count": 0, "check_runs": []},
                )
            if (
                endpoint
                == f"repos/example/backend/actions/runs?head_sha={FULL_SHA}&per_page=100&page=1"
            ):
                if tick == 2:
                    return http_resp(
                        cmd,
                        "304 Not Modified",
                        base_headers,
                        "",
                        rc=1,
                        stderr="gh: HTTP 304",
                    )
                if tick == 1:
                    return http_resp(
                        cmd,
                        "200 OK",
                        {**base_headers, "ETag": 'W/"runs-etag-1"'},
                        {
                            "total_count": 1,
                            "workflow_runs": [
                                {"id": 500, "name": "CI", "status": "queued"}
                            ],
                        },
                    )
                return http_resp(
                    cmd,
                    "200 OK",
                    {**base_headers, "ETag": 'W/"runs-etag-2"'},
                    {
                        "total_count": 1,
                        "workflow_runs": [
                            {
                                "id": 500,
                                "name": "CI",
                                "status": "completed",
                                "conclusion": "success",
                            }
                        ],
                    },
                )
            if (
                endpoint
                == "repos/example/backend/actions/runs/500/jobs?per_page=100&page=1"
            ):
                return http_resp(
                    cmd,
                    "200 OK",
                    {**base_headers, "ETag": 'W/"jobs-etag-1"'},
                    {
                        "total_count": 1,
                        "jobs": [
                            {
                                "id": 501,
                                "name": "Test",
                                "status": "completed",
                                "conclusion": "success",
                                "steps": [],
                            }
                        ],
                    },
                )
            if endpoint == f"repos/example/backend/commits/{FULL_SHA}/status":
                if tick == 2:
                    return http_resp(
                        cmd,
                        "304 Not Modified",
                        base_headers,
                        "",
                        rc=1,
                        stderr="gh: HTTP 304",
                    )
                return http_resp(
                    cmd,
                    "200 OK",
                    {**base_headers, "ETag": 'W/"st-etag-1"'},
                    _ok_status(),
                )
            raise AssertionError(f"Unexpected endpoint: {cmd}")

        clock = FakeClock()
        out = io.StringIO()
        rc, events = ci_watch.watch_ci(
            target,
            ci_watch.WatchConfig(interval=10.0, settle_seconds=0, json_output=True),
            runner=runner,
            clock=clock,
            sleep_fn=clock.sleep,
            out=out,
        )
        self.assertEqual(rc, ci_watch.EXIT_ALL_PASSED)
        self.assertEqual(events[-1]["event"], "all_passed")
        self.assertIn('If-None-Match: "pr-etag-1"', seen_if_none_match)
        self.assertIn('If-None-Match: W/"runs-etag-1"', seen_if_none_match)
        # Poll 1 was queued (30s adaptive sleep), Poll 2 had all 304 (unchanged_streak=1 -> 45s).
        self.assertEqual(clock.now, 75.0)

    def test_rate_limit_waits_for_reset_and_recovers(self) -> None:
        target = ci_watch.WatchTarget(repo="example/backend", kind="sha", sha=FULL_SHA)
        wall = {"now": 1000.0}
        calls = {"cr": 0}

        def wall_clock() -> float:
            return wall["now"]

        class SyncClock(FakeClock):
            def sleep(self, seconds: float) -> None:
                super().sleep(seconds)
                wall["now"] += seconds

        def cr_handler() -> subprocess.CompletedProcess[str]:
            calls["cr"] += 1
            if calls["cr"] == 1:
                return subprocess.CompletedProcess(
                    ["gh", "api"],
                    1,
                    stdout=(
                        "HTTP/2.0 403 Forbidden\r\n"
                        "X-Ratelimit-Resource: core\r\n"
                        "X-Ratelimit-Remaining: 0\r\n"
                        "X-Ratelimit-Reset: 1050\r\n\r\n"
                        '{"message":"API rate limit exceeded"}'
                    ),
                    stderr="gh: API rate limit exceeded (HTTP 403)",
                )
            if calls["cr"] == 2:
                return subprocess.CompletedProcess(
                    ["gh", "api"],
                    1,
                    stdout=(
                        "HTTP/2.0 429 Too Many Requests\r\n"
                        "Retry-After: 5\r\n\r\n"
                        '{"message":"secondary rate limit"}'
                    ),
                    stderr="gh: HTTP 429",
                )
            return subprocess.CompletedProcess(
                ["gh", "api"],
                0,
                stdout=json.dumps({"total_count": 0, "check_runs": []}),
                stderr="",
            )

        runner = RouteRunner(
            {
                f"repos/example/backend/commits/{FULL_SHA}/check-runs?per_page=100&page=1": cr_handler,
                f"repos/example/backend/actions/runs?head_sha={FULL_SHA}&per_page=100&page=1": {
                    "total_count": 1,
                    "workflow_runs": [
                        {
                            "id": 10,
                            "name": "CI",
                            "status": "completed",
                            "conclusion": "success",
                        }
                    ],
                },
                "repos/example/backend/actions/runs/10/jobs?per_page=100&page=1": {
                    "total_count": 1,
                    "jobs": [
                        {
                            "id": 100,
                            "name": "test",
                            "status": "completed",
                            "conclusion": "success",
                            "steps": [],
                        }
                    ],
                },
                f"repos/example/backend/commits/{FULL_SHA}/status": _ok_status(),
            }
        )

        # In fail-fast --json mode, stdout must remain strictly one JSON line.
        clock_ff = SyncClock()
        out_ff = io.StringIO()
        rc_ff, _ = ci_watch.watch_ci(
            target,
            ci_watch.WatchConfig(mode="fail-fast", settle_seconds=0, json_output=True),
            runner=runner,
            clock=clock_ff,
            sleep_fn=clock_ff.sleep,
            out=out_ff,
            wall_clock=wall_clock,
        )
        self.assertEqual(rc_ff, ci_watch.EXIT_ALL_PASSED)
        stdout_lines = out_ff.getvalue().strip().splitlines()
        self.assertEqual(len(stdout_lines), 1)
        self.assertEqual(json.loads(stdout_lines[0])["event"], "all_passed")
        # Reset wait: (1050 - 1000 + 2.0) = 52.0s + Retry-After (5 + 1.0) = 58.0s
        self.assertEqual(clock_ff.now, 58.0)

        # In stream mode, rate_limit_wait event is emitted on stdout.
        calls["cr"] = 0
        wall["now"] = 1000.0
        clock_st = SyncClock()
        out_st = io.StringIO()
        rc_st, _ = ci_watch.watch_ci(
            target,
            ci_watch.WatchConfig(mode="stream", settle_seconds=0, json_output=True),
            runner=runner,
            clock=clock_st,
            sleep_fn=clock_st.sleep,
            out=out_st,
            wall_clock=wall_clock,
        )
        self.assertEqual(rc_st, ci_watch.EXIT_ALL_PASSED)
        stream_events = [
            json.loads(line)["event"] for line in out_st.getvalue().strip().splitlines()
        ]
        self.assertEqual(
            stream_events,
            ["watch_started", "rate_limit_wait", "rate_limit_wait", "all_passed"],
        )

    def test_rate_limit_reset_exceeding_timeout_exits_timeout(self) -> None:
        target = ci_watch.WatchTarget(repo="example/backend", kind="sha", sha=FULL_SHA)
        runner = RouteRunner(
            {
                f"repos/example/backend/commits/{FULL_SHA}/check-runs?per_page=100&page=1": subprocess.CompletedProcess(
                    ["gh", "api"],
                    1,
                    stdout=(
                        "HTTP/2.0 403 Forbidden\r\n"
                        "X-Ratelimit-Resource: core\r\n"
                        "X-Ratelimit-Remaining: 0\r\n"
                        "X-Ratelimit-Reset: 6000\r\n\r\n"
                        '{"message":"API rate limit exceeded"}'
                    ),
                    stderr="gh: API rate limit exceeded (HTTP 403)",
                )
            }
        )
        clock = FakeClock()
        out = io.StringIO()
        rc, events = ci_watch.watch_ci(
            target,
            ci_watch.WatchConfig(timeout=60.0, json_output=True),
            runner=runner,
            clock=clock,
            sleep_fn=clock.sleep,
            out=out,
            wall_clock=lambda: 1000.0,
        )
        self.assertEqual(rc, ci_watch.EXIT_TIMEOUT)
        self.assertEqual(events[-1]["event"], "timeout")
        self.assertEqual(events[-1]["reason"], "rate_limit_reset_exceeds_timeout")
        self.assertEqual(events[-1]["rate_limit_resource"], "core")
        self.assertEqual(events[-1]["rate_limit_reset_epoch"], 6000.0)
        self.assertEqual(clock.now, 0.0)

    def test_adaptive_interval_queued_vs_in_progress_and_quota_floors(self) -> None:
        cfg = ci_watch.WatchConfig(
            interval=10.0, max_interval=60.0, adaptive_interval=True
        )
        # Queued scales 30 -> 45 -> 60 (capped at max_interval)
        self.assertEqual(
            ci_watch.compute_next_interval(
                cfg, all_queued=True, unchanged_streak=0, remaining_quota=4000
            ),
            30.0,
        )
        self.assertEqual(
            ci_watch.compute_next_interval(
                cfg, all_queued=True, unchanged_streak=1, remaining_quota=4000
            ),
            45.0,
        )
        self.assertEqual(
            ci_watch.compute_next_interval(
                cfg, all_queued=True, unchanged_streak=2, remaining_quota=4000
            ),
            60.0,
        )
        # In-progress stays snappy for first 2 unchanged ticks, then ramps to 30s cap
        self.assertEqual(
            ci_watch.compute_next_interval(
                cfg, all_queued=False, unchanged_streak=0, remaining_quota=4000
            ),
            10.0,
        )
        self.assertEqual(
            ci_watch.compute_next_interval(
                cfg, all_queued=False, unchanged_streak=2, remaining_quota=4000
            ),
            10.0,
        )
        self.assertEqual(
            ci_watch.compute_next_interval(
                cfg, all_queued=False, unchanged_streak=3, remaining_quota=4000
            ),
            15.0,
        )
        self.assertEqual(
            ci_watch.compute_next_interval(
                cfg, all_queued=False, unchanged_streak=10, remaining_quota=4000
            ),
            30.0,
        )
        # Startup wait does not slow down
        self.assertEqual(
            ci_watch.compute_next_interval(
                cfg,
                all_queued=True,
                unchanged_streak=5,
                remaining_quota=4000,
                is_startup_wait=True,
            ),
            10.0,
        )
        # Quota floors always enforce minimum spacing even when adaptive_interval=False
        cfg_no_adapt = ci_watch.WatchConfig(interval=10.0, adaptive_interval=False)
        self.assertEqual(
            ci_watch.compute_next_interval(
                cfg_no_adapt, all_queued=False, unchanged_streak=0, remaining_quota=900
            ),
            30.0,
        )
        self.assertEqual(
            ci_watch.compute_next_interval(
                cfg_no_adapt, all_queued=False, unchanged_streak=0, remaining_quota=250
            ),
            60.0,
        )
        self.assertEqual(
            ci_watch.compute_next_interval(
                cfg_no_adapt, all_queued=False, unchanged_streak=0, remaining_quota=50
            ),
            120.0,
        )

    def test_annotation_cache_skips_unchanged_count_and_refetches_on_increase(
        self,
    ) -> None:
        target = ci_watch.WatchTarget(repo="example/backend", kind="sha", sha=FULL_SHA)
        ann_count_state = {"count": 2}

        def check_runs_handler() -> dict[str, Any]:
            return {
                "total_count": 1,
                "check_runs": [
                    {
                        "id": 701,
                        "name": "Lint",
                        "status": "in_progress",
                        "app": {"slug": "github-actions"},
                        "output": {"annotations_count": ann_count_state["count"]},
                    }
                ],
            }

        def anns_handler() -> list[dict[str, Any]]:
            if ann_count_state["count"] == 2:
                return [
                    {
                        "annotation_level": "warning",
                        "path": "a.py",
                        "start_line": 1,
                        "message": "warn",
                    }
                ]
            return [
                {
                    "annotation_level": "failure",
                    "path": "a.py",
                    "start_line": 5,
                    "message": "boom",
                }
            ]

        runner = RouteRunner(
            {
                f"repos/example/backend/commits/{FULL_SHA}/check-runs?per_page=100&page=1": check_runs_handler,
                f"repos/example/backend/actions/runs?head_sha={FULL_SHA}&per_page=100&page=1": {
                    "total_count": 1,
                    "workflow_runs": [
                        {"id": 70, "name": "CI", "status": "in_progress"}
                    ],
                },
                "repos/example/backend/actions/runs/70/jobs?per_page=100&page=1": {
                    "total_count": 1,
                    "jobs": [
                        {
                            "id": 701,
                            "name": "Lint",
                            "status": "in_progress",
                            "steps": [],
                        }
                    ],
                },
                "repos/example/backend/check-runs/701/annotations?per_page=50": anns_handler,
                f"repos/example/backend/commits/{FULL_SHA}/status": _ok_status(),
            }
        )
        session = ci_watch.ApiSession()
        cfg = ci_watch.WatchConfig()

        # Tick 1 & 2 with annotations_count=2 -> annotations endpoint hit ONLY once
        a1, _, _ = ci_watch.collect_snapshot(
            target, cfg, set(), {}, runner=runner, session=session
        )
        a2, _, _ = ci_watch.collect_snapshot(
            target, cfg, set(), {}, runner=runner, session=session
        )
        self.assertEqual(a1, [])
        self.assertEqual(a2, [])
        ann_calls = [c for c in runner.calls if "annotations" in c[-1]]
        self.assertEqual(len(ann_calls), 1)

        # Tick 3 with annotations_count=3 -> cache invalidated, re-fetches and alerts
        ann_count_state["count"] = 3
        a3, _, _ = ci_watch.collect_snapshot(
            target, cfg, set(), {}, runner=runner, session=session
        )
        self.assertEqual(len(a3), 1)
        self.assertEqual(a3[0].kind, "annotation_failure")
        ann_calls_after = [c for c in runner.calls if "annotations" in c[-1]]
        self.assertEqual(len(ann_calls_after), 2)

    def test_multi_pr_graphql_skips_rest_while_queued_and_detects_superseded(
        self,
    ) -> None:
        targets = [
            ci_watch.WatchTarget(
                repo="example/backend", kind="pr", sha=FULL_SHA, pr_number=10
            ),
            ci_watch.WatchTarget(
                repo="example/web", kind="pr", sha=FULL_SHA, pr_number=20
            ),
        ]
        gql_tick = {"n": 0}

        def gql_handler() -> dict[str, Any]:
            gql_tick["n"] += 1
            sha_20 = FULL_SHA if gql_tick["n"] <= 2 else NEW_SHA
            return {
                "data": {
                    "t0": {
                        "pullRequest": {
                            "number": 10,
                            "headRefOid": FULL_SHA,
                            "url": "https://github.com/example/backend/pull/10",
                            "state": "OPEN",
                            "commits": {
                                "nodes": [
                                    {
                                        "commit": {
                                            "statusCheckRollup": {
                                                "state": "PENDING",
                                                "contexts": {
                                                    "totalCount": 1,
                                                    "nodes": [
                                                        {
                                                            "__typename": "CheckRun",
                                                            "databaseId": 1001,
                                                            "name": "CI / test",
                                                            "status": "QUEUED",
                                                            "conclusion": None,
                                                        }
                                                    ],
                                                },
                                            }
                                        }
                                    }
                                ]
                            },
                        }
                    },
                    "t1": {
                        "pullRequest": {
                            "number": 20,
                            "headRefOid": sha_20,
                            "url": "https://github.com/example/web/pull/20",
                            "state": "OPEN",
                            "commits": {
                                "nodes": [
                                    {
                                        "commit": {
                                            "statusCheckRollup": {
                                                "state": "PENDING",
                                                "contexts": {
                                                    "totalCount": 1,
                                                    "nodes": [
                                                        {
                                                            "__typename": "CheckRun",
                                                            "databaseId": 2001,
                                                            "name": "CI / build",
                                                            "status": "QUEUED",
                                                            "conclusion": None,
                                                        }
                                                    ],
                                                },
                                            }
                                        }
                                    }
                                ]
                            },
                        }
                    },
                    "rateLimit": {
                        "remaining": 4999,
                        "resetAt": "2026-12-11T06:00:00Z",
                        "cost": 1,
                    },
                }
            }

        def runner(
            cmd: list[str],
            *,
            check: bool = False,
            capture_output: bool = True,
            text: bool = True,
        ) -> subprocess.CompletedProcess[str]:
            if (
                len(cmd) >= 3
                and cmd[0] == "gh"
                and cmd[1] == "api"
                and cmd[3] == "graphql"
            ):
                return subprocess.CompletedProcess(
                    cmd, 0, stdout=json.dumps(gql_handler()), stderr=""
                )
            endpoint = cmd[-1]
            # First tick triggers REST snapshot because rollup changed from None -> QUEUED
            if "example/backend" in endpoint:
                if endpoint.endswith("check-runs?per_page=100&page=1"):
                    return subprocess.CompletedProcess(
                        cmd,
                        0,
                        stdout=json.dumps({"total_count": 0, "check_runs": []}),
                        stderr="",
                    )
                if "actions/runs?head_sha=" in endpoint:
                    return subprocess.CompletedProcess(
                        cmd,
                        0,
                        stdout=json.dumps(
                            {
                                "total_count": 1,
                                "workflow_runs": [
                                    {"id": 100, "name": "CI", "status": "queued"}
                                ],
                            }
                        ),
                        stderr="",
                    )
                if endpoint.endswith("/status"):
                    return subprocess.CompletedProcess(
                        cmd, 0, stdout=json.dumps(_ok_status()), stderr=""
                    )
            if "example/web" in endpoint:
                if endpoint.endswith("check-runs?per_page=100&page=1"):
                    return subprocess.CompletedProcess(
                        cmd,
                        0,
                        stdout=json.dumps({"total_count": 0, "check_runs": []}),
                        stderr="",
                    )
                if "actions/runs?head_sha=" in endpoint:
                    return subprocess.CompletedProcess(
                        cmd,
                        0,
                        stdout=json.dumps(
                            {
                                "total_count": 1,
                                "workflow_runs": [
                                    {"id": 200, "name": "CI", "status": "queued"}
                                ],
                            }
                        ),
                        stderr="",
                    )
                if endpoint.endswith("/status"):
                    return subprocess.CompletedProcess(
                        cmd, 0, stdout=json.dumps(_ok_status()), stderr=""
                    )
            raise AssertionError(f"Unexpected call: {cmd}")

        calls_log: list[list[str]] = []

        def tracked_runner(
            cmd: list[str], **kwargs: Any
        ) -> subprocess.CompletedProcess[str]:
            calls_log.append(list(cmd))
            return runner(cmd, **kwargs)

        clock = FakeClock()
        out = io.StringIO()
        rc, events = ci_watch.watch_multi_ci(
            targets,
            ci_watch.WatchConfig(interval=10.0, settle_seconds=0, json_output=True),
            runner=tracked_runner,
            clock=clock,
            sleep_fn=clock.sleep,
            out=out,
        )
        self.assertEqual(rc, ci_watch.EXIT_SUPERSEDED)
        self.assertEqual(events[-1]["event"], "superseded")
        self.assertEqual(events[-1]["pr_number"], 20)
        self.assertEqual(events[-1]["new_sha"], NEW_SHA)
        # Tick 1 did initial REST snapshot (6 REST calls), Tick 2 had unchanged QUEUED rollup -> 0 REST calls!
        rest_calls = [c for c in calls_log if "graphql" not in c]
        self.assertEqual(len(rest_calls), 6)

    def test_multi_pr_early_failure_v2_state_resume_and_all_passed(self) -> None:
        targets = [
            ci_watch.WatchTarget(
                repo="example/backend", kind="pr", sha=FULL_SHA, pr_number=10
            ),
            ci_watch.WatchTarget(
                repo="example/web", kind="pr", sha=FULL_SHA, pr_number=20
            ),
        ]
        phase = {"step": 1}

        def gql_payload() -> dict[str, Any]:
            if phase["step"] == 1:
                c10_status, c10_conc = "IN_PROGRESS", None
                c20_status, c20_conc = "QUEUED", None
            else:
                c10_status, c10_conc = "COMPLETED", "FAILURE"
                c20_status, c20_conc = "COMPLETED", "SUCCESS"
            return {
                "data": {
                    "t0": {
                        "pullRequest": {
                            "number": 10,
                            "headRefOid": FULL_SHA,
                            "url": "https://github.com/example/backend/pull/10",
                            "state": "OPEN",
                            "commits": {
                                "nodes": [
                                    {
                                        "commit": {
                                            "statusCheckRollup": {
                                                "state": "PENDING"
                                                if phase["step"] == 1
                                                else "FAILURE",
                                                "contexts": {
                                                    "totalCount": 1,
                                                    "nodes": [
                                                        {
                                                            "__typename": "CheckRun",
                                                            "databaseId": 101,
                                                            "name": "Lint",
                                                            "status": c10_status,
                                                            "conclusion": c10_conc,
                                                        }
                                                    ],
                                                },
                                            }
                                        }
                                    }
                                ]
                            },
                        }
                    },
                    "t1": {
                        "pullRequest": {
                            "number": 20,
                            "headRefOid": FULL_SHA,
                            "url": "https://github.com/example/web/pull/20",
                            "state": "OPEN",
                            "commits": {
                                "nodes": [
                                    {
                                        "commit": {
                                            "statusCheckRollup": {
                                                "state": "PENDING"
                                                if phase["step"] == 1
                                                else "SUCCESS",
                                                "contexts": {
                                                    "totalCount": 1,
                                                    "nodes": [
                                                        {
                                                            "__typename": "CheckRun",
                                                            "databaseId": 201,
                                                            "name": "Build",
                                                            "status": c20_status,
                                                            "conclusion": c20_conc,
                                                        }
                                                    ],
                                                },
                                            }
                                        }
                                    }
                                ]
                            },
                        }
                    },
                    "rateLimit": {
                        "remaining": 4950,
                        "resetAt": "2026-12-11T06:00:00Z",
                        "cost": 1,
                    },
                }
            }

        def runner(
            cmd: list[str],
            *,
            check: bool = False,
            capture_output: bool = True,
            text: bool = True,
        ) -> subprocess.CompletedProcess[str]:
            if (
                len(cmd) >= 3
                and cmd[0] == "gh"
                and cmd[1] == "api"
                and cmd[3] == "graphql"
            ):
                return subprocess.CompletedProcess(
                    cmd, 0, stdout=json.dumps(gql_payload()), stderr=""
                )
            endpoint = cmd[-1]
            if "example/backend" in endpoint:
                if endpoint.endswith("check-runs?per_page=100&page=1"):
                    return subprocess.CompletedProcess(
                        cmd,
                        0,
                        stdout=json.dumps({"total_count": 0, "check_runs": []}),
                        stderr="",
                    )
                if "actions/runs?head_sha=" in endpoint:
                    status = "in_progress" if phase["step"] == 1 else "completed"
                    conc = None if phase["step"] == 1 else "failure"
                    return subprocess.CompletedProcess(
                        cmd,
                        0,
                        stdout=json.dumps(
                            {
                                "total_count": 1,
                                "workflow_runs": [
                                    {
                                        "id": 100,
                                        "name": "CI",
                                        "status": status,
                                        "conclusion": conc,
                                    }
                                ],
                            }
                        ),
                        stderr="",
                    )
                if (
                    endpoint
                    == "repos/example/backend/actions/runs/100/jobs?per_page=100&page=1"
                ):
                    if phase["step"] == 1:
                        jobs = [
                            {
                                "id": 101,
                                "name": "Lint",
                                "status": "in_progress",
                                "steps": [
                                    {
                                        "number": 1,
                                        "name": "ruff",
                                        "status": "completed",
                                        "conclusion": "failure",
                                    }
                                ],
                            }
                        ]
                    else:
                        jobs = [
                            {
                                "id": 101,
                                "name": "Lint",
                                "status": "completed",
                                "conclusion": "failure",
                                "steps": [],
                            }
                        ]
                    return subprocess.CompletedProcess(
                        cmd,
                        0,
                        stdout=json.dumps({"total_count": 1, "jobs": jobs}),
                        stderr="",
                    )
                if endpoint.endswith("/status"):
                    return subprocess.CompletedProcess(
                        cmd, 0, stdout=json.dumps(_ok_status()), stderr=""
                    )
            if "example/web" in endpoint:
                if endpoint.endswith("check-runs?per_page=100&page=1"):
                    return subprocess.CompletedProcess(
                        cmd,
                        0,
                        stdout=json.dumps({"total_count": 0, "check_runs": []}),
                        stderr="",
                    )
                if "actions/runs?head_sha=" in endpoint:
                    if phase["step"] == 1:
                        return subprocess.CompletedProcess(
                            cmd,
                            0,
                            stdout=json.dumps(
                                {
                                    "total_count": 1,
                                    "workflow_runs": [
                                        {"id": 200, "name": "CI", "status": "queued"}
                                    ],
                                }
                            ),
                            stderr="",
                        )
                    return subprocess.CompletedProcess(
                        cmd,
                        0,
                        stdout=json.dumps(
                            {
                                "total_count": 1,
                                "workflow_runs": [
                                    {
                                        "id": 200,
                                        "name": "CI",
                                        "status": "completed",
                                        "conclusion": "success",
                                    }
                                ],
                            }
                        ),
                        stderr="",
                    )
                if (
                    endpoint
                    == "repos/example/web/actions/runs/200/jobs?per_page=100&page=1"
                ):
                    return subprocess.CompletedProcess(
                        cmd,
                        0,
                        stdout=json.dumps(
                            {
                                "total_count": 1,
                                "jobs": [
                                    {
                                        "id": 201,
                                        "name": "Build",
                                        "status": "completed",
                                        "conclusion": "success",
                                        "steps": [],
                                    }
                                ],
                            }
                        ),
                        stderr="",
                    )
                if endpoint.endswith("/status"):
                    return subprocess.CompletedProcess(
                        cmd, 0, stdout=json.dumps(_ok_status()), stderr=""
                    )
            raise AssertionError(f"Unexpected call: {cmd}")

        with tempfile.TemporaryDirectory() as tmpdir:
            state_path = Path(tmpdir) / "multi.json"
            cfg = ci_watch.WatchConfig(
                state_file=state_path, settle_seconds=0, json_output=True
            )
            clock1 = FakeClock()
            rc1, ev1 = ci_watch.watch_multi_ci(
                targets,
                cfg,
                runner=runner,
                clock=clock1,
                sleep_fn=clock1.sleep,
                out=io.StringIO(),
            )
            self.assertEqual(rc1, ci_watch.EXIT_FAILURE)
            self.assertEqual(ev1[0]["event"], "early_failure")
            self.assertEqual(ev1[0]["pr_number"], 10)
            self.assertIn(
                "--target example/backend#10 --target example/web#20",
                ev1[0]["resume_command"],
            )
            saved = json.loads(state_path.read_text(encoding="utf-8"))
            self.assertEqual(saved["version"], 2)
            self.assertIn("job:101", saved["targets"]["example/backend#10"]["seen"])

            # Resume with step 2: job:101 is already seen -> emits completed_with_failures
            phase["step"] = 2
            clock2 = FakeClock()
            rc2, ev2 = ci_watch.watch_multi_ci(
                targets,
                cfg,
                runner=runner,
                clock=clock2,
                sleep_fn=clock2.sleep,
                out=io.StringIO(),
            )
            self.assertEqual(rc2, ci_watch.EXIT_FAILURE)
            self.assertEqual(ev2[0]["event"], "completed_with_failures")

    def test_multi_pr_all_passed_preserves_counts_across_settle_and_stream_mixed(
        self,
    ) -> None:
        targets = [
            ci_watch.WatchTarget(
                repo="example/backend", kind="pr", sha=FULL_SHA, pr_number=10
            ),
            ci_watch.WatchTarget(
                repo="example/web", kind="pr", sha=FULL_SHA, pr_number=20
            ),
        ]
        stream_tick = {"n": 0}

        def build_gql(sha20: str) -> dict[str, Any]:
            return {
                "data": {
                    "t0": {
                        "pullRequest": {
                            "number": 10,
                            "headRefOid": FULL_SHA,
                            "url": "https://github.com/example/backend/pull/10",
                            "state": "OPEN",
                            "commits": {
                                "nodes": [
                                    {
                                        "commit": {
                                            "statusCheckRollup": {
                                                "state": "SUCCESS",
                                                "contexts": {
                                                    "totalCount": 1,
                                                    "nodes": [
                                                        {
                                                            "__typename": "CheckRun",
                                                            "databaseId": 101,
                                                            "name": "Lint",
                                                            "status": "COMPLETED",
                                                            "conclusion": "SUCCESS",
                                                        }
                                                    ],
                                                },
                                            }
                                        }
                                    }
                                ]
                            },
                        }
                    },
                    "t1": {
                        "pullRequest": {
                            "number": 20,
                            "headRefOid": sha20,
                            "url": "https://github.com/example/web/pull/20",
                            "state": "OPEN",
                            "commits": {
                                "nodes": [
                                    {
                                        "commit": {
                                            "statusCheckRollup": {
                                                "state": "SUCCESS",
                                                "contexts": {
                                                    "totalCount": 1,
                                                    "nodes": [
                                                        {
                                                            "__typename": "CheckRun",
                                                            "databaseId": 201,
                                                            "name": "Build",
                                                            "status": "COMPLETED",
                                                            "conclusion": "SUCCESS",
                                                        }
                                                    ],
                                                },
                                            }
                                        }
                                    }
                                ]
                            },
                        }
                    },
                    "rateLimit": {
                        "remaining": 4950,
                        "resetAt": "2026-12-11T06:00:00Z",
                        "cost": 1,
                    },
                }
            }

        def runner_all_pass(
            cmd: list[str], **kwargs: Any
        ) -> subprocess.CompletedProcess[str]:
            if (
                len(cmd) >= 3
                and cmd[0] == "gh"
                and cmd[1] == "api"
                and cmd[3] == "graphql"
            ):
                return subprocess.CompletedProcess(
                    cmd, 0, stdout=json.dumps(build_gql(FULL_SHA)), stderr=""
                )
            endpoint = cmd[-1]
            if endpoint.endswith("check-runs?per_page=100&page=1") or endpoint.endswith(
                "/status"
            ):
                payload = (
                    {"total_count": 0, "check_runs": []}
                    if "check-runs" in endpoint
                    else _ok_status()
                )
                return subprocess.CompletedProcess(
                    cmd, 0, stdout=json.dumps(payload), stderr=""
                )
            if "actions/runs?head_sha=" in endpoint:
                run_id = 100 if "example/backend" in endpoint else 200
                return subprocess.CompletedProcess(
                    cmd,
                    0,
                    stdout=json.dumps(
                        {
                            "total_count": 1,
                            "workflow_runs": [
                                {
                                    "id": run_id,
                                    "name": "CI",
                                    "status": "completed",
                                    "conclusion": "success",
                                }
                            ],
                        }
                    ),
                    stderr="",
                )
            if "runs/100/jobs" in endpoint:
                return subprocess.CompletedProcess(
                    cmd,
                    0,
                    stdout=json.dumps(
                        {
                            "total_count": 1,
                            "jobs": [
                                {
                                    "id": 101,
                                    "name": "Lint",
                                    "status": "completed",
                                    "conclusion": "success",
                                    "steps": [],
                                }
                            ],
                        }
                    ),
                    stderr="",
                )
            if "runs/200/jobs" in endpoint:
                return subprocess.CompletedProcess(
                    cmd,
                    0,
                    stdout=json.dumps(
                        {
                            "total_count": 1,
                            "jobs": [
                                {
                                    "id": 201,
                                    "name": "Build",
                                    "status": "completed",
                                    "conclusion": "success",
                                    "steps": [],
                                }
                            ],
                        }
                    ),
                    stderr="",
                )
            raise AssertionError(f"Unexpected call: {cmd}")

        clock = FakeClock()
        rc, events = ci_watch.watch_multi_ci(
            targets,
            ci_watch.WatchConfig(
                startup_grace=45.0, settle_seconds=5.0, json_output=True
            ),
            runner=runner_all_pass,
            clock=clock,
            sleep_fn=clock.sleep,
            out=io.StringIO(),
        )
        self.assertEqual(rc, ci_watch.EXIT_ALL_PASSED)
        self.assertEqual(events[-1]["event"], "all_passed")
        self.assertEqual(events[-1]["summary"]["total"], 2)
        self.assertEqual(events[-1]["summary"]["passed"], 2)

        def runner_stream_mixed(
            cmd: list[str], **kwargs: Any
        ) -> subprocess.CompletedProcess[str]:
            if (
                len(cmd) >= 3
                and cmd[0] == "gh"
                and cmd[1] == "api"
                and cmd[3] == "graphql"
            ):
                stream_tick["n"] += 1
                return subprocess.CompletedProcess(
                    cmd, 0, stdout=json.dumps(build_gql(NEW_SHA)), stderr=""
                )
            return runner_all_pass(cmd, **kwargs)

        clock_s = FakeClock()
        out_s = io.StringIO()
        rc_s, _ = ci_watch.watch_multi_ci(
            targets,
            ci_watch.WatchConfig(mode="stream", settle_seconds=0, json_output=True),
            runner=runner_stream_mixed,
            clock=clock_s,
            sleep_fn=clock_s.sleep,
            out=out_s,
        )
        self.assertEqual(rc_s, ci_watch.EXIT_SUPERSEDED)
        stream_events = [
            json.loads(line)["event"] for line in out_s.getvalue().strip().splitlines()
        ]
        self.assertEqual(
            stream_events,
            ["watch_started", "superseded", "all_passed", "multi_complete"],
        )

    def test_cli_parser_defaults_and_target_validation(self) -> None:
        parser = ci_watch.build_parser()
        default_cfg = ci_watch._validate_args(parser.parse_args(["--pr", "12"]))
        self.assertEqual(default_cfg.timeout, 3600.0)
        self.assertEqual(default_cfg.max_interval, 60.0)
        self.assertTrue(default_cfg.adaptive_interval)

        no_adapt_cfg = ci_watch._validate_args(
            parser.parse_args(
                [
                    "--target",
                    "example/repo#1",
                    "--target",
                    "example/backend#2",
                    "--no-adaptive-interval",
                    "--max-interval",
                    "90",
                ]
            )
        )
        self.assertFalse(no_adapt_cfg.adaptive_interval)
        self.assertEqual(no_adapt_cfg.max_interval, 90.0)

        specs = ci_watch._extract_pr_specs(
            parser.parse_args(
                [
                    "--target",
                    "example/repo#1",
                    "--target",
                    "example/backend#2",
                    "--target",
                    "example/repo#1",
                ]
            )
        )
        self.assertEqual(specs, [("example/repo", 1), ("example/backend", 2)])

        pr_specs = ci_watch._extract_pr_specs(
            parser.parse_args(
                ["--repo", "example/backend", "--pr", "10", "--pr", "20", "--pr", "10"]
            )
        )
        self.assertEqual(pr_specs, [("example/backend", 10), ("example/backend", 20)])

        for bad_argv in (
            ["--target", "bad-target"],
            ["--target", "example/backend#0"],
            ["--target", "example/backend#1", "--pr", "2"],
            ["--target", "example/backend#1", "--run", "99"],
            ["--pr", "1", "--branch", "main"],
        ):
            with self.assertRaises(ci_watch.CiWatchError):
                ci_watch._validate_args(parser.parse_args(bad_argv))


if __name__ == "__main__":
    unittest.main()
