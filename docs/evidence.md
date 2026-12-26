# Release evidence · 0.2.0 candidate

**Decision on 2026-12-26 — hold for review.** Local checks passed. Hosted CI run links, maintainer acceptance of the [advisory decisions](dependencies.md) and a production-duration reliability trial remain outstanding. This candidate has not been published or deployed. Do not infer production readiness from a successful replay.

## Checklist

| Task IDs | Local evidence |
| --- | --- |
| RS-01, RS-02 | [Reference inventory](baseline.md) covers 21 unverified originals and seven gitlinks. [Manifest](../fixtures/manifest.json) records independent sources and synthetic negatives. |
| RS-03 to RS-06 | Rust 1.101.0 built the read interfaces under 2021 before workspace edition migration. Ran Cargo edition fixes, then resolver 3 and edition 2024 on all three packages. The [locked graph](dependencies.md) resolves without Git forks. |
| RS-07, RS-08 | Exact quantities, wei precision, malformed inputs, six ABI decoders, real events and a recorded return value have [golden tests](../bot/crates/strategy/tests/main.rs). Changing the expected V3 amount broke the required Rust test. |
| RS-09, RS-10 | The recording stub checked method allowlists, chain, unsupported and null responses, timeouts and hash selectors. [Anvil](../scripts/anvil.sh) exercised confirmed reads and WS wakeups. The bounded catalog is derived from retained canonical reports. |
| RS-11 to RS-15 | Nine offline Forge tests passed per combination of 0.8.39 and 0.9.0 with Shanghai and Cancun. FFI was off. The pinned archive check passed after throttling archive reads. [Artifact verification](../scripts/contract-fixtures.py) matched two clean builds and caught a source edit. Original trading methods were retired from coverage. |
| RS-16 to RS-19 | Four [recorded comparisons](evidence/replays.jsonl) match independent evidence. Missing storage, wrong prestate, parent-only balance, status, gas, event and log-order changes fail. No live submission or local signer dependency in the normal/build tree. |
| RS-20 to RS-24 | [Recovery trial](../scripts/recovery.py), queue lag/closure, actor failure, cancellation, stale input, redaction and snapshot corruption checks passed. Resource measurements follow. |
| RS-25 | [CI](../.github/workflows/ci.yaml) passes actionlint 1.7.12. A clean file export passed offline checks. Deliberate Rust and contract errors each stopped their local job. Remote runs remain unverified. |
| RS-26 | [Scan summary](evidence/audit.json), [review](dependencies.md), [contract manifest](../fixtures/contracts/manifest.json) and [package digests](evidence/release.json). The raw audit remains nonzero. No automatic release. |
| RS-27 | The [package builder](../packaging/build.py) produced a static binary, OCI archive and CycloneDX SBOM. The unpacked image passed [non-root and rollback checks](../packaging/smoke.sh). Production egress policy and disk quota must be configured on the deployment host. |
| RS-28 | A bounded mainnet sample and a local fault trial passed. There was no 24-hour soak. |
| RS-29 | [Operations and rollback](operations.md) cover reproducing output, alerts, upgrades and recovery. Promotion remains blocked as described above. |
| RS-30 | [Update policy and sample](dependencies.md) cover grouped updates, isolated compiler checks, dependency review and expiring exceptions. |

## Reproduce the checks

Use the repository root on x86-64 Linux. Install rustup, jq, Python 3.11+, build tools, iproute2 and the pinned scanners. The first three commands provision network dependencies. The offline wrapper then isolates tests from external networks.

```sh
git submodule update --init contract/lib/forge-std
scripts/install-contract-tools.sh
(cd bot && cargo fetch --locked)
export PATH="$PWD/.tools:$PATH"
scripts/offline.sh scripts/ci-rust.sh
scripts/offline.sh scripts/anvil.sh
scripts/offline.sh scripts/ci-contract.sh baseline
scripts/offline.sh scripts/ci-contract.sh
scripts/audit.sh
```

The Rust gate checks formatting, all targets, warning-free Clippy, default, minimal and all-feature tests, a release build, Cargo graphs, replay and loopback recovery. Each run passed 18 tests. The one ignored Anvil case passed separately. Test logs and feature reports go to `bot/target/evidence/`. The GitHub workflow uploads these and the raw audit as review artifacts. The initial Rust lockfile is an addition relative to `eebeb43b`. Inspect it with `git diff eebeb43b -- bot/Cargo.lock`.

| Mainnet block 17,401,879 index | Outcome | Gas used | Ordered logs |
| --- | --- | ---: | ---: |
| 9 | Revert | 83,616 | 0 |
| 10 | Success | 106,534 | 1 |
| 12 | Success | 21,000 | 0 |
| 23 | Success | 90,566 | 3 |

## Recovery and resource observations

Host was a Core i7-13700H, 20 logical CPUs, 15 GiB RAM, Ubuntu 26.04 on WSL2 x86-64. Measurements use GNU time. These are sample observations on this machine.

- A read-only trial used a bounded block count to limit public RPC use. A one-block pass saved a partial interval and exited unready. Restart with a 64-block budget added 63 blocks in 28.71 seconds, with 195 HTTP calls, no retries and peak RSS of 59,412 KiB. The snapshot occupied about 18 MiB. The complete window ran from 26,717,432 through 26,717,495, covering 12,954 transactions and 103 failures. All 57,821 stored event positions were unique. Another 18,049 logs had unknown layouts or signatures.
- The second reader matched the initial, middle and final blocks at heights 26,717,432, 26,717,464 and 26,717,495. The comparison covered block hashes, transaction totals, failed hashes, log counts, stored log positions, emitters and indexed transfer values. Four events initially flagged as malformed shared a non-indexed Transfer layout. A [captured example](../fixtures/unindexed.json) now passes a dedicated decoder test. The complete mainnet trial predates this decoder refinement.
- The [loopback run](evidence/recovery.json) exercised 146 HTTP reads with zero unexpected methods. The sample took 3.53 seconds, peak RSS 21,796 KiB including the harness. A partial temporary file recovered in 25 ms. A live disconnect followed by two missing heights recovered in 1,003 ms. Two orphaned blocks were invalidated. Restart, rollback and an uninterrupted run produced identical snapshots. Conflicting finalized history stopped the process. A blocked temporary path simulated disk failure. A partial file simulated interrupted writing. These tests do not establish power-loss durability on a specific production volume.
- The local OCI candidate and a previous development build were unpacked or run with umoci and bubblewrap, UID/GID 65532, a read-only root, no capabilities and one writable state directory. Replay and a chain-1 Anvil restart passed. Restoring the previous executable and its matching snapshot preserved the cursor. The [digest record](evidence/release.json) identifies the measured candidate. Build hosts can produce different digests.
