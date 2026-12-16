# Coverage-Led Cross-Vendor Hunting

## Phase 2 Objective

Assign `planned` ledger units to isolated, read-only hunters that inspect the changed code **and its surrounding invariants**, then return strictly structured JSON candidate findings.

## Cross-Vendor Model Diversity

When multiple model vendors are available (for example, code authored with Claude hunted by Codex/Gemini, or vice versa), assign hunters on a **different vendor** from the author model. Same-vendor review shares training blind spots, rationalization patterns, and style bias. Record the hunter model/vendor in `run-metadata.json` when available.

If only one vendor is available, enforce strict context isolation: hunters start with a clean context window containing only the prompt contract below — never the author's reasoning transcript.

## Assignment Discipline

1. Before launching a hunter, the parent marks its assigned ledger units `status: "in_progress"` and sets `owner_agent` to a canonical lowercase agent ID (`^[a-z0-9][a-z0-9_-]{0,63}$`, e.g., `hunter-concurrency`).
2. Group closely related units in the same subsystem onto one hunter only when they share files or invariants; never combine unrelated subsystems into one giant prompt.
3. Priority order when budget limits hunter count:
   - Core state, concurrency, and persistence mutations
   - Public wire, RPC, schema, and CLI contracts
   - Error handling, retries, and lifecycle shutdown paths
   - Build, packaging, and CI workflow changes
4. Hunters are **strictly read-only**: they never edit repository files, `coverage-ledger.json`, `findings.json`, or `AUDIT-REPORT.md`.

## Mandatory Hunter Prompt Structure

Provide every hunter with these items in exact order:

1. **Role & Read-Only Boundary**: Hunt concrete engineering invariant violations in your assigned `unit_id`(s). Do not edit any files. Return **exactly one JSON object** with no surrounding prose.
2. **Diff Context**: `base_ref`, `head_ref`, the assigned `unit_id`(s), their exact `files`, and the PR's stated goal (one sentence — treated as an unverified claim, not truth).
3. **Selected Companion Guides (Verbatim or Referenced)**: Include the exact checklists from the unit's `companions` (`CONCURRENCY-AND-STATE.md`, `CONTRACTS-AND-WIRE.md`, `STACK-TRAPS.md`).
4. **Hunting Method**:
   - Read the full changed files and immediate callers/callees — never inspect diff hunks in isolation.
   - Trace concrete execution paths: entry point -> state/data transform -> lock/await/IO boundary -> failure or corruption point.
   - Check sad paths: empty/zero/max values, partial failure, retry/duplicate delivery, cancellation mid-await, concurrent mutation, mixed versions during rolling upgrade/rollback.
   - Compare sibling code paths for invariant parity (e.g., if `create` validates or acquires locks in order `A -> B`, check `update`, `delete`, and `batch`).
   - If you discover a security/trust-boundary defect (auth bypass, secret leak, injection, mTLS/SPIFFE), do not fabricate an engineering finding: report it in `security_handoffs` so the parent routes it to `security-audit`.
   - Stop chasing a branch once the invariant is proven intact. Return `"candidates": []` when clean — zero findings is a valid outcome.
5. **Candidate Gate**:
   - Every candidate MUST have a real repository-relative `file` and positive `line` number, an ordered `trigger_chain`, a stated `violated_invariant`, a `concrete_failure_mode`, and a `minimal_fix`.
   - Do **not** assign `severity`, `label`, or `verdict` — the independent Phase 3 verifier decides those.
   - Do **not** file style nits, formatting complaints, or hypothetical "what if a future caller passes null" guesses when current callers and types prevent it.
   - Derive a stable `fingerprint` from root cause and symbol (pattern `^[A-Za-z0-9][A-Za-z0-9._:/@+-]{2,127}$`, e.g., `worker/queue::lock-inversion-submit-cancel`). Never embed line numbers, wave numbers, or agent IDs in `fingerprint`.

## Structured Hunter Output Contract

Hunters MUST return exactly one JSON object and no surrounding prose:

```json
{
  "hunter_agent": "hunter-concurrency",
  "units": [
    {
      "unit_id": "worker::concurrency-state",
      "disposition": "finding",
      "reviewed_files": ["src/worker.rs", "src/queue.rs"],
      "candidate_fingerprints": ["worker/queue::lock-inversion-submit-cancel"],
      "blocker_reason": null
    }
  ],
  "candidates": [
    {
      "fingerprint": "worker/queue::lock-inversion-submit-cancel",
      "unit_id": "worker::concurrency-state",
      "title": "Lock order inversion between submit_job and cancel_job deadlocks worker pool",
      "location": {
        "file": "src/worker.rs",
        "line": 142,
        "symbol": "WorkerPool::cancel_job"
      },
      "trigger_chain": [
        "Caller invokes WorkerPool::submit_job which acquires queue_lock then state_lock (src/worker.rs:88-95)",
        "Concurrent caller invokes WorkerPool::cancel_job which acquires state_lock then queue_lock (src/worker.rs:138-145)",
        "Both tasks block forever under concurrent submit + cancel traffic"
      ],
      "violated_invariant": "Global lock hierarchy requires queue_lock to always be acquired before state_lock.",
      "concrete_failure_mode": "Worker pool deadlocks permanently when cancellation overlaps submission, stalling all subsequent jobs.",
      "minimal_fix": "Acquire queue_lock before state_lock in WorkerPool::cancel_job, or release state_lock before calling queue.remove()."
    }
  ],
  "security_handoffs": [],
  "uncovered_surfaces": []
}
```

## Parent Handling of Hunter Output

1. Reject prose-wrapped or schema-invalid JSON without hand-repairing claims. Re-run once if budget permits; otherwise mark the affected unit `status: "blocked"` with reason `"malformed_hunter_output"`.
2. Deduplicate candidates across hunters by `fingerprint`. If two hunters found the same root cause under different fingerprints, consolidate under one canonical fingerprint and link all affected `unit_id` values.
3. For any `security_handoffs` entry, seed a `security_handoff` ledger unit citing `security-audit`.
4. For any `uncovered_surfaces` entry outside assigned units, seed a new `planned` unit (run in wave 2 if budget allows, or mark `deferred` with explicit reason).
5. Never promote a hunter candidate directly to `findings.json` — every unique candidate MUST pass through Phase 3 independent falsification.
