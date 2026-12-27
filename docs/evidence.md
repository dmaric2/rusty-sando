# Release evidence · 0.2.0 candidate

**Decision on 2026-12-27 — hold for trial results.** The [maintainer review](dependencies.md#advisory-decisions) covers this read-only build until 2027-01-26. See the [hosted candidate run](https://github.com/dmaric2/rusty-sando/actions/runs/52066679748) and [latest checks](https://github.com/dmaric2/rusty-sando/actions/workflows/ci.yaml). All required jobs and the full wall-time trial must pass before promotion. The source is public. There is no production deployment or automatic release.

## Checklist

| Task IDs | Evidence |
| --- | --- |
| RS-01, RS-02 | [Reference inventory](baseline.md) covers 21 unverified originals and seven gitlinks. [Manifest](../fixtures/manifest.json) records independent sources and synthetic negatives. |
| RS-03 to RS-06 | Rust 1.101.0 built the read interfaces under 2021 before workspace edition migration. Ran Cargo edition fixes, then resolver 3 and edition 2024 on all three packages. The [locked graph](dependencies.md) resolves without Git forks. |
| RS-07, RS-08 | Exact quantities, wei precision, malformed inputs, six ABI decoders, real events and a recorded return value have [golden tests](../bot/crates/strategy/tests/main.rs). Changing the expected V3 amount broke the required Rust test. |
| RS-09, RS-10 | The recording stub checked method allowlists, chain, unsupported and null responses, timeouts and hash selectors. [Anvil](../scripts/anvil.sh) exercised confirmed reads and WS wakeups. The bounded catalog is derived from retained canonical reports. |
| RS-11 to RS-15 | Nine offline Forge tests passed per combination of 0.8.39 and 0.9.0 with Shanghai and Cancun. FFI was off. The pinned archive check passed after throttling archive reads. [Artifact verification](../scripts/contract-fixtures.py) matched two clean builds and caught a source edit. Original trading methods were retired from coverage. |
| RS-16 to RS-19 | Four [recorded comparisons](evidence/replays.jsonl) match independent evidence. Missing storage, wrong prestate, parent-only balance, status, gas, event and log-order changes fail. No live submission or local signer dependency in the normal/build tree. |
| RS-20 to RS-24 | [Recovery trial](../scripts/recovery.py), queue lag/closure, actor failure, cancellation, stale input, redaction and snapshot corruption checks passed. Resource measurements follow. |
| RS-25 | [Hosted Rust](https://github.com/dmaric2/rusty-sando/actions/runs/52066679748/job/160991792360), [baseline contracts](https://github.com/dmaric2/rusty-sando/actions/runs/52066679748/job/160991792499) and [default contracts](https://github.com/dmaric2/rusty-sando/actions/runs/52066679748/job/160991792506) passed. The downloaded replay results match all four local outputs byte for byte. A clean export passed offline checks and deliberate Rust and contract errors each stopped their local job. |
| RS-26 | The [hosted audit](https://github.com/dmaric2/rusty-sando/actions/runs/52066679748/job/160991792576) matched the local raw scan. [Exposure by target](evidence/audit.json), [review](dependencies.md), [contract manifest](../fixtures/contracts/manifest.json) and [package digests](evidence/release.json). The raw audit remains nonzero. |
| RS-27 | The [package builder](../packaging/build.py) produced a static binary, OCI archive and CycloneDX SBOM. [Offline verification](operations.md#verify-an-existing-package) checks package identity before execution. The unpacked image passed [non-root and rollback checks](../packaging/smoke.sh). Production egress policy and disk quota must be configured on the deployment host. |
| RS-28 | [Live check](evidence/live.json), [recorded comparison](evidence/recorded.json), [interrupted write and disconnect](evidence/recovery.json) and [accelerated workload](evidence/accelerated.json). The [wall-time run](#wall-time-trial) awaits final verification. |
| RS-29 | [Operations and rollback](operations.md) cover reproducing output, alerts, upgrades and recovery. Promotion remains blocked as described above. |
| RS-30 | [Update policy and sample](dependencies.md) cover grouped updates, isolated compiler checks, dependency review and expiring exceptions. |

## Reproduce the checks

Use the repository root on x86-64 Linux. Install rustup, jq, Python 3.11+, build tools, iproute2, util-linux and the pinned scanners. The first three commands provision network dependencies. The offline wrapper then isolates tests from external networks.

```sh
git submodule update --init contract/lib/forge-std
scripts/install-contract-tools.sh
(cd bot && cargo fetch --locked)
export PATH="$PWD/.tools:$PATH"
scripts/offline.sh scripts/ci-rust.sh
scripts/offline.sh scripts/anvil.sh
scripts/offline.sh scripts/ci-contract.sh baseline
scripts/offline.sh scripts/ci-contract.sh
scripts/audit.sh --release
```

The Rust gate checks formatting, all targets, warning-free Clippy, default, minimal and all-feature tests, a release build, Cargo graphs, replay and loopback recovery. Each run passed 18 tests. The one ignored Anvil case passed separately. The gate compares all four CLI replay outputs byte for byte with the reviewed results and checks 160 synthetic heights. Test logs and feature reports go to `bot/evidence/`. The GitHub workflow uploads these and the raw audit as review artifacts. The initial Rust lockfile is an addition relative to `eebeb43b`. Inspect it with `git diff eebeb43b -- bot/Cargo.lock`.

| Mainnet block 17,401,879 index | Outcome | Gas used | Ordered logs |
| --- | --- | ---: | ---: |
| 9 | Revert | 83,616 | 0 |
| 10 | Success | 106,534 | 1 |
| 12 | Success | 21,000 | 0 |
| 23 | Success | 90,566 | 3 |

## Wall-time trial

Use the [offline trial review](operations.md#review-the-trial-offline) for a redacted report. It checks a full day of capture independently of the shorter loopback CI test. Only a completed run with exit code zero can supply the trial evidence.

The [candidate source](https://github.com/dmaric2/rusty-sando/commit/f159e306d71179d3d5e9edcbad52b9a815df315c) and the [local package digest](evidence/release.json) identify the monitored build. The 24-hour trial began on 2026-12-27 at 06:01:53 UTC and is scheduled to end on 2026-12-28 at 06:01:53 UTC. It uses PublicNode for mainnet reads and dRPC for reference data. After repeated reference read failures the checker reduced redundant header reads and added [BlockPI](https://blockpi.io/chain/ethereum/) as a fallback. Only the independent checker restarted. It retained the earlier checks and counted their requests. See [the trial procedure](operations.md#run-a-24-hour-trial) for limits and acceptance criteria. No completed 24-hour result has been recorded yet.

## Recovery and resource observations

Host was a Core i7-13700H, 20 logical CPUs, 15 GiB RAM, Ubuntu 26.04 on WSL2 x86-64. Live and recovery measurements use GNU time. The [workload test](../scripts/workload.py) measures the monitor child with Linux wait4. See [trial instructions](operations.md#verify-the-trial-results).

- A read-only trial used a bounded block count to limit public RPC use. A one-block pass saved a partial interval and exited unready. Restart with a 64-block budget added 63 blocks in 28.71 seconds, with 195 HTTP calls, no retries and peak RSS of 59,412 KiB. The snapshot occupied about 18 MiB. The complete window ran from 26,717,432 through 26,717,495, covering 12,954 transactions and 103 failures. All 57,821 stored event positions were unique. Another 18,049 logs had unknown layouts or signatures.
- Four events initially flagged as malformed shared a non-indexed Transfer layout. A [captured example](../fixtures/unindexed.json) now passes a dedicated decoder test. On December 27 the packaged monitor reprocessed all 64 [PublicNode headers](evidence/headers.jsonl) with dRPC receipts by height. The [independent decoder](../scripts/reference.py) matched every stored report, including all four corrected transfers, failed hashes, event fields and positions, unknown counts and the rolling catalog. The [recorded run](evidence/recorded.json) used 196 loopback reads and 40,852 KiB peak RSS. It correctly stayed unready for stale headers. Changing one expected V2 swap amount in a disposable copy failed the comparison at the first differing block.
- The [new live trial](evidence/live.json) used the packaged binary with PublicNode and a 64-block budget. The monitor reached the safe head at 26,718,894 after 33 blocks, 103 HTTP reads and 11.28 seconds. Peak RSS was 16,396 KiB and the snapshot used 3,482,090 bytes. A separate dRPC receipt read at every height matched the 7,006 transactions, 57 failures, 11,045 stored observations, 15,273 unknown logs and one pool creation. No gaps, duplicate reports, retries or malformed events occurred.
- The [loopback run](evidence/recovery.json) exercised 193 reads with zero unexpected methods in 2.90 seconds, with peak RSS of 21,780 KiB including the harness. Linux terminated the writer with SIGXFSZ after 512 bytes reached the temporary file. The durable snapshot remained intact and restart took 7 ms. A disconnect followed by two missing heights recovered in 1,003 ms. Two orphaned blocks were invalidated. Restart, rollback and an uninterrupted run produced identical snapshots. A two-report window exposed all four intervening heights across two commits. Conflicting finalized history stopped publication, including a conflicting regressed tag. Contradictory timestamps under the same hash failed validation. These checks do not establish power-loss durability on a specific production volume.
- The [accelerated run](evidence/accelerated.json) passed 7,200 synthetic 12-second slots through one packaged daemon in 224.044 seconds. Every one of the 225 commits matched the expected 96-report rolling window or its initial prefix. The sample covered 14,400 transactions, 423 deliberately malformed events, unknown logs, both swap layouts, both transfer layouts and catalog expiry. The server recorded 22,948 reads, zero unexpected methods and no gaps or duplicate reports. Peak child RSS including startup was 30,592 KiB and the largest snapshot was 142,629 bytes. This small, accelerated workload leaves sustained production memory use, disk consumption and provider reliability unverified.
- The local OCI candidate and the previous candidate `0.2.0-6a9b528c3f43` were exercised with umoci and bubblewrap, UID/GID 65532, a read-only root, no capabilities and one writable state directory. Replay and a chain-1 Anvil restart passed. Restoring the previous executable and its matching snapshot preserved the cursor. The [digest record](evidence/release.json) identifies the measured candidate. Build hosts can produce different digests.
