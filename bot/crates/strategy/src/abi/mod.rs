//! ABI data types only. No RPC bindings or wallet integration.
use alloy_sol_types::sol;

sol!(Erc20, "src/abi/IERC20.abi");
sol!(UniswapV2Pair, "src/abi/IUniswapV2Pair.abi");
sol!(UniswapV2Factory, "src/abi/IUniswapV2Factory.abi");
sol!(UniswapV2Router, "src/abi/IUniswapV2Router.abi");
sol!(UniswapV3Pool, "src/abi/IUniswapV3Pool.abi");
sol!(UniswapV3Factory, "src/abi/IUniswapV3Factory.abi");

// Older contracts can emit the same topic without indexed addresses.
sol! { event Transfer(address from, address to, uint256 valueOrId); }
