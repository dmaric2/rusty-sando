# Changelog

## 0.2.0 candidate · 2026-12-27

- Replaced pending-order processing, signing, relay submission and debug switches with explicit confirmed monitoring and offline historical replay.
- Migrated all three packages to Rust 2024, Alloy and published REVM. Pinned dependencies and toolchains.
- Added checksummed report snapshots, reorganization recovery, health reporting, historical fixtures and differential replay tests.
- Removed the localhost and FFI requirements from default Forge tests. Qualified Solidity 0.9.0 while retaining the 0.8.39 comparison profile.
- Added isolated CI checks, supply-chain review, a non-root OCI package and a recovery trial.
- Recheck complete confirmed headers, preserve each backfilled report within small retention windows and count malformed and unknown logs per interval.
- Added independent receipt comparison, interrupted checkpoint tests and an accelerated 7,200-block workload.
- Added offline package verification and a redacted trial report that checks the captured history, independent results and checkpoint restarts.

Existing private-key configurations, relay settings and cfmms checkpoints have no migration path into the new service. Use a new state directory and read-only RPC credentials. The [reference inventory](docs/baseline.md) records retired behavior.
