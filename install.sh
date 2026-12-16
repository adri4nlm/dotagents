#!/usr/bin/env bash
set -euo pipefail

DOTAGENTS_DIR="$(cd "$(dirname "$0")" && pwd)"
MANIFEST_PATH="$DOTAGENTS_DIR/profiles.json"
REBUILD=false
NO_BUILD=false
QUIET=false
CONTAINER_MODE=false
LIST_PROFILES=false
REQUESTED_PROFILES=""
PROFILE_CLI_SET=false

append_profiles() {
    local raw="$1"
    local IFS=','
    for item in $raw; do
        item="${item//[[:space:]]/}"
        [ -z "$item" ] && continue
        if [ "$item" = "none" ]; then
            REQUESTED_PROFILES=""
            continue
        fi
        if [ -z "$REQUESTED_PROFILES" ]; then
            REQUESTED_PROFILES="$item"
        else
            REQUESTED_PROFILES="$REQUESTED_PROFILES,$item"
        fi
    done
}

while [ $# -gt 0 ]; do
    arg="$1"
    case "$arg" in
        --rebuild) REBUILD=true ;;
        --container) CONTAINER_MODE=true ;;
        --no-build) NO_BUILD=true ;;
        --with-golang-skills)
            PROFILE_CLI_SET=true
            append_profiles "go"
            ;;
        --list-profiles) LIST_PROFILES=true ;;
        --profile=*)
            PROFILE_CLI_SET=true
            append_profiles "${arg#--profile=}"
            ;;
        --profile)
            if [ $# -lt 2 ]; then
                echo "Missing value for --profile" >&2
                exit 2
            fi
            shift
            PROFILE_CLI_SET=true
            append_profiles "$1"
            ;;
        --quiet|-q) QUIET=true ;;
        *)
            echo "Unknown option: $arg" >&2
            exit 2
            ;;
    esac
    shift
done

if [ "$PROFILE_CLI_SET" = false ] && [ -n "${DOTAGENTS_PROFILES:-}" ]; then
    append_profiles "$DOTAGENTS_PROFILES"
fi

if [ ! -f "$MANIFEST_PATH" ]; then
    echo "Missing manifest: $MANIFEST_PATH" >&2
    exit 1
fi

if [ "$LIST_PROFILES" = true ]; then
    DOTAGENTS_DIR="$DOTAGENTS_DIR" python3 - <<'PY'
import importlib.machinery
import importlib.util
import os
from pathlib import Path

dotagents = Path(os.environ["DOTAGENTS_DIR"])
loader = importlib.machinery.SourceFileLoader("dotagents_profile", str(dotagents / "scripts/dotagents-profile"))
spec = importlib.util.spec_from_loader("dotagents_profile", loader)
dp = importlib.util.module_from_spec(spec)
loader.exec_module(dp)

manifest = dp.load_manifest(dotagents)
externals = manifest.get("external", {})
profiles = manifest.get("profiles", {})

print("Available dotagents skill profiles:")
for name, cfg in profiles.items():
    desc = cfg.get("description", "")
    source_notes = []
    for src in cfg.get("sources", []):
        if src.get("type") == "local":
            p = Path(src.get("path", ""))
            if not p.is_absolute():
                p = dotagents / p
            count = sum(1 for d in p.iterdir() if d.is_dir() and (d / "SKILL.md").is_file()) if p.is_dir() else 0
            source_notes.append(f"local:{p} ({count} skills)")
        elif src.get("type") == "external":
            ext_id = src.get("external", "")
            ext = externals.get(ext_id, {})
            sub = Path(ext.get("_base_dir", dotagents)) / ext.get("path", "")
            skills_dir = sub / ext.get("skills_subdir", "skills") if ext.get("skills_subdir") else sub
            initialized = skills_dir.is_dir() and any(skills_dir.iterdir())
            state = "initialized" if initialized else "not initialized (lazy)"
            pinned = ext.get("pinned_commit", "")[:12]
            source_notes.append(f"external:{ext_id}@{pinned} [{state}]")
    print(f"  - {name}: {desc}")
    print(f"      sources: {', '.join(source_notes)}")
PY
    exit 0
fi

# Validate and normalize requested profiles against merged profiles catalog
RESOLVED_PROFILES="$(DOTAGENTS_DIR="$DOTAGENTS_DIR" REQUESTED_PROFILES="$REQUESTED_PROFILES" python3 - <<'PY'
import importlib.machinery
import importlib.util
import os
import sys
from pathlib import Path

dotagents = Path(os.environ["DOTAGENTS_DIR"])
loader = importlib.machinery.SourceFileLoader("dotagents_profile", str(dotagents / "scripts/dotagents-profile"))
spec = importlib.util.spec_from_loader("dotagents_profile", loader)
dp = importlib.util.module_from_spec(spec)
loader.exec_module(dp)

manifest = dp.load_manifest(dotagents)
profiles = manifest.get("profiles", {})
raw = [p for p in os.environ.get("REQUESTED_PROFILES", "").split(",") if p]

if "all" in raw:
    selected = list(profiles.keys())
else:
    selected = []
    unknown = []
    for p in raw:
        if p not in profiles:
            unknown.append(p)
        elif p not in selected:
            selected.append(p)
    if unknown:
        valid = ", ".join(sorted(profiles.keys()))
        print(
            f"Unknown profile(s): {', '.join(unknown)}. Valid profiles: {valid}, all",
            file=sys.stderr,
        )
        sys.exit(2)

print(",".join(selected))
PY
)"

if [ "$CONTAINER_MODE" = false ]; then
    if [ -f "/.dockerenv" ] || [ -n "${DEVCONTAINER:-}" ] || [ -n "${REMOTE_CONTAINERS:-}" ] || [ -n "${DOTAGENTS_AGENT_HOME:-}" ]; then
        CONTAINER_MODE=true
    fi
fi

log() {
    [ "$QUIET" = true ] && return 0
    printf '%s\n' "$*"
}

binary_works() {
    local bin="$1"
    [ -x "$bin" ] || return 1
    printf '{}' | "$bin" >/dev/null 2>&1
}

log "==> Installing dotagents from $DOTAGENTS_DIR (container=$CONTAINER_MODE, profiles=${RESOLVED_PROFILES:-core-only})"

# Lazy-initialize and verify external submodules required by requested profiles
if [ -n "$RESOLVED_PROFILES" ]; then
    while IFS=$'\t' read -r ext_name ext_rel_path skills_subdir pinned_commit; do
        [ -z "$ext_name" ] && continue
        sub_dir="$DOTAGENTS_DIR/$ext_rel_path"
        if [ -n "$skills_subdir" ]; then
            skills_dir="$sub_dir/$skills_subdir"
        else
            skills_dir="$sub_dir"
        fi

        if [ ! -d "$skills_dir" ] || [ -z "$(ls -A "$skills_dir" 2>/dev/null)" ]; then
            if [ -e "$DOTAGENTS_DIR/.git" ] && command -v git >/dev/null 2>&1; then
                log "    initializing external submodule $ext_rel_path..."
                if ! git -C "$DOTAGENTS_DIR" submodule update --init --depth 1 -- "$ext_rel_path" >/dev/null 2>&1; then
                    git -C "$DOTAGENTS_DIR" submodule update --init -- "$ext_rel_path" || {
                        echo "ERROR: failed to initialize external submodule '$ext_name' ($ext_rel_path)." >&2
                        exit 1
                    }
                fi
            fi
        fi

        if [ ! -d "$skills_dir" ] || [ -z "$(ls -A "$skills_dir" 2>/dev/null)" ]; then
            echo "ERROR: external skill pack '$ext_name' is missing at $skills_dir. Run: git -C $DOTAGENTS_DIR submodule update --init -- $ext_rel_path" >&2
            exit 1
        fi

        if [ -e "$sub_dir/.git" ] && command -v git >/dev/null 2>&1; then
            actual_commit="$(git -C "$sub_dir" rev-parse HEAD 2>/dev/null || true)"
            if [ "$actual_commit" != "$pinned_commit" ]; then
                echo "ERROR: security check failed for '$ext_name': checked-out commit '$actual_commit' != pinned '$pinned_commit'." >&2
                exit 1
            fi
        fi
    done < <(DOTAGENTS_DIR="$DOTAGENTS_DIR" RESOLVED_PROFILES="$RESOLVED_PROFILES" python3 - <<'PY'
import importlib.machinery
import importlib.util
import os
from pathlib import Path

dotagents = Path(os.environ["DOTAGENTS_DIR"])
loader = importlib.machinery.SourceFileLoader("dotagents_profile", str(dotagents / "scripts/dotagents-profile"))
spec = importlib.util.spec_from_loader("dotagents_profile", loader)
dp = importlib.util.module_from_spec(spec)
loader.exec_module(dp)

manifest = dp.load_manifest(dotagents)
externals = manifest.get("external", {})
profiles = manifest.get("profiles", {})
selected = [p for p in os.environ.get("RESOLVED_PROFILES", "").split(",") if p]

seen = set()
for pname in selected:
    for src in profiles.get(pname, {}).get("sources", []):
        if src.get("type") != "external":
            continue
        ext_id = src.get("external", "")
        if not ext_id or ext_id in seen:
            continue
        seen.add(ext_id)
        ext = externals[ext_id]
        print(
            f"{ext_id}\t{ext['path']}\t{ext.get('skills_subdir', '')}\t{ext['pinned_commit']}"
        )
PY
    )
fi

AGENT_HOME="${DOTAGENTS_AGENT_HOME:-}"
CODEX_HOME="${CODEX_HOME:-$HOME/.codex}"

mkdir -p "$HOME/.agents/bin" "$HOME/.agents/logs" "$HOME/.agents/skills" \
         "$HOME/.local/bin" \
         "$HOME/.gemini/config/rules" \
         "$HOME/.claude/agents" "$HOME/.claude/agents.archive" \
         "$HOME/.claude/skills" "$HOME/.claude/skills.archive" "$HOME/.claude/hooks.archive" \
         "$CODEX_HOME/skills" "$CODEX_HOME/agents"

# 1. Resolve or build Rust quality-gate binary (OS/arch-verified)
QG_BIN="$HOME/.agents/bin/quality-gate"
HAS_QUALITY_GATE=false

if [ "$REBUILD" != true ] && binary_works "$QG_BIN"; then
    HAS_QUALITY_GATE=true
elif [ "$REBUILD" != true ] && binary_works "/usr/local/bin/quality-gate"; then
    ln -sfn "/usr/local/bin/quality-gate" "$QG_BIN"
    HAS_QUALITY_GATE=true
elif [ "$REBUILD" != true ] && [ -n "$AGENT_HOME" ] && binary_works "$AGENT_HOME/.agents/bin/quality-gate"; then
    cp "$AGENT_HOME/.agents/bin/quality-gate" "$QG_BIN"
    chmod +x "$QG_BIN"
    HAS_QUALITY_GATE=true
elif [ "$REBUILD" != true ] && binary_works "$DOTAGENTS_DIR/hooks/bin/quality-gate"; then
    cp "$DOTAGENTS_DIR/hooks/bin/quality-gate" "$QG_BIN"
    chmod +x "$QG_BIN"
    HAS_QUALITY_GATE=true
elif [ "$NO_BUILD" != true ] && command -v cargo >/dev/null 2>&1; then
    "$DOTAGENTS_DIR/hooks/quality-gate/build.sh"
    binary_works "$QG_BIN" && HAS_QUALITY_GATE=true
elif [ "$NO_BUILD" != true ] && command -v gh >/dev/null 2>&1; then
    if [ -n "${GH_TOKEN:-}" ] || gh auth status >/dev/null 2>&1; then
        OS="$(uname -s | tr '[:upper:]' '[:lower:]')"
        RAW_ARCH="$(uname -m)"
        case "$RAW_ARCH" in
            x86_64|amd64) ARCH="amd64" ;;
            aarch64|arm64) ARCH="arm64" ;;
            *) ARCH="$RAW_ARCH" ;;
        esac
        ASSET="quality-gate-${OS}-${ARCH}"
        if gh release download --repo "${DOTAGENTS_REPO:-adri4nlm/dotagents}" --pattern "$ASSET" --output "$QG_BIN" --clobber >/dev/null 2>&1; then
            chmod +x "$QG_BIN"
            binary_works "$QG_BIN" && HAS_QUALITY_GATE=true
        fi
    fi
fi

if [ "$HAS_QUALITY_GATE" != true ]; then
    rm -f "$QG_BIN"
    log "    note: no runnable quality-gate binary for $(uname -s)/$(uname -m); rules/skills installed without quality-gate hook."
fi

# 2. Canonical ~/.agents symlinks
ln -sfn "$DOTAGENTS_DIR" "$HOME/.agents/dotagents"
ln -sfn "$DOTAGENTS_DIR/core/AGENTS.md" "$HOME/.agents/AGENTS.md"
rm -rf "$HOME/.agents/rules"
ln -sfn "$DOTAGENTS_DIR/core/rules" "$HOME/.agents/rules"
rm -rf "$HOME/.agents/agents"
ln -sfn "$DOTAGENTS_DIR/core/agents" "$HOME/.agents/agents"
for tool_bin in ci-watch report-friction dotagents-profile; do
    if [ -x "$DOTAGENTS_DIR/scripts/$tool_bin" ]; then
        ln -sfn "$DOTAGENTS_DIR/scripts/$tool_bin" "$HOME/.agents/bin/$tool_bin"
        ln -sfn "$HOME/.agents/bin/$tool_bin" "$HOME/.local/bin/$tool_bin"
    fi
done

clean_broken_links() {
    local dir="$1"
    [ -d "$dir" ] || return 0
    for p in "$dir"/*; do
        [ -L "$p" ] && [ ! -e "$p" ] && rm -f "$p"
    done
    return 0
}

# Clean legacy symlinks and duplicates in ~/.agents/skills for dotagents-managed skills
# (never deletes real local directories like find-skills)
for dup in rust-best-practices security-audit; do
    if [ -d "$HOME/.agents/skills/$dup" ] && [ ! -L "$HOME/.agents/skills/$dup" ]; then
        rm -rf "$HOME/.agents/skills/$dup"
    fi
done

DOTAGENTS_DIR="$DOTAGENTS_DIR" MANIFEST_PATH="$MANIFEST_PATH" python3 - <<'PY'
import json
import os
from pathlib import Path

home_skills = Path.home() / ".agents/skills"
dotagents = Path(os.environ["DOTAGENTS_DIR"])
manifest = json.loads(Path(os.environ["MANIFEST_PATH"]).read_text(encoding="utf-8"))

managed = {"golang-how-to", "vercel-react", "web-design-guidelines", "unslop"}
for ext in manifest.get("external", {}).values():
    for name in ext.get("include", []) or []:
        managed.add(name)
for base in [dotagents / "core/skills", *(p for p in (dotagents / "profiles").glob("*") if p.is_dir())]:
    if base.is_dir():
        for entry in base.iterdir():
            if entry.is_dir():
                managed.add(entry.name)

if home_skills.is_dir():
    for name in managed:
        p = home_skills / name
        if p.is_symlink():
            p.unlink()
PY

# 3. Wire Antigravity (~/.gemini)
ln -sfn "$HOME/.agents/AGENTS.md" "$HOME/.gemini/GEMINI.md"

for rule_file in SOUL.md simplified_technical_english.md rtk.md; do
    ln -sfn "$HOME/.agents/rules/$rule_file" "$HOME/.gemini/config/rules/$rule_file"
done

# Remove old migrated skill copies/symlinks from ~/.gemini/config/skills & legacy ~/.gemini/skills
if [ -d "$HOME/.gemini/config/skills" ]; then
    for old_skill in ast-grep devcontainer dockerfile gh-cli gh-release-skill \
                     langgraph-core-skill langgraph-hitl-skill langgraph-multi-agent-skill \
                     langgraph-persistence-skill langgraph-routing-skill langgraph-state-skill \
                     llm-code-benchmarking ruff security-audit skill-author soul-manager \
                     spec-kit ty typescript-pro uv; do
        rm -rf "$HOME/.gemini/config/skills/$old_skill"
    done
fi
if [ -d "$HOME/.gemini/skills" ]; then
    for p in "$HOME/.gemini/skills"/*; do
        [ -L "$p" ] && rm -f "$p"
    done
fi

# Generate ~/.gemini/config/skills.json with core + requested profiles + portable existing paths
DOTAGENTS_DIR="$DOTAGENTS_DIR" AGENT_HOME="$AGENT_HOME" RESOLVED_PROFILES="$RESOLVED_PROFILES" python3 - <<'PY'
import importlib.machinery
import importlib.util
import json
import os
from pathlib import Path

home = Path.home()
dotagents = Path(os.environ["DOTAGENTS_DIR"])
agent_home = Path(os.environ["AGENT_HOME"])
loader = importlib.machinery.SourceFileLoader("dotagents_profile", str(dotagents / "scripts/dotagents-profile"))
spec = importlib.util.spec_from_loader("dotagents_profile", loader)
dp = importlib.util.module_from_spec(spec)
loader.exec_module(dp)

manifest = dp.load_manifest(dotagents)
externals = manifest.get("external", {})
profiles = manifest.get("profiles", {})
selected = [p for p in os.environ.get("RESOLVED_PROFILES", "").split(",") if p]

entries = []
seen = set()

def add_entry(path: Path, include_only=None, exclude=None):
    resolved = str(path.resolve()) if path.exists() else str(path)
    if not path.is_dir() or resolved in seen:
        return
    seen.add(resolved)
    item = {"path": str(path)}
    if include_only:
        item["include_only"] = sorted(set(include_only))
    elif exclude:
        item["exclude"] = sorted(set(exclude))
    entries.append(item)

add_entry(dotagents / "core/skills")

for pname in selected:
    prof = profiles[pname]
    prof_inc = list(prof.get("include", []) or [])
    prof_exc = list(prof.get("exclude", []) or [])
    for src in prof.get("sources", []):
        src_inc = list(src.get("include", []) or []) or list(prof_inc)
        src_exc = list(src.get("exclude", []) or []) + prof_exc
        if src.get("type") == "local":
            raw_src = Path(src["path"])
            src_dir = raw_src if raw_src.is_absolute() else (dotagents / raw_src)
        elif src.get("type") == "external":
            ext = externals[src["external"]]
            sub = Path(ext.get("_base_dir", dotagents)) / ext["path"]
            subdir = ext.get("skills_subdir", "")
            src_dir = sub / subdir if subdir else sub
            ext_inc = list(ext.get("include", []) or [])
            if src_inc and ext_inc:
                src_inc = [s for s in src_inc if s in ext_inc]
            elif ext_inc:
                src_inc = ext_inc
        else:
            continue
        if not src_dir.is_dir():
            continue
        if src_inc:
            filtered_inc = [
                name for name in src_inc
                if name not in src_exc and (src_dir / name / "SKILL.md").is_file()
            ]
            add_entry(src_dir, include_only=filtered_inc)
        else:
            exclude_dirs = set(src_exc)
            for child in src_dir.iterdir():
                if not child.is_dir():
                    continue
                if not (child / "SKILL.md").is_file():
                    exclude_dirs.add(child.name)
            add_entry(src_dir, exclude=sorted(exclude_dirs) or None)

raw_agent_home = os.environ.get("DOTAGENTS_AGENT_HOME", "").strip()
if raw_agent_home:
    add_entry(Path(raw_agent_home) / "skills", exclude=["profiles"])
add_entry(home / ".agents/extra-skills", exclude=["profiles"])
add_entry(home / ".agents/skills", exclude=["cc-skills-golang"])

skills_json = home / ".gemini/config/skills.json"
skills_json.write_text(json.dumps({"entries": entries}, indent=2) + "\n", encoding="utf-8")
PY

# Merge or clean code-quality-gate in ~/.gemini/config/hooks.json
DOTAGENTS_DIR="$DOTAGENTS_DIR" HAS_QUALITY_GATE="$HAS_QUALITY_GATE" python3 - <<'PY'
import json
import os
from pathlib import Path

home = Path.home()
dotagents = Path(os.environ["DOTAGENTS_DIR"])
has_qg = os.environ["HAS_QUALITY_GATE"] == "true"
target = home / ".gemini/config/hooks.json"
data = json.loads(target.read_text(encoding="utf-8")) if target.exists() else {}

if has_qg:
    fragment = json.loads((dotagents / "adapters/antigravity/hooks.fragment.json").read_text(encoding="utf-8"))
    data.update(fragment)
else:
    data.pop("code-quality-gate", None)

target.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
PY

# Merge config.base.json globalPermissionGrants into ~/.gemini/config/config.json
DOTAGENTS_DIR="$DOTAGENTS_DIR" python3 - <<'PY'
import json
import os
from pathlib import Path

home = Path.home()
dotagents = Path(os.environ["DOTAGENTS_DIR"])
target = home / ".gemini/config/config.json"
base = json.loads((dotagents / "adapters/antigravity/config.base.json").read_text(encoding="utf-8"))
data = json.loads(target.read_text(encoding="utf-8")) if target.exists() else {}

base_allow = base.get("userSettings", {}).get("globalPermissionGrants", {}).get("allow", [])
us = data.setdefault("userSettings", {})
grants = us.setdefault("globalPermissionGrants", {})
existing = grants.get("allow", [])
grants["allow"] = sorted(set(existing) | set(base_allow))

target.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
PY

# 4. Wire Claude Code (~/.claude)
if [ -f "$HOME/.claude/CLAUDE.md" ] && [ ! -L "$HOME/.claude/CLAUDE.md" ] && [ ! -f "$HOME/.claude/CLAUDE.md.pre-dotagents.bak" ]; then
    cp "$HOME/.claude/CLAUDE.md" "$HOME/.claude/CLAUDE.md.pre-dotagents.bak"
fi
ln -sfn "$DOTAGENTS_DIR/adapters/claude/CLAUDE.md" "$HOME/.claude/CLAUDE.md"

# Clean removed legacy personas from ~/.claude/agents/ (archive real files, remove symlinks)
for legacy_agent in architect.md implementer.md planner.md; do
    target="$HOME/.claude/agents/$legacy_agent"
    if [ -L "$target" ]; then
        rm -f "$target"
    elif [ -f "$target" ]; then
        if [ ! -e "$HOME/.claude/agents.archive/$legacy_agent" ]; then
            mv "$target" "$HOME/.claude/agents.archive/$legacy_agent"
        else
            rm -f "$target"
        fi
    fi
done

# Symlink canonical subagent personas into ~/.claude/agents/ (preserve other local agents)
for agent_file in reviewer.md verifier.md; do
    target="$HOME/.claude/agents/$agent_file"
    if [ -f "$target" ] && [ ! -L "$target" ]; then
        if [ ! -e "$HOME/.claude/agents.archive/$agent_file" ]; then
            mv "$target" "$HOME/.claude/agents.archive/$agent_file"
        else
            rm -f "$target"
        fi
    fi
    ln -sfn "$HOME/.agents/agents/$agent_file" "$target"
done

# Archive non-curated legacy real skill dirs in ~/.claude/skills/ (100% reversible)
for item in "$HOME/.claude/skills"/*; do
    [ -e "$item" ] || [ -L "$item" ] || continue
    if [ -L "$item" ]; then
        rm -f "$item"
    else
        name="$(basename "$item")"
        if [ -e "$HOME/.claude/skills.archive/$name" ]; then
            rm -rf "$item"
        else
            mv "$item" "$HOME/.claude/skills.archive/$name"
        fi
    fi
done

link_skills_from() {
    local src_dir="$1"
    [ -d "$src_dir" ] || return 0
    for skill_dir in "$src_dir"/*; do
        [ -d "$skill_dir" ] || continue
        local name
        name="$(basename "$skill_dir")"
        [ "$name" = "scripts" ] && continue
        [ "$name" = "profiles" ] && continue
        [ -f "$skill_dir/SKILL.md" ] || continue
        ln -sfn "$skill_dir" "$HOME/.claude/skills/$name"
    done
}

link_skills_from "$DOTAGENTS_DIR/core/skills"
if [ -n "$AGENT_HOME" ]; then
    link_skills_from "$AGENT_HOME/skills"
fi
link_skills_from "$HOME/.agents/extra-skills"

# Link individual skill directories from requested profiles into ~/.claude/skills/
if [ -n "$RESOLVED_PROFILES" ]; then
    DOTAGENTS_DIR="$DOTAGENTS_DIR" RESOLVED_PROFILES="$RESOLVED_PROFILES" python3 - <<'PY'
import importlib.machinery
import importlib.util
import os
from pathlib import Path

home_claude_skills = Path.home() / ".claude/skills"
dotagents = Path(os.environ["DOTAGENTS_DIR"])
loader = importlib.machinery.SourceFileLoader("dotagents_profile", str(dotagents / "scripts/dotagents-profile"))
spec = importlib.util.spec_from_loader("dotagents_profile", loader)
dp = importlib.util.module_from_spec(spec)
loader.exec_module(dp)

manifest = dp.load_manifest(dotagents)
externals = manifest.get("external", {})
profiles = manifest.get("profiles", {})
selected = [p for p in os.environ.get("RESOLVED_PROFILES", "").split(",") if p]

for pname in selected:
    prof = profiles[pname]
    prof_inc = set(prof.get("include", []) or [])
    prof_exc = set(prof.get("exclude", []) or [])
    for src in prof.get("sources", []):
        src_inc = set(src.get("include", []) or []) or prof_inc
        src_exc = set(src.get("exclude", []) or []) | prof_exc
        if src.get("type") == "local":
            raw_src = Path(src["path"])
            src_dir = raw_src if raw_src.is_absolute() else (dotagents / raw_src)
        elif src.get("type") == "external":
            ext = externals[src["external"]]
            sub = Path(ext.get("_base_dir", dotagents)) / ext["path"]
            subdir = ext.get("skills_subdir", "")
            src_dir = sub / subdir if subdir else sub
            ext_inc = set(ext.get("include", []) or [])
            if src_inc and ext_inc:
                src_inc = src_inc & ext_inc
            elif ext_inc:
                src_inc = ext_inc
        else:
            continue
        if not src_dir.is_dir():
            continue
        for skill_dir in sorted(src_dir.iterdir(), key=lambda p: p.name):
            if not skill_dir.is_dir() or skill_dir.name.startswith("."):
                continue
            if not (skill_dir / "SKILL.md").is_file():
                continue
            if src_inc and skill_dir.name not in src_inc:
                continue
            if skill_dir.name in src_exc:
                continue
            dest = home_claude_skills / skill_dir.name
            if dest.is_symlink() or dest.exists():
                if dest.is_symlink():
                    dest.unlink()
            if not dest.exists():
                dest.symlink_to(skill_dir)
PY
fi

# Archive legacy slow Claude bash/Python hooks
for old_hook in run-mdformat.sh run-ruff.sh run-toml.sh run-ty.sh; do
    if [ -f "$HOME/.claude/hooks/$old_hook" ]; then
        mv "$HOME/.claude/hooks/$old_hook" "$HOME/.claude/hooks.archive/$old_hook"
    fi
done

# Update ~/.claude/settings.json non-destructively
DOTAGENTS_DIR="$DOTAGENTS_DIR" HAS_QUALITY_GATE="$HAS_QUALITY_GATE" python3 - <<'PY'
import json
import os
from pathlib import Path

home = Path.home()
dotagents = Path(os.environ["DOTAGENTS_DIR"])
has_qg = os.environ["HAS_QUALITY_GATE"] == "true"
settings_path = home / ".claude/settings.json"
if settings_path.exists():
    backup_path = home / ".claude/settings.json.pre-dotagents.bak"
    if not backup_path.exists():
        backup_path.write_text(settings_path.read_text(encoding="utf-8"), encoding="utf-8")
    data = json.loads(settings_path.read_text(encoding="utf-8"))
else:
    data = {}

# Merge non-destructive base defaults (e.g., disable default AI commit/PR attribution)
base_settings_path = dotagents / "adapters/claude/settings.base.json"
if base_settings_path.is_file():
    base_settings = json.loads(base_settings_path.read_text(encoding="utf-8"))
    for key, val in base_settings.items():
        if isinstance(val, dict):
            existing = data.setdefault(key, {})
            if isinstance(existing, dict):
                for sub_k, sub_v in val.items():
                    existing.setdefault(sub_k, sub_v)
        else:
            data.setdefault(key, val)

fragment = json.loads((dotagents / "adapters/claude/hooks.fragment.json").read_text(encoding="utf-8"))
new_pre_entries = fragment.get("PreToolUse", [])
new_post_entries = fragment.get("PostToolUse", [])

hooks = data.setdefault("hooks", {})

def strip_commands(groups, patterns):
    cleaned = []
    for group in groups:
        group_hooks = [
            h for h in group.get("hooks", [])
            if not any(pat in h.get("command", "") for pat in patterns)
        ]
        if group_hooks:
            updated = dict(group)
            updated["hooks"] = group_hooks
            cleaned.append(updated)
    return cleaned

def insert_before_wildcard(groups, entries):
    result = list(groups)
    insert_idx = len(result)
    for idx, g in enumerate(result):
        if g.get("matcher") == "*":
            insert_idx = idx
            break
    for offset, entry in enumerate(entries):
        result.insert(insert_idx + offset, entry)
    return result

# Remove old PostToolUse scripts and deduplicate prior quality-gate entries
old_scripts = ("run-mdformat.sh", "run-toml.sh", "run-ruff.sh", "run-ty.sh")
post_tools = strip_commands(hooks.get("PostToolUse", []), old_scripts + ("quality-gate",))
if has_qg and new_post_entries:
    post_tools = insert_before_wildcard(post_tools, new_post_entries)
if post_tools or "PostToolUse" in hooks:
    hooks["PostToolUse"] = post_tools

# Upsert or remove PreToolUse quality-gate entry while preserving rtk-rewrite and other user hooks
pre_tools = strip_commands(hooks.get("PreToolUse", []), ("quality-gate",))
if has_qg and new_pre_entries:
    pre_tools = insert_before_wildcard(pre_tools, new_pre_entries)
hooks["PreToolUse"] = pre_tools

settings_path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
PY

# 5. Wire Codex CLI (~/.codex, preserving auth.json, hooks.json, plugins, projects, and local skills)
# 5a. Compose ~/.codex/AGENTS.md (Codex does not expand @path imports or load ~/.codex/rules/*.md)
DOTAGENTS_DIR="$DOTAGENTS_DIR" CODEX_HOME="$CODEX_HOME" python3 - <<'PY'
import os
from pathlib import Path

dotagents = Path(os.environ["DOTAGENTS_DIR"])
codex_home = Path(os.environ["CODEX_HOME"])
target = codex_home / "AGENTS.md"
header = (
    "<!-- Managed by dotagents install.sh — edit dotagents/core/ or "
    "adapters/codex/AGENTS.md and re-run ./install.sh -->"
)

if target.is_file() and not target.is_symlink():
    existing = target.read_text(encoding="utf-8")
    if existing.strip() and not existing.lstrip().startswith("<!-- Managed by dotagents"):
        backup = codex_home / "AGENTS.md.pre-dotagents.bak"
        if not backup.exists():
            backup.write_text(existing, encoding="utf-8")
elif target.is_symlink():
    target.unlink()

parts = [
    header,
    (dotagents / "core/AGENTS.md").read_text(encoding="utf-8").strip(),
    (dotagents / "adapters/codex/AGENTS.md").read_text(encoding="utf-8").strip(),
    (dotagents / "core/rules/SOUL.md").read_text(encoding="utf-8").strip(),
    (dotagents / "core/rules/simplified_technical_english.md").read_text(encoding="utf-8").strip(),
]
composed = "\n\n---\n\n".join(p for p in parts if p) + "\n"
target.write_text(composed, encoding="utf-8")
PY

# 5b. Non-destructively merge adapters/codex/config.base.toml into ~/.codex/config.toml
DOTAGENTS_DIR="$DOTAGENTS_DIR" CODEX_HOME="$CODEX_HOME" python3 - <<'PY'
import json
import os
import re
import sys
import tempfile
from pathlib import Path

try:
    import tomllib
except ModuleNotFoundError:  # pragma: no cover - Python < 3.11 fallback
    tomllib = None

dotagents = Path(os.environ["DOTAGENTS_DIR"])
codex_home = Path(os.environ["CODEX_HOME"])
base_path = dotagents / "adapters/codex/config.base.toml"
target = codex_home / "config.toml"

if not base_path.is_file():
    sys.exit(0)

base_text = base_path.read_text(encoding="utf-8")


def parse_top_level_keys_fallback(text: str) -> dict[str, str]:
    found: dict[str, str] = {}
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if stripped.startswith("["):
            break
        m = re.match(r"^([A-Za-z0-9_-]+)\s*=\s*(.+)$", stripped)
        if m:
            found[m.group(1)] = m.group(2)
    return found


def format_toml_value(val) -> str:
    if isinstance(val, bool):
        return "true" if val else "false"
    if isinstance(val, int):
        return str(val)
    if isinstance(val, str):
        return json.dumps(val)
    if isinstance(val, list):
        return "[" + ", ".join(format_toml_value(v) for v in val) + "]"
    raise TypeError(f"Unsupported TOML default value type: {type(val).__name__}")


def atomic_write(path: Path, content: str, mode: int) -> None:
    fd, tmp_name = tempfile.mkstemp(dir=str(path.parent), prefix=".config.toml.dotagents.")
    try:
        os.chmod(tmp_name, mode)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(content)
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


if not target.exists():
    atomic_write(target, base_text, 0o600)
    sys.exit(0)

existing_text = target.read_text(encoding="utf-8")
existing_mode = (os.stat(target).st_mode & 0o777) if target.exists() else 0o600

if tomllib is not None:
    base_data = tomllib.loads(base_text)
    try:
        existing_data = tomllib.loads(existing_text) if existing_text.strip() else {}
    except tomllib.TOMLDecodeError as exc:
        print(
            f"WARNING: skipping Codex config.toml merge; existing {target} failed to parse: {exc}",
            file=sys.stderr,
        )
        sys.exit(0)
    missing_lines = [
        f"{k} = {format_toml_value(v)}"
        for k, v in base_data.items()
        if not isinstance(v, dict) and k not in existing_data
    ]
else:
    base_raw = parse_top_level_keys_fallback(base_text)
    existing_raw = parse_top_level_keys_fallback(existing_text)
    missing_lines = [
        f"{k} = {v}" for k, v in base_raw.items() if k not in existing_raw
    ]

if not missing_lines:
    sys.exit(0)

backup = codex_home / "config.toml.pre-dotagents.bak"
if not backup.exists():
    atomic_write(backup, existing_text, existing_mode)

# Insert missing top-level defaults BEFORE the first [table] header so TOML root scoping stays valid
lines = existing_text.splitlines()


def find_first_table_index(src_lines: list[str]) -> int:
    bracket_depth = 0
    in_triple_double = False
    in_triple_single = False
    for idx, line in enumerate(src_lines):
        stripped = line.lstrip()
        if (
            bracket_depth == 0
            and not in_triple_double
            and not in_triple_single
            and stripped.startswith("[")
        ):
            return idx
        i = 0
        n = len(line)
        in_single = False
        in_double = False
        while i < n:
            if in_triple_double:
                if line[i : i + 3] == '"""':
                    in_triple_double = False
                    i += 3
                elif line[i] == "\\":
                    i += 2
                else:
                    i += 1
                continue
            if in_triple_single:
                if line[i : i + 3] == "'''":
                    in_triple_single = False
                    i += 3
                else:
                    i += 1
                continue
            ch = line[i]
            if in_double:
                if ch == "\\":
                    i += 2
                    continue
                if ch == '"':
                    in_double = False
                i += 1
                continue
            if in_single:
                if ch == "'":
                    in_single = False
                i += 1
                continue
            if ch == "#":
                break
            if line[i : i + 3] == '"""':
                in_triple_double = True
                i += 3
                continue
            if line[i : i + 3] == "'''":
                in_triple_single = True
                i += 3
                continue
            if ch == '"':
                in_double = True
            elif ch == "'":
                in_single = True
            elif ch in "[{":
                bracket_depth += 1
            elif ch in "]}":
                bracket_depth = max(0, bracket_depth - 1)
            i += 1
    return len(src_lines)


first_table_idx = find_first_table_index(lines)
prefix = lines[:first_table_idx]
suffix = lines[first_table_idx:]

while prefix and not prefix[-1].strip():
    prefix.pop()

merged_lines = []
if prefix:
    merged_lines.extend(prefix)
merged_lines.extend(missing_lines)
if suffix:
    merged_lines.append("")
    merged_lines.extend(suffix)

merged_text = "\n".join(merged_lines) + "\n"
if tomllib is not None:
    tomllib.loads(merged_text)

atomic_write(target, merged_text, existing_mode)
PY

# 5c. Generate ~/.codex/agents/{reviewer,verifier}.toml from core/agents/*.md
DOTAGENTS_DIR="$DOTAGENTS_DIR" CODEX_HOME="$CODEX_HOME" python3 - <<'PY'
import json
import os
from pathlib import Path

try:
    import tomllib
except ModuleNotFoundError:  # pragma: no cover
    tomllib = None

dotagents = Path(os.environ["DOTAGENTS_DIR"])
codex_agents = Path(os.environ["CODEX_HOME"]) / "agents"
codex_agents.mkdir(parents=True, exist_ok=True)
managed_marker = "# Managed by dotagents install.sh"

# Remove deprecated legacy personas only if managed by dotagents
for legacy in ("architect.toml", "implementer.toml", "planner.toml"):
    p = codex_agents / legacy
    if p.is_file() and not p.is_symlink():
        if p.read_text(encoding="utf-8").lstrip().startswith(managed_marker):
            p.unlink()

sandbox_overrides = {
    "reviewer": "read-only",
}


def parse_agent_markdown(md_path: Path) -> tuple[str, str, str]:
    raw = md_path.read_text(encoding="utf-8")
    lines = raw.splitlines()
    name = md_path.stem
    description = ""
    body = raw.strip()
    if lines and lines[0].strip() == "---":
        end_idx = None
        for idx in range(1, len(lines)):
            if lines[idx].strip() == "---":
                end_idx = idx
                break
        if end_idx is not None:
            for fm_line in lines[1:end_idx]:
                if ":" not in fm_line:
                    continue
                key, val = fm_line.split(":", 1)
                key = key.strip()
                val = val.strip().strip('"').strip("'")
                if key == "name" and val:
                    name = val
                elif key == "description" and val:
                    description = val
            body = "\n".join(lines[end_idx + 1 :]).strip()
    return name, description, body


for role in ("reviewer", "verifier"):
    src = dotagents / "core/agents" / f"{role}.md"
    if not src.is_file():
        continue
    name, description, body = parse_agent_markdown(src)
    escaped_body = body.replace("\\", "\\\\").replace('"""', '\\"\\"\\"')
    toml_lines = [
        f"{managed_marker} from core/agents/{role}.md",
        f"name = {json.dumps(name)}",
        f"description = {json.dumps(description)}",
    ]
    if role in sandbox_overrides:
        toml_lines.append(f"sandbox_mode = {json.dumps(sandbox_overrides[role])}")
    toml_lines.append('developer_instructions = """')
    toml_lines.append(escaped_body)
    toml_lines.append('"""')
    rendered = "\n".join(toml_lines) + "\n"
    if tomllib is not None:
        tomllib.loads(rendered)
    dest = codex_agents / f"{role}.toml"
    if dest.is_symlink():
        dest.unlink()
    dest.write_text(rendered, encoding="utf-8")
PY

# 5d. Non-destructively link dotagents core + extra-skills + requested profiles into ~/.codex/skills/
# (Strictly preserves .system/, real local skill directories, and non-dotagents symlinks.)
DOTAGENTS_DIR="$DOTAGENTS_DIR" AGENT_HOME="$AGENT_HOME" CODEX_HOME="$CODEX_HOME" RESOLVED_PROFILES="$RESOLVED_PROFILES" python3 - <<'PY'
import importlib.machinery
import importlib.util
import json
import os
from pathlib import Path

home = Path.home()
dotagents = Path(os.environ["DOTAGENTS_DIR"]).resolve()
raw_agent_home = os.environ.get("AGENT_HOME", "").strip()
codex_home = Path(os.environ["CODEX_HOME"])
codex_skills = codex_home / "skills"
codex_skills.mkdir(parents=True, exist_ok=True)
state_path = codex_home / ".dotagents-managed-skills.json"

loader = importlib.machinery.SourceFileLoader(
    "dotagents_profile", str(dotagents / "scripts/dotagents-profile")
)
spec = importlib.util.spec_from_loader("dotagents_profile", loader)
dp = importlib.util.module_from_spec(spec)
loader.exec_module(dp)

manifest = dp.load_manifest(dotagents)
externals = manifest.get("external", {})
profiles = manifest.get("profiles", {})
selected = [p for p in os.environ.get("RESOLVED_PROFILES", "").split(",") if p]

# Build known managed skill names for clean removal on profile changes
managed_names = {"golang-how-to", "vercel-react", "web-design-guidelines", "unslop"}
if state_path.is_file():
    try:
        prev = json.loads(state_path.read_text(encoding="utf-8"))
        managed_names.update(prev.get("symlinks", []))
    except (OSError, json.JSONDecodeError):
        pass

for ext in externals.values():
    for name in ext.get("include", []) or []:
        managed_names.add(name)
for base in [
    dotagents / "core/skills",
    *(p for p in (dotagents / "profiles").glob("*") if p.is_dir()),
]:
    if base.is_dir():
        for entry in base.iterdir():
            if entry.is_dir() and not entry.name.startswith("."):
                managed_names.add(entry.name)

managed_roots = [
    dotagents,
    home / ".agents/extra-skills",
]
if raw_agent_home:
    managed_roots.append(Path(raw_agent_home) / "skills")
resolved_roots = [r.resolve() for r in managed_roots if r.exists()]


def is_under_managed_root(link_path: Path) -> bool:
    try:
        resolved = link_path.resolve(strict=False)
    except OSError:
        return False
    for root in resolved_roots:
        try:
            resolved.relative_to(root)
            return True
        except ValueError:
            continue
    return False


# Unlink ONLY previously managed dotagents/extra-skills symlinks (never dot-entries or real dirs)
for entry in list(codex_skills.iterdir()):
    if entry.name.startswith("."):
        continue
    if entry.is_symlink() and (entry.name in managed_names or is_under_managed_root(entry)):
        entry.unlink()

linked: list[str] = []


def link_skill(name: str, src_dir: Path) -> None:
    if not name or name.startswith(".") or name in ("scripts", "profiles"):
        return
    if not (src_dir / "SKILL.md").is_file():
        return
    dest = codex_skills / name
    if dest.is_symlink():
        dest.unlink()
    if dest.exists():
        # Preserve non-symlink local user skill directory
        return
    dest.symlink_to(src_dir)
    if name not in linked:
        linked.append(name)


def link_skills_from(src_dir: Path) -> None:
    if not src_dir.is_dir():
        return
    for child in sorted(src_dir.iterdir(), key=lambda p: p.name):
        if child.is_dir() and not child.name.startswith("."):
            link_skill(child.name, child)


link_skills_from(dotagents / "core/skills")
if raw_agent_home:
    link_skills_from(Path(raw_agent_home) / "skills")
link_skills_from(home / ".agents/extra-skills")

for pname in selected:
    prof = profiles[pname]
    prof_inc = set(prof.get("include", []) or [])
    prof_exc = set(prof.get("exclude", []) or [])
    for src in prof.get("sources", []):
        src_inc = set(src.get("include", []) or []) or prof_inc
        src_exc = set(src.get("exclude", []) or []) | prof_exc
        if src.get("type") == "local":
            raw_src = Path(src["path"])
            src_dir = raw_src if raw_src.is_absolute() else (dotagents / raw_src)
        elif src.get("type") == "external":
            ext = externals[src["external"]]
            sub = Path(ext.get("_base_dir", dotagents)) / ext["path"]
            subdir = ext.get("skills_subdir", "")
            src_dir = sub / subdir if subdir else sub
            ext_inc = set(ext.get("include", []) or [])
            if src_inc and ext_inc:
                src_inc = src_inc & ext_inc
            elif ext_inc:
                src_inc = ext_inc
        else:
            continue
        if not src_dir.is_dir():
            continue
        for skill_dir in sorted(src_dir.iterdir(), key=lambda p: p.name):
            if not skill_dir.is_dir() or skill_dir.name.startswith("."):
                continue
            if not (skill_dir / "SKILL.md").is_file():
                continue
            if src_inc and skill_dir.name not in src_inc:
                continue
            if skill_dir.name in src_exc:
                continue
            link_skill(skill_dir.name, skill_dir)

state_path.write_text(
    json.dumps({"managed_by": "dotagents", "symlinks": sorted(linked)}, indent=2) + "\n",
    encoding="utf-8",
)
PY

# Clean broken symlinks at the end
clean_broken_links "$HOME/.agents/skills"
clean_broken_links "$HOME/.claude/agents"
clean_broken_links "$HOME/.claude/skills"
clean_broken_links "$HOME/.gemini/skills"
clean_broken_links "$CODEX_HOME/skills"

log "==> dotagents installed successfully."
