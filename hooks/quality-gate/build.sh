#!/usr/bin/env bash
set -euo pipefail

DIR="$(cd "$(dirname "$0")" && pwd)"
cargo build --release --manifest-path "$DIR/Cargo.toml"

mkdir -p "$DIR/../bin" "$HOME/.agents/bin"
cp "$DIR/target/release/quality-gate" "$DIR/../bin/quality-gate"
cp "$DIR/target/release/quality-gate" "$HOME/.agents/bin/quality-gate"
chmod +x "$DIR/../bin/quality-gate" "$HOME/.agents/bin/quality-gate"
