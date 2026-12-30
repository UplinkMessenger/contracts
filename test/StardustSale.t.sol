// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {ERC20} from "@openzeppelin/contracts/token/ERC20/ERC20.sol";
import {ReentrancyGuard} from "@openzeppelin/contracts/utils/ReentrancyGuard.sol";
import {StardustV2} from "../src/StardustV2.sol";
import {StardustSale as Sale} from "../src/StardustSale.sol";
import {TestBase} from "./Vm.sol";

interface SaleVm {
    function etch(address target, bytes calldata code) external;
    function cool(address target) external;
}

/// @dev Copy code to the pinned addresses on an isolated chain. No RPC or external assets.
contract SaleDollars is ERC20 {
    enum Behavior {
        Normal,
        Charge,
        NoOp,
        RestoreAllowance,
        Reenter
    }

    Behavior public behavior;
    bool public rejectedNested;

    constructor() ERC20("Mock USD Coin", "USDC") {}

    function decimals() public pure override returns (uint8) {
        return 6;
    }

    function fund(address buyer, uint256 amount) external {
        _mint(buyer, amount);
    }

    function simulate(Behavior next) external {
        behavior = next;
    }

    function transferFrom(address from, address to, uint256 amount) public override returns (bool) {
        if (behavior == Behavior.NoOp) return true;
        if (behavior == Behavior.Reenter) {
            (bool ok, bytes memory reason) =
                msg.sender.call(abi.encodeCall(Sale.buy, (amount, 1_000 ether, block.timestamp + 100)));
            rejectedNested = !ok && bytes4(reason) == ReentrancyGuard.ReentrancyGuardReentrantCall.selector;
        }
        bool success = super.transferFrom(from, to, amount);
        if (behavior == Behavior.RestoreAllowance) _approve(from, msg.sender, amount);
        if (behavior == Behavior.Charge) _burn(to, 1);
        return success;
    }
}

contract SaleDust is StardustV2 {
    bool public short;

    constructor() StardustV2("Stardust", "SDUST", 1_000_000_000 ether, msg.sender, address(0xDA)) {}

    function initializeFixture(address emergency) external {
        require(owner() == address(0));
        _transferOwnership(msg.sender);
        guardian = emergency;
    }

    function shortDeliveries() external {
        short = true;
    }

    function transfer(address to, uint256 amount) public override returns (bool) {
        return super.transfer(to, short ? amount - 1 : amount);
    }
}

abstract contract SaleFixture is TestBase {
    SaleDollars internal constant usd = SaleDollars(0x754704Bc059F8C67012fEd69BC8A327a5aafb603);
    SaleDust internal constant dust = SaleDust(0x6Dea2DbD05C2d5d535C861dEcc7d3C13263f93FD);
    address internal constant TREASURY = address(0xFEE);
    address internal constant GUARDIAN = address(0xDA);
    address internal constant BUYER = address(0xBEEF);
    address internal constant OTHER = address(0xBABE);
    uint256 internal constant START = 1_800_000_000;
    uint256 internal constant ONE = 1_000_000;
    uint256 internal constant FULL = 10_000 ether;
    uint256 internal constant STOCK = 42_000 ether;
    Sale internal sale;

    function setUp() public {
        vm.warp(START);
        vm.chainId(143);
        SaleVm(address(vm)).etch(address(usd), address(new SaleDollars()).code);
        SaleVm(address(vm)).etch(address(dust), address(new SaleDust()).code);
        dust.initializeFixture(GUARDIAN);
        dust.setMinter(address(this));
        dust.mint(address(this), 5_000_000 ether);
        usd.fund(BUYER, 10_000 * ONE);
        sale = new Sale(TREASURY, 1_000, FULL);
    }

    function _open() internal {
        dust.transfer(address(sale), STOCK);
        sale.unpause();
    }

    function _allow(uint256 amount) internal {
        vm.prank(BUYER);
        usd.approve(address(sale), amount);
    }

    function _buy(uint256 amount, uint256 output) internal returns (uint256) {
        vm.prank(BUYER);
        return sale.buy(amount, output, block.timestamp + 600);
    }

    function _unchanged() internal view {
        assertEq(usd.balanceOf(TREASURY), 0, "no treasury credit");
        assertEq(usd.balanceOf(BUYER), 10_000 * ONE, "no buyer loss");
        assertEq(dust.balanceOf(BUYER), 0, "no partial delivery");
        assertEq(dust.balanceOf(address(sale)), STOCK, "no reserve change");
        assertEq(sale.available(), FULL, "no budget change");
    }
}

contract StardustSaleGovernanceTest is SaleFixture {
    function test_deploymentPinsBothAssetsAndStartsPaused() public {
        assertTrue(sale.paused(), "off at deployment");
        assertEq(address(sale.usdc()), address(usd), "USDC");
        assertEq(address(sale.token()), address(dust), "SDUST");
        assertEq(sale.treasury(), TREASURY, "destination");
        assertEq(sale.rate(), 1_000, "whole tokens per USDC");
        assertEq(sale.dailyLimit(), FULL, "base units");
        assertEq(sale.available(), 0, "sale closed");
        assertTrue(dust.minter() != address(sale) && dust.spender() != address(sale), "no special privileges");
        dust.transfer(address(sale), STOCK);
        _allow(ONE);
        vm.expectRevert(Sale.Unavailable.selector);
        _buy(ONE, 1_000 ether);
        sale.unpause();
        _unchanged();
    }

    function test_rejectsBadPinsDestinationBudgetAndRate() public {
        vm.chainId(10143);
        vm.expectRevert(Sale.BadConfiguration.selector);
        new Sale(TREASURY, 1_000, FULL);
        vm.chainId(143);
        vm.expectRevert(Sale.BadConfiguration.selector);
        new Sale(address(0), 1_000, FULL);
        vm.expectRevert(Sale.BadConfiguration.selector);
        new Sale(address(usd), 1_000, FULL);
        vm.expectRevert(Sale.BadConfiguration.selector);
        new Sale(address(dust), 1_000, FULL);
        vm.expectRevert(Sale.BadConfiguration.selector);
        new Sale(TREASURY, 1_000, FULL + 1);
        vm.expectRevert(Sale.BadConfiguration.selector);
        new Sale(TREASURY, 1_000, 2_000_001 ether);
        vm.expectRevert(Sale.BadRate.selector);
        new Sale(TREASURY, 0, FULL);
        vm.expectRevert(Sale.BadRate.selector);
        new Sale(TREASURY, 1_000, 999 ether);
        vm.expectRevert(Sale.BadRate.selector);
        new Sale(TREASURY, type(uint256).max, FULL);
        SaleVm(address(vm)).etch(address(usd), bytes(""));
        vm.expectRevert(Sale.BadConfiguration.selector);
        new Sale(TREASURY, 1_000, FULL);
    }

    function test_chainOrTokenPauseStopsExecution() public {
        _open();
        _allow(ONE);
        vm.chainId(1);
        vm.expectRevert(Sale.Unavailable.selector);
        _buy(ONE, 1_000 ether);
        vm.chainId(143);
        dust.pause();
        assertEq(sale.available(), 0, "token paused");
        vm.expectRevert(Sale.Unavailable.selector);
        _buy(ONE, 1_000 ether);
        sale.pause();
        vm.expectRevert(Sale.Inactive.selector);
        sale.unpause();
        dust.unpause();
        sale.unpause();
        _unchanged();
    }

    function test_guardianCanOnlyPauseAndOwnerRecoversInventoryWhilePaused() public {
        _open();
        vm.expectRevert();
        sale.withdraw(1 ether);
        vm.prank(OTHER);
        vm.expectRevert(Sale.Unauthorized.selector);
        sale.pause();
        vm.prank(GUARDIAN);
        sale.pause();
        vm.startPrank(GUARDIAN);
        vm.expectRevert(Sale.Unauthorized.selector);
        sale.withdraw(STOCK);
        vm.expectRevert(Sale.Unauthorized.selector);
        sale.unpause();
        vm.expectRevert(Sale.Unauthorized.selector);
        sale.scheduleRate(2_000);
        vm.expectRevert(Sale.Unauthorized.selector);
        sale.applyRate(2_000);
        vm.expectRevert(Sale.Unauthorized.selector);
        sale.cancelRate();
        vm.stopPrank();
        vm.expectRevert(Sale.BadAmount.selector);
        sale.withdraw(STOCK + 1);
        vm.expectRevert(Sale.BadAmount.selector);
        sale.withdraw(0);
        uint256 ownerBefore = dust.balanceOf(address(this));
        sale.withdraw(STOCK);
        assertEq(dust.balanceOf(address(this)), ownerBefore + STOCK, "back to Safe");
        assertEq(dust.balanceOf(address(sale)), 0, "empty reserve");
        assertEq(dust.balanceOf(TREASURY), 0, "USDC treasury cannot draw inventory");
    }

    function test_timelockRejectsEarlyUnexpectedAndStaleRates() public {
        _open();
        _allow(ONE);
        vm.expectRevert(Sale.BadRate.selector);
        sale.scheduleRate(1_000);
        vm.expectRevert(Sale.BadRate.selector);
        sale.scheduleRate(10_001);
        sale.scheduleRate(900);
        assertEq(sale.pendingRateAt(), START + 2 days, "notice");
        vm.warp(START + 2 days - 1);
        vm.expectRevert(Sale.RateNotReady.selector);
        sale.applyRate(900);
        uint256 oldQuote = sale.quote(ONE);
        vm.warp(START + 2 days);
        vm.expectRevert(Sale.RateNotReady.selector);
        sale.applyRate(899);
        sale.applyRate(900);
        assertEq(sale.pendingRate(), 0, "no second application");
        assertEq(sale.rate(), 900, "new rate");
        vm.expectRevert(Sale.QuoteChanged.selector);
        _buy(ONE, oldQuote);
        _unchanged();
        _buy(ONE, sale.quote(ONE));
        assertEq(dust.balanceOf(BUYER), 900 ether, "reviewed new rate");
    }

    function test_replacingCancellingAndExpiringAnnouncements() public {
        sale.scheduleRate(2_000);
        vm.warp(START + 1 days);
        sale.scheduleRate(1_200);
        assertEq(sale.pendingRateAt(), START + 3 days, "notice restarted");
        vm.warp(START + 2 days);
        vm.expectRevert(Sale.RateNotReady.selector);
        sale.applyRate(1_200);
        sale.cancelRate();
        assertEq(sale.pendingRateAt(), 0, "no pending notice");
        vm.warp(START + 3 days);
        vm.expectRevert(Sale.RateNotReady.selector);
        sale.applyRate(1_200);
        sale.scheduleRate(2_000);
        vm.warp(START + 12 days + 1);
        vm.expectRevert(Sale.RateNotReady.selector);
        sale.applyRate(2_000);
        assertEq(sale.rate(), 1_000, "expired proposal cannot change rate");
    }
}

/// Local rehearsal of the pilot after the reserve allocation reaches the Safe.
/// Pranking the Safe tests the caller gate, not the multisig's signature process.
contract StardustSalePilotTest is SaleFixture {
    address internal constant SAFE = 0x39fe23CbFaB7DF7Df07940749596Dc210BAE6D06;
    address internal constant EMERGENCY = 0x52f6207eF126F73Cd4cD0D490d7413A99Aff68a8;
    address internal constant PROCEEDS = 0xBEb2836305Ef8a5D8968200e344C8CC709252A45;
    uint256 internal constant PILOT = 50_000 ether;
    bytes32 internal constant ID = 0xb1d50e672f969df7a38c1ab5942fc979f2d3c9a5569942fa451e1659f22dbd77;

    event PilotApproved(uint256 indexed month, bytes32 indexed id, address indexed recipient, uint256 amount);

    function _pilot() internal returns (Sale) {
        return new Sale(PROCEEDS, 2_000, 2_000_000 ether);
    }

    function test_pilotFundingCheckoutEmergencyAndReconciliation() public {
        SaleVm(address(vm)).etch(SAFE, hex"00");
        dust.setGuardian(EMERGENCY);
        dust.transfer(SAFE, PILOT);
        dust.transferOwnership(SAFE);
        vm.prank(SAFE);
        dust.acceptOwnership();
        uint256 supply = dust.totalSupply();
        sale = _pilot();
        assertEq(sale.pilotMonth(), 0, "no approval on deploy");
        assertEq(sale.pilotRemaining(), 0, "no pilot permissions");
        assertEq(sale.PILOT_ID(), ID, "one global allocation ID");
        vm.expectEmit(true, true, true, true, address(sale));
        emit PilotApproved(202701, ID, SAFE, PILOT);
        vm.prank(SAFE);
        sale.approvePilot(202701);
        assertEq(sale.pilotMonth(), 202701, "UTC approval");
        assertEq(sale.pilotRecipient(), SAFE, "reserve recipient");
        assertEq(sale.pilotRemaining(), PILOT, "one allocation");
        vm.prank(SAFE);
        vm.expectRevert(Sale.BadPilot.selector);
        sale.unpause();
        vm.prank(SAFE);
        dust.transfer(address(sale), PILOT);
        assertEq(sale.available(), 0, "funding must not activate sales");
        vm.prank(PROCEEDS);
        vm.expectRevert(Sale.Unauthorized.selector);
        sale.unpause();
        vm.prank(SAFE);
        sale.unpause();
        assertEq(sale.available(), PILOT, "only the pilot is funded");

        uint256 payment = 2_500_000;
        uint256 output = 5_000 ether;
        _allow(payment);
        _buy(payment, output);
        _allow(payment);
        vm.prank(EMERGENCY);
        sale.pause();
        vm.expectRevert(Sale.Unavailable.selector);
        _buy(payment, output);
        assertEq(usd.allowance(BUYER, address(sale)), payment, "unused approval can still be revoked");
        _allow(0);
        vm.prank(PROCEEDS);
        vm.expectRevert(Sale.Unauthorized.selector);
        sale.withdraw(PILOT - output);
        vm.prank(SAFE);
        sale.withdraw(PILOT - output);
        assertEq(usd.balanceOf(PROCEEDS), payment, "exactly one treasury payment");
        assertEq(usd.balanceOf(BUYER), 10_000 * ONE - payment, "exactly one debit");
        assertEq(dust.balanceOf(BUYER), output, "buyer retains completed delivery");
        assertEq(dust.balanceOf(SAFE), PILOT - output, "Safe recovers unsold stock");
        assertEq(dust.balanceOf(address(sale)), 0, "empty reserve after rollback");
        assertEq(sale.pilotRemaining(), PILOT - output, "only confirmed purchases count");
        assertEq(dust.totalSupply(), supply, "no mint or burn in sale lifecycle");
        assertTrue(sale.paused(), "rollback must keep the sale closed");
        vm.warp(START + 31 days);
        vm.prank(SAFE);
        vm.expectRevert(Sale.BadPilot.selector);
        sale.approvePilot(202702);
    }

    function test_onlyOwnerBeforeActivationWithExactTermsAndNoPendingRate() public {
        Sale wrongRate = new Sale(PROCEEDS, 2_001, 2_000_000 ether);
        Sale wrongLimit = new Sale(PROCEEDS, 2_000, 1_999_999 ether);
        Sale wrongDestination = new Sale(TREASURY, 2_000, 2_000_000 ether);
        vm.expectRevert(Sale.BadPilot.selector);
        wrongRate.approvePilot(202701);
        vm.expectRevert(Sale.BadPilot.selector);
        wrongLimit.approvePilot(202701);
        vm.expectRevert(Sale.BadPilot.selector);
        wrongDestination.approvePilot(202701);
        sale = _pilot();
        vm.prank(GUARDIAN);
        vm.expectRevert(Sale.Unauthorized.selector);
        sale.approvePilot(202701);
        vm.prank(PROCEEDS);
        vm.expectRevert(Sale.Unauthorized.selector);
        sale.approvePilot(202701);
        vm.chainId(10143);
        vm.expectRevert(Sale.BadPilot.selector);
        sale.approvePilot(202701);
        vm.chainId(143);
        dust.pause();
        vm.expectRevert(Sale.BadPilot.selector);
        sale.approvePilot(202701);
        dust.unpause();
        sale.scheduleRate(1_500);
        vm.expectRevert(Sale.BadPilot.selector);
        sale.approvePilot(202701);
        sale.cancelRate();
        sale.unpause();
        vm.expectRevert();
        sale.approvePilot(202701);
        sale.pause();
        vm.expectRevert(Sale.BadPilot.selector);
        sale.approvePilot(202701);
    }

    function test_renewalAfterMonthBoundaryKeepsSameIdAndBudget() public {
        sale = _pilot();
        uint256 february = 1_801_440_000;
        vm.warp(february - 1);
        vm.expectRevert(Sale.BadPilot.selector);
        sale.approvePilot(202702);
        sale.approvePilot(202701);
        vm.expectRevert(Sale.BadPilot.selector);
        sale.approvePilot(202701);
        vm.warp(february);
        vm.expectRevert(Sale.BadPilot.selector);
        sale.approvePilot(202701);
        vm.expectEmit(true, true, true, true, address(sale));
        emit PilotApproved(202702, ID, address(this), PILOT);
        sale.approvePilot(202702);
        assertEq(sale.pilotRemaining(), PILOT, "reauthorization never increases inventory");
        assertEq(sale.pilotMonth(), 202702, "UTC month renewed");
        assertEq(_pilot().PILOT_ID(), ID, "no second bridge ID after redeployment");
        vm.expectRevert(Sale.BadPilot.selector);
        sale.scheduleRate(2_001);
        dust.transfer(address(sale), PILOT);
        vm.warp(1_803_859_200);
        vm.expectRevert(Sale.BadPilot.selector);
        sale.approvePilot(202703);
        sale.unpause();
        assertEq(sale.available(), PILOT, "funded stock remains salable across months");
    }

    function test_invalidMonthsAndLeapYearBoundaries() public {
        sale = _pilot();
        vm.expectRevert(Sale.BadPilot.selector);
        sale.approvePilot(type(uint256).max);
        vm.expectRevert(Sale.BadPilot.selector);
        sale.approvePilot(202700);
        vm.expectRevert(Sale.BadPilot.selector);
        sale.approvePilot(202713);
        vm.warp(1_798_761_599);
        sale.approvePilot(202612);
        vm.warp(1_798_761_600);
        sale.approvePilot(202701);
        vm.warp(1_835_395_200); // 29 February 2028
        vm.expectRevert(Sale.BadPilot.selector);
        sale.approvePilot(202803);
        sale.approvePilot(202802);
        vm.warp(1_835_481_600);
        sale.approvePilot(202803);
        vm.warp(4_107_542_400); // 2100 is not a leap year
        sale.approvePilot(210003);
        vm.warp(13_574_649_599); // 2400 is a leap year
        sale.approvePilot(240002);
        vm.warp(13_574_649_600);
        sale.approvePilot(240003);
    }

    function test_donationsCannotExpandPilotEvenAcrossPausesAndRefills() public {
        sale = _pilot();
        dust.transfer(address(sale), 1);
        vm.expectRevert(Sale.BadPilot.selector);
        sale.approvePilot(202701);
        sale.withdraw(1);
        sale.approvePilot(202701);
        dust.transfer(address(sale), PILOT - 1);
        vm.expectRevert(Sale.BadPilot.selector);
        sale.unpause();
        dust.transfer(address(sale), 1 + PILOT);
        sale.unpause();
        assertEq(sale.available(), PILOT, "surplus is not for sale");
        _allow(ONE);
        _buy(ONE, 2_000 ether);
        sale.pause();
        sale.withdraw(2 * PILOT - 2_000 ether);
        dust.transfer(address(sale), 2 * PILOT);
        sale.unpause();
        vm.warp(START + 30 days);
        assertEq(sale.available(), 48_000 ether, "pause and new day do not reset the pilot");
        _allow(24 * ONE);
        _buy(24 * ONE, 48_000 ether);
        assertEq(sale.pilotRemaining(), 0, "lifetime cap exhausted");
        vm.warp(START + 90 days);
        vm.expectRevert(Sale.Unavailable.selector);
        sale.quote(500);
        assertEq(usd.balanceOf(PROCEEDS), 25 * ONE, "no surplus revenue");
        sale.pause();
        sale.withdraw(dust.balanceOf(address(sale)));
        assertEq(dust.balanceOf(address(sale)), 0, "surplus returned");
    }

    function test_recipientRotationBeforeActivationRequiresNewApproval() public {
        sale = _pilot();
        sale.approvePilot(202701);
        SaleVm(address(vm)).etch(SAFE, hex"00");
        dust.transferOwnership(SAFE);
        vm.prank(SAFE);
        dust.acceptOwnership();
        dust.transfer(address(sale), PILOT);
        vm.prank(SAFE);
        vm.expectRevert(Sale.BadPilot.selector);
        sale.unpause();
        vm.prank(SAFE);
        sale.withdraw(PILOT);
        vm.warp(START + 31 days);
        vm.prank(SAFE);
        sale.approvePilot(202702);
        assertEq(sale.pilotRecipient(), SAFE, "renewal binds the active owner");
        assertEq(sale.pilotRemaining(), PILOT, "same lifetime cap");
    }

    function test_coldPilotPurchaseAndAtomicRollback() public {
        sale = _pilot();
        sale.approvePilot(202701);
        dust.transfer(address(sale), PILOT);
        sale.unpause();
        _allow(2_500_000);
        usd.simulate(SaleDollars.Behavior.Charge);
        vm.expectRevert(Sale.BadDelivery.selector);
        _buy(2_500_000, 5_000 ether);
        assertEq(sale.pilotRemaining(), PILOT, "reverted delivery cannot consume inventory");
        assertEq(usd.balanceOf(PROCEEDS), 0, "no USDC moved on failure");
        assertEq(usd.allowance(BUYER, address(sale)), 2_500_000, "allowance restored");
        usd.simulate(SaleDollars.Behavior.Normal);
        SaleVm(address(vm)).cool(address(usd));
        SaleVm(address(vm)).cool(address(dust));
        SaleVm(address(vm)).cool(address(sale));
        vm.prank(BUYER);
        uint256 beforeGas = gasleft();
        sale.buy(2_500_000, 5_000 ether, block.timestamp + 300);
        uint256 estimated = beforeGas - gasleft() + 25_000;
        assertTrue((estimated * 115 + 99) / 100 < 300_000, "pilot fits local wallet ceiling");
        assertEq(sale.pilotRemaining(), 45_000 ether, "exactly one delivery");
    }
}

contract StardustSaleCheckoutTest is SaleFixture {
    event Transfer(address indexed from, address indexed to, uint256 amount);
    event Purchased(address indexed buyer, uint256 usdcAmount, uint256 sdustAmount);

    function test_receiptOrderAndDeliveryToPayingWallet() public {
        _open();
        uint256 amount = 1_250_000;
        uint256 out = 1_250 ether;
        _allow(amount);
        assertEq(sale.quote(amount), out, "six decimals in, eighteen out");
        vm.expectEmit(true, true, false, true, address(usd));
        emit Transfer(BUYER, TREASURY, amount);
        vm.expectEmit(true, true, false, true, address(dust));
        emit Transfer(address(sale), BUYER, out);
        vm.expectEmit(true, false, false, true, address(sale));
        emit Purchased(BUYER, amount, out);
        assertEq(_buy(amount, out), out, "buy result");
        assertEq(usd.allowance(BUYER, address(sale)), 0, "allowance consumed");
        assertEq(usd.balanceOf(TREASURY), amount, "USDC direct to treasury");
        assertEq(usd.balanceOf(address(sale)), 0, "sale holds no proceeds");
        assertEq(dust.balanceOf(BUYER), out, "buyer receives SDUST");
        assertEq(dust.totalSupply(), 5_000_000 ether, "no new supply");
        assertEq(sale.available(), FULL - out, "sale charged");
        vm.expectRevert(Sale.BadAllowance.selector);
        _buy(amount, out);
    }

    function test_rejectsZeroExcessiveAndFractionalAmounts() public {
        _open();
        vm.expectRevert(Sale.BadAmount.selector);
        sale.quote(0);
        vm.expectRevert(Sale.BadAmount.selector);
        sale.quote(999);
        vm.expectRevert(Sale.BadAmount.selector);
        sale.quote(1_001);
        vm.expectRevert(Sale.BadAmount.selector);
        sale.quote(1_000 * ONE + 1);
        vm.expectRevert(Sale.BadAmount.selector);
        sale.quote(type(uint256).max);
        assertEq(sale.quote(1_000), 1 ether, "one whole SDUST");
        vm.expectRevert(Sale.QuoteChanged.selector);
        _buy(1_000, 1 ether - 1);
        _unchanged();
    }

    function test_maxPaymentIsInclusiveAtExactlyOneThousandUSDC() public {
        sale = new Sale(TREASURY, 1_000, 1_000_000 ether);
        dust.transfer(address(sale), 2_000_000 ether);
        sale.unpause();
        _allow(1_000 * ONE);
        _buy(1_000 * ONE, 1_000_000 ether);
        assertEq(sale.available(), 0, "exact sales limit");
        assertEq(dust.balanceOf(BUYER), 1_000_000 ether, "full delivery");
    }

    function test_approvalMustMatchAndOnlyItsSignerCanBuy() public {
        _open();
        vm.expectRevert(Sale.BadAllowance.selector);
        _buy(ONE, 1_000 ether);
        _allow(ONE - 1);
        vm.expectRevert(Sale.BadAllowance.selector);
        _buy(ONE, 1_000 ether);
        _allow(ONE + 1);
        vm.expectRevert(Sale.BadAllowance.selector);
        _buy(ONE, 1_000 ether);
        _allow(type(uint256).max);
        vm.expectRevert(Sale.BadAllowance.selector);
        _buy(ONE, 1_000 ether);
        _allow(ONE);
        vm.prank(OTHER);
        vm.expectRevert(Sale.BadAllowance.selector);
        sale.buy(ONE, 1_000 ether, START + 30);
        vm.prank(TREASURY);
        vm.expectRevert(Sale.Unauthorized.selector);
        sale.buy(ONE, 1_000 ether, START + 30);
        assertEq(usd.allowance(BUYER, address(sale)), ONE, "no approval stolen");
        _unchanged();
    }

    function test_badDeadlinesRejectWithoutPayment() public {
        _open();
        _allow(ONE);
        vm.startPrank(BUYER);
        vm.expectRevert(Sale.BadDeadline.selector);
        sale.buy(ONE, 1_000 ether, START - 1);
        vm.expectRevert(Sale.BadDeadline.selector);
        sale.buy(ONE, 1_000 ether, START);
        vm.expectRevert(Sale.BadDeadline.selector);
        sale.buy(ONE, 1_000 ether, START + 601);
        vm.expectRevert(Sale.BadDeadline.selector);
        sale.buy(ONE, 1_000 ether, type(uint256).max);
        vm.stopPrank();
        _unchanged();
    }

    function test_remainingBudgetCannotSubstituteForInventoryOrFractionalDust() public {
        sale.unpause();
        assertEq(sale.available(), 0, "no initial inventory");
        dust.transfer(address(sale), 1_000 ether - 1);
        assertEq(sale.available(), 999 ether, "floor inventory");
        _allow(ONE);
        vm.expectRevert(Sale.Unavailable.selector);
        _buy(ONE, 1_000 ether);
        assertEq(usd.balanceOf(TREASURY), 0, "no partial payment");
        dust.transfer(address(sale), 1);
        _buy(ONE, 1_000 ether);
        assertEq(sale.available(), 0, "no inventory");
        dust.transfer(address(sale), STOCK);
        assertEq(sale.available(), FULL - 1_000 ether, "only missing stock restored");
    }

    function test_noMidnightDoubleBudgetOrResetByFundingAndPausing() public {
        _open();
        uint256 nextDay = (START / 1 days + 1) * 1 days;
        vm.warp(nextDay - 1);
        _allow(10 * ONE);
        _buy(10 * ONE, FULL);
        vm.warp(nextDay);
        assertEq(sale.available(), 0, "no midnight reset");
        _allow(ONE);
        vm.expectRevert(Sale.Unavailable.selector);
        _buy(ONE, 1_000 ether);
        sale.pause();
        dust.transfer(address(sale), 100_000 ether);
        sale.unpause();
        assertEq(sale.available(), 0, "no administrative reset");
        vm.warp(nextDay - 1 + 1 days);
        assertEq(sale.available(), 0, "no partial-hour expiry");
        vm.warp(nextDay + 1 days);
        assertEq(sale.available(), FULL, "previous hour entirely outside the window");
        _buy(ONE, 1_000 ether);
        assertEq(sale.available(), FULL - 1_000 ether, "fresh hour");
        vm.warp(nextDay + 365 days);
        assertEq(sale.available(), FULL, "no stockpiling");
    }

    function test_rateChangeCannotResetUsedBudget() public {
        _open();
        sale.scheduleRate(2_000);
        vm.warp(START + 2 days - 5 minutes);
        _allow(9 * ONE);
        _buy(9 * ONE, 9_000 ether);
        vm.warp(START + 2 days);
        sale.applyRate(2_000);
        assertEq(sale.available(), 1_000 ether, "only unused inventory can sell");
        vm.expectRevert(Sale.Unavailable.selector);
        sale.quote(ONE);
        _allow(ONE / 2);
        _buy(ONE / 2, 1_000 ether);
        assertEq(sale.available(), 0, "different rates charged in SDUST");
    }

    function test_pilotSellsOnlyFiftyThousandUntilExplicitlyFunded() public {
        sale = new Sale(TREASURY, 2_000, 2_000_000 ether);
        uint256 supplyBefore = dust.totalSupply();
        dust.transfer(address(sale), 50_000 ether);
        sale.unpause();
        assertEq(sale.available(), 50_000 ether, "inventory binds");
        vm.expectRevert(Sale.Unavailable.selector);
        sale.quote(25 * ONE + 500);
        _allow(25 * ONE);
        _buy(25 * ONE, 50_000 ether);
        assertEq(dust.balanceOf(BUYER), 50_000 ether, "full pilot delivered");
        assertEq(usd.balanceOf(TREASURY), 25 * ONE, "twenty five USDC gross");
        vm.warp(START + 90 days);
        assertEq(sale.available(), 0, "no automatic reserve refill");
        vm.expectRevert(Sale.Unavailable.selector);
        sale.quote(500);
        assertEq(dust.totalSupply(), supplyBefore, "no mint");
    }

    function test_fullCapacityAcceptsOneThousandUSDCAndRejectsOvershoot() public {
        sale = new Sale(TREASURY, 2_000, 2_000_000 ether);
        dust.transfer(address(sale), 4_000_000 ether);
        sale.unpause();
        assertEq(sale.available(), 2_000_000 ether, "rolling ceiling");
        vm.expectRevert(Sale.BadAmount.selector);
        sale.quote(1_000 * ONE + 500);
        _allow(1_000 * ONE);
        _buy(1_000 * ONE, 2_000_000 ether);
        assertEq(usd.balanceOf(TREASURY), 1_000 * ONE, "maximum USDC");
        assertEq(dust.balanceOf(BUYER), 2_000_000 ether, "maximum delivery");
        dust.transfer(address(sale), 50_000 ether);
        usd.fund(OTHER, 500);
        vm.startPrank(OTHER);
        usd.approve(address(sale), 500);
        vm.warp(START + 1 days - 1);
        vm.expectRevert(Sale.Unavailable.selector);
        sale.buy(500, 1 ether, block.timestamp + 300);
        vm.stopPrank();
        assertEq(usd.balanceOf(OTHER), 500, "second payer not charged");
        vm.warp(START + 25 hours);
        assertEq(sale.available(), 2_000_000 ether, "next window");
        _allow(999 * ONE);
        _buy(999 * ONE, 1_998_000 ether);
        vm.expectRevert(Sale.Unavailable.selector);
        sale.quote(ONE + 500);
        assertEq(sale.quote(ONE), 2_000 ether, "exact remainder");
    }

    function test_coldPurchaseWithAllHoursPopulatedFitsWalletGasCap() public {
        _open();
        for (uint256 i = 0; i < 25; ++i) {
            vm.warp(START + i * 1 hours);
            _allow(1_000);
            _buy(1_000, 1 ether);
        }
        assertEq(sale.available(), FULL - 25 ether, "all hours populated");
        // Fresh SDUST recipient and zero treasury USDC balance force both first writes.
        vm.prank(TREASURY);
        usd.transfer(OTHER, 25_000);
        usd.fund(OTHER, ONE);
        vm.prank(OTHER);
        usd.approve(address(sale), ONE);
        SaleVm(address(vm)).cool(address(usd));
        SaleVm(address(vm)).cool(address(dust));
        SaleVm(address(vm)).cool(address(sale));
        vm.prank(OTHER);
        uint256 beforeGas = gasleft();
        sale.buy(ONE, 1_000 ether, block.timestamp + 600);
        // Include room for the 21k transaction envelope and 100 bytes of calldata.
        uint256 estimated = beforeGas - gasleft() + 25_000;
        assertTrue(estimated < 260_000 && (estimated * 115 + 99) / 100 < 300_000, "wallet gas ceiling");
        assertEq(dust.balanceOf(OTHER), 1_000 ether, "cold delivery");
    }

    function test_USDCMustMoveEntireAmountAndConsumeAllowance() public {
        _open();
        _allow(ONE);
        for (uint8 i = 1; i <= 3; ++i) {
            usd.simulate(SaleDollars.Behavior(i));
            vm.expectRevert(Sale.BadDelivery.selector);
            _buy(ONE, 1_000 ether);
            _unchanged();
            assertEq(usd.allowance(BUYER, address(sale)), ONE, "reverted approval consumption");
        }
    }

    function test_failedDustDeliveryRevertsTreasuryPaymentAndBudget() public {
        _open();
        _allow(ONE);
        dust.shortDeliveries();
        vm.expectRevert(Sale.BadDelivery.selector);
        _buy(ONE, 1_000 ether);
        _unchanged();
        assertEq(usd.allowance(BUYER, address(sale)), ONE, "allowance intact");
    }

    function test_nestedPurchaseDeniedWhileTakingPayment() public {
        _open();
        usd.simulate(SaleDollars.Behavior.Reenter);
        _allow(ONE);
        _buy(ONE, 1_000 ether);
        assertTrue(usd.rejectedNested(), "no nested buy");
        assertEq(dust.balanceOf(BUYER), 1_000 ether, "one delivery");
        assertEq(usd.balanceOf(TREASURY), ONE, "one payment");
    }

    function testFuzz_exactWholePurchasesAcrossRates(uint16 rateSeed, uint32 quantitySeed) public {
        uint256 rate = 1 + uint256(rateSeed) % 10_000;
        uint256 maxUsdc = 10_000 / rate;
        if (maxUsdc > 1_000) maxUsdc = 1_000;
        uint256 dollars = 1 + uint256(quantitySeed) % maxUsdc;
        sale = new Sale(TREASURY, rate, FULL);
        _open();
        uint256 value = dollars * ONE;
        uint256 out = dollars * rate * 1 ether;
        _allow(value);
        assertEq(sale.quote(value), out, "exact whole SDUST");
        _buy(value, out);
        assertEq(usd.balanceOf(BUYER), 10_000 * ONE - value, "exact buyer debit");
        assertEq(usd.balanceOf(TREASURY), value, "exact treasury credit");
        assertEq(dust.balanceOf(BUYER), out, "exact wallet credit");
        assertEq(dust.balanceOf(address(sale)), STOCK - out, "exact reserve debit");
        assertEq(sale.available(), FULL - out, "remaining budget");
    }

    function testFuzz_noPartialFillsOrRounding(uint32 raw, uint32 rateSeed) public {
        uint256 rate = 1 + uint256(rateSeed) % 10_000;
        uint256 payment = 1 + uint256(raw) % (1_000 * ONE);
        sale = new Sale(TREASURY, rate, FULL);
        _open();
        _allow(payment);
        uint256 output = payment * rate * 1e12;
        if (output % 1 ether != 0) {
            vm.expectRevert(Sale.BadAmount.selector);
            _buy(payment, output);
            _unchanged();
        } else if (output > FULL) {
            vm.expectRevert(Sale.Unavailable.selector);
            _buy(payment, output);
            _unchanged();
        } else {
            _buy(payment, output);
            assertEq(usd.balanceOf(TREASURY), payment, "USDC proceeds");
            assertEq(dust.balanceOf(BUYER), output, "exact output");
            assertEq(sale.available(), FULL - output, "remaining");
        }
    }

    function testFuzz_rollingLimitNeverExpiresSalesEarly(uint16 first, uint32 gap, uint16 portion) public {
        _open();
        uint256 t0 = START + first;
        uint256 t1 = t0 + uint256(gap) % 1 days;
        uint256 sold = 1 + uint256(portion) % 9_999;
        vm.warp(t0);
        _allow(sold * 1_000);
        _buy(sold * 1_000, sold * 1 ether);
        vm.warp(t1);
        assertEq(sale.available(), (10_000 - sold) * 1 ether, "first order still charged");
        _allow((10_000 - sold) * 1_000);
        _buy((10_000 - sold) * 1_000, (10_000 - sold) * 1 ether);
        vm.warp(t0 + 1 days);
        assertEq(sale.available(), 0, "strict 24h");
        uint256 firstExpires = (t0 / 1 hours + 25) * 1 hours;
        vm.warp(firstExpires);
        uint256 room = t1 / 1 hours == t0 / 1 hours ? FULL : sold * 1 ether;
        assertEq(sale.available(), room, "expire only whole hours");
        _allow(sold * 1_000);
        _buy(sold * 1_000, sold * 1 ether);
        assertEq(sale.available(), room - sold * 1 ether, "ring index reused");
        vm.warp((t1 / 1 hours + 25) * 1 hours);
        assertEq(sale.available(), FULL - sold * 1 ether, "latest purchase survives earlier expiry");
    }
}
