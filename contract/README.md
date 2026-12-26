# Local contract compatibility tests

The archived [Huff source](src/sando.huff) is unchanged. The Solidity helper uses locally declared interfaces for token, pair and pool calls. It assumes trusted test callers and tokens. Its callback and transfer assumptions make it unsuitable for deployment or custody. No runtime package includes these fixtures.

## Build and test

On x86-64 Linux, run from the repository root

```sh
git submodule update --init contract/lib/forge-std
scripts/install-contract-tools.sh
export PATH="$PWD/.tools:$PATH"
scripts/offline.sh scripts/ci-contract.sh
scripts/offline.sh scripts/ci-contract.sh baseline
```

The [installer](../scripts/install-contract-tools.sh) verifies each distribution SHA-256, extracts Forge and Anvil 1.11.0 and Huff Neo 1.7.3 under `.tools/`, and installs solc 0.9.0 and 0.8.39 in the local SVM cache. The only gitlink is forge-std 1.18.0 at `429be6ed31a005436cf769b5919680a53d3cefac`. Its imported sources compiled unchanged under both compilers. The original project pragmas excluded 0.9. The owned files now permit both lines and the profiles select exact compilers.

In this directory, `forge test --offline` uses solc 0.9.0 and Shanghai. Use `FOUNDRY_PROFILE=post_cancun forge test --offline` for Cancun and `FOUNDRY_PROFILE=baseline forge test --offline` for 0.8.39. Both compiler jobs run both hardforks. Optimization uses 200 runs and fuzzing uses 1,000. FFI is disabled. Read access is limited to the contract fixture directory.

The Huff tests install the checked-in runtime on the local VM. They check authorization, malformed calldata, balances and destruction. The destruction test settles the call before inspecting code and balances in the next transaction, following [EIP-6780](https://eips.ethereum.org/EIPS/eip-6780). V2 and token doubles exercise the helper without an external chain.

## Artifact provenance

From the root, run `scripts/contract-fixtures.py` with the pinned tools on PATH. It performs two independent builds and compares the creation and runtime bytes and [manifest](../fixtures/contracts/manifest.json). Only use `--write` for an intentional, reviewed fixture change. The Huff flags are `-e shanghai -b` and `-e shanghai -r` with no jump relaxation. `hnc src/sando.huff -e shanghai -l` preserved the callback offset 0xfa and the recovery offsets 0x32 and 0x37. The archived compiler was unavailable for a byte-for-byte comparison. Retired trading paths are outside the compatibility claim.

## Optional archive check

From this directory, privately export `ARCHIVE_RPC` and run `FOUNDRY_PROFILE=fork forge test --match-contract ArchiveTest`. This selects chain 1 at block 17,401,880, checks the parent hash against the recorded block and rolls back to 17,401,879 to inspect historical code. A mismatched chain or hash fails. Run only on a trusted machine. The CI jobs supply no endpoint.
