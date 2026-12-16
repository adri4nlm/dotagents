# Reconnaissance and Coverage Ledger Seeding

## Phase 1 Objective

Build a complete, source-grounded map of what changed, which invariants are at risk, and which companion guides apply — then seed `coverage-ledger.json` deterministically before launching any hunter.

## Step 1: Derive Changed Files Deterministically

Never derive scope from PR descriptions, commit titles, or memory. Run read-only Git commands against the target repository:

```bash
git -C <target> rev-parse --short HEAD
git -C <target> diff --name-only origin/<base>...HEAD
git -C <target> diff --stat origin/<base>...HEAD
git -C <target> log --oneline origin/<base>...HEAD
```

For an uncommitted local review (when explicitly requested), inspect `git status --porcelain` and `git diff --name-only HEAD` and record `head_ref: "WORKTREE"` in `run-metadata.json`.

Check for untracked or generated files (lockfiles, protobuf stubs, snapshots). Generated files stay in `changed_files` and are explicitly assigned a ledger unit (`out_of_scope` with reason `"generated artifact verified against source schema"`, or in-scope if hand-edited). Never silently drop a changed file from the ledger.

## Step 2: Classify Risk Surfaces and Select Companions

Group changed files by subsystem and risk class, reading immediate callers and sibling implementations (not just diff hunks):

| `risk_class` | Trigger Signals | Companion Guide |
| --- | --- | --- |
| `concurrency-state` | Mutex/RwLock, atomics, channels, `tokio::select!`, goroutines, GPUI `Entity`/`Model` updates, caches, retries, state machines | [CONCURRENCY-AND-STATE.md](CONCURRENCY-AND-STATE.md) |
| `contracts-wire` | `.proto`, ConnectRPC/gRPC, OpenAPI, `serde`, JSON DTOs, DB migrations, CLI flags, env vars, config structs | [CONTRACTS-AND-WIRE.md](CONTRACTS-AND-WIRE.md) |
| `error-lifecycle` | Error mapping, panic/unwrap paths, resource cleanup, shutdown hooks, cancellation, timeout handling | [STACK-TRAPS.md](STACK-TRAPS.md) |
| `data-persistence` | File writes, atomic rename, SQL/SQLite queries, WAL/fsync, serialization, cache invalidation | [CONCURRENCY-AND-STATE.md](CONCURRENCY-AND-STATE.md) |
| `stack-runtime` | Language-specific traps (Rust lifetimes/FFI, Go slices/defer, React effects, Python mutables, Shell quoting) | [STACK-TRAPS.md](STACK-TRAPS.md) |
| `build-ci` | `.github/workflows/`, `Dockerfile`, `Makefile`, `Cargo.toml`, `package.json`, `pyproject.toml`, shell scripts | [STACK-TRAPS.md](STACK-TRAPS.md) |
| `scope-hygiene` | Always included once per full audit for Phase 4 diff minimality and commit hygiene | [SCOPE-AND-SLOP.md](SCOPE-AND-SLOP.md) |
| `security-handoff` | Auth/authz, JWT/OIDC, trust boundaries, secrets/OpenBao, mTLS/SPIFFE, crypto, exec/SQL/template sinks | `security-audit` skill |

Do not select a companion merely because a language appears in the repo; select it because the diff touches a surface with that risk class.

## Step 3: Apply the Strict Budget Gate

Before writing unit assignments or launching hunters:

1. Count planned in-scope hunter units from the seeded ledger.
2. Calculate mandatory reserves:
   - Scope-Prune critic: `1` slot (mandatory in all profiles).
   - Falsification verifiers: `max(1, ceil(0.30 * remaining_after_critic))` or `1-2` per expected candidate.
   - Final coverage critic (`deep` profile only): `1` slot.
3. Verify `budget >= recon_used + hunter_units + mandatory_reserves`.
4. If the budget is insufficient:
   - Prefer coarsening to `quick` or tightening scope (with user approval) over skipping falsification or scope-pruning.
   - Mark unreached planned units `status: "deferred"` with `reason: "budget_cannot_reserve_critics_and_validation"`.
   - If the budget cannot even cover reconnaissance + mandatory reserves, launch zero hunters and record `run_status: "incomplete"`.

## Step 4: Write `run-metadata.json` and `coverage-ledger.json`

The parent alone writes `<output-dir>/run-metadata.json`:

```json
{
  "schema_version": 1,
  "run_id": "2026-12-16-pr-42",
  "repo": "owner/repo",
  "target": "/abs/path/to/repo",
  "base_ref": "origin/main",
  "head_ref": "a1b2c3d",
  "profile": "standard",
  "budget": 10,
  "agents_used": 1,
  "reserved_critic_slots": 1,
  "reserved_verifier_slots": 3,
  "selected_companions": ["CONCURRENCY-AND-STATE.md", "SCOPE-AND-SLOP.md", "STACK-TRAPS.md"],
  "run_status": "in_progress"
}
```

Then seed `<output-dir>/coverage-ledger.json` sorted lexicographically by `unit_id`:

```json
{
  "schema_version": 1,
  "base_ref": "origin/main",
  "head_ref": "a1b2c3d",
  "profile": "standard",
  "changed_files": ["src/worker.rs", "proto/v1/task.proto"],
  "units": [
    {
      "unit_id": "worker::concurrency-state",
      "subsystem": "worker",
      "risk_class": "concurrency-state",
      "files": ["src/worker.rs"],
      "companions": ["CONCURRENCY-AND-STATE.md", "STACK-TRAPS.md"],
      "status": "planned",
      "owner_agent": null,
      "finding_fingerprints": [],
      "reason": null
    },
    {
      "unit_id": "proto::contracts-wire",
      "subsystem": "proto",
      "risk_class": "contracts-wire",
      "files": ["proto/v1/task.proto"],
      "companions": ["CONTRACTS-AND-WIRE.md"],
      "status": "planned",
      "owner_agent": null,
      "finding_fingerprints": [],
      "reason": null
    }
  ]
}
```

### Ledger Status Transitions

| Status | `owner_agent` | `finding_fingerprints` | `reason` | Blocks `GO`? |
| --- | --- | --- | --- | --- |
| `planned` | `null` | empty | `null` | Yes |
| `in_progress` | canonical ID | empty | `null` | Yes |
| `covered` | canonical ID | empty (or only rejected) | `null` | No |
| `finding` | canonical ID | `>= 1` confirmed or `needs_validation` | `null` | Depends on finding severity |
| `blocked` | canonical ID or `null` | empty | non-empty | Yes |
| `deferred` | `null` | empty | non-empty | Yes |
| `out_of_scope` | `null` | empty | non-empty | No |
| `security_handoff` | canonical ID or `null` | empty | non-empty (must cite `security-audit`) | No (tracked separately in `security-audit`) |

### Unit Naming Rules

- Canonical `unit_id` matches `^[a-z0-9][a-z0-9._:/-]{0,127}$` (lowercase, no spaces, no line numbers, no wave numbers).
- Format: `<subsystem>::<risk_class>` (or `<subsystem>/<module>::<risk_class>::<lifecycle>` in `deep` profile).
- Every file in `changed_files` MUST appear in at least one unit's `files` array.
- Duplicate `unit_id` entries are a hard validation error.
