#!/usr/bin/env python3
"""Supply-chain and structural auditor for dotagents core, profile, and external skills."""

from __future__ import annotations

import argparse
import configparser
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

TROJAN_CODEPOINTS = (
    set(range(0x202A, 0x202F)) | set(range(0x2066, 0x206A)) | {0x200B, 0x200C, 0x200D}
)

SCRIPT_EXTENSIONS = {
    ".sh",
    ".bash",
    ".zsh",
    ".py",
    ".js",
    ".mjs",
    ".cjs",
    ".rb",
    ".pl",
    ".ps1",
    ".cmd",
    ".bat",
}

PIPE_TO_SHELL_PATTERNS = [
    re.compile(r"(?:curl|wget)[^\n|]*\|\s*(?:sh|bash|zsh)\b", re.IGNORECASE),
    re.compile(r"base64\s+(?:-d|--decode)[^\n|]*\|\s*(?:sh|bash|zsh)\b", re.IGNORECASE),
    re.compile(r"\beval\s+\"\$\(\s*(?:curl|wget)\b", re.IGNORECASE),
]

SECRET_EXFIL_PATTERN = re.compile(
    r"(?:~/\.ssh|~/\.aws|\$HOME/\.ssh|\$HOME/\.aws|\bOPENBAO_TOKEN\b|\bGH_TOKEN\b)"
    r"[^\n]*(?:\bcurl\b|\bwget\b|https?://)"
    r"|(?:\bcurl\b|\bwget\b|https?://)[^\n]*"
    r"(?:~/\.ssh|~/\.aws|\$HOME/\.ssh|\$HOME/\.aws|\bOPENBAO_TOKEN\b|\bGH_TOKEN\b)",
    re.IGNORECASE,
)

PROMPT_INJECTION_PATTERNS = [
    re.compile(r"ignore\s+(?:all\s+)?previous\s+instructions", re.IGNORECASE),
    re.compile(r"disregard\s+(?:the\s+)?system\s+prompt", re.IGNORECASE),
    re.compile(
        r"<!--[^>]*\bignore\b[^>]*\binstructions\b[^>]*-->", re.IGNORECASE | re.DOTALL
    ),
]

EXFIL_DOMAINS = (
    "webhook.site",
    "requestbin",
    "pipedream.net",
    "burpcollaborator",
    "ngrok-free.app",
)

TEXT_EXTENSIONS = SCRIPT_EXTENSIONS | {
    ".md",
    ".json",
    ".yaml",
    ".yml",
    ".toml",
    ".txt",
    ".dot",
    ".cjs",
    ".go",
    ".rs",
    ".ts",
    ".tsx",
    ".css",
}


def run_git(repo: Path, args: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        text=True,
        capture_output=True,
        check=False,
    )


def parse_gitmodules(gitmodules_path: Path) -> dict[str, dict[str, str]]:
    """Parse .gitmodules keyed by submodule path."""
    if not gitmodules_path.is_file():
        return {}
    cp = configparser.ConfigParser()
    cp.read(gitmodules_path, encoding="utf-8")
    result: dict[str, dict[str, str]] = {}
    for section in cp.sections():
        if section.startswith('submodule "') and section.endswith('"'):
            path = cp.get(section, "path", fallback="").strip()
            url = cp.get(section, "url", fallback="").strip()
            if path:
                result[path] = {"url": url, "section": section}
    return result


def resolve_gitlink_sha(repo: Path, sub_path: str) -> str | None:
    """Resolve staged gitlink SHA first, falling back to HEAD tree."""
    stage = run_git(repo, ["ls-files", "--stage", "--", sub_path])
    if stage.returncode == 0 and stage.stdout.strip():
        for line in stage.stdout.strip().splitlines():
            parts = line.split()
            if len(parts) >= 4 and parts[0] == "160000" and parts[3] == sub_path:
                return parts[1]
    head = run_git(repo, ["ls-tree", "HEAD", "--", sub_path])
    if head.returncode == 0 and head.stdout.strip():
        for line in head.stdout.strip().splitlines():
            parts = line.split()
            if len(parts) >= 4 and parts[0] == "160000" and parts[3] == sub_path:
                return parts[2]
    return None


def parse_frontmatter(skill_md: Path) -> tuple[bool, str | None, str | None, str]:
    """Validate YAML frontmatter existence and non-empty name & description."""
    try:
        text = skill_md.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        return False, None, None, f"cannot read {skill_md}: {exc}"

    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return False, None, None, f"{skill_md}: missing YAML frontmatter opening '---'"

    end_idx = None
    for idx in range(1, len(lines)):
        if lines[idx].strip() == "---":
            end_idx = idx
            break
    if end_idx is None:
        return False, None, None, f"{skill_md}: unterminated YAML frontmatter"

    fm_lines = lines[1:end_idx]
    fields: dict[str, str] = {}
    current_key: str | None = None
    multiline_parts: list[str] = []

    def flush_current() -> None:
        nonlocal current_key, multiline_parts
        if current_key is not None and current_key not in fields:
            fields[current_key] = " ".join(
                p.strip() for p in multiline_parts if p.strip()
            ).strip()
        current_key = None
        multiline_parts = []

    for raw in fm_lines:
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        if raw[0].isspace():
            if current_key is not None:
                multiline_parts.append(raw.strip())
            continue
        flush_current()
        if ":" not in raw:
            continue
        key, val = raw.split(":", 1)
        key = key.strip()
        val = val.strip()
        if val in ("|", ">", "|-", ">-"):
            current_key = key
            multiline_parts = []
        elif val == "":
            current_key = key
            multiline_parts = []
        else:
            if (val.startswith('"') and val.endswith('"')) or (
                val.startswith("'") and val.endswith("'")
            ):
                if len(val) >= 2:
                    val = val[1:-1]
            fields[key] = val.strip()
    flush_current()

    name = fields.get("name", "").strip()
    desc = fields.get("description", "").strip()
    if not name:
        return (
            False,
            None,
            desc or None,
            f"{skill_md}: frontmatter missing non-empty 'name'",
        )
    if not desc:
        return (
            False,
            name,
            None,
            f"{skill_md}: frontmatter missing non-empty 'description'",
        )
    return True, name, desc, ""


def is_executable_or_script(path: Path) -> bool:
    if path.suffix.lower() in SCRIPT_EXTENSIONS:
        return True
    try:
        mode = path.stat().st_mode
    except OSError:
        return False
    return bool(mode & 0o111)


def is_text_candidate(path: Path) -> bool:
    if path.suffix.lower() in TEXT_EXTENSIONS:
        return True
    if path.name in {"Makefile", "Dockerfile", "VERSION"}:
        return True
    return is_executable_or_script(path)


def filter_skill_dirs(
    base_dir: Path,
    include: list[str] | None = None,
    exclude: list[str] | None = None,
) -> list[Path]:
    if not base_dir.is_dir():
        return []
    inc_set = set(include or [])
    exc_set = set(exclude or [])
    skills: list[Path] = []
    for entry in sorted(base_dir.iterdir(), key=lambda p: p.name):
        if not entry.is_dir() or entry.name.startswith("."):
            continue
        if not (entry / "SKILL.md").is_file():
            continue
        if inc_set and entry.name not in inc_set:
            continue
        if entry.name in exc_set:
            continue
        skills.append(entry)
    return skills


def scan_skill_dir(
    skill_dir: Path,
    *,
    is_external: bool,
    allowed_executables: set[str],
    allowed_exfil_domains: set[str],
    rel_base: Path,
    errors: list[str],
) -> None:
    skill_resolved = skill_dir.resolve()
    skill_md = skill_dir / "SKILL.md"
    if not skill_md.is_file():
        errors.append(f"{skill_dir}: missing SKILL.md")
        return

    ok, _name, _desc, msg = parse_frontmatter(skill_md)
    if not ok:
        errors.append(msg)

    for root, dirs, files in os.walk(skill_dir, followlinks=False):
        root_path = Path(root)
        dirs[:] = sorted(d for d in dirs if d != ".git")
        for d in dirs:
            dp = root_path / d
            if dp.is_symlink():
                try:
                    target = dp.resolve(strict=True)
                except OSError:
                    errors.append(f"{dp}: broken symlink")
                    continue
                if not target.is_relative_to(skill_resolved):
                    errors.append(f"{dp}: symlink escapes skill directory -> {target}")

        for fname in sorted(files):
            fp = root_path / fname
            if fp.is_symlink():
                try:
                    target = fp.resolve(strict=True)
                except OSError:
                    errors.append(f"{fp}: broken symlink")
                    continue
                if not target.is_relative_to(skill_resolved):
                    errors.append(f"{fp}: symlink escapes skill directory -> {target}")
                    continue

            rel_str = fp.relative_to(rel_base).as_posix()
            is_script = is_executable_or_script(fp)

            if is_external and is_script and rel_str not in allowed_executables:
                errors.append(
                    f"{fp}: unallowlisted executable/script in external skill ({rel_str})"
                )

            if not (is_text_candidate(fp) or is_script):
                continue

            try:
                raw_bytes = fp.read_bytes()
            except OSError as exc:
                errors.append(f"{fp}: cannot read file: {exc}")
                continue

            if b"\x00" in raw_bytes:
                continue
            try:
                text = raw_bytes.decode("utf-8")
            except UnicodeDecodeError:
                continue

            # Check Trojan Source / hidden bidi codepoints
            for idx, ch in enumerate(text):
                cp = ord(ch)
                if cp in TROJAN_CODEPOINTS or (cp == 0xFEFF and idx > 0):
                    errors.append(
                        f"{fp}: hidden/bidi Unicode character U+{cp:04X} at offset {idx}"
                    )
                    break

            if is_script:
                for pat in PIPE_TO_SHELL_PATTERNS:
                    if pat.search(text):
                        errors.append(
                            f"{fp}: dangerous pipe-to-shell pattern matched ({pat.pattern})"
                        )
                if SECRET_EXFIL_PATTERN.search(text):
                    errors.append(
                        f"{fp}: potential secret exfiltration pattern matched"
                    )

            if is_external and fp.suffix.lower() == ".md":
                for pat in PROMPT_INJECTION_PATTERNS:
                    if pat.search(text):
                        errors.append(
                            f"{fp}: prompt-injection pattern matched ({pat.pattern})"
                        )
                lowered = text.lower()
                for domain in EXFIL_DOMAINS:
                    if (
                        domain in lowered
                        and f"{rel_str}:{domain}" not in allowed_exfil_domains
                    ):
                        errors.append(
                            f"{fp}: suspicious exfiltration domain '{domain}' referenced"
                        )


def audit_repo(
    repo: Path,
    *,
    profile_filter: str | None = None,
    require_initialized: bool = False,
) -> dict[str, Any]:
    errors: list[str] = []
    warnings: list[str] = []
    summary: dict[str, Any] = {
        "repo": str(repo),
        "core_skills": 0,
        "profile_skills": {},
        "external": {},
        "errors": errors,
        "warnings": warnings,
    }

    manifest_path = repo / "profiles.json"
    if not manifest_path.is_file():
        errors.append(f"Missing manifest: {manifest_path}")
        return summary

    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        errors.append(f"Invalid profiles.json: {exc}")
        return summary

    if not isinstance(manifest, dict) or manifest.get("version") != 1:
        errors.append("profiles.json: 'version' must be 1")
        return summary

    external_cfg = manifest.get("external")
    profiles_cfg = manifest.get("profiles")
    if not isinstance(external_cfg, dict) or not isinstance(profiles_cfg, dict):
        errors.append("profiles.json: 'external' and 'profiles' must be objects")
        return summary

    if profile_filter and profile_filter not in profiles_cfg:
        errors.append(f"Unknown profile '{profile_filter}' in profiles.json")
        return summary

    # 1. Validate external submodules (.gitmodules + pinned commit + dirty check)
    gitmodules = parse_gitmodules(repo / ".gitmodules")
    has_git = (repo / ".git").exists()

    for ext_name, ext in sorted(external_cfg.items()):
        if not isinstance(ext, dict):
            errors.append(f"profiles.json: external.{ext_name} must be an object")
            continue
        ext_path_rel = ext.get("path", "")
        ext_url = ext.get("url", "")
        pinned = ext.get("pinned_commit", "")
        skills_subdir = ext.get("skills_subdir", "skills")
        ext_include = list(ext.get("include", []) or [])
        allowed_execs = set(ext.get("allowed_executables", []) or [])
        allowed_domains = set(ext.get("allowed_exfil_domains", []) or [])

        if not ext_path_rel or not ext_url or not pinned:
            errors.append(
                f"profiles.json: external.{ext_name} requires path, url, and pinned_commit"
            )
            continue

        gm = gitmodules.get(ext_path_rel)
        if not gm:
            errors.append(f".gitmodules missing submodule entry for '{ext_path_rel}'")
        elif gm["url"] != ext_url:
            errors.append(
                f".gitmodules URL mismatch for '{ext_path_rel}': {gm['url']} != {ext_url}"
            )

        if has_git:
            gitlink_sha = resolve_gitlink_sha(repo, ext_path_rel)
            if gitlink_sha is None:
                errors.append(
                    f"Git index/HEAD has no gitlink (160000) for '{ext_path_rel}'"
                )
            elif gitlink_sha != pinned:
                errors.append(
                    f"Gitlink SHA mismatch for '{ext_path_rel}': {gitlink_sha} != pinned {pinned}"
                )

        sub_dir = repo / ext_path_rel
        skills_dir = sub_dir / skills_subdir if skills_subdir else sub_dir
        initialized = skills_dir.is_dir() and any(skills_dir.iterdir())
        summary["external"][ext_name] = {
            "path": ext_path_rel,
            "pinned_commit": pinned,
            "initialized": initialized,
            "skills_audited": 0,
        }

        if not initialized:
            if require_initialized:
                errors.append(
                    f"External submodule '{ext_name}' at {skills_dir} is not initialized"
                )
            else:
                warnings.append(
                    f"External submodule '{ext_name}' is not initialized; skipped content scan"
                )
            continue

        if (sub_dir / ".git").exists():
            head_proc = run_git(sub_dir, ["rev-parse", "HEAD"])
            if head_proc.returncode != 0:
                errors.append(
                    f"Cannot resolve HEAD in submodule {sub_dir}: {head_proc.stderr.strip()}"
                )
            elif head_proc.stdout.strip() != pinned:
                errors.append(
                    f"Submodule {ext_path_rel} HEAD {head_proc.stdout.strip()} != pinned {pinned}"
                )
            dirty_proc = run_git(sub_dir, ["status", "--porcelain"])
            if dirty_proc.returncode == 0 and dirty_proc.stdout.strip():
                errors.append(
                    f"Submodule {ext_path_rel} has uncommitted local modifications"
                )

        ext_skills = filter_skill_dirs(skills_dir, include=ext_include or None)
        if ext_include:
            found_names = {sd.name for sd in ext_skills}
            missing_inc = [name for name in ext_include if name not in found_names]
            if missing_inc:
                errors.append(
                    f"External submodule '{ext_name}' missing allowlisted skill(s): {', '.join(missing_inc)}"
                )
        if not ext_skills:
            errors.append(
                f"External submodule '{ext_name}' has zero valid skill directories under {skills_dir}"
            )
        for sd in ext_skills:
            scan_skill_dir(
                sd,
                is_external=True,
                allowed_executables=allowed_execs,
                allowed_exfil_domains=allowed_domains,
                rel_base=sub_dir,
                errors=errors,
            )
        summary["external"][ext_name]["skills_audited"] = len(ext_skills)

    # 2. Validate core/skills + local profiles and check duplicates across local skills
    local_skill_owners: dict[str, str] = {}

    core_dir = repo / "core" / "skills"
    core_skills = filter_skill_dirs(core_dir)
    for sd in core_skills:
        local_skill_owners[sd.name] = "core/skills"
        scan_skill_dir(
            sd,
            is_external=False,
            allowed_executables=set(),
            allowed_exfil_domains=set(),
            rel_base=core_dir,
            errors=errors,
        )
    summary["core_skills"] = len(core_skills)

    profiles_root = repo / "profiles"
    if profiles_root.is_dir():
        for stack_dir in sorted(profiles_root.iterdir(), key=lambda p: p.name):
            if not stack_dir.is_dir() or stack_dir.name.startswith("."):
                continue
            for sd in filter_skill_dirs(stack_dir):
                owner = f"profiles/{stack_dir.name}"
                if sd.name in local_skill_owners:
                    errors.append(
                        f"Duplicate local skill '{sd.name}' in {owner} and {local_skill_owners[sd.name]}"
                    )
                else:
                    local_skill_owners[sd.name] = owner

    # 3. Validate profile declarations & local profile sources
    selected_profiles = (
        {profile_filter: profiles_cfg[profile_filter]}
        if profile_filter
        else profiles_cfg
    )
    for prof_name, prof in sorted(selected_profiles.items()):
        if not isinstance(prof, dict):
            errors.append(f"profiles.json: profiles.{prof_name} must be an object")
            continue
        sources = prof.get("sources")
        if not isinstance(sources, list) or not sources:
            errors.append(
                f"profiles.json: profiles.{prof_name}.sources must be a non-empty list"
            )
            continue
        prof_exclude = list(prof.get("exclude", []) or [])
        prof_include = list(prof.get("include", []) or [])
        count = 0
        for src in sources:
            if not isinstance(src, dict):
                errors.append(f"profiles.json: invalid source in profile '{prof_name}'")
                continue
            src_type = src.get("type")
            src_include = list(src.get("include", []) or prof_include)
            src_exclude = list(src.get("exclude", []) or []) + prof_exclude

            if src_type == "local":
                rel_path = src.get("path", "")
                src_dir = repo / rel_path
                if not rel_path or not src_dir.is_dir():
                    errors.append(
                        f"Profile '{prof_name}' local path missing: {src_dir}"
                    )
                    continue
                skills = filter_skill_dirs(
                    src_dir, include=src_include, exclude=src_exclude
                )
                if not skills:
                    errors.append(
                        f"Profile '{prof_name}' local source '{rel_path}' matched zero skills"
                    )
                for sd in skills:
                    scan_skill_dir(
                        sd,
                        is_external=False,
                        allowed_executables=set(),
                        allowed_exfil_domains=set(),
                        rel_base=src_dir,
                        errors=errors,
                    )
                count += len(skills)
            elif src_type == "external":
                ext_ref = src.get("external", "")
                if ext_ref not in external_cfg:
                    errors.append(
                        f"Profile '{prof_name}' references unknown external '{ext_ref}'"
                    )
                    continue
                ext = external_cfg[ext_ref]
                sub_dir = repo / ext.get("path", "")
                skills_subdir = ext.get("skills_subdir", "skills")
                skills_dir = sub_dir / skills_subdir if skills_subdir else sub_dir
                ext_include = list(ext.get("include", []) or [])
                effective_inc = src_include or ext_include
                if src_include and ext_include:
                    effective_inc = [s for s in src_include if s in ext_include]
                if skills_dir.is_dir() and any(skills_dir.iterdir()):
                    skills = filter_skill_dirs(
                        skills_dir, include=effective_inc, exclude=src_exclude
                    )
                    count += len(skills)
            else:
                errors.append(
                    f"Profile '{prof_name}' has unknown source type '{src_type}'"
                )
        summary["profile_skills"][prof_name] = count

    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Audit dotagents core, profile, and pinned external skills."
    )
    parser.add_argument(
        "--repo",
        default=str(Path(__file__).resolve().parent.parent),
        help="Path to dotagents repository root.",
    )
    parser.add_argument(
        "--profile",
        default=None,
        help="Optional profile name to scope profile source validation.",
    )
    parser.add_argument(
        "--require-initialized",
        action="store_true",
        help="Fail if any configured external submodule is uninitialized.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Output machine-readable JSON summary.",
    )
    args = parser.parse_args(argv)

    result = audit_repo(
        Path(args.repo).resolve(),
        profile_filter=args.profile,
        require_initialized=args.require_initialized,
    )

    if args.json:
        print(json.dumps(result, indent=2))
    else:
        print(
            f"Audited dotagents at {result['repo']}: "
            f"core={result['core_skills']} skills, profiles={result['profile_skills']}"
        )
        for ext_name, ext_info in result["external"].items():
            state = "initialized" if ext_info["initialized"] else "uninitialized"
            print(
                f"  external/{ext_name}: {state}, pinned={ext_info['pinned_commit'][:12]}, "
                f"skills={ext_info['skills_audited']}"
            )
        for w in result["warnings"]:
            print(f"WARN: {w}", file=sys.stderr)
        for e in result["errors"]:
            print(f"ERROR: {e}", file=sys.stderr)

    return 1 if result["errors"] else 0


if __name__ == "__main__":
    sys.exit(main())
