# Rusty Sando

Rusty Sando reads confirmed Ethereum mainnet activity and replays recorded transactions locally. It reports failed transactions, token transfers, swaps, new pools, gaps and changes to canonical history. The executable has two modes. It has no pending-order handler, wallet, signing keys, relay or transaction submission path. Huff and Solidity are local compatibility tests.

## Reproduce a report

Install Rust through rustup. The repository pins Rust and Cargo 1.101.0, rustfmt and Clippy. From the repository root, run

```sh
cd bot
cargo fetch --locked
cargo run --offline --locked -- replay
cargo run --offline --locked -- replay ../fixtures/revert.json
cargo test --offline --locked --workspace
```

The first report identifies block 17,401,879, transaction index 10 by its hash, one log and 106,534 gas. The second reports a verified revert with 83,616 gas. Both use local data. A mismatch exits unsuccessfully and produces no comparison on stdout.

## Monitor confirmed blocks

Use a chain-1 endpoint that provides the safe and finalized tags, full block receipts by hash and logs by block hash. For a local check, install the [pinned tools](contract/README.md) and start `anvil --chain-id 1 --accounts 0 --block-time 1`. Then run in `bot/`

```sh
cargo build --release --locked
RPC_URL=http://127.0.0.1:8545 STATE_DIR=../state target/release/rusty-sando monitor --once
```

Omit `--once` to follow the chain. Start with a separate empty state directory for each feed. Read the durable reports in `state/reports.json`. Stdout shows progress and stderr carries JSON health and error records. No .env file is loaded automatically.

## Project guide

- [CLI, inputs and limitations](bot/README.md)
- [Local contract tests and artifact verification](contract/README.md)
- [Operations, packaging and rollback](docs/operations.md)
- [Original test inventory](docs/baseline.md) and [fixture provenance](fixtures/manifest.json)
- [Dependency review](docs/dependencies.md) and [release evidence](docs/evidence.md)

**Release status** is on hold for the [24-hour trial](docs/evidence.md#wall-time-trial). Review [hosted CI](https://github.com/dmaric2/rusty-sando/actions/workflows/ci.yaml), the [time-limited advisory decisions](docs/dependencies.md#advisory-decisions) and the [trial evidence](docs/evidence.md) before promotion. No build is published automatically. See [the changelog](CHANGELOG.md) for the breaking changes from the original project.

[MIT license](LICENSE)
