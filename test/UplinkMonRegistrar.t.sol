// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {IERC721Receiver} from "@openzeppelin/contracts/token/ERC721/IERC721Receiver.sol";
import {BatchFixture} from "./UplinkBatchRegistrar.t.sol";
import {UplinkMonRegistrar as Router} from "../src/UplinkMonRegistrar.sol";
import {UplinkCollectiblesMainnet} from "../src/UplinkCollectiblesMainnet.sol";

contract MonForwarder is IERC721Receiver {
    function onERC721Received(address, address, uint256 id, bytes calldata) external returns (bytes4) {
        UplinkCollectiblesMainnet(msg.sender).transferFrom(address(this), address(0xFACE), id);
        return IERC721Receiver.onERC721Received.selector;
    }
}

contract RejectMonRemainder {
    receive() external payable {
        require(msg.value == 1 ether);
    }
}

abstract contract MonFixture is BatchFixture {
    Router internal router;
    uint256 internal constant TOTAL = 7.25 ether;

    struct Signed {
        Router.Order order;
        bytes voucher;
        bytes authorization;
        bytes proof;
    }

    function _start() internal {
        router = new Router(market);
        router.unpause();
        extra.deal(ALICE, 2_000 ether);
    }

    function _order(bytes32 key, uint8 mode, address recipient, uint256 total)
        internal
        view
        returns (Router.Order memory)
    {
        uint64 nowAt = uint64(block.timestamp);
        return Router.Order(
            key, mode == 1 ? HOLDER : bytes16(0), mode, ALICE, recipient, total, nowAt + 600, nowAt, nowAt + 120
        );
    }

    function _checkout(Router.Order memory a) internal view returns (bytes32) {
        return a.mode == 1
            ? market.holderMintDigest(a.nameKey, a.holder, address(router), address(0), PRICE, a.deadline)
            : market.mintDigest(a.nameKey, address(router), address(0), PRICE, a.deadline);
    }

    function _sign(Router.Order memory a) internal view returns (Signed memory result) {
        bytes32 checkout = _checkout(a);
        bytes32 quote = router.quoteDigest(a);
        result.order = a;
        result.voucher = _sig(checkout);
        result.authorization = _sig(quote);
        if (a.mode == 2) {
            (, uint256 y) = vm.publicKeyP256(1);
            (bytes32 r, bytes32 s) =
                vm.signP256(1, sha256(directory.upgradeBytes(a.nameKey, address(router), checkout, a.deadline)));
            (bytes32 dr, bytes32 ds) = vm.signP256(1, sha256(abi.encodePacked("uplink-mon-delivery v1\n", quote)));
            result.proof = abi.encode(bytes32(y), r, s, dr, ds);
        }
    }

    function _pay(Signed memory a) internal {
        vm.prank(a.order.buyer);
        router.register{value: a.order.total}(a.order, a.voucher, a.authorization, a.proof);
    }

    function _untouched() internal view {
        _unchanged(0);
    }

    function _unchanged(uint256 nonce) internal view {
        assertEq(ALICE.balance, 2_000 ether, "payer preserved");
        assertEq(TREASURY.balance, 0, "treasury unpaid");
        assertEq(address(router).balance, 0, "no retained MON");
        assertEq(market.mintNonce(FIRST), nonce, "unused voucher");
        (address owner,,,,,,,) = market.lookup(FIRST);
        assertEq(owner, address(0), "no mint");
    }
}

contract UplinkMonRegistrarTest is MonFixture {
    event Registered(
        bytes32 indexed nameKey, address indexed buyer, address indexed recipient, bytes32 quote, uint256 total
    );

    function test_activationAndGuardianAndLiveSigner() public {
        router = new Router(market);
        Signed memory a = _sign(_order(FIRST, 1, ALICE, TOTAL));
        assertTrue(router.paused(), "starts paused");
        assertEq(router.treasury(), TREASURY, "same treasury");
        vm.expectRevert();
        _pay(a);
        vm.prank(GUARDIAN);
        vm.expectRevert(Router.Unauthorized.selector);
        router.unpause();
        router.unpause();
        vm.prank(BOB);
        vm.expectRevert(Router.Unauthorized.selector);
        router.pause();
        vm.prank(GUARDIAN);
        router.pause();
        router.unpause();
        directory.pause();
        vm.expectRevert(Router.Inactive.selector);
        _pay(a);
        directory.unpause();
        market.setSigner(address(0));
        vm.expectRevert(Router.Inactive.selector);
        _pay(a);
        vm.expectRevert(Router.BadConfiguration.selector);
        new Router(market);
    }

    function test_domainAndEveryQuoteField() public {
        _start();
        Router.Order memory a = _order(FIRST, 1, BOB, TOTAL);
        bytes32 domain = keccak256(
            abi.encode(
                keccak256("EIP712Domain(string name,string version,uint256 chainId,address verifyingContract)"),
                keccak256("Uplink MON Registrar"),
                keccak256("1"),
                uint256(143),
                address(router)
            )
        );
        bytes32 typed = keccak256(
            abi.encode(
                keccak256(
                    "Quote(bytes32 checkout,uint8 mode,address buyer,address recipient,address treasury,uint256 total,uint64 quotedAt,uint64 priceExpiry)"
                ),
                _checkout(a),
                uint8(1),
                ALICE,
                BOB,
                TREASURY,
                TOTAL,
                a.quotedAt,
                a.priceExpiry
            )
        );
        assertEq(router.quoteDigest(a), keccak256(abi.encodePacked(hex"1901", domain, typed)), "public digest");
    }

    function test_exactHolderGiftAndReplay() public {
        _start();
        Signed memory a = _sign(_order(FIRST, 1, BOB, TOTAL));
        bytes32 quote = router.quoteDigest(a.order);
        vm.expectEmit(true, true, true, true, address(router));
        emit Registered(FIRST, ALICE, BOB, quote, TOTAL);
        _pay(a);
        assertEq(market.ownerOf(uint256(FIRST)), BOB, "gift received");
        assertEq(TREASURY.balance, TOTAL, "one MON already included");
        assertEq(address(router).balance, 0, "no custody");
        assertEq(ALICE.balance, 2_000 ether - TOTAL, "no second charge");
        assertEq(market.mintNonce(FIRST), 1, "collection nonce consumed");
        vm.expectRevert(Router.BadSignature.selector);
        _pay(a);
        assertEq(TREASURY.balance, TOTAL, "no replay");
    }

    function test_publicPriorityAndDirectVoucherIsolation() public {
        _start();
        vm.warp(market.priorityEndsAt() - 60);
        Signed memory a = _sign(_order(FIRST, 0, ALICE, TOTAL));
        vm.expectRevert();
        _pay(a);
        _untouched();
        vm.warp(END);
        a = _sign(_order(FIRST, 0, ALICE, TOTAL));
        vm.prank(ALICE);
        vm.expectRevert();
        market.mint{value: PRICE}(FIRST, address(0), PRICE, a.order.deadline, a.voucher);
        _untouched();
        _pay(a);
        assertEq(market.ownerOf(uint256(FIRST)), ALICE, "public delivery after priority");
    }

    function test_wrongCallerChainAndRegistrar() public {
        _start();
        Signed memory a = _sign(_order(FIRST, 1, BOB, TOTAL));
        vm.prank(BOB);
        vm.expectRevert(Router.Unauthorized.selector);
        router.register{value: TOTAL}(a.order, a.voucher, a.authorization, a.proof);
        vm.chainId(10143);
        vm.expectRevert(Router.Inactive.selector);
        _pay(a);
        vm.chainId(143);
        Router second = new Router(market);
        second.unpause();
        vm.prank(ALICE);
        vm.expectRevert(Router.BadSignature.selector);
        second.register{value: TOTAL}(a.order, a.voucher, a.authorization, a.proof);
        _untouched();
    }

    function test_rejectAnySubstitutedTermOrMissingSignature() public {
        _start();
        for (uint8 i = 0; i < 11; ++i) {
            Signed memory a = _sign(_order(FIRST, 1, BOB, TOTAL));
            if (i == 0) a.order.recipient = ALICE;
            if (i == 1) a.order.buyer = BOB;
            if (i == 2) a.order.total = PRICE;
            if (i == 3) a.order.nameKey = SECOND;
            if (i == 4) a.order.holder = bytes16(uint128(2));
            if (i == 5) --a.order.deadline;
            if (i == 6) --a.order.priceExpiry;
            if (i == 7) {
                a.order.mode = 0;
                a.order.holder = bytes16(0);
            }
            if (i == 8) a.authorization = a.voucher;
            if (i == 9) a.authorization = bytes("");
            if (i == 10) {
                --a.order.quotedAt;
                --a.order.priceExpiry;
            }
            vm.expectRevert(Router.BadSignature.selector);
            _pay(a);
            _untouched();
        }
        Signed memory bad = _sign(_order(FIRST, 1, ALICE, TOTAL));
        bad.voucher = bad.authorization;
        vm.expectRevert();
        _pay(bad);
        _untouched();
    }

    function test_noOverpaymentOrOutOfBoundsSignedQuotes() public {
        _start();
        Signed memory a = _sign(_order(FIRST, 1, ALICE, TOTAL));
        vm.startPrank(ALICE);
        vm.expectRevert(Router.BadPayment.selector);
        router.register{value: TOTAL - 1}(a.order, a.voucher, a.authorization, a.proof);
        vm.expectRevert(Router.BadPayment.selector);
        router.register{value: TOTAL + 1}(a.order, a.voucher, a.authorization, a.proof);
        vm.stopPrank();
        a = _sign(_order(FIRST, 1, ALICE, PRICE - 1));
        vm.expectRevert(Router.BadPayment.selector);
        _pay(a);
        a = _sign(_order(FIRST, 1, ALICE, 1_000 ether + 1));
        vm.expectRevert(Router.BadPayment.selector);
        _pay(a);
        _untouched();
        _pay(_sign(_order(FIRST, 1, ALICE, 1_000 ether)));
        _pay(_sign(_order(SECOND, 1, BOB, PRICE)));
        assertEq(TREASURY.balance, 1_001 ether, "both boundaries inclusive");
    }

    function test_staleFutureOverlongOrPostHoldQuote() public {
        _start();
        for (uint8 i = 0; i < 4; ++i) {
            Router.Order memory a = _order(FIRST, 1, BOB, TOTAL);
            if (i == 0) ++a.quotedAt;
            if (i == 1) ++a.priceExpiry;
            if (i == 2) a.deadline = a.priceExpiry - 1;
            if (i == 3) ++a.deadline;
            Signed memory s = _sign(a);
            vm.expectRevert(Router.BadDeadline.selector);
            _pay(s);
        }
        Signed memory expired = _sign(_order(FIRST, 1, BOB, TOTAL));
        vm.warp(expired.order.priceExpiry);
        vm.expectRevert(Router.BadDeadline.selector);
        _pay(expired);
        _untouched();
    }

    function test_rejectionOrForwardInsideCallbackRevertsBothPayments() public {
        _start();
        Signed memory a = _sign(_order(FIRST, 1, address(this), TOTAL));
        vm.expectRevert();
        _pay(a);
        _untouched();
        a = _sign(_order(FIRST, 1, address(new MonForwarder()), TOTAL));
        vm.expectRevert(Router.BadDelivery.selector);
        _pay(a);
        _untouched();
    }

    function test_rejectedRemainderRevertsCollectionCharge() public {
        _start();
        extra.etch(TREASURY, address(new RejectMonRemainder()).code);
        Signed memory a = _sign(_order(FIRST, 1, ALICE, TOTAL));
        vm.expectRevert(Router.BadPayment.selector);
        _pay(a);
        _untouched();
    }
}

contract MonUpgradeTest is MonFixture {
    function _claim() private {
        _start();
        (uint256 px, uint256 py) = vm.publicKeyP256(1);
        vm.warp(END - 11 minutes);
        uint64 claimDeadline = END - 1 minutes;
        bytes memory request = directory.signedBytes(1, FIRST, 3, bytes32(px), directory.nonceOf(HOLDER), claimDeadline);
        (bytes32 r, bytes32 s) = vm.signP256(1, sha256(request));
        vm.prank(issuer);
        market.claim(FIRST, bytes32(px), bytes32(py), claimDeadline, r, s);
        vm.warp(END);
    }

    function test_newFreeNameCannotUseUpgradeBeforePriorityEnds() public {
        _claim();
        vm.warp(market.priorityEndsAt() - 30);
        Signed memory a = _sign(_order(FIRST, 2, BOB, TOTAL));
        vm.expectRevert();
        _pay(a);
        _unchanged(1);
        assertEq(directory.nameOf(HOLDER), FIRST, "still protected");
    }

    function test_twoIdentityProofsDeliverUpgrade() public {
        _claim();
        _pay(_sign(_order(FIRST, 2, BOB, TOTAL)));
        assertEq(market.ownerOf(uint256(FIRST)), BOB, "authorized gift");
        assertEq(directory.nameOf(HOLDER), 0, "upgraded");
        assertEq(directory.nonceOf(HOLDER), 2, "claim and release");
        assertEq(TREASURY.balance, TOTAL, "exact payment");
    }

    function test_noRedirectWithNewIssuerSignatureOrMissingHolderProof() public {
        _claim();
        Signed memory a = _sign(_order(FIRST, 2, BOB, TOTAL));
        Signed memory other = _sign(_order(FIRST, 2, ALICE, TOTAL));
        other.proof = a.proof;
        vm.expectRevert(Router.BadProof.selector);
        _pay(other);
        a.proof = bytes("");
        vm.expectRevert(Router.BadProof.selector);
        _pay(a);
        a = _sign(_order(FIRST, 1, ALICE, TOTAL));
        vm.expectRevert();
        _pay(a);
        // The original free claim voided nonce zero. No checkout consumed nonce one.
        _unchanged(1);
        assertEq(directory.nameOf(HOLDER), FIRST, "existing free name retained");
    }
}
