// SPDX-License-Identifier: MIT
pragma solidity >=0.8.0 <0.10.0;

import {Test} from "forge-std/Test.sol";
import {LilRouter} from "../src/LilRouter.sol";
import {TestToken} from "./Sando.t.sol";

contract Pair {
    TestToken internal immutable output;

    constructor(TestToken token) {
        output = token;
    }

    function getReserves() external pure returns (uint112, uint112, uint32) {
        return (1000, 1000, 1);
    }

    function swap(uint256 amount0, uint256 amount1, address to, bytes calldata) external {
        require(output.transfer(to, amount0 + amount1));
    }
}

contract LilRouterTest is Test {
    LilRouter internal router;
    TestToken internal input;
    TestToken internal output;
    Pair internal pair;

    function setUp() public {
        router = new LilRouter();
        input = new TestToken();
        output = new TestToken();
        pair = new Pair(output);
        input.mint(address(pair), 1000);
        output.mint(address(pair), 1000);
        input.mint(address(router), 100);
    }

    function testUniswapV2() public {
        (uint256 quoted, uint256 received) =
            router.calculateSwapV2(100, address(pair), address(input), address(output));
        assertEq(quoted, 90);
        assertEq(received, quoted);
        assertEq(input.balanceOf(address(pair)), 1100);
        assertEq(output.balanceOf(address(pair)), 910);
        assertEq(input.balanceOf(address(router)), 0);
    }

    function testEmptyTransferReverts() public {
        vm.expectRevert("UniswapV2Library: INSUFFICIENT_INPUT_AMOUNT");
        router.calculateSwapV2(0, address(pair), address(input), address(output));
        assertEq(input.balanceOf(address(router)), 100);
    }

    function testUniswapV3InvalidDelta() public {
        vm.expectRevert();
        router.uniswapV3SwapCallback(0, 0, abi.encode(true, address(input)));
        assertEq(input.balanceOf(address(router)), 100);
    }
}
