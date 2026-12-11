---
trigger: model_decision
description: "RTK (Rust Token Killer) CLI proxy usage, verification, and token-savings analytics commands."
---

# RTK - Rust Token Killer

**Usage**: Token-optimized CLI proxy (60-90% savings on dev operations).

## Antigravity & Manual Shell Rules

In Antigravity (`agy`), RTK compresses output when you prefix shell commands with `rtk` (when `rtk` is on `PATH`):

- Prefix verbose dev/VCS/test commands: `rtk git status`, `rtk git diff`, `rtk git log`, `rtk gh pr list/view/checks`, `rtk cargo test`, `rtk go test`, `rtk ruff check`, `rtk pytest`, `rtk ls`.
- **Never** wrap commands whose exact or machine-parsed output is required (such as `--json`, `| jq`, `--porcelain`, or `git diff --name-only`).
- Use `rtk proxy <cmd>` when full unfiltered output is needed for debugging.

## Meta Commands (always use rtk directly)

```bash
rtk gain              # Show token savings analytics
rtk gain --history    # Show command usage history with savings
rtk discover          # Analyze CLI history for missed opportunities
rtk proxy <cmd>       # Execute raw command without filtering (for debugging)
```

## Installation Verification

```bash
rtk --version         # Should show: rtk X.Y.Z
rtk gain              # Should work (not "command not found")
which rtk             # Verify correct binary
```

Note: If `rtk gain` fails, you may have `reachingforthejack/rtk` (Rust Type Kit) installed instead.
