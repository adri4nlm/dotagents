#!/usr/bin/env python3
"""Unit tests for core/skills/deep-code-audit/scripts/validate-audit.py."""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

SCRIPT_PATH = Path(__file__).resolve().parent / "validate-audit.py"
SPEC = importlib.util.spec_from_file_location("validate_audit", SCRIPT_PATH)
assert SPEC is not None and SPEC.loader is not None
validate_audit = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(validate_audit)


def make_ledger(
    *,
    units: list[dict[str, Any]] | None = None,
    changed_files: list[str] | None = None,
) -> dict[str, Any]:
    return {
        "schema_version": 1,
        "base_ref": "origin/main",
        "head_ref": "abc1234",
        "profile": "standard",
        "changed_files": changed_files
        if changed_files is not None
        else ["src/worker.rs", "proto/v1/job.proto"],
        "units": units
        if units is not None
        else [
            {
                "unit_id": "worker::concurrency-state",
                "subsystem": "worker",
                "risk_class": "concurrency-state",
                "files": ["src/worker.rs"],
                "companions": ["CONCURRENCY-AND-STATE.md", "STACK-TRAPS.md"],
                "status": "covered",
                "owner_agent": "hunter-concurrency",
                "finding_fingerprints": [],
                "reason": None,
            },
            {
                "unit_id": "proto::contracts-wire",
                "subsystem": "proto",
                "risk_class": "contracts-wire",
                "files": ["proto/v1/job.proto"],
                "companions": ["CONTRACTS-AND-WIRE.md"],
                "status": "covered",
                "owner_agent": "hunter-contracts",
                "finding_fingerprints": [],
                "reason": None,
            },
        ],
    }


def make_confirmed_finding(
    *,
    fp: str = "worker::lock-order-inversion",
    unit_id: str = "worker::concurrency-state",
    severity: str = "P0",
    label: str = "blocker",
    hunter: str = "hunter-concurrency",
    verifier: str = "verifier-01",
) -> dict[str, Any]:
    return {
        "fingerprint": fp,
        "unit_id": unit_id,
        "verdict": "confirmed",
        "severity": severity,
        "label": label,
        "title": "Lock order inversion deadlocks worker pool",
        "location": {
            "file": "src/worker.rs",
            "line": 142,
            "symbol": "WorkerPool::cancel_job",
        },
        "trigger_chain": [
            "submit_job locks queue_lock then state_lock",
            "cancel_job locks state_lock then queue_lock",
        ],
        "violated_invariant": "Global lock hierarchy requires queue_lock before state_lock.",
        "concrete_failure_mode": "Deadlock under concurrent submit and cancel.",
        "verification_evidence": "Verified lock acquisition order in src/worker.rs:88-145.",
        "minimal_fix": "Acquire queue_lock before state_lock in cancel_job.",
        "hunter_agent": hunter,
        "verifier_agent": verifier,
    }


def make_needs_validation_finding(
    *,
    fp: str = "proto::unknown-enum-fallback",
    unit_id: str = "proto::contracts-wire",
) -> dict[str, Any]:
    return {
        "fingerprint": fp,
        "unit_id": unit_id,
        "verdict": "needs_validation",
        "title": "Gateway may reject unknown proto3 enum values",
        "location": {"file": "proto/v1/job.proto", "line": 28},
        "trigger_chain": [
            "Server emits new JobState enum value 4",
            "External gateway parser may reject unknown enum if strict mode enabled",
        ],
        "violated_invariant": "Forward-compatible proto3 enum parsing.",
        "concrete_failure_mode": "Older proxy drops status responses during rolling upgrade.",
        "missing_fact": "External Envoy gateway protojson strictness flag is outside repository.",
        "validation_plan": "Inspect gateway config map for ignore_unknown_fields setting.",
        "minimal_fix": None,
        "hunter_agent": "hunter-contracts",
        "verifier_agent": "verifier-02",
    }


def make_rejected_finding(
    *,
    fp: str = "worker::spurious-panic-claim",
    unit_id: str = "worker::concurrency-state",
) -> dict[str, Any]:
    return {
        "fingerprint": fp,
        "unit_id": unit_id,
        "verdict": "rejected",
        "title": "Unwrap on empty slice in dispatch",
        "location": {"file": "src/worker.rs", "line": 44},
        "trigger_chain": ["dispatch indexes items[0]"],
        "violated_invariant": "Bounds check before indexing.",
        "concrete_failure_mode": "Panic on empty batch.",
        "rejection_reason": "Caller validates NonEmptyVec before dispatch at src/worker.rs:20.",
        "minimal_fix": None,
        "hunter_agent": "hunter-concurrency",
        "verifier_agent": "verifier-01",
    }


def make_prune_item(
    *,
    item_id: str = "prune-001",
    action: str = "PRUNE",
    category: str = "out_of_scope_edit",
    file: str = "src/worker.rs",
    recommended_change: str | None = "Revert unrelated formatting hunks.",
) -> dict[str, Any]:
    return {
        "item_id": item_id,
        "action": action,
        "category": category,
        "location": {"file": file, "lines": "10-25"},
        "rationale": "Drive-by rename outside task scope.",
        "recommended_change": recommended_change,
    }


def render_report(
    *,
    verdict: str,
    blockers: int = 0,
    suggestions_nits: int = 0,
    needs_validation: int = 0,
    prune_items: int = 0,
    squash_items: int = 0,
    confirmed_fps: list[str] | None = None,
    needs_val_lines: list[str] | None = None,
    prune_ids: list[str] | None = None,
    extra_confirmed_text: str = "",
) -> str:
    lines = [
        "# Deep Code Audit Report",
        "",
        f"- **Verdict:** `{verdict}`",
        "- **Profile:** `standard`",
        "- **Refs:** `origin/main...abc1234`",
        f"- **Confirmed Blockers (P0/P1):** `{blockers}`",
        f"- **Confirmed Suggestions/Nits (P2/P3):** `{suggestions_nits}`",
        f"- **Needs Validation:** `{needs_validation}`",
        f"- **Prune Items:** `{prune_items}`",
        f"- **Squash Items:** `{squash_items}`",
        "",
        "## Confirmed Blockers (`P0`/`P1`)",
        "",
    ]
    for fp in confirmed_fps or []:
        lines.append(f"- `{fp}`")
    if extra_confirmed_text:
        lines.append(extra_confirmed_text)
    lines.extend(["", "## Scope-Prune Actions (`PRUNE` / `SQUASH`)", ""])
    for iid in prune_ids or []:
        lines.append(f"- `{iid}` (`PRUNE`)")
    lines.extend(["", "## Needs Validation (No Severity)", ""])
    for ln in needs_val_lines or []:
        lines.append(ln)
    lines.extend(
        [
            "",
            "## Non-Blocking Suggestions and Nits (`P2`/`P3`)",
            "",
            "## Coverage and Security Handoffs",
            "",
        ]
    )
    return "\n".join(lines) + "\n"


class ValidateAuditTests(unittest.TestCase):
    def write_bundle(
        self,
        ledger: Any,
        findings: Any,
        prune_list: Any,
        report: str,
    ) -> Path:
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        root = Path(td.name)
        (root / "coverage-ledger.json").write_text(
            json.dumps(ledger, indent=2), encoding="utf-8"
        )
        (root / "findings.json").write_text(
            json.dumps(findings, indent=2), encoding="utf-8"
        )
        (root / "prune-list.json").write_text(
            json.dumps(prune_list, indent=2), encoding="utf-8"
        )
        (root / "AUDIT-REPORT.md").write_text(report, encoding="utf-8")
        return root

    def test_valid_go_verdict_with_suggestion_squash_keep_and_rejected(self) -> None:
        ledger = make_ledger()
        ledger["units"][0]["status"] = "finding"
        ledger["units"][0]["finding_fingerprints"] = ["worker::minor-clone-overhead"]
        findings = [
            make_confirmed_finding(
                fp="worker::minor-clone-overhead",
                severity="P2",
                label="suggestion",
            ),
            make_rejected_finding(),
        ]
        prune_list = [
            make_prune_item(
                item_id="squash-001",
                action="SQUASH",
                category="noisy_commit",
                file="git-history",
                recommended_change="Squash two wip commits.",
            ),
            make_prune_item(
                item_id="keep-001",
                action="KEEP",
                category="justified_change",
                recommended_change=None,
            ),
        ]
        report = render_report(
            verdict="GO",
            blockers=0,
            suggestions_nits=1,
            needs_validation=0,
            prune_items=0,
            squash_items=1,
            confirmed_fps=["worker::minor-clone-overhead"],
        )
        root = self.write_bundle(ledger, findings, prune_list, report)
        res = validate_audit.validate_audit_dir(root)
        self.assertTrue(res["valid"], res["errors"])
        self.assertEqual(res["expected_verdict"], "GO")

    def test_valid_go_with_needs_validation_and_security_handoff(self) -> None:
        ledger = make_ledger(
            changed_files=["src/worker.rs", "proto/v1/job.proto", "src/auth.rs"],
            units=[
                make_ledger()["units"][0],
                {
                    **make_ledger()["units"][1],
                    "status": "finding",
                    "finding_fingerprints": ["proto::unknown-enum-fallback"],
                },
                {
                    "unit_id": "auth::security-handoff",
                    "subsystem": "auth",
                    "risk_class": "security-handoff",
                    "files": ["src/auth.rs"],
                    "companions": [],
                    "status": "security_handoff",
                    "owner_agent": "hunter-contracts",
                    "finding_fingerprints": [],
                    "reason": "Handoff to security-audit: JWT verification changes.",
                },
            ],
        )
        findings = [make_needs_validation_finding()]
        report = render_report(
            verdict="GO",
            needs_validation=1,
            needs_val_lines=[
                "- `proto::unknown-enum-fallback` (`proto::contracts-wire`): check Envoy config."
            ],
        )
        root = self.write_bundle(ledger, findings, [], report)
        res = validate_audit.validate_audit_dir(root)
        self.assertTrue(res["valid"], res["errors"])
        self.assertEqual(res["expected_verdict"], "GO")

    def test_valid_prune_first_verdict(self) -> None:
        ledger = make_ledger()
        prune_list = [make_prune_item(item_id="prune-001", action="PRUNE")]
        report = render_report(
            verdict="PRUNE_FIRST",
            prune_items=1,
            prune_ids=["prune-001"],
        )
        root = self.write_bundle(ledger, [], prune_list, report)
        res = validate_audit.validate_audit_dir(root)
        self.assertTrue(res["valid"], res["errors"])
        self.assertEqual(res["expected_verdict"], "PRUNE_FIRST")

    def test_valid_no_go_verdict(self) -> None:
        ledger = make_ledger()
        ledger["units"][0]["status"] = "finding"
        ledger["units"][0]["finding_fingerprints"] = ["worker::lock-order-inversion"]
        findings = [make_confirmed_finding(severity="P1", label="blocker")]
        prune_list = [make_prune_item(item_id="prune-001", action="PRUNE")]
        report = render_report(
            verdict="NO-GO",
            blockers=1,
            prune_items=1,
            confirmed_fps=["worker::lock-order-inversion"],
            prune_ids=["prune-001"],
        )
        root = self.write_bundle(ledger, findings, prune_list, report)
        res = validate_audit.validate_audit_dir(root)
        self.assertTrue(res["valid"], res["errors"])
        self.assertEqual(res["expected_verdict"], "NO-GO")

    def test_rejects_severity_on_needs_validation(self) -> None:
        ledger = make_ledger()
        ledger["units"][1]["status"] = "finding"
        ledger["units"][1]["finding_fingerprints"] = ["proto::unknown-enum-fallback"]
        nv = make_needs_validation_finding()
        nv["severity"] = "P1"
        report = render_report(
            verdict="GO",
            needs_validation=1,
            needs_val_lines=["- `proto::unknown-enum-fallback`: check gateway."],
        )
        root = self.write_bundle(ledger, [nv], [], report)
        res = validate_audit.validate_audit_dir(root)
        self.assertFalse(res["valid"])
        self.assertTrue(
            any("MUST NOT have a severity" in e for e in res["errors"]), res["errors"]
        )

    def test_rejects_needs_validation_severity_tag_in_report(self) -> None:
        ledger = make_ledger()
        ledger["units"][1]["status"] = "finding"
        ledger["units"][1]["finding_fingerprints"] = ["proto::unknown-enum-fallback"]
        nv = make_needs_validation_finding()
        report = render_report(
            verdict="GO",
            needs_validation=1,
            needs_val_lines=["- [P1] `proto::unknown-enum-fallback`: check gateway."],
        )
        root = self.write_bundle(ledger, [nv], [], report)
        res = validate_audit.validate_audit_dir(root)
        self.assertFalse(res["valid"])
        self.assertTrue(
            any("must not carry severity/label tags" in e for e in res["errors"]),
            res["errors"],
        )

    def test_rejects_duplicate_fingerprints(self) -> None:
        ledger = make_ledger()
        ledger["units"][0]["status"] = "finding"
        ledger["units"][0]["finding_fingerprints"] = ["worker::lock-order-inversion"]
        f1 = make_confirmed_finding()
        f2 = make_confirmed_finding()
        report = render_report(
            verdict="NO-GO",
            blockers=1,
            confirmed_fps=["worker::lock-order-inversion"],
        )
        root = self.write_bundle(ledger, [f1, f2], [], report)
        res = validate_audit.validate_audit_dir(root)
        self.assertFalse(res["valid"])
        self.assertTrue(
            any("duplicate fingerprint" in e for e in res["errors"]), res["errors"]
        )

    def test_rejects_orphan_unit_reference(self) -> None:
        ledger = make_ledger()
        f = make_confirmed_finding(unit_id="nonexistent::concurrency-state")
        report = render_report(
            verdict="NO-GO",
            blockers=1,
            confirmed_fps=[f["fingerprint"]],
        )
        root = self.write_bundle(ledger, [f], [], report)
        res = validate_audit.validate_audit_dir(root)
        self.assertFalse(res["valid"])
        self.assertTrue(
            any("orphan unit_id" in e for e in res["errors"]), res["errors"]
        )

    def test_rejects_self_verified_finding(self) -> None:
        ledger = make_ledger()
        ledger["units"][0]["status"] = "finding"
        ledger["units"][0]["finding_fingerprints"] = ["worker::lock-order-inversion"]
        f = make_confirmed_finding(hunter="hunter-1", verifier="hunter-1")
        report = render_report(
            verdict="NO-GO",
            blockers=1,
            confirmed_fps=[f["fingerprint"]],
        )
        root = self.write_bundle(ledger, [f], [], report)
        res = validate_audit.validate_audit_dir(root)
        self.assertFalse(res["valid"])
        self.assertTrue(
            any("must differ from hunter_agent" in e for e in res["errors"]),
            res["errors"],
        )

    def test_rejects_mismatched_severity_label(self) -> None:
        ledger = make_ledger()
        ledger["units"][0]["status"] = "finding"
        ledger["units"][0]["finding_fingerprints"] = ["worker::lock-order-inversion"]
        f = make_confirmed_finding(severity="P2", label="blocker")
        report = render_report(
            verdict="GO",
            suggestions_nits=1,
            confirmed_fps=[f["fingerprint"]],
        )
        root = self.write_bundle(ledger, [f], [], report)
        res = validate_audit.validate_audit_dir(root)
        self.assertFalse(res["valid"])
        self.assertTrue(
            any("requires label 'suggestion'" in e for e in res["errors"]),
            res["errors"],
        )

    def test_rejects_verdict_drift_between_json_and_report(self) -> None:
        ledger = make_ledger()
        prune_list = [make_prune_item(item_id="prune-001", action="PRUNE")]
        # Claims GO even though prune-001 is PRUNE -> must fail!
        report = render_report(
            verdict="GO",
            prune_items=1,
            prune_ids=["prune-001"],
        )
        root = self.write_bundle(ledger, [], prune_list, report)
        res = validate_audit.validate_audit_dir(root)
        self.assertFalse(res["valid"])
        self.assertTrue(any("verdict drift" in e for e in res["errors"]), res["errors"])

    def test_rejects_count_drift_between_json_and_report(self) -> None:
        ledger = make_ledger()
        prune_list = [make_prune_item(item_id="prune-001", action="PRUNE")]
        report = render_report(
            verdict="PRUNE_FIRST",
            prune_items=0,
            prune_ids=["prune-001"],
        )
        root = self.write_bundle(ledger, [], prune_list, report)
        res = validate_audit.validate_audit_dir(root)
        self.assertFalse(res["valid"])
        self.assertTrue(any("count drift" in e for e in res["errors"]), res["errors"])

    def test_rejects_unaccounted_in_scope_units_and_forbids_go(self) -> None:
        ledger = make_ledger()
        ledger["units"][1]["status"] = "deferred"
        ledger["units"][1]["owner_agent"] = None
        ledger["units"][1]["reason"] = "budget_cannot_reserve_critics_and_validation"
        report_go = render_report(verdict="GO")
        root = self.write_bundle(ledger, [], [], report_go)

        res_strict = validate_audit.validate_audit_dir(root)
        self.assertFalse(res_strict["valid"])
        self.assertTrue(
            any("unaccounted in-scope units" in e for e in res_strict["errors"]),
            res_strict["errors"],
        )

        # Even with --allow-incomplete, GO is forbidden
        res_inc_go = validate_audit.validate_audit_dir(root, allow_incomplete=True)
        self.assertFalse(res_inc_go["valid"])
        self.assertTrue(
            any("verdict 'GO' is forbidden" in e for e in res_inc_go["errors"]),
            res_inc_go["errors"],
        )

        # With --allow-incomplete AND NO-GO verdict, passes
        (root / "AUDIT-REPORT.md").write_text(
            render_report(verdict="NO-GO"), encoding="utf-8"
        )
        res_inc_nogo = validate_audit.validate_audit_dir(root, allow_incomplete=True)
        self.assertTrue(res_inc_nogo["valid"], res_inc_nogo["errors"])

    def test_rejects_unmapped_changed_file(self) -> None:
        ledger = make_ledger(
            changed_files=["src/worker.rs", "proto/v1/job.proto", "src/dropped.rs"]
        )
        report = render_report(verdict="GO")
        root = self.write_bundle(ledger, [], [], report)
        res = validate_audit.validate_audit_dir(root)
        self.assertFalse(res["valid"])
        self.assertTrue(
            any("changed_files missing from ledger units" in e for e in res["errors"]),
            res["errors"],
        )

    def test_rejects_keep_on_ai_attribution_leak(self) -> None:
        ledger = make_ledger()
        prune_list = [
            make_prune_item(
                item_id="keep-bad",
                action="KEEP",
                category="ai_attribution_leak",
                recommended_change=None,
            )
        ]
        report = render_report(verdict="GO")
        root = self.write_bundle(ledger, [], prune_list, report)
        res = validate_audit.validate_audit_dir(root)
        self.assertFalse(res["valid"])
        self.assertTrue(
            any("ai_attribution_leak" in e for e in res["errors"]), res["errors"]
        )

    def test_rejects_rejected_finding_in_active_report_section(self) -> None:
        ledger = make_ledger()
        rej = make_rejected_finding()
        report = render_report(
            verdict="GO",
            extra_confirmed_text=f"- leaked `{rej['fingerprint']}`",
        )
        root = self.write_bundle(ledger, [rej], [], report)
        res = validate_audit.validate_audit_dir(root)
        self.assertFalse(res["valid"])
        self.assertTrue(
            any("rejected finding fingerprint" in e for e in res["errors"]),
            res["errors"],
        )

    def test_cli_exit_codes_and_json_output(self) -> None:
        ledger = make_ledger()
        report = render_report(verdict="GO")
        root = self.write_bundle(ledger, [], [], report)

        ok = subprocess.run(
            [sys.executable, str(SCRIPT_PATH), str(root), "--json"],
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(ok.returncode, 0, ok.stderr)
        payload = json.loads(ok.stdout)
        self.assertTrue(payload["valid"])
        self.assertEqual(payload["expected_verdict"], "GO")

        # Break verdict and verify exit code 1
        (root / "AUDIT-REPORT.md").write_text(
            render_report(verdict="NO-GO"), encoding="utf-8"
        )
        bad = subprocess.run(
            [sys.executable, str(SCRIPT_PATH), str(root), "--json"],
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(bad.returncode, 1)
        bad_payload = json.loads(bad.stdout)
        self.assertFalse(bad_payload["valid"])


if __name__ == "__main__":
    unittest.main()
