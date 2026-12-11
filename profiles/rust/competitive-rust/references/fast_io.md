# Fast I/O in Rust for Competitive Programming

Use this `Scanner` implementation to minimize overhead when reading large inputs (e.g., $10^5$ to $10^6$ integers).

```rust
use std::io::{self, Read};

struct Scanner {
    input: Vec<u8>,
    index: usize,
}

impl Scanner {
    fn new(mut reader: impl Read) -> Self {
        let mut input = Vec::new();
        let _ = reader.read_to_end(&mut input);
        Self { input, index: 0 }
    }

    fn next<T: std::str::FromStr>(&mut self) -> Option<T> {
        while self.index < self.input.len() && self.input[self.index].is_ascii_whitespace() {
            self.index += 1;
        }

        if self.index >= self.input.len() {
            return None;
        }

        let start = self.index;
        while self.index < self.input.len() && !self.input[self.index].is_ascii_whitespace() {
            self.index += 1;
        }

        std::str::from_utf8(&self.input[start..self.index])
            .ok()?
            .parse()
            .ok()
    }

    // Faster version for direct integer parsing
    fn next_i32(&mut self) -> Option<i32> {
        while self.index < self.input.len() && !self.input[self.index].is_ascii_digit() && self.input[self.index] != b'-' {
            self.index += 1;
        }
        if self.index >= self.input.len() { return None; }

        let neg = if self.input[self.index] == b'-' {
            self.index += 1;
            true
        } else {
            false
        };

        let mut res = 0;
        while self.index < self.input.len() && self.input[self.index].is_ascii_digit() {
            res = res * 10 + (self.input[self.index] - b'0') as i32;
            self.index += 1;
        }
        Some(if neg { -res } else { res })
    }
}
```

## Usage
Initialize with `io::stdin().lock()`.
```rust
let stdin = io::stdin();
let mut sc = Scanner::new(stdin.lock());
let n: i32 = sc.next_i32().unwrap();
```
