---
name: deep-code-audit
description: Use when auditing critical pull requests, core architecture, concurrency or state invariants, wire and schema contracts, open-source contributions, or AI-generated diff bloat and scope discipline. Runs as guidance by default; run the full six-phase workflow only for explicit deep audits, high-stakes PR gates, or requested audit report artifacts.
---

# Deep Code Audit

Sister engineering-audit skill to `security-audit`. Find concrete invariant violations, concurrency/state bugs, wire-contract regressions, and out-of-scope AI bloat — then give owners a deterministic `GO` | `PRUNE_FIRST` | `NO-GO` verdict backed by source traces, independent falsification, and the smallest fix.

A candidate without a reachable trigger chain, violated invariant, and concrete failure mode is not a confirmed finding. Trust-boundary, auth/authz, secrets, cryptography, and mTLS/SPIFFE defects belong to `security-audit`.

## Operating Modes

This skill runs as **guidance by default**. Loading it does not authorize file creation or a full multi-agent run.

- **Guidance mode (default)**: For architecture questions, targeted code reviews, concurrency/contract checklists, or scope sanity checks, apply only the relevant companion guides directly in the current context. Do not create an output directory or write audit JSON/report artifacts.
- **Full audit mode**: Activate only when the user explicitly requests a deep code audit, a critical production PR or OSS gate, or audit report artifacts. Run all six phases in order and enforce write isolation, budget reservation, independent falsification, and `scripts/validate-audit.py`.

If the request could mean either mode, ask one focused question before creating files or spawning agents.

## Run Profiles and Strict Budget Gate

Select a profile during setup and record it in `run-metadata.json` (`profile`, `budget`):

- **`quick`**: Bounded pass for focused critical PRs or fast re-runs. Coarsen ledger units to `subsystem::risk_class`, run one diff-scoped hunter wave, one Scope-Prune critic pass, and one fresh falsification verifier per candidate.
- **`standard` (default)**: Full six-phase workflow with cross-vendor hunters (when available), fresh falsification verifier per candidate, Scope-Prune critic, deterministic validation, and single-pass convergence report.
- **`deep`**: High-stakes core engine, release, or OSS contributions. Split ledger units per changed module and lifecycle/state mode, run coverage-critic follow-up waves to a clean pass, separate candidate falsification from final record verification, and give unchanged high-risk neighbor paths a second independent pass.

### Strict Budget Gate

When a `budget` (maximum total agent invocations across all phases) is set or proposed for a large diff, apply this gate **before launching any hunter**:

1. Count reconnaissance calls, every hunter wave, the mandatory Scope-Prune critic, and falsification verifiers against the same total budget.
2. **Reserve critics and verifiers first**: lock at least `1` Scope-Prune critic slot plus verifier reserve (`>= 1` slot, or `30%` of the remaining balance after critic reservation — roughly `1-2` agents per expected candidate). For `deep` runs, also reserve `1` final coverage-critic slot.
3. Never launch hunters using reserved critic or verifier slots.
4. If the budget cannot fund reconnaissance plus mandatory reserves, launch **zero** agents, set `run_status: "incomplete"` with `incomplete_reason: "budget_cannot_fund_reserves"`, and ask for a narrower scope, coarser profile, or higher budget.
5. If an unexpectedly large candidate set exhausts the validation reserve, stop hunting, validate candidates in sorted fingerprint order while budget permits, set `run_status: "incomplete"` (`incomplete_reason: "validation_budget_exhausted"`), and keep unvalidated candidates out of `findings.json`. Never exceed a user-set budget silently or emit `GO` on an incomplete run.

## Write Isolation

The **parent** is the sole writer of shared audit artifacts under `<output-dir>` (default outside the target repo: `~/deep-code-audit/<repo-name>/run-<N>`; use an in-repo path only when explicitly requested and verified gitignored):

- `run-metadata.json` — `run_id`, `repo`, `base_ref`, `head_ref`, `profile`, `budget`, `run_status`, `selected_companions`
- `coverage-ledger.json` — deterministic in-scope units derived from `git diff --name-only origin/<base>...HEAD`
- `findings.json` — independently falsified `confirmed`, `needs_validation`, and `rejected` records
- `prune-list.json` — Scope-Prune critic `PRUNE` / `SQUASH` / `KEEP` items
- `AUDIT-REPORT.md` — final report derived strictly from the validated JSON files

**Strict agent boundaries:**

- Hunters, the Scope-Prune critic, and falsification verifiers are **strictly read-only against target source**. They never edit target files or shared audit artifacts.
- Each delegated agent returns one structured JSON payload to the parent.
- Bounded local verification commands (unit tests, `cargo check`, `go test -race`, `tsc --noEmit`, `pytest`) must run offline without mutating tracked repository files or contacting external services. If local execution requires writes, run inside a disposable copy under `<output-dir>/scratch/<agent-id>/`.

## Six-Phase Full Audit Workflow

Follow all six phases in order:

1. **Reconnaissance & Deterministic Ledger Seeding** ([RECONNAISSANCE.md](RECONNAISSANCE.md))
   - Derive the exact changed file list from `git diff --name-only origin/<base>...HEAD` (never from memory or PR descriptions).
   - Map affected subsystems, invariants, sibling callers, and companion guides.
   - Write `run-metadata.json` and seed `coverage-ledger.json`.
2. **Coverage-Led Cross-Vendor Hunting** ([HUNTING.md](HUNTING.md))
   - Assign ledger units to isolated read-only hunters. Prefer a **different model vendor** from the code author when available to break shared blind spots.
   - Hunters return structured JSON candidates only (`fingerprint`, `unit_id`, `location`, `trigger_chain`, `violated_invariant`, `concrete_failure_mode`, `minimal_fix`).
3. **Independent Falsification Verification** ([VALIDATION-AND-REPORTING.md](VALIDATION-AND-REPORTING.md))
   - Deduplicate candidates by `fingerprint` and send each unique candidate to a **fresh verifier** (`verifier_agent != hunter_agent`) whose job is to **disprove** it against actual source and bounded local tests.
   - Outcomes:
     - `confirmed`: falsification failed; concrete failure mode holds. Receives exact severity/label mapping (`P0`/`P1` -> `blocker`, `P2` -> `suggestion`, `P3` -> `nit`).
     - `needs_validation`: source-grounded claim blocked by a missing runtime/environment fact. **Zero severity and zero label.**
     - `rejected`: disproved by source, invariants, or tests. Retained for audit trail; never reported as a finding.
4. **Scope-Prune & AI-Slop Critic** ([SCOPE-AND-SLOP.md](SCOPE-AND-SLOP.md))
   - Run an independent read-only critic over the full diff and commit history to hunt out-of-scope edits, speculative abstractions, dead code, robotic comments, mock-only test theater, noisy commits, and AI-attribution leaks.
   - Parent writes `prune-list.json` (`PRUNE`, `SQUASH`, `KEEP`).
5. **Deterministic Validation** (`scripts/validate-audit.py`)
   - Run `python3 <skill-dir>/scripts/validate-audit.py <output-dir>`.
   - Enforces JSON schema compliance (`report-schema.json`), unique fingerprints, valid `coverage-ledger.json` linkage, `verifier_agent != hunter_agent`, zero severity on `needs_validation`/`rejected`, complete accounting of in-scope units, and exact JSON <-> `AUDIT-REPORT.md` verdict and count agreement.
   - Verdict rules:
     - **`NO-GO`**: `>= 1` confirmed `P0`/`P1` `blocker` finding (or incomplete in-scope ledger coverage).
     - **`PRUNE_FIRST`**: `0` confirmed blockers and `>= 1` `PRUNE` item in `prune-list.json`.
     - **`GO`**: `0` confirmed blockers, `0` `PRUNE` items, and every in-scope ledger unit accounted for.
6. **Single-Pass Convergence Report** ([VALIDATION-AND-REPORTING.md](VALIDATION-AND-REPORTING.md))
   - Emit `AUDIT-REPORT.md` from validated JSON.
   - Only confirmed `P0`/`P1` `blocker` findings and `PRUNE` items trigger **one fix pass**. Re-verify **only the fix diff**. List `P2`/`P3` `suggestion`/`nit` items without looping.

## Companion Routing

Select only companions triggered by actual diff surfaces:

| Diff Surface | Load Companion |
| --- | --- |
| Locks, atomics, async/Tokio, GPUI views, queues, persistence, retries | [CONCURRENCY-AND-STATE.md](CONCURRENCY-AND-STATE.md) |
| Protobuf, ConnectRPC, OpenAPI, JSON/serde schemas, CLI flags, env vars, migrations | [CONTRACTS-AND-WIRE.md](CONTRACTS-AND-WIRE.md) |
| Every full audit (mandatory Phase 4), OSS PRs, large AI-assisted diffs | [SCOPE-AND-SLOP.md](SCOPE-AND-SLOP.md) |
| Rust, Go, TypeScript/React, Python, Shell, GitHub Actions CI | [STACK-TRAPS.md](STACK-TRAPS.md) |
| Auth/authz, trust boundaries, secrets, OpenBao, mTLS/SPIFFE, crypto, untrusted sinks | **Handoff to `security-audit`** (`status: "security_handoff"` in ledger) |

## 10 Hard Anti-Patterns

1. **Style nits as blockers**: Never assign `P0`/`P1` or `blocker` to formatting, naming, or preference comments.
2. **Unreachable speculative claims**: Never file a candidate without a real caller-to-failure `trigger_chain` grounded in current source.
3. **Severity on `needs_validation`**: Never attach `P0`-`P3` severity or `blocker`/`suggestion`/`nit` labels to `needs_validation` or `rejected` records.
4. **Prose-only hunter dumps**: Never accept unstructured prose from hunters or verifiers; discard malformed outputs instead of guessing.
5. **AI-slop praise and trust-on-prose**: Never open with filler praise or trust PR descriptions over `git diff --name-only origin/<base>...HEAD`.
6. **Skipping `security-audit` handoff**: Never absorb auth, trust-boundary, secrets, mTLS/SPIFFE, or crypto reviews into a generic code audit; record a `security_handoff` unit and invoke `security-audit`.
7. **Breaking write isolation**: Never let hunters, critics, or verifiers edit target source or shared audit artifacts.
8. **Starving reserves**: Never spend reserved Scope-Prune critic or falsification verifier slots on extra hunters.
9. **JSON/report drift**: Never ship `AUDIT-REPORT.md` whose verdict, counts, or fingerprints disagree with `findings.json`, `prune-list.json`, and `coverage-ledger.json`.
10. **Infinite polish loops**: Never re-audit the whole repo or loop on `P2`/`P3` suggestions/nits; converge in one fix pass on `blocker` + `PRUNE` items and re-verify only the fix diff.

## Quick Reference

```bash
# Validate a completed audit output directory (strict deterministic checks)
python3 core/skills/deep-code-audit/scripts/validate-audit.py <output-dir>

# Validate an explicitly incomplete budget-exhausted run (still forbids GO verdict)
python3 core/skills/deep-code-audit/scripts/validate-audit.py --allow-incomplete <output-dir>

# Run the validator self-test suite
python3 core/skills/deep-code-audit/scripts/test_validate_audit.py -v
```
