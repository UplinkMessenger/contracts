// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {TeamUplinkMainnet} from "../src/TeamUplinkMainnet.sol";
import {TestBase} from "./Vm.sol";

interface TeamTestVm {
    function etch(address target, bytes calldata code) external;
}

contract TeamUplinkMainnetTest is TestBase {
    address private constant SAFE = 0x39fe23CbFaB7DF7Df07940749596Dc210BAE6D06;
    address private constant FIRST = 0x4Da0e2113680004e1E2589eaA4Fd0Fb4E7105b14;
    address private constant SECOND = 0xcF7925847590b58331147569B6c1d703EDFDAF95;

    function testRequiresMainnetAndADeployedOwner() public {
        vm.chainId(143);
        vm.expectRevert(TeamUplinkMainnet.WrongNetworkOrOwner.selector);
        new TeamUplinkMainnet();
        TeamTestVm(address(vm)).etch(SAFE, hex"00");
        vm.chainId(10143);
        vm.expectRevert(TeamUplinkMainnet.WrongNetworkOrOwner.selector);
        new TeamUplinkMainnet();
    }

    function testImportsOnlyRecordedReviewersAndRetainsSafeControl() public {
        vm.chainId(143);
        TeamTestVm(address(vm)).etch(SAFE, hex"00");
        TeamUplinkMainnet team = new TeamUplinkMainnet();
        (uint256 chain, address[] memory members) = team.admins();
        assertEq(chain, 143, "chain");
        assertEq(team.owner(), SAFE, "Safe owner");
        assertEq(team.pendingOwner(), address(0), "pending owner");
        assertEq(members.length, 2, "roster size");
        assertEq(members[0], FIRST, "first reviewer");
        assertEq(members[1], SECOND, "second reviewer");
        assertTrue(!team.isAdmin(SAFE) && !team.isAdmin(address(this)), "no extra admins");
        vm.expectRevert();
        team.setAdmin(SECOND, false);
        vm.prank(FIRST);
        vm.expectRevert();
        team.setAdmin(SECOND, false);
        vm.prank(SAFE);
        team.setAdmin(SECOND, false);
        assertTrue(team.isAdmin(FIRST) && !team.isAdmin(SECOND), "reviewer removed");
    }
}
