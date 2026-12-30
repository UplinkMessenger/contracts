// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;
import {TestBase} from "./Vm.sol";
import {ForkVm, CirclePilotToken} from "./StardustSaleFork.t.sol";
import {StardustReserve} from "../src/StardustReserve.sol";
import {StardustBridgeV2} from "../src/StardustBridgeV2.sol";
import {StardustSale} from "../src/StardustSale.sol";

/// Local fork only. No live signatures, accounts or transfers.
contract StardustReserveForkTest is TestBase {
    ForkVm constant fork = ForkVm(address(vm));
    address constant SAFE = 0x39fe23CbFaB7DF7Df07940749596Dc210BAE6D06;
    uint256 constant KEY = 743;
    uint256 constant START = 1799259700 + 1 hours;
    event log_named_uint(string key, uint256 val);

    function test_forkApprovedCapAndFullOpening() public {
        if (fork.envOr("UPLINK_RESERVE_FORK", 0) != 1) {
            fork.skip(true);
            return;
        }
        fork.activeFork();
        assertEq(block.chainid, 143, "local Monad fork");
        StardustReserve stock = new StardustReserve();
        StardustBridgeV2 bridge = stock.bridge();
        StardustSale sale = stock.sale();
        assertEq(
            address(sale).codehash, 0x76b3dc28e8c7df78717a5269b5938811bb03bc01566b066dfaf943755993d307, "sale runtime"
        );
        assertEq(bridge.pendingLimitsAt(), 1799259700, "actual scheduled proposal");
        // Use a synthetic voucher signer in this fork alone. The signing
        // fixture follows the bridge's normal role delay.
        vm.prank(SAFE);
        bridge.setSigner(vm.addr(KEY));
        vm.warp(START);
        bridge.acceptSigner();
        bridge.acceptLimits();
        vm.prank(SAFE);
        stock.approveMonth(202701, 1_000_000 ether);
        for (uint256 i = 1; i <= 7; i++) {
            vm.warp(START + i * 1 days);
            uint256 first = stock.issued() / 50_000 ether;
            bytes memory signatures;
            uint64 deadline = uint64(block.timestamp + 300);
            for (uint256 j = 0; j < stock.due() / 50_000 ether; j++) {
                StardustBridgeV2.Voucher memory item =
                    StardustBridgeV2.Voucher(address(stock), 50_000 ether, stock.voucherId(first + j), deadline);
                (uint8 v, bytes32 r, bytes32 s) = vm.sign(KEY, bridge.digest(item));
                signatures = abi.encodePacked(signatures, r, s, v);
            }
            uint256 before = gasleft();
            stock.fund(first, deadline, signatures);
            emit log_named_uint("fund() gas", before - gasleft());
            assertTrue(bridge.mintable() >= 500_000 ether, "reward room");
        }
        assertEq(stock.token().balanceOf(address(sale)), 1_000_000 ether, "opening");
        vm.prank(SAFE);
        sale.unpause();
        assertEq(sale.available(), 150_000 ether, "daily");
        CirclePilotToken usd = CirclePilotToken(address(sale.usdc()));
        vm.prank(usd.masterMinter());
        assertTrue(usd.configureMinter(address(this), 2_500_000), "synthetic minter");
        address user = address(0xACED);
        assertTrue(usd.mint(user, 2_500_000), "synthetic funds");
        uint256 initial = stock.token().balanceOf(user);
        vm.startPrank(user);
        usd.approve(address(sale), 2_500_000);
        sale.buy(2_500_000, 5_000 ether, block.timestamp + 300);
        vm.stopPrank();
        assertEq(stock.token().balanceOf(user) - initial, 5000 ether, "buyer received");
        assertEq(sale.available(), 145_000 ether, "remaining daily capacity");
    }
}
