---
name: competitive-rust
description: High-performance Rust patterns and boilerplate for competitive programming (Kattis, Codeforces, LeetCode). Use when solving problems with tight time limits (1s) and large inputs (10^5+), or when optimizing Rust code for maximum throughput.
---

# Competitive Rust

Maximize performance and minimize latency in Rust for competitive programming and performance-critical tasks.

## Workflows

### 1. Project Initialization
When starting a new problem:
- Copy the optimized profile from [Cargo.toml](assets/Cargo.toml).
- Use `Scanner` from [fast_io.md](references/fast_io.md) for I/O.

### 2. Optimization Phase
If the solution is too slow:
- **Zero-Allocation**: Switch from `Vec` to fixed arrays or reusable slices. See [optimization_patterns.md](references/optimization_patterns.md).
- **DP Pruning**: Check if the state space can be reduced based on problem constraints (e.g., total point sums).
- **Categorization**: Group data to avoid complex DP transitions.

## Capabilities

### High-Speed I/O
- `Scanner` with byte-level parsing for `i32`, `u32`, and strings.
- Buffering entire input for $O(N)$ read performance.

### Memory Efficiency
- Patterns for in-place sorting and slice reuse.
- Avoiding heap allocations in hot loops.

### Advanced DP
- Prefix sum techniques for range-based point calculations.
- Multi-objective DP state management (count vs. cost).

## Example Triggers
- "Optimize this Rust code for Kattis."
- "Implement a fast scanner in Rust."
- "Solve this problem with a 1-second time limit in Rust."
- "My Rust DP is too slow, how can I prune it?"
