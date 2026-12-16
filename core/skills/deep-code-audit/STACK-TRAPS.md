# Stack Traps and Security Handoff Matrix

Load this companion when a diff touches Rust, Go, TypeScript/React, Python, Shell, or GitHub Actions CI. Use it to catch concrete runtime traps — never style preferences.

## 1. Rust Traps

- **Panic on untrusted or runtime input**: `.unwrap()`, `.expect()`, direct slice indexing `buf[i]`, or unchecked integer casts/arithmetic (`as usize`, `a - b` underflow in debug / wrap in release) on external, config, or IPC inputs.
- **Sync blocking inside async runtime**: Calling `std::fs::*`, `std::thread::sleep`, `Command::output()`, or heavy CPU loops directly on a Tokio worker without `spawn_blocking` stalls all co-scheduled tasks.
- **`std::sync::Mutex` across `.await`** or poisoned mutex `.lock().unwrap()` crashing healthy worker threads after an unrelated panic.
- **Silent truncation / lossy UTF-8**: `String::from_utf8_lossy` used on paths, keys, or protocol tokens; slicing UTF-8 strings by byte index (`&s[..n]`) panics on multi-byte characters.
- **`Drop` order and temp-file leaks**: Struct fields drop in declaration order; holding a lock or handle whose drop order depends on another field can deadlock or fail silently.
- **`unsafe` invariants**: Missing `// SAFETY:` justification, unaligned pointer casts, aliased `&mut`, or lifetime extension without proven backing storage.

## 2. Go Traps

- **Goroutine leaks**: Spawning goroutines that block forever on unbuffered channel sends/receives when the caller returns early on `ctx.Done()`. Always select on `ctx.Done()` or buffer with guaranteed drain.
- **Slice aliasing and append mutation**: Sub-slicing (`s[:n]`) shares the backing array; subsequent `append` silently overwrites caller data unless three-index slicing (`s[:n:n]`) or `slices.Clone` is used.
- **Unclosed `http.Response.Body` / `sql.Rows` / `time.Ticker`**: Skipping `defer resp.Body.Close()` (or calling `defer` inside a loop!) leaks TCP connections, file descriptors, and timers. Also drain `resp.Body` before close if connection reuse matters.
- **Error shadowing and swallowed errors**: `if err := ...; err != nil` shadowing outer `err`, ignoring `Close()` errors on writable files (which can lose buffered flush errors), or comparing errors with `==` instead of `errors.Is` / `errors.As`.
- **Nil interface trap**: Returning a typed `nil` pointer (`var p *MyErr = nil; return p`) as an `error` interface yields `err != nil`.
- **Data races on shared maps/structs**: Concurrent map read/write crashes the Go runtime (`fatal error: concurrent map writes`). Verify with `go test -race`.

## 3. TypeScript and React Traps

- **Stale closures and missing/broken `useEffect` cleanup**: Async fetches inside `useEffect` without `AbortController` or cancellation flag race and overwrite newer state when props/routes change fast.
- **Unstable effect/memo dependencies**: Inline object/array literals or non-memoized callbacks in dependency arrays trigger infinite re-render or refetch loops.
- **Type-safety bypasses**: `as any`, `as unknown as T`, non-null assertions (`x!`), or unvalidated `JSON.parse(...) as MyType` turning runtime API/storage drift into `TypeError: Cannot read properties of undefined`.
- **Unhandled Promise rejections**: Floating promises (`asyncFn()` without `await` or `.catch()`) or `Promise.all` failing silently when partial failure semantics need `Promise.allSettled`.
- **Mutation of React state / props**: In-place `.sort()`, `.push()`, or nested object mutation prevents re-renders or corrupts shared cache objects.

## 4. Python Traps

- **Mutable default arguments**: `def fn(items=[]):` or `cfg={}` shares state across every call. Require `None` sentinel or `field(default_factory=list)`.
- **Late-binding closures in loops**: `[lambda: i for i in range(5)]` captures the loop variable by reference; bind explicitly `lambda i=i: i`.
- **Bare `except:` or broad `except Exception: pass`**: Swallows `KeyboardInterrupt`, `SystemExit`, or real programming bugs (`AttributeError`, `KeyError`) and masks data corruption.
- **Encoding and newline assumptions**: Opening text files without `encoding="utf-8"` fails on non-UTF-8 locales; using `yaml.load` without `SafeLoader` is a security handoff.
- **Subprocess hazards**: `shell=True` with interpolated args (also security handoff), missing `timeout=` on subprocess calls (hangs CI/workers forever), or reading `stdout`/`stderr` pipes manually causing deadlocks instead of `subprocess.run(..., capture_output=True)`.

## 5. Shell and GitHub Actions CI Traps

- **Missing strict mode**: Bash scripts missing `set -euo pipefail` continue running after failed commands or expand unset variables into destructive paths (`rm -rf "$DIR/"`).
- **Unquoted expansions and word splitting**: `$VAR`, `$(cmd)`, or unquoted globs break on spaces/metacharacters and cause glob expansion bugs.
- **Subshell exit-status loss**: `local out="$(failing_cmd)"` masks the exit code of `failing_cmd` (`local` returns `0`). Split declaration and assignment: `local out; out="$(failing_cmd)"`.
- **GitHub Actions workflow traps**:
  - Untrusted expression interpolation (`${{ github.event.pull_request.title }}`) directly inside `run:` shell blocks (mandatory handoff to `security-audit`!).
  - Missing `permissions:` block (defaults to overly broad `GITHUB_TOKEN`), missing `concurrency:` cancel-in-progress on PR workflows, or unpinned third-party actions.
  - `pull_request_target` checking out untrusted PR head code (mandatory handoff to `security-audit`!).

## 6. Mandatory Handoff Matrix to `security-audit`

Do **not** treat security/trust-boundary defects as ordinary code quality findings. When a diff touches any row below, record a `status: "security_handoff"` unit in `coverage-ledger.json` with `reason: "Handoff to security-audit: <surface>"` and invoke the `security-audit` skill:

| Trigger Surface in Diff | Why Hand Off to `security-audit` |
| --- | --- |
| AuthN / AuthZ, JWT/OIDC, RBAC, session cookies, tenant checks | Requires principal/boundary threat modeling and bypass verification |
| Secrets, API keys, OpenBao/Vault, TLS/mTLS, SPIFFE/SVID, WireGuard keys | Requires secret-lifecycle, key-material, and identity-attestation audit |
| Cryptography, hashing, signing, RNG, certificate validation | Requires cryptographic primitive and downgrade-resistance analysis |
| Untrusted input reaching SQL, shell/exec, templates, HTML/DOM, deserializers, file paths | Requires source-to-sink injection/traversal exploitation verification |
| CI `pull_request_target`, runner permissions, supply-chain scripts, artifact signing | Requires release-authority and privilege-escalation audit |
| Browser CORS/CSP/postMessage, sandbox boundaries, IPC privilege escalation | Requires cross-origin and isolation boundary verification |
