# Codex CLI Operational Rules

| Rule | Directive |
| --- | --- |
| Delete | For untracked files, use `mv <file> ~/.Trash/` instead of `rm` without confirmation (tracked files are protected by `git`) |
| Commit | Only commit when the user explicitly requests it; edit approval is never commit approval |
| Attribution | Never add AI/agent/model names, `Co-Authored-By:` AI trailers, or "Generated with Codex" footers to commit messages, PR titles, PR descriptions, or branch names unless explicitly requested |
| Scope | Do not extend authorization scope beyond what was requested |
| Format & Lint | Codex does not attach `quality-gate` to `~/.codex/hooks.json` (to avoid invalidating per-index `[hooks.state]` trust hashes); run `ruff`, `gofmt`, `rumdl`, `jq`, and `bash -n` explicitly before finishing edits |
| Subagents | Use the native `~/.codex/agents/reviewer.toml` (read-only) and `~/.codex/agents/verifier.toml` personas for opt-in final review and verification |
