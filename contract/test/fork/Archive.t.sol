// SPDX-License-Identifier: MIT
pragma solidity >=0.8.15 <0.10.0;

import {Test} from "forge-std/Test.sol";

contract ArchiveTest is Test {
    function testRecordedBlock() public {
        // Verify the target via its child before inspecting historical state.
        vm.createSelectFork(vm.envString("ARCHIVE_RPC"), 17401880);
        assertEq(block.chainid, 1);
        assertEq(block.number, 17401880);
        assertEq(blockhash(17401879), 0x84f7c7f15f42dada1acbdb6f302218816825e8ce3090707341280f0c850c6b9b);
        vm.rollFork(17401879);
        assertEq(block.number, 17401879);
        assertGt(address(0x967da4048cD07aB37855c090aAF366e4ce1b9F48).code.length, 0);
    }
}
