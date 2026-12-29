// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {StardustMainnet} from "../src/StardustMainnet.sol";
import {StardustV2} from "../src/StardustV2.sol";
import {StardustBridgeV2} from "../src/StardustBridgeV2.sol";
import {TestBase} from "./Vm.sol";

contract MockOwner {}

contract StardustMainnetTest is TestBase {
    address private safe;
    address[] private wallets;
    uint256[] private amounts;
    uint256 private constant HEIGHT = 92485442;
    bytes32 private constant BLOCK = bytes32(uint256(91));
    address private constant TOKEN = 0xaeeA20c8B730bE209a62D8D82375662ac8A1D7ab;

    function setUp() public {
        vm.chainId(143);
        safe = address(new MockOwner());
        wallets.push(address(100));
        wallets.push(address(200));
        amounts.push(1);
        amounts.push(10 ether - 1);
    }

    function digest() private view returns (bytes32) {
        return keccak256(abi.encode(uint256(10143), TOKEN, HEIGHT, BLOCK, uint256(10 ether), wallets, amounts));
    }

    function create(bytes32 expected) private returns (StardustMainnet) {
        return new StardustMainnet(safe, address(890), HEIGHT, BLOCK, 10 ether, wallets, amounts, expected);
    }

    function test_importExactUnitsAndNoDeployerPrivileges() public {
        StardustMainnet token = create(digest());
        require(token.balanceOf(wallets[0]) == 1 && token.balanceOf(wallets[1]) == 10 ether - 1);
        require(token.totalSupply() == 10 ether && token.snapshotHash() == digest());
        require(token.owner() == safe && token.minter() == address(0) && token.spender() == address(0));
        vm.expectRevert();
        token.mint(address(100), 1);
        vm.expectRevert();
        token.setSpender(address(123));
    }

    function signature(uint256 key, bytes32 hash) private pure returns (bytes memory) {
        (uint8 v, bytes32 r, bytes32 s) = vm.sign(key, hash);
        return abi.encodePacked(r, s, v);
    }

    function test_mainnetSetupAndSponsoredPayoutWithSeparateRoles() public {
        StardustMainnet token = create(digest());
        uint256 issuer = 34;
        uint256 user = 62;
        address payer = address(345);
        StardustBridgeV2 bridge = new StardustBridgeV2(
            token, vm.addr(issuer), address(890), safe, 50_000 ether, 500_000 ether, 5_000_000 ether
        );
        vm.prank(safe);
        token.setMinter(address(bridge));
        vm.prank(safe);
        token.setSpender(payer);
        assertEq(bridge.owner(), token.owner(), "same Safe");
        uint64 deadline = uint64(block.timestamp + 1 days);
        StardustBridgeV2.Voucher memory grant = StardustBridgeV2.Voucher(
            vm.addr(user), 5000 ether, keccak256("slot-1"), deadline
        );
        bytes memory voucher = signature(issuer, bridge.digest(grant));
        vm.prank(payer);
        bridge.claim{gas: 170_000}(grant, voucher);
        vm.expectRevert();
        vm.prank(payer);
        bridge.claim(grant, voucher);
        assertEq(token.balanceOf(grant.to), 5000 ether, "paid once");
        assertEq(bridge.mintable(), 495_000 ether, "one budget charge");
        StardustV2.SignedTransfer memory payment = StardustV2.SignedTransfer(
            grant.to, wallets[0], 2 ether, 0, deadline
        );
        bytes memory authorization = signature(user, token.transferDigest(payment));
        vm.prank(payer);
        token.transferWithSig{gas: 120_000}(payment, authorization);
        assertEq(token.balanceOf(wallets[0]), 2 ether + 1, "fraction preserved");
        assertEq(token.totalSupply(), 5010 ether, "import and one payment");
    }

    function test_rejectDuplicatePartialOrChangedSnapshot() public {
        bytes32 original = digest();
        amounts[0] = 2;
        vm.expectRevert(StardustMainnet.BadSnapshot.selector);
        create(digest());
        amounts[1] -= 1;
        vm.expectRevert(StardustMainnet.BadSnapshot.selector);
        create(original);
        wallets[1] = wallets[0];
        vm.expectRevert(StardustMainnet.BadSnapshot.selector);
        create(digest());
    }

    function test_rejectOtherNetworksAndBareOwners() public {
        vm.chainId(10143);
        vm.expectRevert(StardustMainnet.WrongNetworkOrRoles.selector);
        create(digest());
        vm.chainId(143);
        safe = address(123);
        vm.expectRevert(StardustMainnet.WrongNetworkOrRoles.selector);
        create(digest());
    }
}
