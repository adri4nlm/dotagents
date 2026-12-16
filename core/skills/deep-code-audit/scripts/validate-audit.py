#!/usr/bin/env python3
"""Deterministic validator for deep-code-audit JSON artifacts and AUDIT-REPORT.md.

Python 3 standard library only. Enforces schema contracts, fingerprint uniqueness,
ledger linkage, independent verification, zero severity on needs_validation/rejected,
complete accounting of in-scope units, and exact JSON <-> AUDIT-REPORT.md verdict
and count consistency.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

MAX_JSON_BYTES = 5 * 1024 * 1024
MAX_NESTING_DEPTH = 64
MAX_ERRORS = 100

RE_AGENT_ID = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
RE_UNIT_ID = re.compile(r"^[a-z0-9][a-z0-9._:/-]{0,127}$")
RE_FINGERPRINT = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/@+-]{2,127}$")
RE_ITEM_ID = re.compile(r"^[a-z0-9][a-z0-9._-]{1,63}$")

VALID_PROFILES = {"quick", "standard", "deep"}
VALID_RISK_CLASSES = {
    "concurrency-state",
    "contracts-wire",
    "error-lifecycle",
    "data-persistence",
    "scope-hygiene",
    "stack-runtime",
    "build-ci",
    "security-handoff",
}
VALID_UNIT_STATUSES = {
    "planned",
    "in_progress",
    "covered",
    "finding",
    "blocked",
    "deferred",
    "out_of_scope",
    "security_handoff",
}
UNACCOUNTED_UNIT_STATUSES = {"planned", "in_progress", "blocked", "deferred"}

SEVERITY_TO_LABEL = {
    "P0": "blocker",
    "P1": "blocker",
    "P2": "suggestion",
    "P3": "nit",
}

VALID_PRUNE_ACTIONS = {"PRUNE", "SQUASH", "KEEP"}
VALID_PRUNE_CATEGORIES = {
    "out_of_scope_edit",
    "speculative_abstraction",
    "dead_code",
    "robotic_comment",
    "mock_only_test",
    "noisy_commit",
    "ai_attribution_leak",
    "justified_change",
}
NEVER_KEEP_CATEGORIES = {"out_of_scope_edit", "dead_code", "ai_attribution_leak"}

LEDGER_KEYS = {
    "schema_version",
    "base_ref",
    "head_ref",
    "profile",
    "changed_files",
    "units",
}
UNIT_KEYS = {
    "unit_id",
    "subsystem",
    "risk_class",
    "files",
    "companions",
    "status",
    "owner_agent",
    "finding_fingerprints",
    "reason",
}
LOCATION_KEYS = {"file", "line", "symbol"}

CONFIRMED_KEYS = {
    "fingerprint",
    "unit_id",
    "verdict",
    "severity",
    "label",
    "title",
    "location",
    "trigger_chain",
    "violated_invariant",
    "concrete_failure_mode",
    "verification_evidence",
    "minimal_fix",
    "hunter_agent",
    "verifier_agent",
}
NEEDS_VALIDATION_KEYS = {
    "fingerprint",
    "unit_id",
    "verdict",
    "title",
    "location",
    "trigger_chain",
    "violated_invariant",
    "concrete_failure_mode",
    "missing_fact",
    "validation_plan",
    "minimal_fix",
    "hunter_agent",
    "verifier_agent",
}
REJECTED_KEYS = {
    "fingerprint",
    "unit_id",
    "verdict",
    "title",
    "location",
    "trigger_chain",
    "violated_invariant",
    "concrete_failure_mode",
    "rejection_reason",
    "minimal_fix",
    "hunter_agent",
    "verifier_agent",
}

PRUNE_ITEM_KEYS = {
    "item_id",
    "action",
    "category",
    "location",
    "rationale",
    "recommended_change",
}
PRUNE_LOCATION_KEYS = {"file", "lines", "commit"}

RE_REPORT_VERDICT = re.compile(
    r"^\s*(?:[-*]\s*)?(?:\*\*Verdict:\*\*|##\s*Verdict:)\s*`?(GO|PRUNE_FIRST|NO-GO)`?\s*$",
    re.MULTILINE,
)
RE_REPORT_COUNT_TMPL = r"^\s*[-*]\s*\*\*{label}:\*\*\s*`?(\d+)`?\s*$"
RE_NEEDS_VAL_SEVERITY = re.compile(
    r"(?:\[P[0-3]\]|\bP[0-3]\b|\bblocker\s*:|\bsuggestion\s*:|\bnit\s*:)",
    re.IGNORECASE,
)


def is_non_empty_str(val: Any) -> bool:
    return isinstance(val, str) and bool(val.strip())


def is_valid_repo_path(val: Any) -> bool:
    if not is_non_empty_str(val):
        return False
    if val.startswith("/") or "\\" in val:
        return False
    parts = val.split("/")
    if any(p in ("", ".", "..") for p in parts):
        return False
    return True


def check_depth(obj: Any, depth: int = 0) -> bool:
    if depth > MAX_NESTING_DEPTH:
        return False
    if isinstance(obj, dict):
        return all(check_depth(v, depth + 1) for v in obj.values())
    if isinstance(obj, list):
        return all(check_depth(v, depth + 1) for v in obj)
    return True


def load_json_file(path: Path, label: str, errors: list[str]) -> Any | None:
    if not path.is_file():
        errors.append(f"{label}: missing file {path}")
        return None
    try:
        raw = path.read_bytes()
    except OSError as exc:
        errors.append(f"{label}: cannot read {path}: {exc}")
        return None
    if len(raw) > MAX_JSON_BYTES:
        errors.append(f"{label}: file exceeds {MAX_JSON_BYTES} byte limit")
        return None
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        errors.append(f"{label}: invalid JSON: {exc}")
        return None
    if not check_depth(data):
        errors.append(f"{label}: JSON nesting exceeds {MAX_NESTING_DEPTH} levels")
        return None
    return data


def validate_location(loc: Any, ctx: str, errors: list[str]) -> None:
    if not isinstance(loc, dict):
        errors.append(f"{ctx}: location must be an object")
        return
    extra = set(loc.keys()) - LOCATION_KEYS
    if extra:
        errors.append(f"{ctx}: location has unexpected keys: {sorted(extra)}")
    if not is_valid_repo_path(loc.get("file")):
        errors.append(f"{ctx}: location.file must be a valid repo-relative path")
    line = loc.get("line")
    if isinstance(line, bool) or not isinstance(line, int) or line < 1:
        errors.append(f"{ctx}: location.line must be a positive integer")
    if "symbol" in loc and not is_non_empty_str(loc["symbol"]):
        errors.append(f"{ctx}: location.symbol must be a non-empty string when present")


def validate_ledger(
    ledger: Any,
    errors: list[str],
    *,
    allow_incomplete: bool,
) -> tuple[dict[str, dict[str, Any]], list[str]]:
    units_by_id: dict[str, dict[str, Any]] = {}
    unaccounted_units: list[str] = []

    if not isinstance(ledger, dict):
        errors.append("coverage-ledger.json: root must be an object")
        return units_by_id, unaccounted_units

    extra = set(ledger.keys()) - LEDGER_KEYS
    if extra:
        errors.append(f"coverage-ledger.json: unexpected keys: {sorted(extra)}")
    missing = LEDGER_KEYS - set(ledger.keys())
    if missing:
        errors.append(f"coverage-ledger.json: missing required keys: {sorted(missing)}")

    if ledger.get("schema_version") != 1 or isinstance(
        ledger.get("schema_version"), bool
    ):
        errors.append("coverage-ledger.json: schema_version must be integer 1")
    if not is_non_empty_str(ledger.get("base_ref")):
        errors.append("coverage-ledger.json: base_ref must be a non-empty string")
    if not is_non_empty_str(ledger.get("head_ref")):
        errors.append("coverage-ledger.json: head_ref must be a non-empty string")
    if ledger.get("profile") not in VALID_PROFILES:
        errors.append(
            f"coverage-ledger.json: profile must be one of {sorted(VALID_PROFILES)}"
        )

    changed_files = ledger.get("changed_files")
    valid_changed_files: set[str] = set()
    if not isinstance(changed_files, list):
        errors.append("coverage-ledger.json: changed_files must be a list")
    else:
        for idx, cf in enumerate(changed_files):
            if not is_valid_repo_path(cf):
                errors.append(
                    f"coverage-ledger.json: changed_files[{idx}] is not a valid repo-relative path"
                )
            elif cf in valid_changed_files:
                errors.append(
                    f"coverage-ledger.json: duplicate changed_files entry '{cf}'"
                )
            else:
                valid_changed_files.add(cf)

    units = ledger.get("units")
    if not isinstance(units, list) or not units:
        errors.append("coverage-ledger.json: units must be a non-empty list")
        return units_by_id, unaccounted_units

    covered_changed_files: set[str] = set()
    for idx, unit in enumerate(units):
        ctx = f"coverage-ledger.json: units[{idx}]"
        if not isinstance(unit, dict):
            errors.append(f"{ctx} must be an object")
            continue
        u_extra = set(unit.keys()) - UNIT_KEYS
        if u_extra:
            errors.append(f"{ctx}: unexpected keys: {sorted(u_extra)}")
        u_missing = UNIT_KEYS - set(unit.keys())
        if u_missing:
            errors.append(f"{ctx}: missing required keys: {sorted(u_missing)}")

        uid = unit.get("unit_id")
        if not isinstance(uid, str) or not RE_UNIT_ID.match(uid):
            errors.append(f"{ctx}: invalid unit_id '{uid}'")
        elif uid in units_by_id:
            errors.append(f"{ctx}: duplicate unit_id '{uid}'")
        else:
            units_by_id[uid] = unit

        if not is_non_empty_str(unit.get("subsystem")):
            errors.append(f"{ctx} ({uid}): subsystem must be a non-empty string")
        if unit.get("risk_class") not in VALID_RISK_CLASSES:
            errors.append(
                f"{ctx} ({uid}): invalid risk_class '{unit.get('risk_class')}'"
            )

        u_files = unit.get("files")
        if not isinstance(u_files, list) or not u_files:
            errors.append(f"{ctx} ({uid}): files must be a non-empty list")
        else:
            seen_ufiles: set[str] = set()
            for f in u_files:
                if not is_valid_repo_path(f):
                    errors.append(f"{ctx} ({uid}): invalid file path '{f}'")
                elif f in seen_ufiles:
                    errors.append(f"{ctx} ({uid}): duplicate file '{f}'")
                else:
                    seen_ufiles.add(f)
                    covered_changed_files.add(f)

        companions = unit.get("companions")
        if not isinstance(companions, list) or not all(
            is_non_empty_str(c) for c in companions
        ):
            errors.append(
                f"{ctx} ({uid}): companions must be a list of non-empty strings"
            )
        elif len(set(companions)) != len(companions):
            errors.append(f"{ctx} ({uid}): companions contains duplicates")

        status = unit.get("status")
        if status not in VALID_UNIT_STATUSES:
            errors.append(f"{ctx} ({uid}): invalid status '{status}'")

        owner = unit.get("owner_agent")
        if owner is not None and (
            not isinstance(owner, str) or not RE_AGENT_ID.match(owner)
        ):
            errors.append(f"{ctx} ({uid}): invalid owner_agent '{owner}'")

        fps = unit.get("finding_fingerprints")
        if not isinstance(fps, list) or not all(
            isinstance(fp, str) and RE_FINGERPRINT.match(fp) for fp in fps
        ):
            errors.append(
                f"{ctx} ({uid}): finding_fingerprints must be a list of valid fingerprints"
            )
        elif len(set(fps)) != len(fps):
            errors.append(f"{ctx} ({uid}): finding_fingerprints contains duplicates")

        reason = unit.get("reason")
        if reason is not None and not is_non_empty_str(reason):
            errors.append(f"{ctx} ({uid}): reason must be null or a non-empty string")

        # Status invariants
        if status == "planned":
            if owner is not None or fps or reason is not None:
                errors.append(
                    f"{ctx} ({uid}): planned unit must have null owner_agent, empty finding_fingerprints, null reason"
                )
        elif status == "in_progress":
            if owner is None or fps or reason is not None:
                errors.append(
                    f"{ctx} ({uid}): in_progress unit must have owner_agent, empty finding_fingerprints, null reason"
                )
        elif status == "covered":
            if owner is None or reason is not None:
                errors.append(
                    f"{ctx} ({uid}): covered unit must have owner_agent and null reason"
                )
        elif status == "finding":
            if owner is None or not fps or reason is not None:
                errors.append(
                    f"{ctx} ({uid}): finding unit must have owner_agent, non-empty finding_fingerprints, null reason"
                )
        elif status == "blocked":
            if fps or reason is None:
                errors.append(
                    f"{ctx} ({uid}): blocked unit must have empty finding_fingerprints and non-empty reason"
                )
        elif status in ("deferred", "out_of_scope"):
            if owner is not None or fps or reason is None:
                errors.append(
                    f"{ctx} ({uid}): {status} unit must have null owner_agent, empty finding_fingerprints, non-empty reason"
                )
        elif status == "security_handoff":
            if fps or reason is None:
                errors.append(
                    f"{ctx} ({uid}): security_handoff unit must have empty finding_fingerprints and non-empty reason"
                )
            elif "security-audit" not in reason.lower():
                errors.append(
                    f"{ctx} ({uid}): security_handoff reason must reference 'security-audit'"
                )

        if (
            status not in ("out_of_scope", "security_handoff")
            and isinstance(companions, list)
            and not companions
        ):
            errors.append(
                f"{ctx} ({uid}): in-scope unit must declare at least one companion guide"
            )

        if status in UNACCOUNTED_UNIT_STATUSES and isinstance(uid, str):
            unaccounted_units.append(uid)

    unmapped = sorted(valid_changed_files - covered_changed_files)
    if unmapped:
        errors.append(
            f"coverage-ledger.json: changed_files missing from ledger units: {unmapped}"
        )

    if unaccounted_units and not allow_incomplete:
        errors.append(
            f"coverage-ledger.json: unaccounted in-scope units remain (planned/in_progress/blocked/deferred): {unaccounted_units}"
        )

    return units_by_id, unaccounted_units


def validate_findings(
    findings: Any,
    units_by_id: dict[str, dict[str, Any]],
    errors: list[str],
) -> dict[str, dict[str, Any]]:
    findings_by_fp: dict[str, dict[str, Any]] = {}

    if not isinstance(findings, list):
        errors.append("findings.json: root must be a JSON array")
        return findings_by_fp

    for idx, item in enumerate(findings):
        ctx = f"findings.json[{idx}]"
        if not isinstance(item, dict):
            errors.append(f"{ctx}: finding must be an object")
            continue

        fp = item.get("fingerprint")
        if not isinstance(fp, str) or not RE_FINGERPRINT.match(fp):
            errors.append(f"{ctx}: invalid fingerprint '{fp}'")
        elif fp in findings_by_fp:
            errors.append(f"{ctx}: duplicate fingerprint '{fp}'")
        else:
            findings_by_fp[fp] = item

        uid = item.get("unit_id")
        if not isinstance(uid, str) or not RE_UNIT_ID.match(uid):
            errors.append(f"{ctx} ({fp}): invalid unit_id '{uid}'")
        elif uid not in units_by_id:
            errors.append(
                f"{ctx} ({fp}): orphan unit_id '{uid}' not found in coverage-ledger.json"
            )

        verdict = item.get("verdict")
        if verdict not in ("confirmed", "needs_validation", "rejected"):
            errors.append(f"{ctx} ({fp}): invalid verdict '{verdict}'")
            continue

        if not is_non_empty_str(item.get("title")):
            errors.append(f"{ctx} ({fp}): title must be a non-empty string")
        validate_location(item.get("location"), f"{ctx} ({fp})", errors)

        chain = item.get("trigger_chain")
        if (
            not isinstance(chain, list)
            or not chain
            or not all(is_non_empty_str(step) for step in chain)
        ):
            errors.append(
                f"{ctx} ({fp}): trigger_chain must be a non-empty list of non-empty strings"
            )
        if not is_non_empty_str(item.get("violated_invariant")):
            errors.append(
                f"{ctx} ({fp}): violated_invariant must be a non-empty string"
            )
        if not is_non_empty_str(item.get("concrete_failure_mode")):
            errors.append(
                f"{ctx} ({fp}): concrete_failure_mode must be a non-empty string"
            )

        hunter = item.get("hunter_agent")
        verifier = item.get("verifier_agent")
        if not isinstance(hunter, str) or not RE_AGENT_ID.match(hunter):
            errors.append(f"{ctx} ({fp}): invalid hunter_agent '{hunter}'")
        if not isinstance(verifier, str) or not RE_AGENT_ID.match(verifier):
            errors.append(f"{ctx} ({fp}): invalid verifier_agent '{verifier}'")
        if isinstance(hunter, str) and isinstance(verifier, str) and hunter == verifier:
            errors.append(
                f"{ctx} ({fp}): verifier_agent '{verifier}' must differ from hunter_agent '{hunter}'"
            )

        keys = set(item.keys())
        if verdict == "confirmed":
            extra = keys - CONFIRMED_KEYS
            if extra:
                errors.append(
                    f"{ctx} ({fp}): confirmed finding has forbidden/unexpected keys: {sorted(extra)}"
                )
            sev = item.get("severity")
            lbl = item.get("label")
            if sev not in SEVERITY_TO_LABEL:
                errors.append(
                    f"{ctx} ({fp}): confirmed finding requires severity in {sorted(SEVERITY_TO_LABEL)}"
                )
            elif lbl != SEVERITY_TO_LABEL[sev]:
                errors.append(
                    f"{ctx} ({fp}): severity '{sev}' requires label '{SEVERITY_TO_LABEL[sev]}', got '{lbl}'"
                )
            if not is_non_empty_str(item.get("verification_evidence")):
                errors.append(
                    f"{ctx} ({fp}): confirmed finding requires non-empty verification_evidence"
                )
            if not is_non_empty_str(item.get("minimal_fix")):
                errors.append(
                    f"{ctx} ({fp}): confirmed finding requires non-empty minimal_fix"
                )

        elif verdict == "needs_validation":
            if "severity" in item:
                errors.append(
                    f"{ctx} ({fp}): needs_validation finding MUST NOT have a severity field"
                )
            if "label" in item:
                errors.append(
                    f"{ctx} ({fp}): needs_validation finding MUST NOT have a label field"
                )
            extra = keys - NEEDS_VALIDATION_KEYS
            if extra:
                errors.append(
                    f"{ctx} ({fp}): needs_validation finding has forbidden/unexpected keys: {sorted(extra)}"
                )
            if not is_non_empty_str(item.get("missing_fact")):
                errors.append(
                    f"{ctx} ({fp}): needs_validation finding requires non-empty missing_fact"
                )
            if not is_non_empty_str(item.get("validation_plan")):
                errors.append(
                    f"{ctx} ({fp}): needs_validation finding requires non-empty validation_plan"
                )
            if (
                "minimal_fix" in item
                and item["minimal_fix"] is not None
                and not is_non_empty_str(item["minimal_fix"])
            ):
                errors.append(
                    f"{ctx} ({fp}): minimal_fix must be null or non-empty string"
                )

        elif verdict == "rejected":
            if "severity" in item:
                errors.append(
                    f"{ctx} ({fp}): rejected finding MUST NOT have a severity field"
                )
            if "label" in item:
                errors.append(
                    f"{ctx} ({fp}): rejected finding MUST NOT have a label field"
                )
            extra = keys - REJECTED_KEYS
            if extra:
                errors.append(
                    f"{ctx} ({fp}): rejected finding has forbidden/unexpected keys: {sorted(extra)}"
                )
            if not is_non_empty_str(item.get("rejection_reason")):
                errors.append(
                    f"{ctx} ({fp}): rejected finding requires non-empty rejection_reason"
                )
            if (
                "minimal_fix" in item
                and item["minimal_fix"] is not None
                and not is_non_empty_str(item["minimal_fix"])
            ):
                errors.append(
                    f"{ctx} ({fp}): minimal_fix must be null or non-empty string"
                )

    # Cross-file linkage between ledger units and findings
    for uid, unit in units_by_id.items():
        unit_fps = unit.get("finding_fingerprints")
        if not isinstance(unit_fps, list):
            continue
        active_linked = 0
        for fp in unit_fps:
            rec = findings_by_fp.get(fp)
            if rec is None:
                errors.append(
                    f"coverage-ledger.json ({uid}): finding_fingerprint '{fp}' not found in findings.json"
                )
                continue
            if rec.get("unit_id") != uid:
                errors.append(
                    f"coverage-ledger.json ({uid}): finding '{fp}' points to unit_id '{rec.get('unit_id')}' instead of '{uid}'"
                )
            if rec.get("verdict") in ("confirmed", "needs_validation"):
                active_linked += 1
        if unit.get("status") == "finding" and active_linked == 0:
            errors.append(
                f"coverage-ledger.json ({uid}): unit has status 'finding' but zero linked confirmed/needs_validation findings"
            )
        if unit.get("status") == "covered" and active_linked > 0:
            errors.append(
                f"coverage-ledger.json ({uid}): unit has status 'covered' but links active confirmed/needs_validation findings"
            )

    for fp, rec in findings_by_fp.items():
        if rec.get("verdict") not in ("confirmed", "needs_validation"):
            continue
        uid = rec.get("unit_id")
        unit = units_by_id.get(uid)
        if unit is None:
            continue
        unit_fps = unit.get("finding_fingerprints") or []
        if fp not in unit_fps:
            errors.append(
                f"findings.json ({fp}): active {rec.get('verdict')} finding is not listed in ledger unit '{uid}' finding_fingerprints"
            )
        if unit.get("status") != "finding":
            errors.append(
                f"findings.json ({fp}): active {rec.get('verdict')} finding requires ledger unit '{uid}' status 'finding', got '{unit.get('status')}'"
            )

    return findings_by_fp


def validate_prune_list(
    prune_list: Any,
    errors: list[str],
) -> list[dict[str, Any]]:
    valid_items: list[dict[str, Any]] = []
    if not isinstance(prune_list, list):
        errors.append("prune-list.json: root must be a JSON array")
        return valid_items

    seen_ids: set[str] = set()
    for idx, item in enumerate(prune_list):
        ctx = f"prune-list.json[{idx}]"
        if not isinstance(item, dict):
            errors.append(f"{ctx}: item must be an object")
            continue

        extra = set(item.keys()) - PRUNE_ITEM_KEYS
        if extra:
            errors.append(f"{ctx}: unexpected keys: {sorted(extra)}")

        item_id = item.get("item_id")
        if not isinstance(item_id, str) or not RE_ITEM_ID.match(item_id):
            errors.append(f"{ctx}: invalid item_id '{item_id}'")
        elif item_id in seen_ids:
            errors.append(f"{ctx}: duplicate item_id '{item_id}'")
        else:
            seen_ids.add(item_id)

        action = item.get("action")
        if action not in VALID_PRUNE_ACTIONS:
            errors.append(f"{ctx} ({item_id}): invalid action '{action}'")

        category = item.get("category")
        if category not in VALID_PRUNE_CATEGORIES:
            errors.append(f"{ctx} ({item_id}): invalid category '{category}'")

        loc = item.get("location")
        if not isinstance(loc, dict):
            errors.append(f"{ctx} ({item_id}): location must be an object")
        else:
            l_extra = set(loc.keys()) - PRUNE_LOCATION_KEYS
            if l_extra:
                errors.append(
                    f"{ctx} ({item_id}): location has unexpected keys: {sorted(l_extra)}"
                )
            f = loc.get("file")
            if f != "git-history" and not is_valid_repo_path(f):
                errors.append(
                    f"{ctx} ({item_id}): location.file must be 'git-history' or a valid repo-relative path"
                )
            if "lines" in loc and not is_non_empty_str(loc["lines"]):
                errors.append(
                    f"{ctx} ({item_id}): location.lines must be non-empty string"
                )
            if "commit" in loc and (
                not is_non_empty_str(loc["commit"]) or len(loc["commit"].strip()) < 4
            ):
                errors.append(
                    f"{ctx} ({item_id}): location.commit must be a commit ref (>= 4 chars)"
                )

        if not is_non_empty_str(item.get("rationale")):
            errors.append(f"{ctx} ({item_id}): rationale must be a non-empty string")

        rec_change = item.get("recommended_change")
        if action in ("PRUNE", "SQUASH"):
            if not is_non_empty_str(rec_change):
                errors.append(
                    f"{ctx} ({item_id}): action '{action}' requires non-empty recommended_change"
                )
        elif rec_change is not None and not is_non_empty_str(rec_change):
            errors.append(
                f"{ctx} ({item_id}): recommended_change must be null or non-empty string"
            )

        if category == "ai_attribution_leak" and action != "PRUNE":
            errors.append(
                f"{ctx} ({item_id}): category 'ai_attribution_leak' MUST have action 'PRUNE'"
            )
        if category == "justified_change" and action != "KEEP":
            errors.append(
                f"{ctx} ({item_id}): category 'justified_change' MUST have action 'KEEP'"
            )
        if action == "KEEP" and category in NEVER_KEEP_CATEGORIES:
            errors.append(
                f"{ctx} ({item_id}): action 'KEEP' cannot be used with category '{category}'"
            )

        valid_items.append(item)

    return valid_items


def compute_expected_summary(
    findings_by_fp: dict[str, dict[str, Any]],
    prune_items: list[dict[str, Any]],
    unaccounted_units: list[str],
) -> dict[str, Any]:
    confirmed_blockers = 0
    confirmed_non_blockers = 0
    needs_validation = 0
    rejected = 0

    for rec in findings_by_fp.values():
        v = rec.get("verdict")
        if v == "confirmed":
            if rec.get("severity") in ("P0", "P1"):
                confirmed_blockers += 1
            else:
                confirmed_non_blockers += 1
        elif v == "needs_validation":
            needs_validation += 1
        elif v == "rejected":
            rejected += 1

    prune_count = sum(1 for it in prune_items if it.get("action") == "PRUNE")
    squash_count = sum(1 for it in prune_items if it.get("action") == "SQUASH")
    keep_count = sum(1 for it in prune_items if it.get("action") == "KEEP")

    if confirmed_blockers > 0 or unaccounted_units:
        verdict = "NO-GO"
    elif prune_count > 0:
        verdict = "PRUNE_FIRST"
    else:
        verdict = "GO"

    return {
        "verdict": verdict,
        "confirmed_blockers": confirmed_blockers,
        "confirmed_non_blockers": confirmed_non_blockers,
        "needs_validation": needs_validation,
        "rejected": rejected,
        "prune_items": prune_count,
        "squash_items": squash_count,
        "keep_items": keep_count,
        "unaccounted_units": unaccounted_units,
    }


def extract_sections(report_text: str) -> dict[str, str]:
    sections: dict[str, list[str]] = {}
    current = "__header__"
    sections[current] = []
    for line in report_text.splitlines():
        if line.startswith("## "):
            current = line[3:].strip().lower()
            sections.setdefault(current, [])
        else:
            sections.setdefault(current, []).append(line)
    return {k: "\n".join(v) for k, v in sections.items()}


def validate_report(
    report_path: Path,
    findings_by_fp: dict[str, dict[str, Any]],
    prune_items: list[dict[str, Any]],
    expected: dict[str, Any],
    errors: list[str],
) -> None:
    if not report_path.is_file():
        errors.append(f"AUDIT-REPORT.md: missing file {report_path}")
        return
    try:
        text = report_path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        errors.append(f"AUDIT-REPORT.md: cannot read {report_path}: {exc}")
        return

    verdict_matches = RE_REPORT_VERDICT.findall(text)
    if len(verdict_matches) != 1:
        errors.append(
            f"AUDIT-REPORT.md: expected exactly 1 Verdict header ('- **Verdict:** `GO|PRUNE_FIRST|NO-GO`'), found {len(verdict_matches)}"
        )
    else:
        report_verdict = verdict_matches[0]
        if expected["unaccounted_units"] and report_verdict == "GO":
            errors.append(
                f"AUDIT-REPORT.md: verdict 'GO' is forbidden when unaccounted ledger units remain ({expected['unaccounted_units']})"
            )
        if report_verdict != expected["verdict"]:
            errors.append(
                f"AUDIT-REPORT.md: verdict drift — report states '{report_verdict}' but deterministic JSON rules require '{expected['verdict']}'"
            )

    count_checks = [
        ("Confirmed Blockers (P0/P1)", expected["confirmed_blockers"]),
        ("Confirmed Suggestions/Nits (P2/P3)", expected["confirmed_non_blockers"]),
        ("Needs Validation", expected["needs_validation"]),
        ("Prune Items", expected["prune_items"]),
        ("Squash Items", expected["squash_items"]),
    ]
    for label, expected_val in count_checks:
        pat = re.compile(
            RE_REPORT_COUNT_TMPL.format(label=re.escape(label)),
            re.MULTILINE,
        )
        matches = pat.findall(text)
        if len(matches) != 1:
            errors.append(
                f"AUDIT-REPORT.md: missing or duplicate summary line '- **{label}:** `<N>`'"
            )
        elif int(matches[0]) != expected_val:
            errors.append(
                f"AUDIT-REPORT.md: count drift for '{label}' — report has {matches[0]}, JSON has {expected_val}"
            )

    lines = text.splitlines()
    for fp, rec in findings_by_fp.items():
        v = rec.get("verdict")
        if v == "confirmed":
            if fp not in text:
                errors.append(
                    f"AUDIT-REPORT.md: confirmed finding fingerprint '{fp}' is missing from report"
                )
        elif v == "needs_validation":
            matching_lines = [ln for ln in lines if fp in ln]
            if not matching_lines:
                errors.append(
                    f"AUDIT-REPORT.md: needs_validation fingerprint '{fp}' is missing from report"
                )
            else:
                for ln in matching_lines:
                    if RE_NEEDS_VAL_SEVERITY.search(ln):
                        errors.append(
                            f"AUDIT-REPORT.md: needs_validation fingerprint '{fp}' must not carry severity/label tags on line: {ln.strip()}"
                        )

    sections = extract_sections(text)
    active_section_text = "\n".join(
        body
        for heading, body in sections.items()
        if any(
            kw in heading
            for kw in ("confirmed", "blocker", "suggestion", "nit", "needs validation")
        )
    )
    for fp, rec in findings_by_fp.items():
        if rec.get("verdict") == "rejected" and fp in active_section_text:
            errors.append(
                f"AUDIT-REPORT.md: rejected finding fingerprint '{fp}' must not appear under active findings/needs-validation sections"
            )

    for item in prune_items:
        if item.get("action") == "PRUNE":
            iid = item.get("item_id", "")
            if iid and iid not in text:
                errors.append(
                    f"AUDIT-REPORT.md: PRUNE item '{iid}' is missing from report"
                )


def validate_audit_dir(
    output_dir: Path,
    *,
    allow_incomplete: bool = False,
) -> dict[str, Any]:
    errors: list[str] = []

    ledger = load_json_file(
        output_dir / "coverage-ledger.json", "coverage-ledger.json", errors
    )
    findings = load_json_file(output_dir / "findings.json", "findings.json", errors)
    prune_list = load_json_file(
        output_dir / "prune-list.json", "prune-list.json", errors
    )

    units_by_id: dict[str, dict[str, Any]] = {}
    unaccounted_units: list[str] = []
    if ledger is not None:
        units_by_id, unaccounted_units = validate_ledger(
            ledger, errors, allow_incomplete=allow_incomplete
        )

    findings_by_fp: dict[str, dict[str, Any]] = {}
    if findings is not None:
        findings_by_fp = validate_findings(findings, units_by_id, errors)

    valid_prune_items: list[dict[str, Any]] = []
    if prune_list is not None:
        valid_prune_items = validate_prune_list(prune_list, errors)

    summary = compute_expected_summary(
        findings_by_fp, valid_prune_items, unaccounted_units
    )
    validate_report(
        output_dir / "AUDIT-REPORT.md",
        findings_by_fp,
        valid_prune_items,
        summary,
        errors,
    )

    capped_errors = errors[:MAX_ERRORS]
    if len(errors) > MAX_ERRORS:
        capped_errors.append(
            f"... truncated {len(errors) - MAX_ERRORS} additional errors"
        )

    return {
        "valid": len(errors) == 0,
        "output_dir": str(output_dir),
        "expected_verdict": summary["verdict"],
        "summary": summary,
        "errors": capped_errors,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Validate deep-code-audit JSON artifacts and AUDIT-REPORT.md consistency."
    )
    parser.add_argument(
        "output_dir",
        help="Audit output directory containing coverage-ledger.json, findings.json, prune-list.json, and AUDIT-REPORT.md.",
    )
    parser.add_argument(
        "--allow-incomplete",
        action="store_true",
        help="Allow unaccounted ledger units for explicitly incomplete budget-exhausted runs (still forbids GO verdict).",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Emit machine-readable JSON validation output.",
    )
    args = parser.parse_args(argv)

    result = validate_audit_dir(
        Path(args.output_dir).resolve(),
        allow_incomplete=args.allow_incomplete,
    )

    if args.json:
        print(json.dumps(result, indent=2))
    else:
        status = "PASS" if result["valid"] else "FAIL"
        s = result["summary"]
        print(
            f"[{status}] deep-code-audit validation: expected_verdict={result['expected_verdict']} "
            f"(blockers={s['confirmed_blockers']}, suggestions_nits={s['confirmed_non_blockers']}, "
            f"needs_validation={s['needs_validation']}, prune={s['prune_items']}, squash={s['squash_items']})"
        )
        for err in result["errors"]:
            print(f"ERROR: {err}", file=sys.stderr)

    return 0 if result["valid"] else 1


if __name__ == "__main__":
    sys.exit(main())
