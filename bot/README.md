# Rust CLI

The Rust 2024 workspace uses resolver 3. `artemis-core` owns the Alloy reader, verified block types and supervised notifications. `strategy` decodes logs, manages the report snapshot and runs REVM. `rusty-sando` validates the CLI and environment, starts workers and reports health.

## Replay

From this directory, run `cargo run --locked -- replay [FILE]`, replacing the optional argument with a path. With no argument, the CLI reads `REPLAY_FILE` or uses the bundled [transfer](../fixtures/transfer.json). Replay opens one regular file of up to 2 MiB on one blocking worker. There are no network reads. Input and output use JSON.

Schema 1 supports recorded Ethereum mainnet calls during Shanghai, blocks 17,034,870 through 19,426,586. It checks both block height and the [mainnet fork timestamps](https://github.com/ethereum/go-ethereum/blob/v1.15.11/params/config.go#L56-L57). Supported transactions are legacy calls with an explicit chain ID and type 2 calls with an empty access list. The header gas limit must be at most 30 million. Creation, other transaction kinds and other forks remain unsupported.

A record contains a header, the transaction with hash and index, prestate at that exact index, a projected receipt and expected post-transaction balances. See [the manifest](../fixtures/manifest.json). For non-first transactions the trace includes earlier changes in the block. The beneficiary balance at the parent block is intentionally different in the negative test.

- Header timestamps are Unix seconds. Fees are wei per gas and balances are wei. RPC quantities use hex. Addresses and hashes have fixed widths. Reports use exact decimal strings for token amounts and wei.
- A null account means known absence. Missing accounts, code, slots and ancestor hashes cannot be read as zero. A known zero slot must appear in storage. All code comes from the trace. Every replay gets a fresh journal.
- Output distinguishes success, revert and halt. Verification compares status, gas, ordered log payloads and the listed balances. Exit zero means the comparison passed, including a recorded revert. Unsupported, incomplete and inconsistent records exit nonzero. The input is trusted historical evidence. This format does not independently authenticate a transaction signature, block header or state proof.

## Monitor

`cargo run --release --locked -- monitor` continuously checks the endpoint. Add `--once` for one bounded interval. A partial interval commits only its verified prefix and exits nonzero. Repeat using the same state directory to catch up.

The only HTTP requests are `eth_chainId`, `eth_getBlockByNumber`, `eth_getBlockReceipts` and `eth_getLogs`. Optional WebSocket `eth_subscribe` notifications for `newHeads` only wake the reader. Each pass checks the chain, the finalized anchor and the safe height over HTTP. All other block reads specify a number. The receipt and log reads use the same block hash. A missing method or null result never falls back to latest.

The first run begins at the current finalized block. Reports cover the retained window. Every entry combines chain ID, block hash, transaction hash and log index to identify an observation. The catalog is rebuilt from factory events in that window. Older cfmms checkpoints are left untouched. To start over, use a fresh directory and keep the original snapshot for review.

Each successful interval prints JSON with the verified `tip`, the provider's `safe` height and counts of `added` and `orphaned` reports. The `unknown_logs` and `malformed_logs` counts cover only the added reports. A repeated idle check returns zero counts. The snapshot retains malformed observations with their log positions and counts unsupported signatures or layouts separately. Reorganizations can replace older observations, so use the canonical snapshot when computing totals.

## Environment schema 1

Use [the example](.env.example) as an export list. Monitor accepts HTTPS, or HTTP on localhost, 127.0.0.1 or ::1. An optional WebSocket URL must use the same host and WSS, with WS permitted on loopback. URLs with user information or fragments are rejected. The HTTP client disables redirects and automatic proxy use. No webhook or key variables are consumed.

| Name | Default | Scope or range |
| --- | --- | --- |
| REPLAY_FILE | embedded transfer | Replay only, explicit path takes precedence |
| RPC_URL | required | Monitor only |
| HEADS_URL | unset | Continuous monitor only |
| CHAIN_ID | 1 | Ethereum mainnet or chain-1 test server |
| STATE_DIR | state | Dedicated local directory, one writer |
| TIMEOUT_MS | 10000 | 50–60000 per HTTP request or subscription startup |
| RETRIES | 2 | 0–3 additional HTTP attempts |
| POLL_SECS | 12 | 1–300 |
| FRESHNESS_SECS | 1800 | 1–86400, measured from the confirmed block timestamp |
| BATCH | 8 | 1–64 new blocks per interval, capped by RETENTION |
| RETENTION | 96 | 2–256 reports, must accommodate the unfinalized suffix and anchor |

## Checks

From the repository root, after `(cd bot && cargo fetch --locked)`, run `scripts/offline.sh scripts/ci-rust.sh`. This Linux wrapper uses a network namespace with only loopback. It requires iproute2, util-linux and user namespaces. The checks use jq and Python 3.11 or newer. The default tests require no server. [The pinned Anvil check](../scripts/anvil.sh) runs separately after a release build.
