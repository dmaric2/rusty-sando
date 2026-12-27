# Dependency and provenance review

Reviewed on 2026-12-27. [Cargo.lock](../bot/Cargo.lock) SHA-256 is `e31533f9f8ba48ab228208a56872542c368614b9fdfa869d4a341b395629f25b`. This is the first tracked lockfile. The [workspace manifest](../bot/Cargo.toml) is the source of version requirements and the lockfile fixes the tested resolution. All external packages come from crates.io with checksums.

| Direct dependency and resolved version | Owner and use |
| --- | --- |
| artemis-core 0.2.0, strategy 0.2.0 | Local packages used by the CLI. Strategy also consumes core observations. |
| alloy-primitives 1.8.1 | Core and strategy share Address, B256, Bytes and U256. |
| alloy-provider and alloy-transport 2.9.1 | Core uses explicit HTTP, rustls and WS features and redacts transport errors. |
| reqwest 0.13.5 | Core configures Alloy's client to disable redirects, proxy discovery and implicit retries. |
| alloy-sol-types 1.8.1 | Strategy generates JSON ABI types for decoding. |
| revm 43.0.3 | Strategy uses the public database and execution APIs with a per-run journal. |
| tokio 1.55.0 | Core and CLI run tasks, timers, bounded channels and signals. |
| serde 1.0.230, serde_json 1.0.157 | Core and strategy define wire and snapshot formats. All three packages use JSON. |
| thiserror 2.0.24 | All three packages expose bounded diagnostics. |
| tracing 0.1.45, tracing-subscriber 0.3.24 | Core and CLI instrument errors. The CLI limits JSON output to application targets. |
| url 2.5.9 | Core and CLI handle endpoint URLs. |
| tempfile 3.27.0 | Strategy and CLI tests only, for isolated state and malformed input. |

All six ABI arrays are retained. The ERC-20 interface decodes indexed transfers. A separate event covers the historical unindexed layout. Pair and pool interfaces decode V2 and V3 swaps. The factory interfaces decode pool creation only at their mainnet factory addresses. The V2 router is retained for historical call and return decoding. There are no generated provider bindings.

The normal/build graph contains a single version of alloy-primitives and ruint. Cargo also shows copies of the same version built for host macros and target code. Transitive families with multiple versions include base64, digest and related hash utilities, hashbrown, random-number utilities, syn and webpki-roots. Their upstream version requirements differ. The application does not expose them as alternative Ethereum types. Alloy pulls in the abstract signer trait through its network API. The graph excludes the local signer, ethers, Flashbots, cfmms and Foundry internals. The CI script saves the feature and duplicate reports.

## Advisory decisions

**Decision on 2026-12-27 — accept four findings for this read-only build until 2027-01-26.** Codex made this decision as the delegated project maintainer. The Rust workspace maintainer owns remediation and renewal. The exception expires at the start of January 26. It covers the [reviewed source and lockfile](../bot/advisory-review.json) for Ethereum mainnet public data on x86-64 Linux, including the GNU test build and musl package. A different application, a build that handles private keys or confidential simulation inputs, or an expired exception requires a new review. This decision covers dependencies only.

The [unfiltered scan summary](evidence/audit.json) contains one vulnerability and three unmaintained-package warnings. The raw `cargo audit` exit is 1. The technical review covers the normal and build graphs of both targets, compared with the packaged CycloneDX inventory. No license exception was necessary.

| Advisory | Assessment and action |
| --- | --- |
| [RUSTSEC-2026-0387](https://rustsec.org/advisories/RUSTSEC-2026-0387.html) | **crypto-bigint 0.5.5** is in both graphs. RustSec describes timing leakage when arithmetic handles secret integers. The Ethereum paths in this application consume public chain and trace data. Keep signing, wallet inputs and private transactions out of scope. Upgrade through compatible upstream releases as soon as possible. |
| [RUSTSEC-2026-0543](https://rustsec.org/advisories/RUSTSEC-2026-0543.html) | **chrono 0.4.46** is locked through serde_with 3.25.0. It is absent from both active graphs and the package inventory. Reassess before enabling any feature that brings it into the build. |
| [RUSTSEC-2024-0388](https://rustsec.org/advisories/RUSTSEC-2024-0388.html) | **derivative 2.2.0** is locked through ark-ff 0.3.0 and 0.4.2. It is absent from both active graphs and the inventory. Track removal upstream. |
| [RUSTSEC-2024-0436](https://rustsec.org/advisories/RUSTSEC-2024-0436.html) | **paste 1.0.15** is an unmaintained procedural macro through syn-solidity 1.8.1. It runs on the build host and appears in the inventory. Use only checked-in ABI inputs, keep the build isolated and review an upstream replacement. |

The crypto-bigint dependency comes through elliptic-curve 0.13.8. Its parents include Alloy's abstract signer and the k256 and p256 dependencies of REVM precompiles. Neither the reqwest nor rustls tree includes crypto-bigint. The release tree contains no concrete Alloy signer. This reduces exposure to the reported timing issue. The underlying library remains affected, and this analysis does not prove that the linked code has no side channels.

RustSec identifies 0.7.6 as the first fixed version and recommends 0.7.9 or later because the intervening versions were yanked. A dry run of `cargo update --package crypto-bigint@0.5.5 --precise 0.7.9 --dry-run` failed the upstream `^0.5` constraint. An unrestricted dry run found zero compatible upgrades. Retest both Alloy and REVM paths after the constraint changes. Retire this exception when an unaffected graph passes the full suite.

The [review checker](../scripts/check-advisories.py) fails CI on a new finding, a changed version, classification, active parent or target usage, a concrete Alloy signer, or expired review. Use `scripts/audit.sh --release` for the additional source and lockfile acceptance check. Its result is recorded independently of the raw scanner exit. Changes to reviewed Rust inputs invalidate approval and require a new maintainer assessment. The [deny configuration](../bot/deny.toml) separately checks licenses, banned packages and unknown sources.

Run `scripts/audit.sh` with cargo-audit 0.23.0 and cargo-deny 0.22.1. CI also runs Gitleaks 8.30.1 on the checkout. The raw scanner report remains available under `bot/evidence`. The [contract installer](../scripts/install-contract-tools.sh) verifies Linux distributions against fixed SHA-256 values. Rustup verifies components against the 1.101.0 release manifest, whose published SHA-256 is `b750ac42a1da37e4f7cb272b27926dccfd7832a5c502ec5706a4bb9c6e1f441f`. See [the baseline](baseline.md) for submodule licenses. The one retained forge-std gitlink uses MIT or Apache-2.0. The package builder verifies the dated Mozilla CA bundle and includes it in the inventory.

## Update procedure

Dependabot groups weekly minor and patch changes by ecosystem. Keep majors, rust-toolchain, Forge, solc, Huff, forge-std and CA bundle changes separate. Review checksums, upstream release notes, lockfile diff, features, advisories and licenses. Re-run every [CI job](../.github/workflows/ci.yaml), compare contract artifacts and replay results, then repeat the recovery and rollback checks. Never auto-promote. Record who owns any exception and its expiry.

A disposable [tempfile 3.27.0 update](https://github.com/Stebalien/tempfile/blob/5c8fa12eb584931b4f1bccfde87eb72fbfa7dc61/CHANGELOG.md) from 3.26.0 changed the dev package, getrandom and transitive Windows resolution. The release adjusts handling of relative temporary paths. The isolated Rust and both contract checks passed after rebuilding the mutated fixture test. Re-resolving also selected a different compatible windows-sys version for rustix. The main lockfile retains the original reviewed resolution.

### GitHub Actions review on 2026-12-27

Both proposed pins matched their upstream release tags. Each changed only the action references in the CI workflow and passed actionlint separately against `6531c9e`. The proposals leave the Rust build and lockfile unchanged. Keep both updates separate and verify the checks on the final revisions before accepting them.

| Proposal | Review evidence |
| --- | --- |
| [Upload Artifact 7.0.2](https://github.com/dmaric2/rusty-sando/pull/1) | Three pins at `cf430e030ddbb5b0abf93d22962f4752f3646cd9`. [Upstream notes](https://github.com/actions/upload-artifact/releases/tag/v7.0.2) describe retry handling and a library update. The [earlier run](https://github.com/dmaric2/rusty-sando/actions/runs/52068013792/job/160996071966) failed during the loopback test before uploading Rust evidence. Retest the upload and compare the downloaded package and replay digests. |
| [Checkout 7.0.1](https://github.com/dmaric2/rusty-sando/pull/2) | Four pins at `3d3c42e5aac5ba805825da76410c181273ba90b1`. The [major release](https://github.com/actions/checkout/releases/tag/v7.0.0) changes fork handling for privileged triggers. See the [patch notes](https://github.com/actions/checkout/releases/tag/v7.0.1). This workflow uses push and pull request events with read-only permissions and disables credential persistence. The [initial run](https://github.com/dmaric2/rusty-sando/actions/runs/52066759721) passed all five jobs on the earlier base. |

The loopback failure reproduced locally without changing either action. In 20 three-second captures with one-second polling, four runs closed a socket during the last response. With two-second polling, all 20 runs completed both the initial and idle reads. The [regression test](../scripts/test-qualification.py) now checks that the two requests for chain ID correspond to two completed intervals. The live trial retains its 60-second polling period.
