# dotagents

Unified personal CLI runtime configuration, rules, curated core & stack skill profiles, pinned external skill submodules, and dual-phase Rust `quality-gate` hooks (`PreToolUse` syntax guard + `PostToolUse` auto-formatter) shared across **Antigravity (`agy`)** and **Claude Code**.

> [!NOTE]
> This repository contains the standalone agent runtime layer (rules, adapters, curated skills, profile management, and tooling). Project-specific governance and workflows belong in each repository's own `AGENTS.md`.

## Design & Layering

1. **Global CLI Runtime (`dotagents`)**: Keeps coding CLIs fast and consistent (`SOUL.md`, `simplified_technical_english.md`, `rtk.md`, tooling baselines, 2 read-only boundary roles, curated universal core skills, opt-in stack profiles, `ci-watch`, `report-friction`, and the Rust `quality-gate` binary).
2. **Repository-Level `AGENTS.md`**: Project-specific workflow, architecture, commit conventions, and CI contracts take precedence over personal global defaults.

## Layout

```text
dotagents/
├── install.sh                    # Idempotent installer (--container, --profile, --list-profiles, --rebuild)
├── profiles.json                 # Curated stack profiles (go, rust, python, frontend) + pinned external commits
├── core/
│   ├── AGENTS.md                 # Canonical personal runtime & opt-in delegation baseline
│   ├── agents/                   # Read-only boundary roles (reviewer, verifier)
│   ├── rules/                    # SOUL.md, simplified_technical_english.md, rtk.md
│   └── skills/                   # Curated 8 universal CLI-agnostic & repo-agnostic skills
├── profiles/                     # Stack-specific local skill directories (rust, frontend)
├── external/                     # Audited third-party skill repositories pinned by Git submodule commit SHA
├── hooks/quality-gate/           # Dual-phase Rust hook (PreToolUse syntax guard + PostToolUse auto-formatter)
├── adapters/
│   ├── antigravity/              # GEMINI.md, config.base.json, hooks.fragment.json, keybindings.json
│   └── claude/                   # CLAUDE.md, hooks.fragment.json
└── scripts/
    ├── audit-skills.py           # Skill frontmatter, symlink, allowlist, Trojan Source, & prompt-injection audit
    ├── dotagents-profile         # Workspace/worktree profile manager (~/.agents/bin/dotagents-profile)
    ├── ci-watch                  # Self-contained Python 3 stdlib early-alert CI watcher (~/.agents/bin/ci-watch)
    ├── report-friction           # Harness friction JSONL logger (~/.agents/bin/report-friction)
    └── verify.sh                 # Cross-CLI E2E test suite & config validator
```

## Quickstart

```bash
git clone https://github.com/adri4nlm/dotagents.git
cd dotagents
./install.sh
./scripts/verify.sh
```

By default, `./install.sh` installs only the 8 universal `core/skills/` without initializing external submodules.

### Opt-In Stack Profiles

Install one or more curated language/domain profiles (lazily initializes only the required `external/` submodules and verifies pinned commit SHAs):

```bash
./install.sh --list-profiles
./install.sh --profile go                  # or legacy alias --with-golang-skills
./install.sh --profile rust,python
./install.sh --profile frontend
./install.sh --profile all
```

Or manage per-workspace/worktree profiles without mutating `$HOME` or polluting `git status`:

```bash
dotagents-profile apply --dir . --profile go
dotagents-profile apply --dir ../ui-worktree --profile frontend
dotagents-profile status --dir .
dotagents-profile clear --dir .
```

`dotagents-profile` writes `.agents/skills.json` (for Antigravity) and `.claude/skills/*` symlinks (for Claude Code), excluding them in `.git/info/exclude` (resolved via `--git-common-dir` for worktrees).

For single-repo containers that want a stack profile wired directly into `$HOME`, set `DOTAGENTS_PROFILES` in the environment (overridable via `--profile <name>` or `--profile none`).

### Extra Profile Catalogs

Custom profile manifests can be layered at runtime via `DOTAGENTS_EXTRA_PROFILES_MANIFEST`, `--catalog`, `~/.agents/extra-profiles.json`, `~/.agents/extra-skills/profiles.json`, or `$DOTAGENTS_AGENT_HOME/extra-skills/profiles.json`.

### Auditing External Skills

Validate all local skills, `.gitmodules` entries, pinned commit SHAs, executable allowlists, Trojan Source codepoints, and prompt-injection rules:

```bash
python3 scripts/audit-skills.py --require-initialized
```

### Containers & Prebuilt Binaries

`install.sh --container` (auto-detected under `/.dockerenv`, `DEVCONTAINER`, `REMOTE_CONTAINERS`, or `DOTAGENTS_AGENT_HOME`) sets up Antigravity and Claude Code inside containers with zero host-only paths. It reuses `/usr/local/bin/quality-gate` when runnable on the container OS/arch, builds with `cargo` or downloads a tagged release binary (`release-quality-gate.yml`) when available, and fails open if no binary is present.
