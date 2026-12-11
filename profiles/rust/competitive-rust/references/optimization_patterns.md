# High Performance Patterns in Rust

## 1. Zero-Allocation Scoring
Avoid `Vec` allocation in loops. Use a fixed-size array and in-place sorting for "top K" problems.

```rust
fn get_top_four(all_scores: &mut [i32]) -> (i32, i32, usize) {
    // Sort in place to avoid Vec::new()
    all_scores.sort_unstable_by(|a, b| b.cmp(a));
    let n = all_scores.len().min(4);
    let top_four = &all_scores[..n];
    let sum = top_four.iter().sum::<i32>();
    let min_val = if n == 4 { top_four[3] } else { 0 };
    (sum, min_val, n)
}
```

## 2. Dynamic Programming Optimizations
- **Prefix Sums for Ranges**: Pre-calculate point sums to compute group averages or scores in $O(1)$.
- **State Pruning**: Limit DP `used` space based on total possible points (e.g., if only 30 ranks give points, only up to 30 people can get those specific points).
- **Two-Phase DP**: Track both a "best" count and a "minimal" cost (like people skipped) in a single state object/pair.

```rust
#[derive(Clone, Copy, Debug)]
struct State {
    count: i32,
    skip: i32,
}

impl State {
    fn better_than(&self, other: &State) -> bool {
        self.count > other.count || (self.count == other.count && self.skip < other.skip)
    }
}
```

## 3. Pre-Categorization
Group inputs by "requirements" to simplify DP transitions.
- `always_satisfied`: $O(1)$ addition to final answer.
- `needs_fixed_cost`: $O(1)$ addition if capacity exists.
- `hard`: Sorted and used in DP transitions.
