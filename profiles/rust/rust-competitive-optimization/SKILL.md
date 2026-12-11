---
name: rust-competitive-optimization
description: Optimize Rust competitive-programming solutions for correctness and speed with a measure-first workflow. Use when a Rust solver is already working or close to working and Codex needs to profile hotspots, rank optimization candidates, avoid false bottlenecks, validate aggressive performance changes, or push for leaderboard-grade runtimes on judges such as Kattis.
---

# Rust Competitive Optimization

Use this skill to optimize a Rust contest solution without guessing. Treat the solver as a system with three separate concerns: parsing, per-item preprocessing, and the core algorithm. Measure first, then change one thing at a time, validate hard, and keep only changes that move the true bottleneck.

## Workflow

1. Confirm correctness before optimizing.
2. Build a release binary and keep one fixed benchmark input for repeated comparison.
3. Identify the real hotspot with phase timing or tightly controlled A/B benchmarks.
4. Rank candidates by benefit-to-risk, not by how clever they look.
5. Change one hypothesis at a time.
6. Revalidate against a reference or randomized differential tests after every aggressive change.
7. Keep the faster version only if the gain is repeatable.

## Core Lessons

- Measure early. The visually complex part of the code is often not the runtime bottleneck.
- Separate CPU time from process-launch noise. For micro-optimizations, prefer measurements that isolate the solver rather than external subprocess overhead.
- Assume parsing and lightweight per-item work can dominate once the algorithm is decent.
- Treat the input path as part of the algorithm in contest code.
- Optimize in narrow slices. If three things change at once, the result is hard to trust.
- Correctness regressions are normal during aggressive optimization. Reduce them to a concrete counterexample, fix only the broken assumption, and keep the valid speedups.
- Expect diminishing returns. Once a region stops moving the benchmark, stop touching it.

## Triage Order

Use this ranking when deciding where to spend time.

1. Parser and tokenization.
2. Per-row or per-item preprocessing done for every record.
3. Branch-heavy classification logic executed on every item.
4. Memory layout in genuinely hot loops.
5. Core DP or solver logic only if measurements still show it matters.

Do not keep optimizing the most sophisticated code path if timings say it is cheap.

## Measurement Rules

- Use a fixed large input for repeatability.
- Measure at least 5 runs for local shell timing and compare the stable range, not the single best run.
- Prefer user CPU time for solver comparisons.
- When the judge publishes its exact `rustc` invocation, measure with that command, not only with `cargo --release`. Differences in edition, codegen path, and flags can matter.
- If local launch overhead is large, instrument phases inside the binary temporarily.
- Remove profiling code once the decision is made.
- Keep a reference implementation or differential test harness available while changing hot code.

## Phase-Splitting Checklist

When the hotspot is unclear, split timing into these phases.

- `stdin_read`: time spent reading the whole input buffer.
- `parse_only`: parse integers and discard.
- `top4_only` or equivalent per-item preprocessing.
- `classify_only`: parse plus per-item classification without the full solver.
- `solve_only`: core DP or algorithm after preprocessing.

If `parse_only` is already most of the cost, stop tuning the solver and focus on the scanner.

## Aggressive Optimization Checklist

Before applying `unsafe` or problem-specific parsing assumptions, verify these items.

- The input format guarantees the assumption.
- The benchmark shows this code path is still hot.
- The optimized path is isolated to one small region.
- There is a strong correctness harness ready.
- The change can be reverted independently.

After the change, check these items.

- Release build still passes.
- Differential tests still pass.
- The fixed benchmark improves consistently.
- No unsupported assumption was introduced accidentally.

## Typical High-Value Moves

- Remove intermediate vectors and process rows inline.
- Fuse parse plus preprocessing plus classification into one pass.
- Replace general parsing with a specialized fast path only when the input format guarantees it.
- Avoid copying query or dictionary strings if the full input buffer is already resident; prefer borrowed slices or offsets into the input when lifetimes allow it.
- Reduce repeated allocations and repeated sorting when value ranges are small.
- Replace repeated recomputation in a hot loop with precomputed tables only if that loop is actually hot.
- Use contiguous state layouts when the benchmark says the solver loop still matters.
- Do not preprocess groups, lengths, or subgraphs that are never referenced by actual queries.
- If many queries share the same source, consider one BFS from that source and reuse the parent tree instead of rerunning shortest paths independently.

## Red Flags

Stop and reassess if any of these happen.

- The benchmark improvement is smaller than run-to-run noise.
- A micro-optimization makes the code much riskier without moving CPU time.
- The optimization depends on an unstated input assumption.
- Time is being spent on DP tables or fancy logic while parsing still dominates.
- A local benchmark improves but the judge still reports no gain.

## Rust-Specific Guidance

- Always benchmark `--release`.
- Treat `unsafe` as a scalpel. Keep it in one small block with explicit invariants.
- Prefer `#[inline(always)]` only on truly hot tiny helpers.
- Reuse fixed-size scalars or arrays in hot paths when they reduce overhead.
- Validate any scanner specialization against values outside the expected “common” range unless the statement forbids them.
- Compare build profiles empirically. `lto`, `codegen-units`, and similar flags are not automatically wins on every machine or judge.
- Re-check syntax against the judge's edition and compiler command before submitting; features accepted by a local Cargo project may fail under an older edition or a raw `rustc` invocation.

## Judge Push Checklist

Before submitting an aggressively optimized version, confirm all of the following.

- The code still matches a trusted reference on randomized tests.
- The measured hotspot actually moved.
- The final binary has no temporary instrumentation.
- The fastest local version is also the one with the strongest correctness evidence.
- Any remaining risky assumption is backed by the problem statement.
