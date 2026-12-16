# Concurrency, Async Lifecycle, and State Persistence

Load this companion when a diff touches locks, atomics, channels, async tasks, UI entity leases, caches, retries, or file/database state writes.

## 1. Lock Ordering and Contention

- **Hierarchy violation (deadlock)**: Map every multi-lock path across the changed module and its siblings (`create`, `update`, `delete`, `cancel`, `shutdown`). If path A acquires `L1 -> L2` and path B acquires `L2 -> L1`, file a `P0` deadlock candidate.
- **Blocking across `.await`**: Holding `std::sync::Mutex` or `parking_lot::Mutex` across an `.await` point starves Tokio worker threads or deadlocks single-threaded runtimes. Flag whenever a sync guard lives across an await boundary.
- **Lock held during external I/O or callbacks**: Invoking user callbacks, event listeners, or network/disk I/O while holding a mutex invites re-entrant deadlock and tail-latency collapse. Snapshot minimal state, drop the lock, then execute I/O or callbacks.
- **Read-upgrade races (`RwLock`)**: Dropping a read lock and re-acquiring a write lock without re-checking the precondition creates TOCTOU bugs. Re-validate state under the write lock.

## 2. Tokio and Async Cancellation Safety

- **`tokio::select!` branch cancellation**: Dropping an in-flight future when another branch resolves can discard buffered bytes, half-read frames, or acquired permits.
  - Unsafe inside `select!`: `AsyncReadExt::read_exact`, `AsyncWriteExt::write_all`, multi-step DB transactions, custom futures with internal progress state.
  - Safe inside `select!`: `mpsc::Receiver::recv`, `broadcast::Receiver::recv`, `tokio::time::sleep`, `TcpListener::accept`, or pre-pinned `&mut fut` reused across loop iterations.
- **Dropped `JoinHandle` / fire-and-forget tasks**: Detached `tokio::spawn` tasks lose panic visibility, leak resources on shutdown, and outlive request context. Check for structured shutdown (`CancellationToken`, `JoinSet`, or bounded channel drain).
- **Unbounded channels and queues**: `mpsc::unbounded_channel()` or growing `VecDeque` fed by external/network producers leads to OOM under backpressure. Verify bounded capacity and explicit drop/backpressure behavior.

## 3. GPUI Double-Lease and Re-Entrancy

- **Double mutable borrow (`Entity::update` / `cx.update_entity`)**: Calling `entity.update(cx, |state, cx| ...)` while the same `Entity` is already borrowed mutably higher in the call stack panics at runtime (`RefCell` / lease panic).
  - Common trigger: inside `update`, emitting `cx.emit(Event)` whose synchronous subscriber calls `entity.update(cx, ...)` or `entity.read(cx)` on the same entity.
  - Fix pattern: collect data or defer follow-up work via `cx.defer(...)` / `cx.spawn(...)` after the active lease ends.
- **Stale `WeakEntity` / dropped view tasks**: Async tasks spawned from views (`cx.spawn`) that ignore `WeakEntity::upgrade` failures or mutate view state after unmount cause silent state drift or panics. Verify cancellation (`Task` handle stored on view) and clean `None` handling.
- **Recursive `cx.notify()` loops**: Calling `cx.notify()` unconditionally inside `render` or layout-triggered callbacks causes infinite redraw loops and 100% CPU burn.

## 4. Atomic Persistence and Crash Recovery

- **Non-atomic config/state writes**: Writing directly with `fs::write` / `open(path, "w")` truncates the target file first; a crash or `SIGKILL` mid-write leaves a zero-byte or half-written corrupt file.
  - Required pattern: write to a sibling temp file in the **same directory** (`tempfile::NamedTempFile::new_in(parent)` / `mkstemp` in `path.parent`), flush + `sync_all()` (for durable state), preserve mode/permissions, then atomic `rename`/`os.replace` (and directory fsync when durability across power loss is required).
- **Cross-filesystem rename (`EXDEV`)**: Creating temp files in `/tmp` and renaming into `$HOME` or `/var` fails with `EXDEV` across mount boundaries. Temp file MUST live in the destination directory.
- **Partial multi-file or DB+filesystem updates**: Updating a file on disk without matching DB transaction status (or vice versa) leaves orphan blobs or dangling pointers on crash. Verify write-ahead ordering and cleanup/reconciliation on startup.
- **Read-modify-write without locking or CAS**: Two concurrent processes reading JSON/TOML/SQLite state, modifying in memory, and writing back silently clobber each other's updates. Check for file locks (`flock`), SQLite `BEGIN IMMEDIATE`, or version/ETag compare-and-swap.

## 5. Race Conditions and Idempotency

- **Check-then-act races**: `if !path.exists() { create(path) }`, `if map.get(k).is_none() { map.insert(k, v) }`, or checking DB balance before decrementing outside a transaction/atomic op. Require `O_CREAT | O_EXCL`, `entry().or_insert()`, or atomic SQL `UPDATE ... WHERE`.
- **Non-idempotent retries and duplicate delivery**: Network retries, webhook redeliveries, queue visibility timeouts, and page refreshes replay the same request. Verify idempotency keys, unique DB constraints, or state-machine guards (`status == Pending -> Running`) so replays do not duplicate side effects or corrupt counters.
- **Clock and timer assumptions**: Using wall-clock `SystemTime::now()` / `time.Now()` (without monotonic component) for elapsed timeouts or lease expiry breaks on NTP jumps or suspend/resume. Require monotonic clocks (`Instant::now()`, `time.monotonic()`).
- **Shutdown race**: Accepting new work after shutdown starts, or dropping in-flight acks before workers flush. Trace the exact ordering: stop intake -> signal cancellation -> drain/timeout -> flush state -> close resources.
