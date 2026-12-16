#!/usr/bin/env python3
"""Unit tests for core/skills/frontend-ux-audit/scripts/validate-ux-audit.py."""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

SCRIPT_PATH = Path(__file__).resolve().parent / "validate-ux-audit.py"
SPEC = importlib.util.spec_from_file_location("validate_ux_audit", SCRIPT_PATH)
assert SPEC is not None and SPEC.loader is not None
validate_ux_audit = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(validate_ux_audit)

PNG_BYTES = (
    b"\x89PNG\r\n\x1a\n"
    b"\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02\x00\x00\x00\x90wS\xde"
)
WEBP_BYTES = b"RIFF\x18\x00\x00\x00WEBPVP8 \x0c\x00\x00\x00\x00\x00\x00\x00"


def make_verdict(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "commit_sha": "a1b2c3d4e5f6",
        "surface": "frontend",
        "juror_role": "auditor-frontend",
        "verdict": "GO",
        "checked_artifacts": [
            "screenshots/desktop-dark-menu-open.png",
            "screenshots/mobile-light-empty.webp",
        ],
        "blockers": [],
        "scope_prune": [],
    }
    payload.update(overrides)
    return payload


def make_blocker(
    *,
    severity: str = "P1",
    category: str = "collision-overflow",
    location: str = "src/components/ActionMenu.tsx:48",
    issue: str = "Open menu clips below bottom viewport edge on narrow screen.",
    fix: str = "Enable flip middleware on popover container.",
) -> dict[str, Any]:
    return {
        "severity": severity,
        "category": category,
        "location": location,
        "issue": issue,
        "fix": fix,
    }


class ValidateUxAuditTests(unittest.TestCase):
    def test_valid_go_passes(self) -> None:
        res = validate_ux_audit.validate_verdict(make_verdict())
        self.assertTrue(res["valid"], res["errors"])
        self.assertEqual(res["summary"]["verdict"], "GO")
        self.assertEqual(res["summary"]["checked_artifacts_count"], 2)
        self.assertEqual(res["summary"]["blocking_count"], 0)

    def test_valid_go_with_p2_p3_notes_passes(self) -> None:
        payload = make_verdict(
            blockers=[
                make_blocker(severity="P2", category="legibility-hierarchy"),
                make_blocker(severity="P3", category="design-system-tokens"),
            ],
            author_vendor="vendor-a",
            juror_vendor="vendor-b",
            viewports_checked=["desktop-dark-menu-open", "mobile-light-empty"],
            summary="Clean hierarchy and crisp token adherence across both themes.",
        )
        res = validate_ux_audit.validate_verdict(payload)
        self.assertTrue(res["valid"], res["errors"])
        self.assertEqual(res["summary"]["blocking_count"], 0)
        self.assertEqual(res["summary"]["non_blocking_count"], 2)

    def test_valid_block_with_p0_and_empty_artifacts_passes(self) -> None:
        payload = make_verdict(
            verdict="BLOCK",
            checked_artifacts=[],
            blockers=[
                make_blocker(
                    severity="P0",
                    category="visual-evidence",
                    location="PR diff",
                    issue="No rendered screenshots provided for changed popover menu.",
                    fix="Attach dark/light desktop and mobile screenshots with the menu open.",
                )
            ],
        )
        res = validate_ux_audit.validate_verdict(payload)
        self.assertTrue(res["valid"], res["errors"])
        self.assertEqual(res["summary"]["verdict"], "BLOCK")
        self.assertEqual(res["summary"]["blocking_count"], 1)

    def test_valid_block_with_scope_prune_only_passes(self) -> None:
        payload = make_verdict(
            verdict="BLOCK",
            checked_artifacts=["screenshots/desktop-dark.png"],
            blockers=[],
            scope_prune=[
                {
                    "location": "src/styles/popover.css:19",
                    "issue": "Speculative z-[99999] !important override outside task scope.",
                    "fix": "Remove override and use semantic popover layer token.",
                }
            ],
        )
        res = validate_ux_audit.validate_verdict(payload)
        self.assertTrue(res["valid"], res["errors"])
        self.assertEqual(res["summary"]["scope_prune_count"], 1)

    def test_go_with_empty_checked_artifacts_rejected(self) -> None:
        res = validate_ux_audit.validate_verdict(make_verdict(checked_artifacts=[]))
        self.assertFalse(res["valid"])
        self.assertTrue(
            any("checked_artifacts" in err and "GO" in err for err in res["errors"]),
            res["errors"],
        )

    def test_go_with_non_image_artifact_paths_rejected(self) -> None:
        for bad_path in [
            "src/components/Menu.tsx",
            "docs/notes.md",
            "coverage/report.html",
            "verdict.json",
            "https://example.com/screen.png",
            "../escape.png",
            "data:image/png;base64,abc",
            ".png",
        ]:
            with self.subTest(bad_path=bad_path):
                res = validate_ux_audit.validate_verdict(
                    make_verdict(checked_artifacts=[bad_path])
                )
                self.assertFalse(res["valid"], f"Expected rejection for {bad_path!r}")

    def test_go_with_mixed_valid_and_non_image_artifact_rejected(self) -> None:
        res = validate_ux_audit.validate_verdict(
            make_verdict(
                checked_artifacts=[
                    "screenshots/desktop-dark.png",
                    "src/App.tsx",
                ]
            )
        )
        self.assertFalse(res["valid"])
        self.assertTrue(
            any("non-image artifact path" in err for err in res["errors"]),
            res["errors"],
        )

    def test_go_with_unresolved_p0_or_p1_blocker_rejected(self) -> None:
        for sev in ("P0", "P1"):
            with self.subTest(severity=sev):
                res = validate_ux_audit.validate_verdict(
                    make_verdict(blockers=[make_blocker(severity=sev)])
                )
                self.assertFalse(res["valid"])
                self.assertTrue(
                    any("unresolved P0/P1" in err for err in res["errors"]),
                    res["errors"],
                )

    def test_go_with_unresolved_scope_prune_rejected(self) -> None:
        res = validate_ux_audit.validate_verdict(
            make_verdict(
                scope_prune=[
                    {
                        "location": "src/App.css:10",
                        "issue": "Dead wrapper rule left behind.",
                        "fix": "Delete unused rule.",
                    }
                ]
            )
        )
        self.assertFalse(res["valid"])
        self.assertTrue(
            any("unresolved scope_prune" in err for err in res["errors"]),
            res["errors"],
        )

    def test_block_without_blockers_or_scope_prune_rejected(self) -> None:
        res = validate_ux_audit.validate_verdict(
            make_verdict(verdict="BLOCK", blockers=[], scope_prune=[])
        )
        self.assertFalse(res["valid"])
        self.assertTrue(
            any("BLOCK verdict rejected" in err for err in res["errors"]),
            res["errors"],
        )

    def test_go_rejects_same_vendor_unless_overridden(self) -> None:
        payload = make_verdict(author_vendor="VendorX", juror_vendor="vendorx")
        res = validate_ux_audit.validate_verdict(payload)
        self.assertFalse(res["valid"])
        self.assertTrue(
            any("cross-vendor" in err for err in res["errors"]), res["errors"]
        )

        allowed = validate_ux_audit.validate_verdict(payload, allow_same_vendor=True)
        self.assertTrue(allowed["valid"], allowed["errors"])

    def test_invalid_contract_fields_rejected(self) -> None:
        bad_cases = [
            make_verdict(commit_sha="not-a-sha"),
            make_verdict(surface="backend"),
            make_verdict(juror_role="auditor-code"),
            make_verdict(verdict="MAYBE"),
            make_verdict(unexpected_field=True),
        ]
        for case in bad_cases:
            res = validate_ux_audit.validate_verdict(case)
            self.assertFalse(res["valid"], f"Expected rejection for {case}")

    def test_verify_files_accepts_real_images_and_rejects_fakes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            shots = root / "screenshots"
            shots.mkdir()
            (shots / "dark.png").write_bytes(PNG_BYTES)
            (shots / "light.webp").write_bytes(WEBP_BYTES)
            (shots / "fake.png").write_text("not actually a png", encoding="utf-8")
            (shots / "empty.png").write_bytes(b"")

            ok_res = validate_ux_audit.validate_verdict(
                make_verdict(
                    checked_artifacts=[
                        "screenshots/dark.png",
                        "screenshots/light.webp",
                    ]
                ),
                verify_files=True,
                base_dir=root,
            )
            self.assertTrue(ok_res["valid"], ok_res["errors"])

            fake_res = validate_ux_audit.validate_verdict(
                make_verdict(checked_artifacts=["screenshots/fake.png"]),
                verify_files=True,
                base_dir=root,
            )
            self.assertFalse(fake_res["valid"])
            self.assertTrue(
                any("magic bytes" in err for err in fake_res["errors"]),
                fake_res["errors"],
            )

            empty_res = validate_ux_audit.validate_verdict(
                make_verdict(checked_artifacts=["screenshots/empty.png"]),
                verify_files=True,
                base_dir=root,
            )
            self.assertFalse(empty_res["valid"])
            self.assertTrue(
                any("empty (0 bytes)" in err for err in empty_res["errors"]),
                empty_res["errors"],
            )

            missing_res = validate_ux_audit.validate_verdict(
                make_verdict(checked_artifacts=["screenshots/missing.png"]),
                verify_files=True,
                base_dir=root,
            )
            self.assertFalse(missing_res["valid"])
            self.assertTrue(
                any("does not exist" in err for err in missing_res["errors"]),
                missing_res["errors"],
            )

    def test_cli_file_and_stdin_modes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            verdict_path = Path(tmp) / "verdict.json"
            verdict_path.write_text(json.dumps(make_verdict()), encoding="utf-8")

            proc_ok = subprocess.run(
                [sys.executable, str(SCRIPT_PATH), str(verdict_path), "--json"],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc_ok.returncode, 0, proc_ok.stderr)
            out = json.loads(proc_ok.stdout)
            self.assertTrue(out["valid"])

            bad_payload = json.dumps(make_verdict(checked_artifacts=[]))
            proc_fail = subprocess.run(
                [sys.executable, str(SCRIPT_PATH), "-", "--json"],
                input=bad_payload,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc_fail.returncode, 1)
            out_fail = json.loads(proc_fail.stdout)
            self.assertFalse(out_fail["valid"])


if __name__ == "__main__":
    unittest.main()
