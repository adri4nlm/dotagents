#!/usr/bin/env python3
"""Deterministic validator for frontend-ux-audit jury verdict JSON payloads.

Python 3 standard library only. Enforces references/verdict-schema.json and the
Customer-Eyes Jury gate invariants:
- GO verdicts require >= 1 real raster image path in checked_artifacts.
- Non-image paths in checked_artifacts are rejected.
- GO verdicts forbid unresolved P0/P1 blockers and unresolved scope_prune items.
- BLOCK verdicts require at least one P0/P1 blocker or scope_prune item.
- Optional --verify-files verifies artifact existence, non-empty size, and raster magic bytes.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

MAX_JSON_BYTES = 2 * 1024 * 1024
MAX_NESTING_DEPTH = 32
MAX_ERRORS = 100

RE_COMMIT_SHA = re.compile(r"^[0-9a-fA-F]{7,40}$")
RE_URL_SCHEME = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*://")
RE_DATA_OR_JS_URI = re.compile(r"^(?:data|javascript|file):", re.IGNORECASE)

VALID_IMAGE_EXTENSIONS = {
    ".png": "png",
    ".jpg": "jpeg",
    ".jpeg": "jpeg",
    ".webp": "webp",
    ".gif": "gif",
    ".bmp": "bmp",
    ".avif": "avif",
}

VALID_VERDICTS = {"GO", "BLOCK"}
VALID_SEVERITIES = {"P0", "P1", "P2", "P3"}
BLOCKING_SEVERITIES = {"P0", "P1"}
VALID_CATEGORIES = {
    "visual-evidence",
    "collision-overflow",
    "legibility-hierarchy",
    "design-system-tokens",
    "interactive-ergonomics",
    "scope-discipline",
}

REQUIRED_TOP_KEYS = {
    "commit_sha",
    "surface",
    "juror_role",
    "verdict",
    "checked_artifacts",
    "blockers",
    "scope_prune",
}
OPTIONAL_TOP_KEYS = {
    "summary",
    "author_vendor",
    "juror_vendor",
    "viewports_checked",
}
ALLOWED_TOP_KEYS = REQUIRED_TOP_KEYS | OPTIONAL_TOP_KEYS

REQUIRED_BLOCKER_KEYS = {"severity", "category", "location", "issue", "fix"}
ALLOWED_BLOCKER_KEYS = REQUIRED_BLOCKER_KEYS | {"artifact"}

REQUIRED_SCOPE_PRUNE_KEYS = {"location", "issue", "fix"}


def _check_depth(obj: Any, depth: int = 0) -> None:
    if depth > MAX_NESTING_DEPTH:
        raise ValueError(f"JSON nesting depth exceeds limit ({MAX_NESTING_DEPTH})")
    if isinstance(obj, dict):
        for v in obj.values():
            _check_depth(v, depth + 1)
    elif isinstance(obj, list):
        for item in obj:
            _check_depth(item, depth + 1)


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    obj: dict[str, Any] = {}
    for key, val in pairs:
        if key in obj:
            raise ValueError(f"Duplicate JSON key: {key!r}")
        obj[key] = val
    return obj


def parse_json_payload(raw_text: str) -> Any:
    raw_bytes = raw_text.encode("utf-8")
    if len(raw_bytes) > MAX_JSON_BYTES:
        raise ValueError(f"JSON payload exceeds {MAX_JSON_BYTES} bytes")
    data = json.loads(raw_text, object_pairs_hook=_reject_duplicate_keys)
    _check_depth(data)
    return data


def detect_raster_format(header: bytes) -> str | None:
    if header.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if header.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    if header.startswith((b"GIF87a", b"GIF89a")):
        return "gif"
    if len(header) >= 12 and header[:4] == b"RIFF" and header[8:12] == b"WEBP":
        return "webp"
    if header.startswith(b"BM"):
        return "bmp"
    if len(header) >= 12 and header[4:8] == b"ftyp":
        brand = header[8:12]
        if brand in {b"avif", b"avis", b"mif1", b"msf1"}:
            return "avif"
    return None


def validate_image_path(
    value: Any,
    field_name: str,
    errors: list[str],
    *,
    verify_files: bool = False,
    base_dir: Path | None = None,
) -> bool:
    if not isinstance(value, str) or not value.strip():
        errors.append(f"{field_name}: must be a non-empty image file path string")
        return False

    if value != value.strip() or any(ord(ch) < 32 for ch in value):
        errors.append(
            f"{field_name}: image path contains leading/trailing whitespace or control characters ({value!r})"
        )
        return False

    if RE_URL_SCHEME.match(value) or RE_DATA_OR_JS_URI.match(value):
        errors.append(
            f"{field_name}: must be a local/repo image file path, not a URI ({value!r})"
        )
        return False

    if "\\" in value:
        errors.append(f"{field_name}: use forward slashes in image path ({value!r})")
        return False

    p = Path(value)
    if not p.is_absolute() and ".." in p.parts:
        errors.append(
            f"{field_name}: relative image path must not contain '..' traversal ({value!r})"
        )
        return False

    suffix = p.suffix.lower()
    expected_fmt = VALID_IMAGE_EXTENSIONS.get(suffix)
    if expected_fmt is None:
        allowed = ", ".join(sorted(VALID_IMAGE_EXTENSIONS))
        errors.append(
            f"{field_name}: non-image artifact path {value!r} (allowed extensions: {allowed})"
        )
        return False

    if not p.stem or p.stem in {".", ".."}:
        errors.append(f"{field_name}: invalid image filename ({value!r})")
        return False

    if verify_files:
        resolved = p if p.is_absolute() else ((base_dir or Path.cwd()) / p)
        if not resolved.exists():
            errors.append(
                f"{field_name}: image artifact does not exist on disk ({resolved})"
            )
            return False
        if not resolved.is_file():
            errors.append(
                f"{field_name}: image artifact is not a regular file ({resolved})"
            )
            return False
        try:
            size = resolved.stat().st_size
            with resolved.open("rb") as fh:
                header = fh.read(32)
        except OSError as exc:
            errors.append(
                f"{field_name}: cannot read image artifact ({resolved}): {exc}"
            )
            return False
        if size == 0:
            errors.append(
                f"{field_name}: image artifact is empty (0 bytes) ({resolved})"
            )
            return False
        detected_fmt = detect_raster_format(header)
        if detected_fmt is None:
            errors.append(
                f"{field_name}: file does not start with valid raster image magic bytes ({resolved})"
            )
            return False
        if detected_fmt != expected_fmt:
            errors.append(
                f"{field_name}: image format mismatch for {resolved} "
                f"(extension implies {expected_fmt}, header is {detected_fmt})"
            )
            return False

    return True


def _require_non_empty_string(
    obj: dict[str, Any], key: str, ctx: str, errors: list[str]
) -> str | None:
    val = obj.get(key)
    if not isinstance(val, str) or not val.strip():
        errors.append(f"{ctx}.{key}: must be a non-empty string")
        return None
    return val


def validate_verdict(
    payload: Any,
    *,
    verify_files: bool = False,
    base_dir: Path | None = None,
    allow_same_vendor: bool = False,
) -> dict[str, Any]:
    errors: list[str] = []
    summary: dict[str, Any] = {
        "verdict": None,
        "checked_artifacts_count": 0,
        "blocking_count": 0,
        "non_blocking_count": 0,
        "scope_prune_count": 0,
    }

    if not isinstance(payload, dict):
        errors.append("Root payload must be a JSON object")
        return {"valid": False, "summary": summary, "errors": errors}

    missing = sorted(REQUIRED_TOP_KEYS - set(payload.keys()))
    if missing:
        errors.append(f"Missing required field(s): {', '.join(missing)}")

    unknown = sorted(set(payload.keys()) - ALLOWED_TOP_KEYS)
    if unknown:
        errors.append(f"Unknown top-level field(s): {', '.join(unknown)}")

    # commit_sha
    commit_sha = payload.get("commit_sha")
    if not isinstance(commit_sha, str) or not RE_COMMIT_SHA.match(commit_sha):
        errors.append("commit_sha: must be a 7-40 character hexadecimal git commit SHA")

    # surface
    if payload.get("surface") != "frontend":
        errors.append(f"surface: must be 'frontend' (got {payload.get('surface')!r})")

    # juror_role
    if payload.get("juror_role") != "auditor-frontend":
        errors.append(
            f"juror_role: must be 'auditor-frontend' (got {payload.get('juror_role')!r})"
        )

    # verdict
    verdict = payload.get("verdict")
    if verdict not in VALID_VERDICTS:
        errors.append(
            f"verdict: must be one of {sorted(VALID_VERDICTS)} (got {verdict!r})"
        )
    else:
        summary["verdict"] = verdict

    # checked_artifacts
    valid_artifact_count = 0
    raw_artifacts = payload.get("checked_artifacts")
    if not isinstance(raw_artifacts, list):
        errors.append("checked_artifacts: must be a JSON array of image paths")
    else:
        seen_artifacts: set[str] = set()
        for idx, item in enumerate(raw_artifacts):
            field = f"checked_artifacts[{idx}]"
            if validate_image_path(
                item,
                field,
                errors,
                verify_files=verify_files,
                base_dir=base_dir,
            ):
                if item in seen_artifacts:
                    errors.append(f"{field}: duplicate artifact path {item!r}")
                else:
                    seen_artifacts.add(item)
                    valid_artifact_count += 1
        summary["checked_artifacts_count"] = valid_artifact_count

    # blockers
    blocking_count = 0
    non_blocking_count = 0
    raw_blockers = payload.get("blockers")
    if not isinstance(raw_blockers, list):
        errors.append("blockers: must be a JSON array")
    else:
        for idx, item in enumerate(raw_blockers):
            ctx = f"blockers[{idx}]"
            if not isinstance(item, dict):
                errors.append(f"{ctx}: must be a JSON object")
                continue
            b_missing = sorted(REQUIRED_BLOCKER_KEYS - set(item.keys()))
            if b_missing:
                errors.append(
                    f"{ctx}: missing required field(s): {', '.join(b_missing)}"
                )
            b_unknown = sorted(set(item.keys()) - ALLOWED_BLOCKER_KEYS)
            if b_unknown:
                errors.append(f"{ctx}: unknown field(s): {', '.join(b_unknown)}")

            sev = item.get("severity")
            if sev not in VALID_SEVERITIES:
                errors.append(
                    f"{ctx}.severity: must be one of {sorted(VALID_SEVERITIES)} (got {sev!r})"
                )
            elif sev in BLOCKING_SEVERITIES:
                blocking_count += 1
            else:
                non_blocking_count += 1

            cat = item.get("category")
            if cat not in VALID_CATEGORIES:
                errors.append(
                    f"{ctx}.category: must be one of {sorted(VALID_CATEGORIES)} (got {cat!r})"
                )

            _require_non_empty_string(item, "location", ctx, errors)
            _require_non_empty_string(item, "issue", ctx, errors)
            _require_non_empty_string(item, "fix", ctx, errors)

            if "artifact" in item:
                validate_image_path(
                    item["artifact"],
                    f"{ctx}.artifact",
                    errors,
                    verify_files=verify_files,
                    base_dir=base_dir,
                )

    summary["blocking_count"] = blocking_count
    summary["non_blocking_count"] = non_blocking_count

    # scope_prune
    scope_prune_count = 0
    raw_prune = payload.get("scope_prune")
    if not isinstance(raw_prune, list):
        errors.append("scope_prune: must be a JSON array")
    else:
        for idx, item in enumerate(raw_prune):
            ctx = f"scope_prune[{idx}]"
            if not isinstance(item, dict):
                errors.append(f"{ctx}: must be a JSON object")
                continue
            p_missing = sorted(REQUIRED_SCOPE_PRUNE_KEYS - set(item.keys()))
            if p_missing:
                errors.append(
                    f"{ctx}: missing required field(s): {', '.join(p_missing)}"
                )
            p_unknown = sorted(set(item.keys()) - REQUIRED_SCOPE_PRUNE_KEYS)
            if p_unknown:
                errors.append(f"{ctx}: unknown field(s): {', '.join(p_unknown)}")

            _require_non_empty_string(item, "location", ctx, errors)
            _require_non_empty_string(item, "issue", ctx, errors)
            _require_non_empty_string(item, "fix", ctx, errors)
            scope_prune_count += 1

    summary["scope_prune_count"] = scope_prune_count

    # Optional fields
    if "summary" in payload:
        _require_non_empty_string(payload, "summary", "verdict", errors)

    author_vendor = None
    if "author_vendor" in payload:
        author_vendor = _require_non_empty_string(
            payload, "author_vendor", "verdict", errors
        )

    juror_vendor = None
    if "juror_vendor" in payload:
        juror_vendor = _require_non_empty_string(
            payload, "juror_vendor", "verdict", errors
        )

    if "viewports_checked" in payload:
        vp = payload["viewports_checked"]
        if not isinstance(vp, list):
            errors.append("viewports_checked: must be a JSON array of strings")
        else:
            seen_vp: set[str] = set()
            for idx, entry in enumerate(vp):
                if not isinstance(entry, str) or not entry.strip():
                    errors.append(
                        f"viewports_checked[{idx}]: must be a non-empty string"
                    )
                elif entry in seen_vp:
                    errors.append(
                        f"viewports_checked[{idx}]: duplicate entry {entry!r}"
                    )
                else:
                    seen_vp.add(entry)

    # Gate semantics
    if verdict == "GO":
        if valid_artifact_count < 1:
            errors.append(
                "GO verdict rejected: checked_artifacts must include >= 1 real rendered image path "
                "(code-only GO verdicts are forbidden)"
            )
        if blocking_count > 0:
            errors.append(
                f"GO verdict rejected: {blocking_count} unresolved P0/P1 blocker(s) present"
            )
        if scope_prune_count > 0:
            errors.append(
                f"GO verdict rejected: {scope_prune_count} unresolved scope_prune item(s) present"
            )
        if (
            not allow_same_vendor
            and author_vendor
            and juror_vendor
            and author_vendor.strip().lower() == juror_vendor.strip().lower()
        ):
            errors.append(
                f"GO verdict rejected: juror_vendor ({juror_vendor!r}) matches "
                f"author_vendor ({author_vendor!r}); cross-vendor independence is required"
            )
    elif verdict == "BLOCK" and blocking_count == 0 and scope_prune_count == 0:
        errors.append(
            "BLOCK verdict rejected: must cite at least one P0/P1 blocker or scope_prune item"
        )

    capped_errors = errors[:MAX_ERRORS]
    if len(errors) > MAX_ERRORS:
        capped_errors.append(
            f"... truncated {len(errors) - MAX_ERRORS} additional errors"
        )

    return {
        "valid": len(errors) == 0,
        "summary": summary,
        "errors": capped_errors,
    }


def validate_verdict_file(
    path_arg: str,
    *,
    verify_files: bool = False,
    base_dir: Path | None = None,
    allow_same_vendor: bool = False,
) -> dict[str, Any]:
    if path_arg == "-":
        raw_text = sys.stdin.read()
        effective_base = base_dir or Path.cwd()
    else:
        p = Path(path_arg)
        try:
            raw_text = p.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            return {
                "valid": False,
                "summary": {
                    "verdict": None,
                    "checked_artifacts_count": 0,
                    "blocking_count": 0,
                    "non_blocking_count": 0,
                    "scope_prune_count": 0,
                },
                "errors": [f"Cannot read verdict file {p}: {exc}"],
            }
        effective_base = base_dir or p.resolve().parent

    try:
        payload = parse_json_payload(raw_text)
    except (ValueError, json.JSONDecodeError) as exc:
        return {
            "valid": False,
            "summary": {
                "verdict": None,
                "checked_artifacts_count": 0,
                "blocking_count": 0,
                "non_blocking_count": 0,
                "scope_prune_count": 0,
            },
            "errors": [f"Invalid JSON payload: {exc}"],
        }

    return validate_verdict(
        payload,
        verify_files=verify_files,
        base_dir=effective_base,
        allow_same_vendor=allow_same_vendor,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Validate frontend-ux-audit JSON jury verdict payloads."
    )
    parser.add_argument(
        "verdict_file",
        help="Path to verdict JSON file, or '-' to read from stdin.",
    )
    parser.add_argument(
        "--verify-files",
        action="store_true",
        help="Verify every checked_artifacts image exists on disk, is non-empty, and has valid raster magic bytes.",
    )
    parser.add_argument(
        "--base-dir",
        default=None,
        help="Base directory for resolving relative artifact paths when --verify-files is enabled.",
    )
    parser.add_argument(
        "--allow-same-vendor",
        action="store_true",
        help="Allow juror_vendor == author_vendor on GO verdicts (when only one vendor is available).",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Emit machine-readable JSON validation output.",
    )
    args = parser.parse_args(argv)

    result = validate_verdict_file(
        args.verdict_file,
        verify_files=args.verify_files,
        base_dir=Path(args.base_dir).resolve() if args.base_dir else None,
        allow_same_vendor=args.allow_same_vendor,
    )

    if args.json:
        print(json.dumps(result, indent=2))
    else:
        status = "PASS" if result["valid"] else "FAIL"
        s = result["summary"]
        print(
            f"[{status}] frontend-ux-audit validation: verdict={s['verdict']} "
            f"(artifacts={s['checked_artifacts_count']}, blockers={s['blocking_count']}, "
            f"notes={s['non_blocking_count']}, scope_prune={s['scope_prune_count']})"
        )
        for err in result["errors"]:
            print(f"ERROR: {err}", file=sys.stderr)

    return 0 if result["valid"] else 1


if __name__ == "__main__":
    sys.exit(main())
