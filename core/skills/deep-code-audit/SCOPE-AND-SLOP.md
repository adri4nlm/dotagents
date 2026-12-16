# Scope-Prune and AI-Slop Critic

## Phase 4 Objective

Run an independent, read-only critic over the full diff (`git diff origin/<base>...HEAD`) and commit history (`git log origin/<base>...HEAD`) to hunt out-of-scope edits, AI-generated bloat, mock-only test theater, noisy commits, and AI-attribution leaks.

Every full audit MUST run Phase 4 and emit `prune-list.json`. One or more `PRUNE` items prevent a `GO` verdict (`PRUNE_FIRST` when 0 confirmed blockers exist).

## 1. Strict Diff-Minimality Discipline

Enforce strict diff-minimality on every changed file and hunk:

- **One hunk, one justification**: Every added, modified, or deleted hunk MUST trace directly to the stated task, issue, or bug fix.
- **Zero drive-by refactors**: Revert unrelated renames, import re-sorting, formatting sweeps in untouched files, docstring rewrites, or "while I'm here" cleanups.
- **Zero unrelated dependency or lockfile churn**: Flag version bumps, unused packages, or lockfile diffs not required by the change.
- **OSS & critical PR bar**: Upstream maintainers reject bloated diffs faster than subtle bugs. If a hunk can be removed without changing the feature or fix, mark it `PRUNE`.

## 2. Speculative Abstractions and Dead Code

- **One-caller helpers / premature interfaces**: Traits, interfaces, factories, registries, or generic wrappers created for a single concrete implementation with no second caller in the diff.
- **Unused parameters, flags, and config knobs**: Feature flags, env vars, options, or fallback branches added "just in case" that no caller uses or tests.
- **Dead code and orphaned files**: Unreferenced functions, unreachable error variants, commented-out blocks, leftover scratch fixtures, or debug print statements.
- **Duplicate logic**: Re-implementing an existing helper already present in the repository instead of reusing it.

## 3. Robotic Comments and AI-Slop Tells

- **Narration comments**: Comments that restate the next line of code verbatim (`// Increment counter`, `# Return the result`, `// Initialize the client`). Mark `PRUNE` when noisy across the diff.
- **Defensive over-explanation**: Multi-paragraph comments justifying obvious code, or change-log narration inside source files (`// Updated to fix bug #123 by ...`, `// NOTE: previously this did X`).
- **Sycophantic or hollow docstrings**: Generic boilerplate docstrings with zero contract information (`"""Process data and return result."""`).
- **Unnecessary try/catch or defensive fallbacks**: Catching broad exceptions just to log and return dummy defaults, hiding real failures and adding dead branches.

## 4. Test-vs-Mock Honesty

Audit every new or modified test for **mock-only false confidence**:

- **Testing the mock, not the unit**: Assertions that only verify mock call counts or mocked return values while bypassing the real parsing, serialization, state transition, or SQL/filesystem behavior.
- **Tautological assertions**: `assert result is not None`, `assertTrue(True)`, or snapshotting buggy output without asserting the actual invariant.
- **Missing sad-path regression**: A bugfix PR whose test only exercises the happy path and would still pass with the fix reverted.
- **Disabled or weakened assertions**: Skipped tests (`@pytest.mark.skip`, `#[ignore]`, `it.skip`), widened tolerances, or deleted assertions disguised as "test cleanup" -> `PRUNE` (or escalate to Phase 2/3 if masking a real bug).

## 5. Commit-History Hygiene and Zero AI Attribution

Inspect `git log --format=fuller origin/<base>...HEAD`:

- **Noisy commits (`SQUASH`)**: WIP commits, `"fix lint"`, `"oops"`, `"address review"`, or revert-and-reapply churn that should be squashed into clean logical commits (unless repository policy always squash-merges and PR title/body are clean).
- **AI-attribution leaks (`PRUNE`)**: ANY mention of AI/agent/model names, `Co-Authored-By:` AI trailers, AI `Signed-off-by:` lines, or `"Generated with Claude / Codex / Gemini / Antigravity / OpenCode"` footers in:
  - Commit messages
  - PR title or PR description
  - Branch name
  - Source comments or test fixtures (unless explicitly requested by the user or testing an attribution filter)
  - An `ai_attribution_leak` MUST always have `action: "PRUNE"` (never `KEEP`).

## Structured Critic Output Contract (`prune-list.json`)

The Phase 4 critic returns a JSON array (which the parent validates and writes to `<output-dir>/prune-list.json`):

```json
[
  {
    "item_id": "prune-001",
    "action": "PRUNE",
    "category": "out_of_scope_edit",
    "location": {
      "file": "src/formatter.rs",
      "lines": "14-59"
    },
    "rationale": "Reformats unrelated helper functions outside the task scope.",
    "recommended_change": "Revert all hunks in src/formatter.rs."
  },
  {
    "item_id": "prune-002",
    "action": "SQUASH",
    "category": "noisy_commit",
    "location": {
      "file": "git-history",
      "commit": "a1b2c3d"
    },
    "rationale": "Three fixup commits ('fix clippy', 'typo', 'wip') clutter PR history.",
    "recommended_change": "Squash fixup commits into the primary feature commit before merge."
  },
  {
    "item_id": "prune-003",
    "action": "KEEP",
    "category": "justified_change",
    "location": {
      "file": "src/queue.rs",
      "lines": "80-112"
    },
    "rationale": "Directly enforces lock ordering required by the fix; zero dead branches.",
    "recommended_change": null
  }
]
```

### Action Decision Rules

- **`PRUNE`**: Must be removed, reverted, or stripped before merge. Forces verdict to `PRUNE_FIRST` (if 0 blockers) or adds to `NO-GO` remediation list.
- **`SQUASH`**: History cleanup before merge (or confirm squash-merge on PR). Advisory unless repo requires linear clean commits; does not alone block `GO`.
- **`KEEP`**: Explicitly audited borderline change confirmed necessary; recorded to prevent reviewers re-debating it.
