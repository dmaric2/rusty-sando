# Dependency and provenance review

Review date 2026-12-26. [Cargo.lock](../bot/Cargo.lock) SHA-256 is `e31533f9f8ba48ab228208a56872542c368614b9fdfa869d4a341b395629f25b`. This is the first tracked lockfile. The [workspace manifest](../bot/Cargo.toml) is the source of version requirements and the lockfile fixes the tested resolution. All external packages come from crates.io with checksums.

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

**Release review is pending.** Unfiltered `cargo audit` returns a vulnerability for crypto-bigint and three maintenance warnings. The [raw finding summary](evidence/audit.json) records the database revision. The following proposed exceptions belong to the Rust workspace maintainer and expire on **2027-01-26**. The project gate checks exact IDs, versions and expiry. It fails on new findings. The [deny configuration](../bot/deny.toml) separately checks licenses, banned packages and unknown sources. No license exceptions were required.

| Advisory | Scope and decision |
| --- | --- |
| [RUSTSEC-2026-0387](https://rustsec.org/advisories/RUSTSEC-2026-0387.html) | crypto-bigint 0.5.5 is pulled in through elliptic-curve 0.13.8. The patched 0.7.6 line is outside the upstream requirement. This service supplies no wallet secrets to that graph. Keep the read-only restriction and retest after the upstream upgrade. Do not approve a release without reviewing this finding. |
| [RUSTSEC-2026-0543](https://rustsec.org/advisories/RUSTSEC-2026-0543.html) | chrono 0.4.46 is locked but absent from the active release tree. Recheck on feature changes. |
| [RUSTSEC-2024-0388](https://rustsec.org/advisories/RUSTSEC-2024-0388.html) | derivative 2.2.0 is locked but absent from the active release tree. Monitor upstream removal. |
| [RUSTSEC-2024-0436](https://rustsec.org/advisories/RUSTSEC-2024-0436.html) | paste 1.0.15 is a build-time macro dependency of syn-solidity. Track replacement by the macro maintainer. |

Run `scripts/audit.sh` with cargo-audit 0.23.0 and cargo-deny 0.22.1. CI also runs Gitleaks 8.30.1 on the checkout. The raw scanner report remains available under `bot/target/evidence`. The [contract installer](../scripts/install-contract-tools.sh) verifies Linux distributions against fixed SHA-256 values. Rustup verifies components against the 1.101.0 release manifest, whose published SHA-256 is `b750ac42a1da37e4f7cb272b27926dccfd7832a5c502ec5706a4bb9c6e1f441f`. See [the baseline](baseline.md) for submodule licenses. The one retained forge-std gitlink uses MIT or Apache-2.0. The package builder verifies the dated Mozilla CA bundle and includes it in the inventory.

## Update procedure

Dependabot groups weekly minor and patch changes by ecosystem. Keep majors, rust-toolchain, Forge, solc, Huff, forge-std and CA bundle changes separate. Review checksums, upstream release notes, lockfile diff, features, advisories and licenses. Re-run every [CI job](../.github/workflows/ci.yaml), compare contract artifacts and replay results, then repeat the recovery and rollback checks. Never auto-promote. Record who owns any exception and its expiry.

A disposable [tempfile 3.27.0 update](https://github.com/Stebalien/tempfile/blob/5c8fa12eb584931b4f1bccfde87eb72fbfa7dc61/CHANGELOG.md) from 3.26.0 changed the dev package, getrandom and transitive Windows resolution. The release adjusts handling of relative temporary paths. The isolated Rust and both contract checks passed after rebuilding the mutated fixture test. Re-resolving also selected a different compatible windows-sys version for rustix. The main lockfile retains the original reviewed resolution.
