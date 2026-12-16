# Global Agent Runtime Baseline (`dotagents`)

Personal CLI runtime, tooling, and delegation standards shared across **Antigravity (`agy`)**, **Claude Code**, **Codex CLI**, and **OpenCode**.

## Instruction Priority

1. System & security boundaries (sandbox, secrets, explicit user directives).
2. Repository `AGENTS.md` (when present) takes precedence over personal defaults for project workflow, branching, commits, and PRs.
3. This `core/AGENTS.md` and `core/rules/` (`SOUL.md`, `simplified_technical_english.md`, `rtk.md`).
4. CLI adapter (`GEMINI.md` / `CLAUDE.md` / `~/.codex/AGENTS.md`) and active skills.

## Tooling

- **Python**: `uv` (`uv run`, `uv add`), `ruff` (lint/format), `ty` (types); skip `pip` and `uv pip`.
- **Go / Rust / Markdown / Config / Shell**: `gofmt` + `go vet`; `cargo fmt` + `cargo clippy -- -D warnings`; `rumdl fmt --disable MD013`; `jq`; `pyyaml`; `bash -n`.
- **Hooks**: `PreToolUse` checks hard syntax only; `PostToolUse` auto-formats Markdown, Python, Go, and JSON/JSONL silently.
- **Containers / GitHub / AST**: `docker compose up -d --remove-orphans`; `gh` CLI; `ast-grep`.
- **CLI Compression (`rtk`)**: Prefix verbose CLI commands (`rtk git status/diff/log`, `rtk gh pr ...`, `rtk cargo/go test`, `rtk pytest`, `rtk ruff check`); skip `rtk` for machine-parsed output (`--json`, `--porcelain`, `--name-only`).
- **SCM Safety**: No `force-push`, `git reset --hard` without permission, or auto-commit unless requested.
- **No AI Attribution (Default)**: NEVER include AI, agent, or model names, `Co-Authored-By:` AI trailers, AI `Signed-off-by:` lines, or "Generated with Claude / Codex / Gemini / Antigravity / OpenCode" footers or badges in git commit messages, PR titles, PR descriptions, or branch names unless the user explicitly asks for them.

## Scope & Design Discipline

- Keep routine fixes, refactors, docs, and small/medium non-sensitive changes lightweight with no formal spec overhead.
- Write a concise design note or ADR before implementing large features or changes touching sensitive surfaces (CI/CD workflows, authentication, cryptography, secrets, or infrastructure).

## Delegation & Verification

- **Opt-In Subagents**: Work directly in one context when continuity matters. Delegate when it pays off: isolating noisy exploration/logs, true parallel fan-out across independent targets (`Workspace: "share"` or `"branch"` for concurrent repo edits; lighter models for mechanical sweeps), or final independent review/verification via the 2 read-only boundary roles (`reviewer`, `verifier` in `~/.agents/agents/`).
- **Wiring**: Claude Code loads `~/.claude/agents/*.md` natively; Codex CLI loads `~/.codex/agents/*.toml` natively; `agy` reads `~/.agents/agents/<role>.md` and registers via `define_subagent` (`EnableWriteTools: true` only when `verifier` needs temp test scripts).
- **Anti-Loop**: Verify once after the final edit; converge review in one pass on `blocker:` items (list `suggestion:`/`nit:` without looping); derive changed paths from `git diff --name-only`.
- **Resourcefulness**: Read relevant code and exhaust tools before asking.

## Session Performance & Friction

- Run scoped checks while iterating and the full build/suite once after the final edit; batch independent reads and edits.
- Never poll background tasks; use `NotificationTimeoutSeconds` or `ci-watch --repo <owner/repo> --pr <pr> --state-file /tmp/ci-watch-<slug>.json --json` (or `--target <owner/repo>#<pr1> --target <owner/repo>#<pr2>` for multi-PR) instead of blind `gh run watch`.
- Keep one repository or vertical slice per session (or `/compact` between slices).
- In unattended, container, or swarm runs, log harness/env/credential/hook problems via `report-friction --category <cat> --summary "<msg>"` (`~/.agents/logs/harness-friction.jsonl`).
- Verify frontend/Tailwind changes with visual diffs/screenshots, DOM tests, and accessibility checks.
