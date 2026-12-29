// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {UplinkCollectibles} from "../src/UplinkCollectibles.sol";
import {UplinkCollectiblesMainnet} from "../src/UplinkCollectiblesMainnet.sol";
import {UplinkNames} from "../src/UplinkNames.sol";
import {TestDollars, CollectiblesVm} from "./UplinkCollectibles.t.sol";
import {TestBase} from "./Vm.sol";

/// @notice Offline chain-id simulation only. No RPC, external signer or fork.
contract UplinkCollectiblesMainnetTest is TestBase {
    CollectiblesVm private constant extra = CollectiblesVm(address(vm));
    uint64 private constant END = 1767225600;
    address private constant BUYER = 0x7E5F4552091A69125d5DfCb7b8C2659029395Bdf;
    address private constant OTHER = address(0xBA);
    address private constant GUARDIAN = address(0xDA);
    address private constant TREASURY = address(0xFEE);
    address private constant MON = address(0);
    address private constant USDC = 0x754704Bc059F8C67012fEd69BC8A327a5aafb603;
    address private constant TEST_USDC = 0x534b2f3A21130d7a60830c2Df862319e593943A3;
    bytes32 private constant KEY = 0x7424c70d1e57abcbec308bfb95f77ffecad755e0ab10acc47f0f881404982a4c;
    uint256 private constant ID = uint256(KEY);
    uint256 private constant PRICE = 1 ether;

    UplinkNames private directory;
    UplinkCollectiblesMainnet private market;
    address private payer;

    event SaleFeePaid(bytes32 indexed nameKey, address indexed treasury, address indexed currency, uint256 fee);

    function setUp() public {
        vm.chainId(143);
        vm.warp(END - 10 minutes);
        extra.etch(USDC, address(new TestDollars()).code);
        extra.etch(TEST_USDC, address(new TestDollars()).code);
        payer = vm.addr(2);
        directory = new UplinkNames(address(this), GUARDIAN);
        market = new UplinkCollectiblesMainnet(directory, payer, TREASURY);
        extra.deal(BUYER, 10 ether);
        extra.deal(OTHER, 10 ether);
    }

    function _sig(address token, uint256 price) private view returns (bytes memory) {
        (uint8 v, bytes32 r, bytes32 s) = vm.sign(2, market.mintDigest(KEY, BUYER, token, price, END));
        return abi.encodePacked(r, s, v);
    }

    function _enable() private {
        directory.setRegistrar(address(market));
        market.activate();
    }

    function _mint() private {
        bytes memory signature = _sig(MON, PRICE);
        vm.prank(BUYER);
        market.mint{value: PRICE}(KEY, MON, PRICE, END, signature);
    }

    function test_domainAndBindingBytesMatchRustOnMainnet() public {
        address shared = 0x5FbDB2315678afecb367f032d93F642f64180aa3;
        extra.etch(shared, address(market).code);
        market = UplinkCollectiblesMainnet(shared);
        vm.warp(END - 10 minutes - 7 days);
        market.setSigner(payer);
        vm.warp(END - 10 minutes);
        market.acceptSigner();
        _enable();
        assertEq(
            market.mintDigest(KEY, BUYER, MON, 1 ether, END),
            0x8226e35339193ac38032d1fba751f11e47dbcf578c2ccdfd5b3d5e537505f9f5,
            "mainnet EIP-712"
        );
        _mint();
        assertEq(
            sha256(market.bindingBytes(KEY, END)),
            0x76c964b5638a22589b717b0dc70751bc07e6b0ccbf4eaeede455195b88c8d5a1,
            "mainnet binding"
        );
    }

    function test_mainnetAndTestnetContractsCannotSwapNetworks() public {
        assertEq(market.usdc(), USDC, "Circle mainnet");
        assertTrue(market.protectedName(sha256("ghost-name v1|matt")), "no test exception");
        vm.expectRevert(UplinkCollectibles.BadConfiguration.selector);
        new UplinkCollectibles(directory, payer, TREASURY);
        vm.chainId(10143);
        vm.expectRevert(UplinkCollectibles.BadConfiguration.selector);
        new UplinkCollectiblesMainnet(directory, payer, TREASURY);
    }

    function test_ownerMustHaveCodeAndAllRolesMustBeDifferent() public {
        UplinkNames eoa = new UplinkNames(OTHER, GUARDIAN);
        vm.expectRevert(UplinkCollectibles.BadConfiguration.selector);
        new UplinkCollectiblesMainnet(eoa, payer, TREASURY);
        vm.expectRevert(UplinkCollectibles.BadConfiguration.selector);
        new UplinkCollectiblesMainnet(directory, GUARDIAN, TREASURY);
        vm.expectRevert(UplinkCollectibles.BadConfiguration.selector);
        new UplinkCollectiblesMainnet(directory, payer, address(this));
        vm.expectRevert(UplinkCollectibles.BadConfiguration.selector);
        new UplinkCollectiblesMainnet(directory, payer, GUARDIAN);
        vm.expectRevert(UplinkCollectibles.BadConfiguration.selector);
        new UplinkCollectiblesMainnet(directory, payer, payer);
        vm.expectRevert(UplinkCollectibles.BadConfiguration.selector);
        new UplinkCollectiblesMainnet(directory, USDC, TREASURY);
        vm.expectRevert(UplinkCollectibles.BadConfiguration.selector);
        new UplinkCollectiblesMainnet(directory, payer, address(directory));
    }

    function test_dualGateAndEmergencyPause() public {
        assertTrue(!market.enabled() && !market.active(), "starts off");
        vm.expectRevert(UplinkCollectibles.Inactive.selector);
        market.activate();
        directory.setRegistrar(address(market));
        vm.prank(GUARDIAN);
        vm.expectRevert(UplinkCollectibles.Unauthorized.selector);
        market.activate();
        bytes memory sig = _sig(MON, PRICE);
        vm.prank(BUYER);
        vm.expectRevert(UplinkCollectibles.Inactive.selector);
        market.mint{value: PRICE}(KEY, MON, PRICE, END, sig);
        directory.pause();
        vm.expectRevert(UplinkCollectibles.Inactive.selector);
        market.activate();
        directory.unpause();
        market.activate();
        vm.expectRevert(UplinkCollectibles.Inactive.selector);
        market.activate();
        assertTrue(market.active(), "active");
        vm.prank(GUARDIAN);
        directory.pause();
        assertTrue(!market.active(), "guardian paused");
    }

    function test_proposedSignerCannotBecomeTreasuryOrGuardian() public {
        _enable();
        vm.expectRevert(UplinkCollectibles.BadConfiguration.selector);
        market.setSigner(TREASURY);
        market.setSigner(OTHER);
        directory.setGuardian(OTHER);
        vm.warp(block.timestamp + 7 days);
        vm.expectRevert(UplinkCollectibles.BadConfiguration.selector);
        market.acceptSigner();
        directory.setGuardian(payer);
        assertTrue(!market.active(), "role conflict fails closed");
        directory.setGuardian(GUARDIAN);
        assertTrue(market.active(), "role separation restored");
    }

    function test_freeRegistrationStaysAvailableBeforeActivation() public {
        directory.setRegistrar(address(market));
        (uint256 x, uint256 y) = vm.publicKeyP256(42);
        uint8 prefix = uint8(2 + (y & 1));
        bytes memory statement = directory.signedBytes(1, KEY, prefix, bytes32(x), 0, END);
        (bytes32 r, bytes32 s) = vm.signP256(42, sha256(statement));
        vm.prank(payer);
        market.claim(KEY, bytes32(x), bytes32(y), END, r, s);
        assertEq(directory.nameOf(directory.idOf(prefix, bytes32(x))), KEY, "free name");
        assertEq(TREASURY.balance, 0, "no charge");
        market.activate();
        bytes memory sig = _sig(MON, PRICE);
        vm.prank(BUYER);
        vm.expectRevert(UplinkCollectibles.Unavailable.selector);
        market.mint{value: PRICE}(KEY, MON, PRICE, END, sig);
    }

    function test_registrarCannotSetAnotherMintPriceOrToken() public {
        _enable();
        assertEq(market.MINT_PRICE(), PRICE, "fixed price");
        bytes memory high = _sig(MON, PRICE + 1);
        bytes memory low = _sig(MON, PRICE - 1);
        bytes memory usd = _sig(USDC, 1e6);
        vm.startPrank(BUYER);
        vm.expectRevert(UplinkCollectibles.BadPayment.selector);
        market.mint{value: PRICE + 1}(KEY, MON, PRICE + 1, END, high);
        vm.expectRevert(UplinkCollectibles.BadPayment.selector);
        market.mint{value: PRICE - 1}(KEY, MON, PRICE - 1, END, low);
        vm.expectRevert(UplinkCollectibles.UnsupportedCurrency.selector);
        market.mint(KEY, USDC, 1e6, END, usd);
        vm.stopPrank();
        _mint();
        assertEq(TREASURY.balance, PRICE, "exact mint proceeds");
    }

    function test_giftsStayFree() public {
        _enable();
        _mint();
        vm.prank(BUYER);
        market.safeTransferFrom(BUYER, OTHER, ID);
        assertEq(market.ownerOf(ID), OTHER, "recipient");
        assertEq(TREASURY.balance, PRICE, "no gift fee");
    }

    function test_nativeAndUSDCSalesRejectTestnetToken() public {
        _enable();
        _mint();
        vm.startPrank(BUYER);
        vm.expectRevert(UplinkCollectibles.UnsupportedCurrency.selector);
        market.list(KEY, OTHER, TEST_USDC, 1e6, END);
        market.list(KEY, OTHER, MON, 2 ether, END);
        vm.stopPrank();
        vm.startPrank(OTHER);
        vm.expectEmit(true, true, true, true, address(market));
        emit SaleFeePaid(KEY, TREASURY, MON, 0.06 ether);
        market.buy{value: 2 ether}(KEY, 2, MON, 2 ether);
        market.list(KEY, BUYER, USDC, 5000001, END);
        vm.stopPrank();
        assertEq(BUYER.balance, 11.94 ether - PRICE, "native proceeds");
        assertEq(TREASURY.balance, PRICE + 0.06 ether, "native fee");
        assertEq(OTHER.balance, 8 ether, "no native surcharge");
        TestDollars token = TestDollars(USDC);
        token.fund(BUYER, 5000001);
        vm.startPrank(BUYER);
        token.approve(address(market), 5000001);
        vm.expectEmit(true, true, true, true, address(market));
        emit SaleFeePaid(KEY, TREASURY, USDC, 150000);
        market.buy(KEY, 4, USDC, 5000001);
        vm.stopPrank();
        assertEq(token.balanceOf(OTHER), 4850001, "USDC proceeds");
        assertEq(token.balanceOf(TREASURY), 150000, "USDC fee");
        assertEq(token.balanceOf(BUYER), 0, "no USDC surcharge");
        assertEq(token.allowance(BUYER, address(market)), 0, "exact total allowance");
        assertEq(market.ownerOf(ID), BUYER, "purchased back");
    }

    function test_tinySalesHaveAMinimumAndGiftsUseERC721() public {
        _enable();
        _mint();
        assertEq(market.MIN_SALE_PRICE(), 34, "minimum");
        assertEq(market.SALE_FEE_BPS(), 300, "basis points");
        vm.startPrank(BUYER);
        vm.expectRevert(UplinkCollectibles.InvalidSale.selector);
        market.list(KEY, OTHER, MON, 33, END);
        vm.expectRevert(UplinkCollectibles.InvalidSale.selector);
        market.list(KEY, OTHER, USDC, 33, END);
        market.list(KEY, OTHER, MON, 34, END);
        vm.stopPrank();
        vm.prank(OTHER);
        market.buy{value: 34}(KEY, 2, MON, 34);
        assertEq(TREASURY.balance, PRICE + 1, "minimum fee");
        assertEq(BUYER.balance, 10 ether - PRICE + 33, "minimum seller proceeds");
    }

    function test_insufficientUSDCForSecondLegRollsBackFeeAndToken() public {
        _enable();
        _mint();
        vm.prank(BUYER);
        market.list(KEY, OTHER, USDC, 100, END);
        TestDollars token = TestDollars(USDC);
        token.fund(OTHER, 100);
        vm.startPrank(OTHER);
        token.approve(address(market), 3);
        vm.expectRevert();
        market.buy(KEY, 2, USDC, 100);
        vm.stopPrank();
        assertEq(token.balanceOf(OTHER), 100, "full refund");
        assertEq(token.balanceOf(TREASURY), 0, "fee reverted");
        assertEq(token.allowance(OTHER, address(market)), 3, "allowance intact");
        assertEq(market.ownerOf(ID), BUYER, "sale reverted");
    }

    function test_refusedNativeFeeRollsBackNFTAndPayment() public {
        _enable();
        _mint();
        vm.prank(BUYER);
        market.list(KEY, OTHER, MON, 100, END);
        extra.etch(TREASURY, hex"60006000fd");
        vm.prank(OTHER);
        vm.expectRevert(UplinkCollectibles.BadPayment.selector);
        market.buy{value: 100}(KEY, 2, MON, 100);
        assertEq(OTHER.balance, 10 ether, "buyer kept payment");
        assertEq(market.ownerOf(ID), BUYER, "seller kept name");
    }

    function test_royaltySignalIsSameFeeAndNeverChargesAGift() public view {
        assertTrue(market.supportsInterface(0x2a55205a), "ERC-2981");
        assertTrue(market.supportsInterface(0x80ac58cd), "ERC-721");
        assertEq(market.saleFee(0), 0, "gift");
        assertEq(market.saleFee(33), 0, "rounded down");
        assertEq(market.saleFee(34), 1, "minimum paid sale");
        assertEq(market.saleFee(99), 2, "fraction");
        assertEq(market.saleFee(100), 3, "whole");
        assertEq(market.saleFee(101), 3, "fraction for seller");
        (address receiver, uint256 fee) = market.royaltyInfo(ID, type(uint256).max);
        assertEq(receiver, TREASURY, "signal treasury");
        assertEq(fee, type(uint256).max / 100 * 3 + (type(uint256).max % 100 * 3) / 100, "full width");
    }

    function testFuzz_royaltyMatchesSettlement(uint256 gross) public view {
        (address receiver, uint256 fee) = market.royaltyInfo(ID, gross);
        assertEq(receiver, TREASURY, "single treasury");
        assertEq(fee, market.saleFee(gross), "single fee");
        assertEq(fee, gross / 100 * 3 + gross % 100 * 3 / 100, "round toward seller");
        if (gross >= 34) assertTrue(fee > 0 && fee < gross, "both sides paid");
    }
}
