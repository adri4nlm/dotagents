# Wire, Schema, CLI, and Rollback Contracts

Load this companion when a diff touches `.proto` definitions, ConnectRPC/gRPC/HTTP handlers, JSON/`serde` models, database schemas, CLI flags, environment variables, or config files.

## 1. Protobuf and ConnectRPC Compatibility

- **Field number or wire-type reuse**: Never change a field's tag number, reuse a deleted tag number without `reserved`, or change incompatible wire types (e.g., `string` <-> `bytes` when UTF-8 invalid, `int32` <-> `sint32`, `fixed64` <-> `int64`, scalar <-> `message`).
- **Enum zero-value and unknown variants**:
  - Every proto3 enum MUST keep `0` as `*_UNSPECIFIED` so unset wire values do not masquerade as active modes (`ACTIVE`, `ALLOW`, `ADMIN`).
  - Clients and servers must handle unknown enum values gracefully without panicking on `unwrap()` / exhaustive switch traps.
- **ConnectRPC / ProtoJSON naming and presence**:
  - Renaming a proto field breaks JSON wire encoding (`json_name` / camelCase) even when binary field numbers stay identical.
  - Removing `optional` or changing a scalar to a wrapper/message breaks JSON nullability and generated Go/TS/Rust signatures.
  - Watch Protobuf v1 vs v2 / ConnectRPC v2 structural changes (such as required `parent` resource fields, streaming framing headers, and error code mappings).
- **Error code contract drift**: Changing `NOT_FOUND` to `INVALID_ARGUMENT` or `INTERNAL`, or changing HTTP status mappings, breaks caller retry logic (e.g., retrying `INVALID_ARGUMENT` or failing to retry `UNAVAILABLE`).

## 2. JSON and Serde Evolution

- **Missing `#[serde(default)]` on new fields**: Adding a required field to a deserialized Rust struct (config file, persisted state, API payload, IPC message) breaks reading existing files and older-client requests. Require `#[serde(default)]` (or `Option<T>`) for any newly added field unless a hard breaking version bump is explicitly intended.
- **`#[serde(deny_unknown_fields)]` rollback trap**: Adding `deny_unknown_fields` on a struct read by older binaries during a rolling deploy or rollback causes crashes when a newer binary writes a new field and an older binary reads it back.
- **Tagged enum and rename drift**: Changing `#[serde(tag = "...")]`, `#[serde(rename_all = "...")]`, or variant names without `#[serde(alias = "...")]` silently breaks persisted JSON/TOML/YAML state.
- **Precision and type coercion**:
  - 64-bit integers (`i64`/`u64`) serialized as raw JSON numbers lose precision above `2^53 - 1` in JavaScript/TypeScript clients; encode IDs/counters as strings when crossing JS boundaries.
  - Go `omitempty` drops legitimate zero values (`0`, `false`, `""`) when pointers/wrappers are omitted; verify distinction between "unset" and "explicit zero".
  - Python `dataclass`/Pydantic defaults: verify `None` vs omitted field semantics on `PATCH` endpoints (do not overwrite existing fields with `None` when omitted).

## 3. CLI Flags, Exit Codes, and Environment Variables

- **Silent breaking changes in CLI surface**: Renaming/removing flags, changing short flags, flipping default boolean behavior, or altering `--json` stdout schema breaks scripts, hooks, and CI pipelines.
- **Stdout vs stderr contamination**: Machine-parsed commands (`--json`, `--porcelain`, `--name-only`) MUST keep logs, warnings, and progress banners strictly on `stderr`. A single `print(...)` to `stdout` corrupts downstream pipes.
- **Exit code contract**: Preserve documented exit codes (`0` success, `1` domain/validation failure, `2` usage/CLI error). Swallowing errors and returning `0` breaks CI gates silently.
- **Precedence invariants**: Verify deterministic precedence (typically CLI flag > env var > repo config > global config > default). Check empty-string env vars (`FOO=""`) vs unset (`FOO` absent) — `os.environ.get("FOO") or default` behaves differently from `"FOO" in os.environ`.

## 4. Database and Rolling-Upgrade / Rollback Safety

Apply the **expand-and-contract** check to every schema, config, or wire change:

1. **N-1 compatibility (mixed fleet)**: During rolling deploy, old code (`vN`) runs alongside new code (`vN+1`) against the same database, queue, and disk state.
   - Can `vN` still read rows/messages/files written by `vN+1`?
   - Can `vN+1` read rows/messages/files written by `vN`?
2. **Dangerous single-step migrations**:
   - Dropping or renaming a column/table still queried by `vN`.
   - Adding a `NOT NULL` column without a default value or backfill.
   - Adding a `UNIQUE` index before deduplicating existing rows, or running a table-locking `ALTER TABLE` without `CONCURRENTLY` / online migration strategy.
3. **Rollback safety**: If `vN+1` must be rolled back 10 minutes after deploy, does `vN` crash on newly written schema fields, enum variants, or file formats? If rollback is irreversible, require an explicit warning and migration gate.
