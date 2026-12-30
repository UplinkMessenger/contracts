// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;
import {StardustV2} from "../src/StardustV2.sol";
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
        StardustV2 token = StardustV2(0x6Dea2DbD05C2d5d535C861dEcc7d3C13263f93FD);
        StardustBridgeV2 old = StardustBridgeV2(token.minter());
        assertEq(old.pendingLimitsAt(), 1799259700, "scheduled proposal");
        StardustBridgeV2 bridge = new StardustBridgeV2(
            token, old.signer(), old.guardian(), SAFE, 500_000 ether, 6_500_000 ether, 6_500_000 ether
        );
        StardustReserve stock = new StardustReserve(bridge);
        StardustSale sale = stock.sale();
        // Local fixture only. The real issuer key stays unchanged.
        vm.startPrank(SAFE);
        old.setLimits(50_000 ether, 500_000 ether);
        token.setMinter(address(bridge));
        bridge.setSigner(vm.addr(KEY));
        vm.stopPrank();
        assertEq(old.pendingLimitsAt(), 0, "superseded increase cancelled");
        _exercise(stock, bridge, token, sale);
    }

    /// UPLINK_RESERVE_FORK=2 with Monad block 135379908, after the deployment.
    function test_deployedReserveOnLocalFork() public {
        if (fork.envOr("UPLINK_RESERVE_FORK", 0) != 2) {
            fork.skip(true);
            return;
        }
        fork.activeFork();
        assertEq(block.chainid, 143, "local Monad fork");
        StardustReserve stock = StardustReserve(0x083bb211762E7aa55f67126BdA3853e16076DAd2);
        StardustBridgeV2 bridge = stock.bridge();
        StardustV2 token = stock.token();
        assertEq(token.pendingMinter(), address(bridge), "pending proposal");
        assertEq(token.pendingMinterAt(), 1799260461, "earliest acceptance");
        assertEq(address(stock.sale()), 0xe85c7ff317eF84f08645d4160209B540D5649E7F, "child sale");
        assertTrue(stock.sale().paused() && stock.sale().available() == 0, "disabled before approval");
        // Only the local fork gets a synthetic voucher signer.
        vm.prank(SAFE);
        bridge.setSigner(vm.addr(KEY));
        _exercise(stock, bridge, token, stock.sale());
    }

    function _exercise(StardustReserve stock, StardustBridgeV2 bridge, StardustV2 token, StardustSale sale) private {
        vm.warp(START);
        token.acceptMinter();
        bridge.acceptSigner();
        vm.prank(SAFE);
        stock.approveMonth(202701, 10_000_000 ether);
        for (uint256 i = 1; i <= 7; i++) {
            vm.warp(START + (i - 1) * 1 days);
            uint256 first = stock.issued() / 500_000 ether;
            bytes memory signatures;
            uint64 deadline = uint64(block.timestamp + 300);
            for (uint256 j = 0; j < stock.due() / 500_000 ether; j++) {
                StardustBridgeV2.Voucher memory item =
                    StardustBridgeV2.Voucher(address(stock), 500_000 ether, stock.voucherId(first + j), deadline);
                (uint8 v, bytes32 r, bytes32 s) = vm.sign(KEY, bridge.digest(item));
                signatures = abi.encodePacked(signatures, r, s, v);
            }
            uint256 before = gasleft();
            stock.fund(first, deadline, signatures);
            emit log_named_uint("fund() gas", before - gasleft());
            assertTrue(bridge.mintable() >= 5_000_000 ether, "reward room");
        }
        assertEq(stock.token().balanceOf(address(sale)), 10_000_000 ether, "opening");
        vm.prank(SAFE);
        sale.unpause();
        assertEq(sale.available(), 1_500_000 ether, "daily");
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
        assertEq(sale.available(), 1_495_000 ether, "remaining daily capacity");
    }
}
