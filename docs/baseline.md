# Reference inventory · RS-01

Frozen at `eebeb43ba8f912c754cde2259fd87cfa505723b0`. Use `git show eebeb43b:<path>` for the original sources. Both repository licenses and the local contract SPDX headers are MIT. Rust used edition 2021, an implicit virtual workspace resolver, no pinned compiler and no tracked lock. Forge used solc 0.8.15, auto detection off, optimizer 200, Shanghai, FFI on, a top-level 1,000 fuzz runs setting and localhost 8545. CI selected nightly Forge and Huff.

Original gitlinks from `git ls-tree eebeb43b:contract/lib` and repository licenses at those revisions follow. Only forge-std is needed by the new tests. The helper uses narrow local interfaces for the methods it actually calls.

| Module | Original revision | Repository license |
| --- | --- | --- |
| forge-std | e8a047e3f40f13fa37af6fe14e6e06283d9a060e | MIT or Apache-2.0 |
| foundry-huff | e691315769147cffb6245536e039e590aed78455 | Apache-2.0 |
| solmate | bfc9c25865a274a7827fea5abf6e4fb64fc64e6c | AGPL-3.0 |
| v2-core | 4dd59067c76dea4a0e8e4bfdda41877a6b16dedc | GPL-3.0 |
| v2-periphery | 0335e8f7e1bd1e8d8329fd300aea2ef2f36dd19f | GPL-3.0 |
| v3-core | e3589b192d0be27e100cd0daaf6c97204fdb1899 | BUSL-1.1 at revision, see its change terms and interface notices |
| v3-periphery | 80f26c86c57b8a5e4b913f42844d4c8bd274d058 | GPL-2.0 |

## Original tests

All 21 original cases are **unverified**. This inventory comes from source inspection. The two missing forks prevent a faithful Rust build. Original node requirements are shown below. The helper suite also needed mainnet code and funding even though it never selected a fork itself.

| Original case | Original environment | Disposition and reason |
| --- | --- | --- |
| test_block_collector_sends_blocks | local Anvil | Replaced by confirmed RPC and continuity tests |
| test_mempool_collector_sends_txs | local Anvil | Retired, pending transactions and writes excluded |
| can_sandwich_uni_v2 | archive WS | Replaced by recorded event and receipt verification |
| can_sandwich_sushi_swap | archive WS | Retired, strategy execution removed |
| can_sandwich_multi_v2_swaps | archive WS | Replaced by ordered log and transaction state comparisons |
| can_sandwich_uni_v3 | archive WS | Replaced by historical decoding, no strategy execution |
| testRecoverEth | archive 17401879 | Retained with local balances |
| testSepukku | archive 17401879 | Replaced with pre/post Cancun state assertions |
| testRecoverWeth | archive 17401879 | Retained using a local token |
| testUnauthorizedAccessToCallback | archive 17401879 | Retained with balance invariants |
| testV3FrontrunWeth1 | archive 17401879 | Retired, trade generation removed |
| testV3FrontrunWeth0 | archive 17401879 | Retired, trade generation removed |
| testV3BackrunWeth0 | archive 17401879 | Retired, trade generation removed |
| testV3BackrunWeth1 | archive 17401879 | Retired, trade generation removed |
| testV2FrontrunWeth0 | archive 17401879 | Retired, trade generation removed |
| testV2FrontrunWeth1 | archive 17401879 | Retired, trade generation removed |
| testV2BackrunWeth0 | archive 17401879 | Retired, trade generation removed |
| testV2BackrunWeth1 | archive 17401879 | Retired, trade generation removed |
| testUniswapV3 | mainnet fork | Replaced by local callback checks |
| testUniswapV2 | mainnet fork | Replaced by local reserve, transfer and revert checks |
| testGetLilRouterCode | mainnet fork setup | Replaced by reproducible artifact hashes |

## Rust migration boundary

Retire the pending collector, executor, override middleware, bot, sando state manager, transaction encoders, packing helpers, legacy constants, sandwich simulators and inspector. Their callers depended on executing new orders, fork internals or signing. Replace the engine, block collector, shared types, block and pool managers, simulator and binary initialization with confirmed reads, local reports and fixture replay. Keep the six JSON ABIs as decoder inputs. No archived implementation belongs in the release build.
