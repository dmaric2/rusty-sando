# Operating the monitor

## Start and inspect

Build the [CLI](../bot/README.md) with `cargo build --offline --locked --release` in `bot/`. Use an endpoint restricted to the four HTTP read methods listed there. Set `RPC_URL` using your process supervisor. Use a private, persistent local filesystem for `STATE_DIR`. The process does not load .env files, contact webhooks or consume wallet files.

```sh
export STATE_DIR="$PWD/../state"
BATCH=64 target/release/rusty-sando monitor --once
jq '.state | {chain_id, finalized, tip: .reports[-1].block, pools: (.catalog.records | length)}' "$STATE_DIR/reports.json"
target/release/rusty-sando monitor
```

A fresh instance starts with the current finalized block and reads forward to the safe head. A restarting instance checks its stored finalized hash, walks back any orphaned suffix, fills missing heights and rechecks the tip. It verifies the ordered transaction hashes, receipts, log positions and payloads before writing. Reports in the current snapshot are authoritative. Re-read the snapshot after a reorg and invalidate observations from orphaned hashes. The rolling catalog covers canonical V2 and V3 factory creation events in retained reports. A swap signature alone does not establish a pool's identity.

Each snapshot contains a checksum and one schema-1 state object. The last report is the cursor. The service syncs a new file, hard-links the old snapshot to `reports.previous`, renames the new file and syncs the directory. Incomplete `reports.next` files are disposable. The writer lock prevents simultaneous monitors. Use a filesystem that supports hard links, file locking, atomic rename and directory sync.

## Health and failure response

JSON health records on stderr report process-local counters and a heartbeat. Use the latest sample. Alert separately on absent heartbeats, `ready=false` and an exited process. A healthy idle daemon stays live. Readiness requires a reconciled cursor, zero confirmed lag and a block timestamp younger than the freshness limit. A clock more than 12 seconds behind the block also prevents readiness. Allow for normal finalization latency when setting the limit.

| Signal | Operator response |
| --- | --- |
| Missing heartbeat or failed startup | Check exit diagnostics, directory ownership, free space and the endpoint. Startup errors are fatal. Restart using the same snapshot. |
| Stale or incomplete, increasing confirmed lag | Compare safe and finalized heights with an independent reader. Check system time and node sync. Keep the existing directory and let the reader backfill. A partial one-shot run exits nonzero. |
| Rising queue depth or gaps | Check consumer speed and disk latency. Notifications may coalesce. Reconciliation checks every missing height. |
| Retries or report failures | Check provider limits, receipt coverage and hash-pinned log support. Increase polling intervals or use a healthy read-only feed. Inspect the last good tip before resuming. |
| Wrong chain or conflicting finalized hash | Stop publication. Preserve both snapshots, compare hashes at the affected heights through independent nodes, investigate the endpoint and obtain operator review before restart. Never discard an anchor to bypass a conflict. |
| Reorg count or orphaned suffix | Refresh downstream data from the new canonical snapshot. Escalate if no retained common ancestor exists. |
| Incomplete or unsupported replay | Inspect the [schema and limits](../bot/README.md). Obtain the exact transaction trace and independent receipt. Keep failures out of successful comparisons. |
| Corrupt snapshot, disk or retention limit | Stop the writer, keep the state directory for inspection and restore a verified backup. Increase retention within limits if the safe-to-finalized distance exceeded the window. |

## Resource limits

An interval permits 512 HTTP attempts including retries. Each new height normally costs three reads plus interval and anchor checks. A retry sleeps 500, 1,000 or 2,000 milliseconds. The HTTP deadline defaults to 10 seconds per attempt. After startup, transient failures leave the cursor in place and the next notification retries reconciliation. Each cycle processes at most 64 blocks. The wakeup channel holds two items and the optional subscription holds eight. The number of in-flight reads is one. The service cancels outstanding reads on SIGINT or SIGTERM and allows five seconds for collector shutdown. Synchronous filesystem sync can delay signal handling.

Snapshot size is capped at 64 MiB per file. Allow 256 MiB of quota for three files and filesystem overhead. Use a dedicated volume. The application bounds saved data and request counts. The transport buffers whole RPC responses, so use a trusted provider with response limits and enforce process memory limits. Replay handles one regular file of up to 2 MiB at a time. See [measurements](evidence.md).

## Package for review

Use x86-64 Linux, Python 3.11+, binutils, musl-tools and rustup. The package builder verifies a dated CA bundle, requires a static executable and generates the image locally.

```sh
rustup target add x86_64-unknown-linux-musl
(cd bot && cargo fetch --locked)
mkdir -p .tools
curl -fsSL https://curl.se/ca/cacert-2026-12-03.pem -o .tools/ca-certificates.crt
candidate=$(scripts/offline.sh packaging/build.py)
scripts/offline.sh scripts/recovery.py "$candidate/rusty-sando"
cat "$candidate/release.json"
```

The versioned directory includes a standalone binary, an OCI archive, a CycloneDX inventory of Rust normal/build dependencies and the CA bundle, plus SHA-256 digests. The image starts with replay and uses UID and GID 65532. With umoci, bubblewrap and the pinned Anvil on PATH, run `packaging/smoke.sh "$candidate"` to unpack and exercise it. Add a previous package directory as a second argument to test rollback.

After review, load the OCI archive into a local image store and verify its manifest digest. [The Compose example](../packaging/compose.yaml) expects a reviewed local image in `MONITOR_IMAGE`, an HTTPS URL and an absolute state directory writable by 65532. It drops capabilities and makes the application filesystem read-only. Restrict outbound access to the configured endpoint and DNS at the host or cluster boundary. Optional WebSocket notifications need the same host. The Compose example sets a memory limit of 512 MiB. The operator supplies the disk quota and network policy.

## Upgrade and rollback

1. Stop the service and wait for the writer to exit. Store a copy of `reports.json`, the prior package, its digest and settings together. Preserve at least one previous compatible version. Keep keys out of both packages.
2. Check schema versions and compare the build inventory. Exercise both versions on copies of the saved data. Run offline replay, the recovery script and the package smoke check. Review the [release gates](evidence.md).
3. Start the new version on its own state copy. Check chain ID, the stored finalized anchor, lag and readiness before repointing consumers. Use a separate directory for an incompatible format. A fresh directory begins at the current finalized height and cannot recover earlier history on its own.
4. To roll back, stop the new writer and preserve its directory. Restore the earlier binary **and its matching snapshot** into a clean directory as `reports.json`. Use the earlier settings and endpoint. Run one bounded pass, verify the anchor and continue until ready. Restore downstream reports from the canonical snapshot.
