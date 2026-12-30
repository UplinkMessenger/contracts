// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {Nonces} from "@openzeppelin/contracts/utils/Nonces.sol";
import {ECDSA} from "@openzeppelin/contracts/utils/cryptography/ECDSA.sol";
import {StardustV2 as Token} from "../src/StardustV2.sol";
import {UplinkStardustRegistrar as Router} from "../src/UplinkStardustRegistrar.sol";
import {UplinkCollectiblesMainnet} from "../src/UplinkCollectiblesMainnet.sol";
import {UplinkNamesMainnet} from "../src/UplinkNamesMainnet.sol";
import {TestDollars, CollectiblesVm} from "./UplinkCollectibles.t.sol";
import {TestBase} from "./Vm.sol";

/// @dev Real token, issuer, directory and collection logic on an isolated chain. No RPC.
abstract contract StardustRegistrationFixture is TestBase {
    CollectiblesVm internal constant extra = CollectiblesVm(address(vm));
    uint64 internal constant END = 1767225600;
    uint256 internal constant PRICE = 1 ether;
    uint256 internal constant COST = 5000 ether;
    uint256 internal constant CREDIT = 0.05 ether;
    address internal constant GUARDIAN = address(0xDA);
    address internal constant PAYER = address(0xDAD);
    address internal constant TREASURY = address(0xFEE);
    address internal constant USDC = 0x754704Bc059F8C67012fEd69BC8A327a5aafb603;
    bytes16 internal constant HOLDER = 0x5baff89de7de5c1d7b6193a1567ceeeb;
    bytes32 internal immutable FIRST = sha256("ghost-name v1|alice");
    bytes32 internal immutable SECOND = sha256("ghost-name v1|second");
    address internal immutable buyer = vm.addr(1);
    address internal immutable issuer = vm.addr(2);
    UplinkNamesMainnet internal directory;
    UplinkCollectiblesMainnet internal market;
    Token internal token;
    Router internal router;

    struct Signed {
        Router.Order order;
        bytes voucher;
        bytes delivery;
        bytes purchase;
        bytes proof;
    }

    receive() external payable {}

    function setUp() public virtual {
        vm.chainId(143);
        vm.warp(END - 10 minutes - 90 days);
        extra.etch(USDC, address(new TestDollars()).code);
        directory = new UplinkNamesMainnet(address(this), GUARDIAN);
        market = new UplinkCollectiblesMainnet(directory, issuer, TREASURY);
        directory.setRegistrar(address(market));
        market.activate();
        token = new Token("Stardust", "SDUST", 1_000_000_000 ether, address(this), GUARDIAN);
        token.setMinter(address(this));
        token.setSpender(PAYER);
        token.mint(buyer, 4 * COST);
        router = new Router(market, token, PAYER, 2, CREDIT);
        _approve(buyer, COST);
        router.fund{value: 5 ether}();
        router.unpause();
        vm.warp(END - 10 minutes);
    }

    function _sig(uint256 key, bytes32 digest) internal pure returns (bytes memory) {
        (uint8 v, bytes32 r, bytes32 s) = vm.sign(key, digest);
        return abi.encodePacked(r, s, v);
    }

    function _signed(bytes32 key, uint8 mode, uint64 end, uint256 signingKey) internal view returns (Signed memory a) {
        address recipient = vm.addr(signingKey);
        a.order = Router.Order(key, mode == 1 ? HOLDER : bytes16(0), mode, recipient, end, router.nonces(recipient));
        bytes32 checkout = mode == 1
            ? market.holderMintDigest(key, HOLDER, address(router), address(0), PRICE, end)
            : market.mintDigest(key, address(router), address(0), PRICE, end);
        bytes32 registration = router.registrationDigest(a.order);
        a.voucher = _sig(2, checkout);
        a.delivery = _sig(2, registration);
        a.purchase = _sig(signingKey, router.purchaseDigest(a.order));
        if (mode == 2) a.proof = _proof(key, end, checkout, registration);
    }

    function _proof(bytes32 key, uint64 end, bytes32 checkout, bytes32 registration)
        private
        view
        returns (bytes memory)
    {
        (, uint256 y) = vm.publicKeyP256(1);
        (bytes32 r, bytes32 s) = vm.signP256(1, sha256(directory.upgradeBytes(key, address(router), checkout, end)));
        (bytes32 dr, bytes32 ds) =
            vm.signP256(1, sha256(abi.encodePacked("uplink-stardust-delivery v1\n", registration)));
        return abi.encode(bytes32(y), r, s, dr, ds);
    }

    function _approve(address who, uint256 amount) internal {
        vm.prank(who);
        token.approve(address(router), amount);
    }

    function _register(Signed memory a) internal {
        vm.prank(PAYER);
        router.register(a.order, a.voucher, a.delivery, a.purchase, a.proof);
    }
}

/// @dev Run with --isolate for a separate transaction, with --hardfork osaka for native P256
/// or --hardfork cancun for Solidity fallback. Gas is measured on isolated fixture state.
contract SponsoredBindingGasTest is StardustRegistrationFixture {
    function setUp() public override {
        super.setUp();
        _register(_signed(FIRST, 1, END, 1));
    }

    function testFuzz_firstBindingAfterSponsoredDelivery(uint64 seed) public {
        uint64 end = uint64(block.timestamp) + 1 + seed % 899;
        (uint256 px, uint256 py) = vm.publicKeyP256(1);
        (bytes32 r, bytes32 s) = vm.signP256(1, sha256(market.bindingBytes(FIRST, end)));
        vm.prank(buyer);
        market.bind(FIRST, bytes32(px), bytes32(py), end, r, s);
        (, bytes16 id,,,,,,) = market.lookup(FIRST);
        assertEq(bytes32(id), bytes32(HOLDER), "bound by owner after delivery");
    }
}

contract SponsoredUpgradeTest is StardustRegistrationFixture {
    function setUp() public override {
        super.setUp();
        (uint256 px, uint256 py) = vm.publicKeyP256(1);
        bytes memory request = directory.signedBytes(1, FIRST, 3, bytes32(px), directory.nonceOf(HOLDER), END);
        (bytes32 r, bytes32 s) = vm.signP256(1, sha256(request));
        vm.prank(issuer);
        market.claim(FIRST, bytes32(px), bytes32(py), END, r, s);
    }

    function test_upgradeConsumesBothHolderProofsAndDeliversToBuyer() public {
        _register(_signed(FIRST, 2, END, 1));
        assertEq(directory.nameOf(HOLDER), 0, "released");
        assertEq(directory.nonceOf(HOLDER), 2, "claim and release");
        assertEq(market.ownerOf(uint256(FIRST)), buyer, "delivered");
        assertEq(token.balanceOf(buyer), COST * 3, "one charge");
        assertEq(buyer.balance, CREDIT, "gas for linking");
    }

    function test_newCheckoutToAnotherWalletCannotReuseIdentityProofs() public {
        Signed memory original = _signed(FIRST, 2, END, 1);
        Signed memory other = _signed(FIRST, 2, END, 3);
        token.mint(other.order.buyer, COST);
        _approve(other.order.buyer, COST);
        // The collection's upgrade bytes refer to the router. A second authorization
        // is required even with valid issuer and buyer signatures for the other wallet.
        other.proof = original.proof;
        vm.expectRevert(Router.BadProof.selector);
        _register(other);
        assertEq(directory.nameOf(HOLDER), FIRST, "free name intact");
        assertEq(token.balanceOf(other.order.buyer), COST, "no payment");
        assertEq(router.nonces(other.order.buyer), 0, "nonce intact");
        assertEq(directory.nonceOf(HOLDER), 1, "no release");
        _register(original);
        assertEq(market.ownerOf(uint256(FIRST)), buyer, "original checkout still valid");
    }

    function test_missingProofOrInvalidDirectorySignatureRollsBackSpend() public {
        Signed memory a = _signed(FIRST, 2, END, 1);
        bytes memory valid = a.proof;
        a.proof = new bytes(96);
        vm.expectRevert(Router.BadProof.selector);
        _register(a);
        a.proof = valid;
        a.proof[40] ^= 0xff;
        vm.expectRevert();
        _register(a);
        assertEq(directory.nameOf(HOLDER), FIRST, "preserved name");
        assertEq(token.balanceOf(buyer), 4 * COST, "preserved balance");
        assertEq(router.nonces(buyer), 0, "no payment");
        assertEq(router.remainingToday(), 2, "quota intact");
        assertEq(address(router).balance, 5 ether, "reserve intact");
    }

    function test_ordinaryCheckoutCannotTakeExistingName() public {
        Signed memory a = _signed(FIRST, 1, END, 1);
        vm.expectRevert();
        _register(a);
        assertEq(directory.nameOf(HOLDER), FIRST, "no release");
        assertEq(router.nonces(buyer), 0, "no spend");
    }
}

interface RegistrarFixtureVm {
    function cloneAccount(address source, address target) external;
}

/// @dev Replay the shared offline Rust, relay and contract checkout vector with fixture-only keys.
contract SponsoredVectorTest is TestBase {
    Router private constant router = Router(0x2222222222222222222222222222222222222222);
    Token private constant token = Token(0x6Dea2DbD05C2d5d535C861dEcc7d3C13263f93FD);
    UplinkCollectiblesMainnet private constant market =
        UplinkCollectiblesMainnet(0x914C2cc6966Be297b95217A4EaC0799E6896AFBf);
    address private constant payer = address(0xDAD);
    address private constant buyer = 0x7E5F4552091A69125d5DfCb7b8C2659029395Bdf;
    address private constant treasury = 0xBEb2836305Ef8a5D8968200e344C8CC709252A45;

    function setUp() public {
        vm.chainId(143);
        vm.warp(1767225600 - 20 days);
        CollectiblesVm(address(vm)).etch(0x754704Bc059F8C67012fEd69BC8A327a5aafb603, address(new TestDollars()).code);
        RegistrarFixtureVm fixture = RegistrarFixtureVm(address(vm));
        address issuer = 0x70997970C51812dc3A010C7d01b50e0d17dc79C8;
        UplinkNamesMainnet directory = UplinkNamesMainnet(0xC7d1A734EbE3DfFfa1327Dcfaa1Df4558A13D8Ea);
        fixture.cloneAccount(address(new UplinkNamesMainnet(address(this), address(0xDA))), address(directory));
        fixture.cloneAccount(address(new UplinkCollectiblesMainnet(directory, issuer, treasury)), address(market));
        directory.setRegistrar(address(market));
        market.activate();
        fixture.cloneAccount(
            address(new Token("Stardust", "SDUST", 1_000_000_000 ether, address(this), address(0xDA))), address(token)
        );
        token.setMinter(address(this));
        token.setSpender(payer);
        fixture.cloneAccount(address(new Router(market, token, payer, 2, 0.05 ether)), address(router));
        for (uint256 i; i < 7; ++i) {
            vm.prank(buyer);
            router.useNonce();
        }
        vm.warp(1767225600 - 10 minutes);
        router.fund{value: 1.05 ether}();
        router.unpause();
    }

    function test_sharedHolderMintCalldataAndTreasury() public {
        token.mint(buyer, 5000 ether);
        vm.prank(buyer);
        token.approve(address(router), 5000 ether);
        Router.Order memory order = Router.Order(
            0x7424c70d1e57abcbec308bfb95f77ffecad755e0ab10acc47f0f881404982a4c,
            0x5baff89de7de5c1d7b6193a1567ceeeb,
            1,
            buyer,
            1767225600,
            7
        );
        assertEq(
            market.holderMintDigest(order.nameKey, order.holder, address(router), address(0), 1 ether, order.deadline),
            0x22cb56756f2bd71913d7a1e03f59f8831dd16882c023fa418f87bafe14d8420f,
            "collection"
        );
        assertEq(
            router.registrationDigest(order),
            0x431466fafdd41097417bc0314a1e7c4af384c9d5a03740517a5dafd7c7f15287,
            "registration"
        );
        assertEq(
            router.purchaseDigest(order), 0x92b720ac97a5ac6a2eca2fb4b5b23205f633a3161d03e6eb2b0c3f43036b44b7, "purchase"
        );
        bytes memory payload = abi.encodeCall(
            Router.register,
            (
                order,
                hex"8f3d14e3c0e696422283d340e258cabf43e1da516cf9841e32d08ae2c06b9f8915f667597957c25431320731130eadfe4fe6765cd91ce46a36f4ffc5d7cd1c651b",
                hex"884fcdf0c000eb3db42654b87842cdafe555e63df189c6e4d00d925a3d793e5c6d325ddcb487081f7a65478ea0d913901784a9c81cf9ac61da76870b5f20575c1b",
                hex"2e91926e8b7ebb75c39b3087541e0aa4c80df371b80f774766cb126a67f345ef7bca8f45766b7c3810e565d5f74568ec1e03d142cb4ce27cb8900507111ba4e41c",
                hex""
            )
        );
        assertEq(
            keccak256(payload), 0xbb90199a8082280aa5662571f7bef824edfe54e879e9966807e841a478f791cc, "register calldata"
        );
        vm.prank(payer);
        (bool ok,) = address(router).call(payload);
        assertTrue(ok, "registration");
        assertEq(market.ownerOf(uint256(order.nameKey)), buyer, "wallet");
        assertEq(token.balanceOf(buyer), 0, "exact spend");
        assertEq(router.nonces(buyer), 8, "one purchase");
        assertEq(token.balanceOf(treasury), 5000 ether, "treasury");
        assertEq(buyer.balance, 0.05 ether, "funded for link");
    }

    function _saleFixture() private returns (Router.Listing memory listing) {
        listing = Router.Listing(
            0x7424c70d1e57abcbec308bfb95f77ffecad755e0ab10acc47f0f881404982a4c,
            0x2B5AD5c4795c026514f8317c7a215E218DcCD6cF,
            address(0),
            7001000000000000000037,
            2,
            3,
            4,
            1767226500
        );
        vm.warp(1767225600 - 9 days);
        market.setSigner(vm.addr(3));
        vm.warp(1767225600 - 10 minutes);
        market.acceptSigner();
        bytes16 holder = 0x5baff89de7de5c1d7b6193a1567ceeeb;
        bytes32 digest =
            market.holderMintDigest(listing.nameKey, holder, address(this), address(0), 1 ether, 1767225600);
        (uint8 v, bytes32 r, bytes32 s) = vm.sign(3, digest);
        market.holderMint{value: 1 ether}(
            listing.nameKey, holder, address(0), 1 ether, 1767225600, abi.encodePacked(r, s, v)
        );
        market.transferFrom(address(this), listing.seller, uint256(listing.nameKey));
        vm.startPrank(listing.seller);
        market.list(listing.nameKey, address(0), address(0), 1 ether, 1767226500);
        for (uint256 i; i < 4; ++i) router.cancel(listing.nameKey);
        market.approve(address(router), uint256(listing.nameKey));
        vm.stopPrank();
        token.mint(buyer, listing.price);
        vm.prank(buyer);
        token.approve(address(router), listing.price);
    }

    function onERC721Received(address, address, uint256, bytes calldata) external pure returns (bytes4) {
        return this.onERC721Received.selector;
    }

    function test_sharedSaleCalldataAndSettlement() public {
        Router.Listing memory listing = _saleFixture();
        assertEq(
            router.listingDigest(listing), 0xd17750385539d4c4d51e9daaa40f69c9cdbe381b696555d4f32b74a4c0455d98, "listing"
        );
        assertEq(
            router.buyDigest(listing, buyer, 7, 1767225600),
            0x0e6f72cc80717c1c01c20e87017dfaa6c878940490a0fa994d4e5f7fe087f965,
            "buy"
        );
        bytes memory payload = abi.encodeCall(
            Router.buy,
            (
                listing,
                buyer,
                7,
                1767225600,
                hex"061e5be8eab16c18d6c5071782e5d056700200d5820056d6bb7fce773066c6265eeb71748d6ed81f13f17917f65488bbe61f25a6a1b01c8c44563084363d73cb1c",
                hex"2deec9fca704c9734a674a487b27d7eb889191a6c9e8cf3701ceeff04e5070e422dfa456c27f26407d898453459f6bce103fb403f8ed77c6556f1344503812711b"
            )
        );
        assertEq(keccak256(payload), 0x461fb9c9a612b158ff8552df3852fd5b5afa6bb9382bc283687921d113ff4d1a, "buy calldata");
        vm.prank(payer);
        (bool ok,) = address(router).call(payload);
        assertTrue(ok, "settled sale");
        assertEq(market.ownerOf(uint256(listing.nameKey)), buyer, "delivered");
        assertEq(token.balanceOf(treasury), 210030000000000000001, "rounded fee");
        assertEq(token.balanceOf(listing.seller), 6790970000000000000036, "seller proceeds");
        assertEq(router.nonces(buyer), 8, "one purchase");
        assertEq(router.listingNonces(listing.nameKey), 5, "one sale");
        assertEq(buyer.balance, 0.05 ether, "funded for link");
    }

    function test_sharedCancellationCalldataAndNonce() public {
        Router.Listing memory listing = _saleFixture();
        assertEq(
            router.cancelDigest(listing.nameKey, listing.seller, 2, 4, 1767225600),
            0xf297c8581c9ede1d5823150f99480a686c334ec30e9b45f2c702bdbca1ad3bb2,
            "cancel"
        );
        bytes memory payload = abi.encodeCall(
            Router.cancelWithSig,
            (
                listing.nameKey,
                listing.seller,
                2,
                4,
                1767225600,
                hex"9e9c70692754051ab608a9a5eb94103b4163d31585c533c24152317819da15c72cdd22226c1ea3dcb7ee9dc3abc7bba6e2020e6d3f57cd333b269f2896510ab71c"
            )
        );
        assertEq(
            keccak256(payload), 0x011cfd744dbede1e52e887488c3f274315936b9f35976bf7528877ef6d2033f8, "cancel calldata"
        );
        vm.prank(payer);
        (bool ok,) = address(router).call(payload);
        assertTrue(ok, "cancelled");
        assertEq(router.listingNonces(listing.nameKey), 5, "one cancellation");
        assertEq(router.nonces(buyer), 7, "no purchase");
        assertEq(market.ownerOf(uint256(listing.nameKey)), listing.seller, "owner unchanged");
    }
}

contract SponsoredCheckoutTest is StardustRegistrationFixture {
    event Registered(bytes32 indexed nameKey, address indexed buyer, bytes32 indexed what, uint256 nonce);
    event Transfer(address indexed from, address indexed to, uint256 amount);

    function _intact() internal view {
        assertEq(token.balanceOf(buyer), 4 * COST, "no payment");
        assertEq(router.nonces(buyer), 0, "nonce intact");
        assertEq(market.balanceOf(buyer), 0, "no delivery");
        assertEq(market.balanceOf(address(router)), 0, "no stuck inventory");
        assertEq(router.remainingToday(), 2, "no quota used");
        assertEq(address(router).balance, 5 ether, "reserve intact");
        assertEq(TREASURY.balance, 0, "no fees");
        assertEq(buyer.balance, 0, "no gas credit");
    }

    function test_zeroMonExactAllowancePublicCheckoutAndReplay() public {
        assertEq(buyer.balance, 0, "buyer has no MON");
        assertEq(token.allowance(buyer, address(router)), COST, "exact approval");
        Signed memory a = _signed(FIRST, 0, END, 1);
        bytes32 what = router.purchaseDigest(a.order);
        vm.expectEmit(true, true, false, true, address(token));
        emit Transfer(buyer, TREASURY, COST);
        vm.expectEmit(true, true, true, true, address(router));
        emit Registered(FIRST, buyer, what, 0);
        _register(a);
        assertEq(token.balanceOf(buyer), 3 * COST, "one payment");
        assertEq(token.totalSupply(), 4 * COST, "no burn");
        assertEq(token.balanceOf(TREASURY), COST, "treasury revenue");
        assertEq(token.allowance(buyer, address(router)), 0, "approval consumed");
        assertEq(router.nonces(buyer), 1, "one spend");
        assertEq(market.ownerOf(uint256(FIRST)), buyer, "delivered");
        assertEq(directory.registrar(), address(market), "same collection");
        (, bytes16 id,,,,,,) = market.lookup(FIRST);
        assertEq(bytes32(id), 0, "binding requires approval");
        assertEq(TREASURY.balance, PRICE, "original treasury");
        assertEq(buyer.balance, CREDIT, "gas for link");
        assertEq(address(router).balance, 5 ether - PRICE - CREDIT, "reserve paid");
        vm.expectRevert();
        _register(a);
        assertEq(router.nonces(buyer), 1, "no replay");
        assertEq(router.remainingToday(), 1, "only successful registration counts");
    }

    function test_nonPayerAndTokenCannotSeparatelyConsumeOrder() public {
        Signed memory a = _signed(FIRST, 1, END, 1);
        vm.expectRevert(Router.Unauthorized.selector);
        router.register(a.order, a.voucher, a.delivery, a.purchase, a.proof);
        Token.Spend memory spend = Token.Spend(buyer, COST, router.purchaseDigest(a.order), 0, END);
        vm.expectRevert();
        vm.prank(PAYER);
        token.spendWithSig(spend, a.purchase);
        _intact();
    }

    function test_mismatchedVoucherDeliverySpendAndExtraProofRejected() public {
        Signed memory a = _signed(FIRST, 1, END, 1);
        Signed memory b = _signed(SECOND, 1, END, 1);
        vm.startPrank(PAYER);
        vm.expectRevert();
        router.register(a.order, b.voucher, a.delivery, a.purchase, "");
        vm.expectRevert(Router.BadDelivery.selector);
        router.register(a.order, a.voucher, b.delivery, a.purchase, "");
        vm.expectRevert();
        router.register(a.order, a.voucher, a.delivery, b.purchase, "");
        vm.expectRevert(Router.BadProof.selector);
        router.register(a.order, a.voucher, a.delivery, a.purchase, hex"00");
        vm.stopPrank();
        _intact();
    }

    function test_invalidModesAndWrongBuyerOrTokenAmount() public {
        Signed memory a = _signed(FIRST, 1, END, 1);
        _approve(buyer, COST - 1);
        vm.expectRevert(Router.BadAllowance.selector);
        _register(a);
        _approve(buyer, COST + 1);
        vm.expectRevert(Router.BadAllowance.selector);
        _register(a);
        _approve(buyer, type(uint256).max);
        vm.expectRevert(Router.BadAllowance.selector);
        _register(a);
        _approve(buyer, COST);
        a.order.buyer = vm.addr(3);
        vm.expectRevert(Router.BadDelivery.selector);
        _register(a);
        a.order.mode = 2;
        vm.expectRevert(Router.BadOrder.selector);
        _register(a);
        a.order.holder = 0;
        a.order.mode = 3;
        vm.expectRevert(Router.BadOrder.selector);
        _register(a);
        a.order.mode = 1;
        vm.expectRevert(Router.BadOrder.selector);
        _register(a);
        _intact();
    }

    function test_insufficientBalanceAndRevokedNonceCannotSpend() public {
        Signed memory empty = _signed(FIRST, 1, END, 3);
        _approve(empty.order.buyer, COST);
        vm.expectRevert();
        _register(empty);
        assertEq(router.nonces(empty.order.buyer), 0, "no spend");
        _intact();
        Signed memory revoked = _signed(FIRST, 1, END, 1);
        vm.prank(buyer);
        router.useNonce();
        vm.expectRevert();
        _register(revoked);
        assertEq(router.nonces(buyer), 1, "only cancellation");
        assertEq(token.balanceOf(buyer), 4 * COST, "no payment");
        assertEq(address(router).balance, 5 ether, "reserve intact");
    }

    function test_issuerVoidsNameOrNameProtectedOrExpired() public {
        Signed memory a = _signed(FIRST, 1, END, 1);
        vm.prank(issuer);
        market.voidMint(FIRST);
        vm.expectRevert(Router.BadDelivery.selector);
        _register(a);
        Signed memory blocked = _signed(sha256("ghost-name v1|support"), 1, END, 1);
        vm.expectRevert();
        _register(blocked);
        Signed memory expired = _signed(SECOND, 0, END, 1);
        vm.warp(END);
        vm.expectRevert();
        _register(expired);
        _intact();
    }

    function test_holderPriorityIsEnforcedByExistingCollection() public {
        vm.warp(END - 11 minutes);
        Signed memory early = _signed(FIRST, 0, END - 1 minutes, 1);
        vm.expectRevert();
        _register(early);
        _intact();
        _register(_signed(FIRST, 1, END - 1 minutes, 1));
        assertEq(market.ownerOf(uint256(FIRST)), buyer, "holder delivery");
    }

    function test_dailyQuotaResetsAtUtcDay() public {
        _register(_signed(FIRST, 1, END, 1));
        _approve(buyer, COST);
        _register(_signed(SECOND, 1, END, 1));
        assertEq(router.remainingToday(), 0, "quota reached");
        Signed memory third = _signed(sha256("ghost-name v1|third"), 1, END, 1);
        vm.expectRevert(Router.LimitReached.selector);
        _register(third);
        assertEq(router.nonces(buyer), 2, "no charge for blocked attempt");
        vm.warp(END);
        assertEq(router.remainingToday(), 2, "quota reset");
        _approve(buyer, COST);
        _register(_signed(third.order.nameKey, 1, END + 10 minutes, 1));
        assertEq(router.remainingToday(), 1, "new day");
    }

    function test_pendingChangeAndGlobalStopsDisableSponsorship() public {
        Signed memory a = _signed(FIRST, 1, END, 1);
        token.pause();
        vm.expectRevert(Router.Inactive.selector);
        _register(a);
        token.unpause();
        directory.pause();
        vm.expectRevert(Router.Inactive.selector);
        _register(a);
        directory.unpause();
        directory.setRegistrar(address(0xDD));
        vm.expectRevert(Router.Inactive.selector);
        _register(a);
        _intact();
    }

    function test_creditFailureOrForwardingCannotStrandFunds() public {
        Signed memory a = _signed(FIRST, 1, END, 1);
        extra.etch(buyer, address(new RegistrationReceiver(false)).code);
        vm.expectRevert(Router.PaymentFailed.selector);
        _register(a);
        _intact();
        extra.etch(buyer, address(new RegistrationReceiver(true)).code);
        vm.expectRevert(Router.BadDelivery.selector);
        _register(a);
        assertEq(market.balanceOf(address(0xBAD)), 0, "forward undone");
        _intact();
    }
}

/// @dev Simulate a delegated wallet that declines native transfers or forwards the NFT.
contract RegistrationReceiver {
    bool private immutable forward;

    constructor(bool forward_) {
        forward = forward_;
    }

    receive() external payable {
        require(forward);
    }

    function isValidSignature(bytes32 digest, bytes memory signature) external view returns (bytes4) {
        return ECDSA.recover(digest, signature) == address(this) ? this.isValidSignature.selector : bytes4(0);
    }

    function onERC721Received(address, address, uint256 tokenId, bytes calldata) external returns (bytes4) {
        if (forward) UplinkCollectiblesMainnet(msg.sender).transferFrom(address(this), address(0xBAD), tokenId);
        return this.onERC721Received.selector;
    }
}

contract SponsoredRolesTest is StardustRegistrationFixture {
    function test_noTokenRoleChangeAndStartsPaused() public {
        Router proposed = new Router(market, token, PAYER, 100, CREDIT);
        assertTrue(proposed.paused(), "paused at construction");
        assertEq(token.spender(), PAYER, "token payer unchanged");
        assertEq(token.pendingSpender(), address(0), "no new role");
        vm.expectRevert(Router.Unauthorized.selector);
        vm.prank(GUARDIAN);
        proposed.unpause();
        proposed.unpause();
        assertTrue(!proposed.paused(), "token owner enabled");
        vm.expectRevert(Router.Unauthorized.selector);
        vm.prank(PAYER);
        proposed.pause();
        vm.prank(GUARDIAN);
        proposed.pause();
        assertTrue(proposed.paused(), "guardian disabled");
    }

    function test_ordinaryShopStillUsesOriginalPayerWhileSponsorshipPaused() public {
        Signed memory a = _signed(FIRST, 0, END, 1);
        router.pause();
        vm.expectRevert();
        _register(a);
        Token.Spend memory spend = Token.Spend(buyer, 50 ether, keccak256("item"), 0, END);
        bytes memory approval = _sig(1, token.spendDigest(spend));
        vm.prank(PAYER);
        token.spendWithSig(spend, approval);
        assertEq(token.nonces(buyer), 1, "token nonce");
        router.unpause();
        _register(a);
        assertEq(router.nonces(buyer), 1, "independent purchase nonce");
        assertEq(token.nonces(buyer), 1, "token nonce unchanged");
        assertEq(token.balanceOf(TREASURY), COST, "registration revenue");
    }

    function test_reserveDrainsOnlyWhenPausedAndOnlyToSafe() public {
        vm.expectRevert();
        router.withdraw(1 ether);
        router.pause();
        vm.expectRevert(Router.Unauthorized.selector);
        vm.prank(GUARDIAN);
        router.withdraw(1 ether);
        vm.expectRevert(Router.Unauthorized.selector);
        vm.prank(PAYER);
        router.withdraw(1 ether);
        uint256 before = address(this).balance;
        router.withdraw(4 ether);
        assertEq(address(this).balance - before, 4 ether, "token owner receives");
        router.unpause();
        Signed memory a = _signed(FIRST, 1, END, 1);
        vm.expectRevert(Router.InsufficientReserve.selector);
        _register(a);
        assertEq(router.nonces(buyer), 0, "no payment without link funds");
        (bool ok,) = address(router).call{value: CREDIT}("");
        assertTrue(!ok, "plain transfer refused");
        router.fund{value: CREDIT}();
        _register(a);
        assertEq(address(router).balance, 0, "exact funding");
        assertEq(buyer.balance, CREDIT, "only credit");
    }

    function test_rejectsUnsafeLimitsWrongChainAndConflictingPayer() public {
        Token next = new Token("Stardust", "SDUST", 1_000_000_000 ether, address(this), GUARDIAN);
        next.setSpender(PAYER);
        vm.expectRevert(Router.BadConfiguration.selector);
        new Router(market, next, PAYER, 0, CREDIT);
        vm.expectRevert(Router.BadConfiguration.selector);
        new Router(market, next, PAYER, 1001, CREDIT);
        vm.expectRevert(Router.BadConfiguration.selector);
        new Router(market, next, PAYER, 10, CREDIT + 1);
        vm.expectRevert(Router.BadConfiguration.selector);
        new Router(market, next, issuer, 10, CREDIT);
        vm.chainId(10143);
        vm.expectRevert(Router.BadConfiguration.selector);
        new Router(market, next, PAYER, 10, CREDIT);
    }
}

contract SponsoredMarketTest is StardustRegistrationFixture {
    address internal immutable seller = vm.addr(3);

    struct Sale {
        Router.Listing terms;
        bytes ask;
        bytes bid;
    }

    event Sold(
        bytes32 indexed nameKey,
        address indexed seller,
        address indexed buyer,
        uint256 price,
        uint256 fee,
        bytes32 listing,
        uint256 nonce
    );
    event Transfer(address indexed from, address indexed to, uint256 amount);
    event Cancelled(bytes32 indexed nameKey, address indexed seller, uint256 nonce);

    function setUp() public override {
        super.setUp();
        _approve(seller, COST);
        token.mint(seller, COST);
        _register(_signed(FIRST, 1, END, 3));
        vm.prank(seller);
        market.approve(address(router), uint256(FIRST));
    }

    function _offer(address target, uint256 price) private view returns (Sale memory o) {
        (,, uint256 epoch, uint256 revision,,,,) = market.lookup(FIRST);
        o.terms =
            Router.Listing(FIRST, seller, target, price, epoch, revision, router.listingNonces(FIRST), END + 1 days);
        o.ask = _sig(3, router.listingDigest(o.terms));
        o.bid = _sig(1, router.buyDigest(o.terms, buyer, 0, END));
    }

    function _buy(Sale memory o) private {
        vm.prank(PAYER);
        router.buy(o.terms, buyer, 0, END, o.ask, o.bid);
    }

    function _intact() private view {
        assertEq(market.ownerOf(uint256(FIRST)), seller, "seller retains NFT");
        assertEq(token.balanceOf(buyer), 4 * COST, "no payment");
        assertEq(token.balanceOf(seller), 0, "no proceeds");
        assertEq(token.balanceOf(TREASURY), COST, "only initial registration");
        assertEq(router.nonces(buyer), 0, "no buyer authorization consumed");
        assertEq(router.remainingToday(), 1, "sale quota intact");
        assertEq(buyer.balance, 0, "no link gas paid");
        assertEq(address(router).balance, 5 ether - PRICE - CREDIT, "no reserve loss");
    }

    function test_directSaleDeliversCreditChargesThreePercentAndSharesDailyQuota() public {
        Sale memory o = _offer(buyer, COST);
        bytes32 listing = router.listingDigest(o.terms);
        vm.expectEmit(true, true, false, true, address(token));
        emit Transfer(buyer, TREASURY, 150 ether);
        vm.expectEmit(true, true, false, true, address(token));
        emit Transfer(buyer, seller, 4850 ether);
        vm.expectEmit(true, true, true, true, address(router));
        emit Sold(FIRST, seller, buyer, COST, 150 ether, listing, 0);
        _buy(o);
        assertEq(market.ownerOf(uint256(FIRST)), buyer, "name delivered");
        assertEq(market.getApproved(uint256(FIRST)), address(0), "token approval consumed");
        assertEq(token.balanceOf(buyer), 3 * COST, "buyer charged gross");
        assertEq(token.balanceOf(seller), 4850 ether, "seller paid net");
        assertEq(token.balanceOf(TREASURY), COST + 150 ether, "three percent fee");
        assertEq(token.allowance(buyer, address(router)), 0, "exact approval consumed");
        assertEq(buyer.balance, CREDIT, "buyer funded for linking");
        assertEq(seller.balance, CREDIT, "former owner's original credit only");
        assertEq(TREASURY.balance, PRICE, "no second MON mint fee");
        assertEq(router.remainingToday(), 0, "combined quota");
        assertEq(router.listingNonces(FIRST), 1, "sale consumed");
        assertEq(router.nonces(buyer), 1, "buyer approval consumed");
        vm.warp(END);
        vm.expectRevert(Router.BadDeadline.selector);
        _buy(o);
    }

    function test_onlyPayerAndOnlyNamedBuyerMaySettle() public {
        Sale memory o = _offer(buyer, COST);
        vm.expectRevert(Router.Unauthorized.selector);
        router.buy(o.terms, buyer, 0, END, o.ask, o.bid);
        Sale memory other = _offer(vm.addr(4), COST);
        vm.expectRevert(Router.BadListing.selector);
        _buy(other);
        vm.expectRevert(Router.BadListing.selector);
        vm.prank(PAYER);
        router.buy(o.terms, seller, 0, END, o.ask, o.bid);
        _intact();
    }

    function test_zeroPriceAndBelowFloorFailEvenWhenBothSignAndApprove() public {
        assertEq(router.MIN_SALE_PRICE(), COST, "same floor as mint");
        Sale memory o = _offer(address(0), COST - 1);
        _approve(buyer, COST - 1);
        vm.expectRevert(Router.BadListing.selector);
        _buy(o);
        o = _offer(address(0), 0);
        _approve(buyer, 0);
        vm.expectRevert(Router.BadListing.selector);
        _buy(o);
        _intact();
    }

    function test_invalidSignaturesOrSubstitutedPriceCannotUseApprovals() public {
        Sale memory o = _offer(buyer, COST);
        Sale memory other = _offer(buyer, COST + 1);
        vm.startPrank(PAYER);
        vm.expectRevert(Router.BadSignature.selector);
        router.buy(o.terms, buyer, 0, END, other.ask, o.bid);
        vm.expectRevert(Router.BadSignature.selector);
        router.buy(o.terms, buyer, 0, END, o.ask, other.bid);
        vm.expectRevert(Router.BadSignature.selector);
        router.buy(o.terms, buyer, 0, END - 1, o.ask, o.bid);
        vm.expectRevert(Router.BadDeadline.selector);
        router.buy(o.terms, buyer, 0, END + 1, o.ask, o.bid);
        vm.stopPrank();
        _intact();
    }

    function test_approvalsMustBeExactAndTokenSpecific() public {
        Sale memory o = _offer(address(0), COST);
        _approve(buyer, type(uint256).max);
        vm.expectRevert(Router.BadAllowance.selector);
        _buy(o);
        _approve(buyer, COST);
        vm.startPrank(seller);
        market.approve(address(0), uint256(FIRST));
        market.setApprovalForAll(address(router), true);
        vm.stopPrank();
        vm.expectRevert(Router.BadListing.selector);
        _buy(o);
        _intact();
    }

    function test_marketplaceRevisionAndOwnershipRoundTripInvalidateSale() public {
        Sale memory o = _offer(address(0), COST);
        vm.prank(seller);
        market.list(FIRST, buyer, address(0), PRICE, END);
        vm.expectRevert(Router.BadListing.selector);
        _buy(o);
        o = _offer(address(0), COST);
        vm.prank(seller);
        market.transferFrom(seller, buyer, uint256(FIRST));
        vm.prank(buyer);
        market.transferFrom(buyer, seller, uint256(FIRST));
        vm.prank(seller);
        market.approve(address(router), uint256(FIRST));
        vm.expectRevert(Router.BadListing.selector);
        _buy(o);
        _intact();
    }

    function test_cancelAndGasSponsoredCancelInvalidateListingsWhilePaused() public {
        Sale memory o = _offer(address(0), COST);
        router.pause();
        vm.expectRevert();
        _buy(o);
        vm.expectRevert(Router.Unauthorized.selector);
        vm.prank(buyer);
        router.cancel(FIRST);
        vm.prank(seller);
        router.cancel(FIRST);
        router.unpause();
        vm.expectRevert(Router.BadListing.selector);
        _buy(o);
        o = _offer(address(0), COST);
        router.pause();
        bytes memory auth = _sig(3, router.cancelDigest(FIRST, seller, o.terms.epoch, 1, END));
        vm.expectRevert(Router.Unauthorized.selector);
        router.cancelWithSig(FIRST, seller, o.terms.epoch, 1, END, auth);
        vm.startPrank(PAYER);
        vm.expectRevert(Router.BadSignature.selector);
        router.cancelWithSig(FIRST, seller, o.terms.epoch, 1, END - 1, auth);
        vm.expectEmit(true, true, false, true, address(router));
        emit Cancelled(FIRST, seller, 1);
        router.cancelWithSig(FIRST, seller, o.terms.epoch, 1, END, auth);
        vm.expectRevert(Router.BadListing.selector);
        router.cancelWithSig(FIRST, seller, o.terms.epoch, 1, END, auth);
        vm.stopPrank();
        router.unpause();
        vm.expectRevert(Router.BadListing.selector);
        _buy(o);
        assertEq(router.listingNonces(FIRST), 2, "two cancellations");
        _intact();
    }

    function test_creditRejectionRollsBackBothPaymentsApprovalAndOwner() public {
        Sale memory o = _offer(address(0), COST);
        extra.etch(buyer, address(new RegistrationReceiver(false)).code);
        vm.expectRevert(Router.PaymentFailed.selector);
        _buy(o);
        assertEq(market.getApproved(uint256(FIRST)), address(router), "approval restored");
        assertEq(token.allowance(buyer, address(router)), COST, "allowance restored");
        assertEq(router.listingNonces(FIRST), 0, "listing remains valid");
        _intact();
    }

    function test_buyerAuthorizationSharedWithRegistration() public {
        vm.warp(END - 1 minutes);
        Signed memory a = _signed(SECOND, 1, END + 1 minutes, 1);
        Sale memory o = _offer(buyer, COST);
        _buy(o);
        _approve(buyer, COST);
        // Confirm nonce protection independently of daily quota and prior allowance.
        vm.warp(END);
        vm.expectRevert(abi.encodeWithSelector(Nonces.InvalidAccountNonce.selector, buyer, 1));
        _register(a);
        assertEq(router.nonces(buyer), 1, "one purchase");
    }
}
