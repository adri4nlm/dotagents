# CLAUDE.md

@~/.agents/AGENTS.md
@~/.agents/rules/SOUL.md
@~/.agents/rules/simplified_technical_english.md

## Claude Code Operational Rules

| Rule | Directive |
| --- | --- |
| Delete | For untracked files, use `mv <file> ~/.Trash/` instead of `rm` without confirmation (tracked files are protected by `git`) |
| Commit | Only commit when the user explicitly requests it; edit approval is never commit approval |
| Scope | Do not extend authorization scope beyond what was requested |
