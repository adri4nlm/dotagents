# Independent Falsification, Deterministic Validation, and Reporting

## Phase 3: Independent Falsification Verifier

Every unique candidate from Phase 2 goes to a **fresh verifier** that did **not** hunt it (`verifier_agent != hunter_agent`). The verifier's mandate is **falsification**: try to **disprove** the candidate using real repository source, type guarantees, caller analysis, and bounded local tests.

### Verifier Rules

- **Strict isolation**: Pass only the candidate JSON, its linked unit files, and relevant companion checklists. Never pass another verifier's opinion or the author's PR justification.
- **Read-only against target**: Do not modify tracked repository files. If running a bounded reproduction test (`cargo test`, `go test -race`, `pytest`, `vitest`), run offline against existing tests or in an isolated scratch copy under `<output-dir>/scratch/<verifier-id>/`.
- **Falsification checklist**:
  1. Read `location.file` around `location.line` and every hop in `trigger_chain`. Verify symbols, line numbers, types, and control flow exist as claimed.
  2. Search for preventing guards: mutex wrappers, single-threaded executors, compile-time ownership/borrowing, validation middleware, exhaustive enum matches, or caller preconditions that make the trigger chain impossible.
  3. Test the smallest bounded local reproduction when static proof alone is ambiguous (e.g., race detector, serialization round-trip, edge-case unit test).
  4. Decide one of three verdicts:
     - **`confirmed`**: Falsification failed. Trigger chain is reachable, invariant is broken, and failure mode is concrete. Assign exact severity and label:
       - `P0` -> `label: "blocker"` — data loss, silent corruption, crash/panic on valid input, deadlock, breaking wire contract on live clients.
       - `P1` -> `label: "blocker"` — incorrect core behavior, broken invariant under realistic concurrency/error paths, severe performance regression.
       - `P2` -> `label: "suggestion"` — localized maintainability issue, fragile error handling, missing edge-case safeguard with low blast radius.
       - `P3` -> `label: "nit"` — minor clarity or idiomatic improvement. Never blocks merge.
     - **`needs_validation`**: Source path is real and not disproved, but a decisive runtime/environment fact (external service behavior, kernel/OS limit, production config, unavailable toolchain) prevents settling it locally. **MUST NOT include `severity` or `label`.** Must include exact `missing_fact` and `validation_plan`.
     - **`rejected`**: Disproved by source, types, caller preconditions, or tests — or the claimed impact is speculative/unreachable. **MUST NOT include `severity` or `label`.** Must include exact `rejection_reason`.

### Verifier Output Contract

Return **exactly one JSON object** matching the chosen verdict branch in [report-schema.json](report-schema.json), with no surrounding prose:

```json
{
  "fingerprint": "worker/queue::lock-inversion-submit-cancel",
  "unit_id": "worker::concurrency-state",
  "verdict": "confirmed",
  "severity": "P0",
  "label": "blocker",
  "title": "Lock order inversion between submit_job and cancel_job deadlocks worker pool",
  "location": {
    "file": "src/worker.rs",
    "line": 142,
    "symbol": "WorkerPool::cancel_job"
  },
  "trigger_chain": [
    "WorkerPool::submit_job locks queue_lock then state_lock (src/worker.rs:88-95)",
    "WorkerPool::cancel_job locks state_lock then queue_lock (src/worker.rs:138-145)",
    "Concurrent submit + cancel tasks deadlock permanently"
  ],
  "violated_invariant": "Global lock hierarchy requires queue_lock before state_lock.",
  "concrete_failure_mode": "Permanent deadlock of all worker pool operations under concurrent submit/cancel.",
  "verification_evidence": "Verified src/worker.rs:88-95 and 138-145; both locks are tokio::sync::Mutex acquired across concurrent RPC handlers with no outer coordinator lock.",
  "minimal_fix": "Acquire queue_lock before state_lock in WorkerPool::cancel_job.",
  "hunter_agent": "hunter-concurrency",
  "verifier_agent": "verifier-01"
}
```

### Parent Ledger Reconciliation After Phase 3

- Write all finalized records (`confirmed`, `needs_validation`, `rejected`) to `<output-dir>/findings.json`, sorted by `fingerprint`.
- Update each unit in `coverage-ledger.json`:
  - If the unit has `>= 1` `confirmed` or `needs_validation` record -> set `status: "finding"` and list those fingerprints in `finding_fingerprints`.
  - If all candidates on the unit were `rejected` (or none were filed) -> set `status: "covered"` and `finding_fingerprints: []`.
- In `deep` profile, run an additional fresh verification pass on every `confirmed` and `needs_validation` record to double-check citations, severity calibration, and remediation accuracy before Phase 5.

## Phase 5: Deterministic Validation

After writing `coverage-ledger.json`, `findings.json`, `prune-list.json` (from Phase 4 [SCOPE-AND-SLOP.md](SCOPE-AND-SLOP.md)), and `AUDIT-REPORT.md`, run the zero-dependency validator:

```bash
python3 <skill-dir>/scripts/validate-audit.py <output-dir>
```

The validator enforces every hard invariant:

1. Valid JSON structure matching `report-schema.json` for all three JSON files.
2. Every file in `coverage-ledger.json` `changed_files` is mapped to at least one unit; no duplicate `unit_id`s.
3. No duplicate `fingerprint`s in `findings.json`; every `finding.unit_id` exists in `coverage-ledger.json` (zero orphan references).
4. `verifier_agent != hunter_agent` on every finding (enforced independence).
5. Exact severity/label mapping on `confirmed` (`P0`/`P1` -> `blocker`, `P2` -> `suggestion`, `P3` -> `nit`); **zero** `severity` or `label` on `needs_validation` and `rejected`.
6. Unique `item_id`s and valid actions (`PRUNE`, `SQUASH`, `KEEP`) in `prune-list.json`; `ai_attribution_leak` cannot be `KEEP`.
7. Complete accounting of in-scope ledger units (no `planned`, `in_progress`, `blocked`, or `deferred` units unless `--allow-incomplete` is passed — and `--allow-incomplete` still forbids `GO`).
8. Exact deterministic verdict in `AUDIT-REPORT.md`:
   - `NO-GO`: `>= 1` confirmed `P0`/`P1` `blocker` (or incomplete in-scope units)
   - `PRUNE_FIRST`: `0` confirmed blockers and `>= 1` `PRUNE` item
   - `GO`: `0` confirmed blockers, `0` `PRUNE` items, and all in-scope units accounted for
9. Exact JSON <-> `AUDIT-REPORT.md` agreement on all summary counts, all `confirmed` fingerprints, all `needs_validation` fingerprints (with zero severity tags), and all `PRUNE` `item_id`s.

Fix any structural or consistency error and re-run `validate-audit.py` until exit code is `0`.

## Phase 6: Single-Pass Convergence Report

Write `<output-dir>/AUDIT-REPORT.md` strictly from validated JSON using this required structure:

```markdown
# Deep Code Audit Report

- **Verdict:** `GO | PRUNE_FIRST | NO-GO`
- **Profile:** `quick | standard | deep`
- **Refs:** `<base_ref>...<head_ref>`
- **Confirmed Blockers (P0/P1):** `<count>`
- **Confirmed Suggestions/Nits (P2/P3):** `<count>`
- **Needs Validation:** `<count>`
- **Prune Items:** `<count>`
- **Squash Items:** `<count>`

## Confirmed Blockers (`P0`/`P1`)

### [P0] blocker: <Title> (`<fingerprint>`)

- **Unit:** `<unit_id>`
- **Location:** `path/to/file.ext:line` (`symbol`)
- **Trigger Chain:** ...
- **Violated Invariant:** ...
- **Concrete Failure Mode:** ...
- **Verification Evidence:** ...
- **Minimal Fix:** ...

## Scope-Prune Actions (`PRUNE` / `SQUASH`)

- **`<item_id>` (`PRUNE` | `category`)**: `path/to/file.ext` — rationale and recommended change.

## Needs Validation (No Severity)

- **`<fingerprint>` (`<unit_id>`)**: `path/to/file.ext:line` — **Missing fact:** ... **Validation plan:** ...

## Non-Blocking Suggestions and Nits (`P2`/`P3`)

- **[P2] suggestion (`<fingerprint>`)**: `path/to/file.ext:line` — concise note and fix.

## Coverage and Security Handoffs

- Summary of covered, finding, out-of-scope, and `security_handoff` units from `coverage-ledger.json`.
```

### Single-Pass Convergence Rule

- Only **confirmed `P0`/`P1` `blocker` findings** and **`PRUNE` items** trigger remediation.
- Execute **one** focused fix pass addressing those items only.
- After the fix pass, re-verify **only the fix diff** (confirm each blocker and prune item is resolved and no new invariant was broken).
- Never loop on `P2`/`P3` `suggestion`/`nit` items or re-audit untouched files.
