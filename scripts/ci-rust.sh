#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/../bot"
test -f crates/artemis-core/tests/main.rs
test -f crates/strategy/tests/main.rs
test -f sando-bin/tests/cli.rs
mkdir -p target/evidence
rustc --version | tee target/evidence/compiler.txt
cargo metadata --offline --locked --no-deps --format-version 1 |
  jq -e '(.packages | length == 3) and all(.packages[]; .edition == "2024" and .rust_version == "1.101")'
cargo fmt --all -- --check
cargo check --offline --locked --workspace --all-targets
cargo clippy --offline --locked --workspace --all-targets -- -D warnings
for feature in default minimal all; do
  flags=()
  case $feature in
    minimal) flags=(--no-default-features);;
    all) flags=(--all-features);;
  esac
  output="target/evidence/tests-$feature.log"
  cargo test --offline --workspace --locked "${flags[@]}" | tee "$output"
  for required in lag_marks_gap_and_close_exits historical_replay_is_order_independent bad_modes_and_secrets_fail_closed; do
    grep -Fq "test $required ... ok" "$output"
  done
done
cargo build --offline --workspace --release --locked
cargo tree --offline --locked --workspace -e normal,build --duplicates >target/evidence/duplicates.txt
cargo tree --offline --locked --workspace -e features >target/evidence/features.txt
cargo tree --offline --locked --workspace -e normal,build >target/evidence/release.txt
if grep -E 'ethers(-flashbots)? |alloy-signer-local |foundry-evm |cfmms |git\+' target/evidence/{features,release}.txt; then
  exit 1
fi
jq -er '.replays[]' ../fixtures/manifest.json | while read -r fixture; do
  target/release/rusty-sando replay "../fixtures/$fixture"
done | tee target/evidence/replays.jsonl
grep -q '"outcome":"revert"' target/evidence/replays.jsonl
../scripts/recovery.py target/release/rusty-sando | tee target/evidence/recovery.json
