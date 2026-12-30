// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {SaleVm, SaleDust, SaleDollars} from "./StardustSale.t.sol";
import {StardustSale} from "../src/StardustSale.sol";
import {StardustReserve} from "../src/StardustReserve.sol";
import {StardustBridgeV2} from "../src/StardustBridgeV2.sol";
import {TestBase} from "./Vm.sol";

contract StardustReserveTest is TestBase {
    uint256 constant JAN = 1798761600;
    uint256 constant KEY = 154;
    address constant GUARD = address(0xDA);
    address constant BUYER = address(0xBEEF);
    SaleDust constant dust = SaleDust(0x6Dea2DbD05C2d5d535C861dEcc7d3C13263f93FD);
    SaleDollars constant usd = SaleDollars(0x754704Bc059F8C67012fEd69BC8A327a5aafb603);
    StardustBridgeV2 bridge;
    StardustReserve stock;
    StardustSale sale;

    function setUp() public {
        vm.warp(JAN);
        vm.chainId(143);
        SaleVm(address(vm)).etch(address(usd), address(new SaleDollars()).code);
        SaleVm(address(vm)).etch(address(dust), address(new SaleDust()).code);
        dust.initializeFixture(GUARD);
        bridge = new StardustBridgeV2(
            dust, vm.addr(KEY), GUARD, address(this), 50_000 ether, 500_000 ether, 5_000_000 ether
        );
        dust.setMinter(address(bridge));
        stock = new StardustReserve();
        sale = stock.sale();
        usd.fund(BUYER, 10_000e6);
        bridge.setLimits(50_000 ether, 650_000 ether);
    }

    function _start(uint256 budget) internal {
        vm.warp(JAN + 7 days);
        bridge.acceptLimits();
        stock.approveMonth(202701, budget);
    }

    function _voucher(uint256 index) internal view returns (StardustBridgeV2.Voucher memory) {
        return
            StardustBridgeV2.Voucher(
                address(stock), 50_000 ether, stock.voucherId(index), uint64(block.timestamp + 300)
            );
    }

    function _sign(StardustBridgeV2.Voucher memory voucher) internal returns (bytes memory) {
        (uint8 v, bytes32 r, bytes32 s) = vm.sign(KEY, bridge.digest(voucher));
        return abi.encodePacked(r, s, v);
    }

    function _fund() internal {
        uint256 first = stock.issued() / 50_000 ether;
        uint256 n = stock.due() / 50_000 ether;
        bytes memory sigs;
        for (uint256 i = 0; i < n; i++) sigs = bytes.concat(sigs, _sign(_voucher(first + i)));
        stock.fund(first, uint64(block.timestamp + 300), sigs);
    }

    function _opening() internal {
        _start(2_000_000 ether);
        for (uint256 i = 1; i <= 7; i++) {
            vm.warp(JAN + 7 days + i * 1 days);
            assertEq(stock.due(), i == 7 ? 100_000 ether : 150_000 ether, "daily tranche");
            _fund();
            assertEq(stock.due(), 0, "no replay");
            assertEq(dust.balanceOf(address(sale)), i == 7 ? 1_000_000 ether : 0, "opening delivery");
        }
    }

    function _buy(uint256 whole) internal {
        uint256 usdc = whole * 500;
        vm.startPrank(BUYER);
        usd.approve(address(sale), usdc);
        sale.buy(usdc, whole * 1 ether, block.timestamp + 600);
        vm.stopPrank();
    }

    function testOpeningAndRollingDay() public {
        vm.expectRevert(StardustReserve.BadTerms.selector);
        stock.approveMonth(202701, 1_000_000 ether);
        _opening();
        assertEq(dust.totalSupply(), 1_000_000 ether, "supply");
        assertEq(dust.balanceOf(address(stock)), 0, "no staged balance");
        assertEq(sale.available(), 0, "owner must open");
        sale.unpause();
        assertEq(sale.available(), 150_000 ether, "daily sales");
        _buy(150_000);
        assertEq(usd.balanceOf(stock.TREASURY()), 75e6, "exact proceeds");
        vm.warp(block.timestamp + 1 days - 1);
        assertEq(sale.available(), 0, "no midnight reset");
        assertEq(stock.due(), 0, "zero sales allowance is not low inventory");
        // This sale conservatively retains all of the purchase hour.
        vm.warp(JAN + 15 days);
        assertEq(sale.available(), 0, "original hour still counted");
        vm.warp(JAN + 15 days + 1 hours);
        assertEq(sale.available(), 150_000 ether, "new rolling allowance");
    }

    function testStrictThresholdAndRefill() public {
        _opening();
        sale.unpause();
        for (uint256 i = 0; i < 6; i++) {
            _buy(150_000);
            vm.warp(JAN + 14 days + (i + 1) * 25 hours);
            assertEq(stock.due(), 0, "no top up yet");
        }
        _buy(50_000);
        assertEq(stock.due(), 0, "not below 50000");
        _buy(1);
        assertEq(stock.due(), 150_000 ether, "eligible");
        _fund();
        assertEq(dust.balanceOf(address(sale)), 199_999 ether, "exact top up");
        assertEq(sale.available(), 99_999 ether, "no allowance reset");
        assertEq(stock.due(), 0, "one delivery per day");
        assertEq(bridge.mintable(), 500_000 ether, "protected reward capacity");
        assertEq(stock.remaining(), 850_000 ether, "month includes opening");
    }

    function testNoCatchupBudgetRolloverAndPause() public {
        _start(150_000 ether);
        assertEq(stock.due(), 0, "wait 24 hours");
        vm.warp(JAN + 20 days);
        _fund();
        vm.warp(JAN + 23 days);
        assertEq(stock.due(), 0, "monthly budget");
        vm.expectRevert(StardustReserve.BadTerms.selector);
        stock.approveMonth(202701, 150_000 ether);
        vm.warp(JAN + 31 days);
        assertEq(stock.due(), 0, "expired");
        stock.approveMonth(202702, 300_000 ether);
        vm.prank(GUARD);
        stock.halt();
        assertEq(stock.due(), 0, "halt");
        stock.resume();
        _fund();
        assertEq(stock.issued(), 300_000 ether, "only one more delivery");
        stock.halt();
        stock.retire();
        assertEq(dust.balanceOf(address(this)), 300_000 ether, "return only to Safe");
        vm.expectRevert(StardustReserve.BadTerms.selector);
        stock.resume();
    }

    function testNoPartialOnInvalidSignatures() public {
        _start(150_000 ether);
        vm.warp(JAN + 8 days);
        bytes memory sig = _sign(_voucher(0));
        vm.expectRevert();
        stock.fund(0, uint64(block.timestamp + 300), bytes.concat(sig, sig, sig));
        assertEq(dust.totalSupply(), 0, "atomic");
        assertEq(stock.issued(), 0, "no debit");
        assertEq(stock.remaining(), 150_000 ether, "budget restored");
    }

    function testDirectVoucherPaysOnlyReserveAndIsCountedOnce() public {
        _start(150_000 ether);
        vm.warp(JAN + 8 days);
        StardustBridgeV2.Voucher memory v = _voucher(0);
        bridge.claim(v, _sign(v));
        _fund();
        assertEq(dust.totalSupply(), 150_000 ether, "reconciled without duplicate");
        assertEq(dust.balanceOf(address(stock)), 150_000 ether, "full tranche");
    }

    function testRewardsFirst() public {
        _start(150_000 ether);
        vm.warp(JAN + 8 days);
        StardustBridgeV2.Voucher memory reward =
            StardustBridgeV2.Voucher(BUYER, 50_000 ether, bytes32(uint256(87)), uint64(block.timestamp + 300));
        bridge.claim(reward, _sign(reward));
        bytes memory sigs = bytes.concat(_sign(_voucher(0)), _sign(_voucher(1)), _sign(_voucher(2)));
        vm.expectRevert(StardustReserve.BadDelivery.selector);
        stock.fund(0, uint64(block.timestamp + 300), sigs);
        assertEq(dust.totalSupply(), 50_000 ether, "reward only");
        assertEq(stock.issued(), 0, "no sale mint");
    }
}
