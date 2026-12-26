// SPDX-License-Identifier: MIT
pragma solidity >=0.8.15 <0.10.0;

import {Test} from "forge-std/Test.sol";

contract TestToken {
    mapping(address => uint256) public balanceOf;

    function mint(address owner, uint256 amount) external {
        balanceOf[owner] += amount;
    }

    function transfer(address to, uint256 amount) external returns (bool) {
        balanceOf[msg.sender] -= amount;
        balanceOf[to] += amount;
        return true;
    }
}

abstract contract HuffFixture is Test {
    address internal constant OWNER = 0x7E5F4552091A69125d5DfCb7b8C2659029395Bdf;
    address internal constant SUBJECT = address(0x5151);
    TestToken internal constant WETH = TestToken(0xC02aaA39b223FE8D0A0e5C4F27eAD9083C756Cc2);

    function setUp() public virtual {
        vm.etch(SUBJECT, vm.parseBytes(vm.trim(vm.readFile("../fixtures/contracts/sando.runtime.hex"))));
        vm.deal(SUBJECT, 3 ether);
        vm.deal(OWNER, 0);
        vm.etch(address(WETH), type(TestToken).runtimeCode);
        WETH.mint(SUBJECT, 17);
    }
}

contract SandoTest is HuffFixture {
    function testRecoverEth() public {
        vm.prank(OWNER);
        (bool ok,) = SUBJECT.call(hex"32");
        assertTrue(ok);
        assertEq(SUBJECT.balance, 0);
        assertEq(OWNER.balance, 3 ether);
    }

    function testRecoverWeth() public {
        vm.prank(OWNER);
        (bool ok,) = SUBJECT.call(abi.encodePacked(hex"37", uint256(17)));
        assertTrue(ok);
        assertEq(WETH.balanceOf(SUBJECT), 0);
        assertEq(WETH.balanceOf(OWNER), 17);
    }

    function testUnauthorizedAccessToCallback(address caller, bytes32 poolKey) public {
        vm.prank(caller);
        (bool ok,) = SUBJECT.call(abi.encodePacked(hex"fa", uint256(7), uint256(9), hex"01", WETH, poolKey));
        assertFalse(ok);
        assertEq(WETH.balanceOf(SUBJECT), 17);
    }

    function testRejectUnauthorizedRecovery() public {
        (bool ok, bytes memory reason) = SUBJECT.call(hex"32");
        assertFalse(ok);
        assertEq(reason, hex"000000");
        assertEq(SUBJECT.balance, 3 ether);
    }

    function testMalformedInput() public {
        (bool ok,) = SUBJECT.call{gas: 100000}(hex"ff");
        assertFalse(ok);
        assertEq(SUBJECT.balance, 3 ether);
        assertEq(WETH.balanceOf(SUBJECT), 17);
    }
}

// setUp and the test execute in distinct transactions. Deletion is visible only after settlement.
contract DestructionTest is HuffFixture {
    function setUp() public override {
        super.setUp();
        vm.prank(OWNER);
        (bool ok,) = SUBJECT.call(hex"2d");
        require(ok);
    }

    function testSepukku() public view {
        assertEq(SUBJECT.balance, 0);
        assertEq(OWNER.balance, 3 ether);
        if (keccak256(bytes(vm.getEvmVersion())) == keccak256("shanghai")) {
            assertEq(SUBJECT.code.length, 0);
        } else {
            assertEq(vm.getEvmVersion(), "cancun");
            assertGt(SUBJECT.code.length, 0);
        }
    }
}
