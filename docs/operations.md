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
| Malformed confirmed events | Inspect the stored transaction, emitter and log index against a separate receipt reader. Check the ABI layout before changing any decoded value. An unknown log can be a valid unsupported event. |
| Incomplete or unsupported replay | Inspect the [schema and limits](../bot/README.md). Obtain the exact transaction trace and independent receipt. Keep failures out of successful comparisons. |
| Corrupt snapshot, disk or retention limit | Stop the writer, keep the state directory for inspection and restore a verified backup. Increase retention within limits if the safe-to-finalized distance exceeded the window. |

## Resource limits

An interval permits 512 HTTP attempts including retries. Each new height normally costs three reads plus interval and anchor checks. A retry sleeps 500, 1,000 or 2,000 milliseconds. The HTTP deadline defaults to 10 seconds per attempt. After startup, transient failures leave the cursor in place and the next notification retries reconciliation. Each cycle processes at most the smaller of `BATCH` and `RETENTION` so every new report appears in a committed window. Downstream readers must keep up with this window. The wakeup channel holds two items and the optional subscription holds eight. The number of in-flight reads is one. The service cancels outstanding reads on SIGINT or SIGTERM and allows five seconds for collector shutdown. Synchronous filesystem sync can delay signal handling.

Snapshot size is capped at 64 MiB per file. Allow 256 MiB of quota for three files and filesystem overhead. Use a dedicated volume. The application bounds saved data and request counts. The transport buffers whole RPC responses, so use a trusted provider with response limits and enforce process memory limits. Replay handles one regular file of up to 2 MiB at a time. See [measurements](evidence.md).

## Package for review

Use x86-64 Linux, Python 3.11+, binutils, musl-tools and rustup. The package builder verifies a dated CA bundle, requires a static executable and generates the image locally.

```sh
rustup target add x86_64-unknown-linux-musl
(cd bot && cargo fetch --locked)
mkdir -p .tools
curl -fsSL https://curl.se/ca/cacert-2026-12-03.pem -o .tools/ca-certificates.crt
candidate=$(scripts/offline.sh packaging/build.py)
scripts/offline.sh packaging/verify.py "$candidate" --from-build
scripts/offline.sh python3 packaging/test-verify.py "$candidate"
scripts/offline.sh scripts/recovery.py "$candidate/rusty-sando"
scripts/offline.sh scripts/workload.py "$candidate/rusty-sando"
cat "$candidate/release.json"
```

The versioned directory includes a standalone binary, an OCI archive, a CycloneDX inventory of Rust normal/build dependencies and the CA bundle, plus SHA-256 digests. The image starts with replay and uses UID and GID 65532. With umoci, bubblewrap and the pinned Anvil on PATH, run `packaging/smoke.sh "$candidate"` to unpack and exercise it. Add a previous package directory as a second argument to test rollback.

### Verify an existing package

Before unpacking or running a downloaded package, obtain the reviewed release record from a trusted checkout. Point `candidate` at the directory containing the four package files. Use the record for that specific build. For the [local trial candidate](evidence/release.json), run

```sh
scripts/offline.sh packaging/verify.py "$candidate" --expected docs/evidence/release.json
```

The [verifier](../packaging/verify.py) needs Python 3.11+ and the source checkout. It checks all three file digests, the OCI manifest, layers, file permissions, command, user, CA bundle, license and SBOM identity without running the executable or extracting files to disk. A successful check against a trusted record prints `reviewed-release`. That result establishes package identity only. A copy of the bundled manifest has no independent authority.

The build command above uses `--from-build` instead. It compares the SBOM with the offline Cargo graph and reports `build-consistency`. Different build hosts can produce different executable digests from the same commit. A hosted package that differs from the trial record needs its own review. CI runs the [substitution tests](../packaging/test-verify.py) before exercising a new package.

After review, load the OCI archive into a local image store and verify its manifest digest. [The Compose example](../packaging/compose.yaml) expects a reviewed local image in `MONITOR_IMAGE`, an HTTPS URL and an absolute state directory writable by 65532. It drops capabilities and makes the application filesystem read-only. Restrict outbound access to the configured endpoint and DNS at the host or cluster boundary. Optional WebSocket notifications need the same host. The Compose example sets a memory limit of 512 MiB. The operator supplies the disk quota and network policy.

## Verify the trial results

The recovery test uses `prlimit` from util-linux to terminate one monitor during a real file write. It uses a disposable state directory. The workload test runs a single daemon for 225 intervals with a local RPC server. Each interval advances 32 synthetic blocks. The test takes about four minutes and checks the retained reports and catalog against an [independent decoder](../scripts/reference.py). Use `--blocks 160` for the short CI check.

To reproduce the recorded mainnet comparison, set `REFERENCE_RPC_URL` to an independent HTTPS provider that supports `eth_getBlockReceipts` by number. The optional [capture script](../scripts/record-window.py) reads the [64 recorded heights](evidence/headers.jsonl), one call per height, and checks each receipt against its block hash. Allow 100 MiB of local space. Rerun after rate limiting to reuse complete files. Keep this archive outside the checkout.

```sh
sample=$(mktemp -d)
scripts/record-window.py "$sample"
scripts/offline.sh scripts/workload.py "$candidate/rusty-sando" --archive "$sample" > "$sample/result.json"
jq -e --slurpfile expected docs/evidence/recorded.json \
  '.reports_sha256 == $expected[0].reports_sha256 and .mismatches == 0 and .ready == false' "$sample/result.json"
```

Archived headers are stale by design. The harness requires an unready monitor and verifies the stored reports. The digest covers one compact, key-sorted JSON report per line in height order. The loopback server derives transaction lists and log responses from the recorded receipts. The live trial separately exercised the provider's block, receipt and log endpoints.

To cross-check your own live window, copy `reports.json` to a stable location and run `scripts/record-window.py "$(mktemp -d)" --snapshot /path/to/reports.json` with `REFERENCE_RPC_URL` set. This checks up to 256 retained blocks, making one read per uncached height. It compares all decoded fields and positions, failed hashes, unsupported log counts and the catalog. An empty receipt list cannot establish the block hash and stops this check. Use a separate block reader to verify empty heights. Set the endpoint only for capture. An existing complete capture can be verified offline.

## Run a 24-hour trial

Use an always-on Linux host and a persistent directory with at least 5 GiB free. Use the reviewed binary from the package step. Set `RPC_URL` for the monitor and `REFERENCE_RPC_URL` for a separate HTTPS provider. Optionally set `REFERENCE_FALLBACK_URL` for a second independent reader. Use provider hosts without secrets in the hostname. The status files record those hostnames. The monitor receives only its own endpoint and settings.

Run the following commands from the repository root in a supervised session. The monitor and checker can also run under separate user services. Keep the host and session awake. The checker can finish after the monitor exits.

```sh
umask 077
trial="$HOME/.local/state/rusty-sando/$(date -u +%Y%m%dT%H%M%SZ)/monitor"
scripts/soak.py "$candidate/rusty-sando" "$trial" &
monitor_pid=$!
while [ ! -f "$trial/progress.jsonl" ] && kill -0 "$monitor_pid" 2>/dev/null; do sleep 1; done
scripts/check-soak.py "$trial" &
checker_pid=$!
wait "$monitor_pid"
wait "$checker_pid"
jq . "$trial/status.json" "$trial/verification.json"
```

The [capture process](../scripts/soak.py) polls every 60 seconds with a batch of 64, retention of 96, two retries per request and a 30-minute freshness limit. It reserves 512 attempts before each interval against a 36,000-read budget. Each changed snapshot is compressed into `windows/`. The archive limit is 4 GiB. Keep the current, previous and temporary state files on a volume with room for an additional 256 MiB. Keep all raw logs and snapshots local.

The [checker](../scripts/check-soak.py) verifies the complete retained overlap, orphan removals, log positions and pool catalog. It compares each added report with receipts fetched by height, including the block hash, ordered transaction and log identities and decoded values. It reads complete headers and transaction lists at both ends of each added batch and at empty heights. It allows 18,000 calls including retries, spaced by at least six seconds. Only failed reads can switch providers. A differing report remains a mismatch. If the checker is interrupted, restart it with the same providers using `scripts/check-soak.py "$trial" --resume`. This rechecks prior report digests and keeps prior read counts, failures and mismatches.

Require 86,400 elapsed seconds, an uninterrupted monitor, healthy final readiness, a matching binary digest, no unexplained heartbeat gaps, and one independent result for each published report. The capture status `elapsed` describes duration. Review `verification.json`, all unavailable reads and mismatches, and the health and recovery logs before promotion. An interrupted monitor requires a fresh trial. Investigate discrepancies, repeat failed cases and attach redacted results to the [release review](evidence.md).

### Review the trial offline

Use the same `trial` directory and the [verified package](#verify-an-existing-package). The following example uses the executable and trusted digest from this trial. Run from the repository root with Python assertions enabled.

```sh
scripts/offline.sh scripts/review-soak.py "$trial" "$candidate/rusty-sando" \
  --expected docs/evidence/release.json
```

The [reviewer](../scripts/review-soak.py) reads the published counts at startup. It checks heartbeat times and recovery periods, rebuilds canonical history from the archived windows and compares report digests with the independent checker's results. It starts the reviewed executable on disposable copies with a loopback header server. Stale historical headers can make a one-shot read unready. Each saved tip and every byte of its checkpoint must survive restart unchanged.

| Exit | Meaning | Next step |
| --- | --- | --- |
| 0 | `matched` | Inspect the aggregate JSON and any anomalies before attaching it to the release review. |
| 2 | `pending` | Capture or independent verification is still running. Check both services and run again after they exit. |
| 1 | `review` or an evidence error | Preserve the run and investigate the reported check. A shorter trial cannot qualify. |

Wait for the first checkpoint and reference results before taking an interim reading. The report counts all captured transactions and events, including any blocks still awaiting comparison or later orphaned. On completion the reviewer also checks the final durable snapshot, the reference request ledger and the independent totals. It uses saved comparison results and makes no new provider requests. Keep the underlying trial files private. A successful trial does not publish a release.

## Upgrade and rollback

1. Stop the service and wait for the writer to exit. Store a copy of `reports.json`, the prior package, its digest and settings together. Preserve at least one previous compatible version. Keep keys out of both packages.
2. Check schema versions and compare the build inventory. Exercise both versions on copies of the saved data. Run offline replay, the recovery script and the package smoke check. Review the [release gates](evidence.md).
3. Start the new version on its own state copy. Check chain ID, the stored finalized anchor, lag and readiness before repointing consumers. Use a separate directory for an incompatible format. A fresh directory begins at the current finalized height and cannot recover earlier history on its own.
4. To roll back, stop the new writer and preserve its directory. Restore the earlier binary **and its matching snapshot** into a clean directory as `reports.json`. Use the earlier settings and endpoint. Run one bounded pass, verify the anchor and continue until ready. Restore downstream reports from the canonical snapshot.
