// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {IERC721Receiver} from "@openzeppelin/contracts/token/ERC721/IERC721Receiver.sol";
import {ReentrancyGuard} from "@openzeppelin/contracts/utils/ReentrancyGuard.sol";

import {UplinkBatchRegistrar as Batch} from "../src/UplinkBatchRegistrar.sol";
import {UplinkCollectiblesMainnet} from "../src/UplinkCollectiblesMainnet.sol";
import {UplinkNamesMainnet} from "../src/UplinkNamesMainnet.sol";
import {CollectiblesVm, TestDollars} from "./UplinkCollectibles.t.sol";
import {TestBase} from "./Vm.sol";

/// @dev No public RPC. Exercise the existing directory and collection on an isolated chain.
abstract contract BatchFixture is TestBase {
    CollectiblesVm internal constant extra = CollectiblesVm(address(vm));
    uint64 internal constant END = 1767225600;
    uint256 internal constant PRICE = 1 ether;
    address internal constant ALICE = address(0xA11CE);
    address internal constant BOB = address(0xB0B);
    address internal constant GUARDIAN = address(0xDA);
    address internal constant TREASURY = address(0xFEE);
    address internal constant USDC = 0x754704Bc059F8C67012fEd69BC8A327a5aafb603;
    bytes16 internal constant HOLDER = 0x5baff89de7de5c1d7b6193a1567ceeeb;
    bytes32 internal immutable FIRST = sha256("ghost-name v1|first");
    bytes32 internal immutable SECOND = sha256("ghost-name v1|second");
    UplinkNamesMainnet internal directory;
    UplinkCollectiblesMainnet internal market;
    Batch internal helper;
    address internal issuer;

    function setUp() public {
        vm.chainId(143);
        vm.warp(END - 10 minutes - 90 days);
        extra.etch(USDC, address(new TestDollars()).code);
        issuer = vm.addr(2);
        directory = new UplinkNamesMainnet(address(this), GUARDIAN);
        market = new UplinkCollectiblesMainnet(directory, issuer, TREASURY);
        directory.setRegistrar(address(market));
        market.activate();
        helper = new Batch(market);
        vm.warp(END - 10 minutes);
        extra.deal(ALICE, 100 ether);
        extra.deal(BOB, 100 ether);
    }

    function _sig(bytes32 digest) internal pure returns (bytes memory) {
        (uint8 v, bytes32 r, bytes32 s) = vm.sign(2, digest);
        return abi.encodePacked(r, s, v);
    }

    function _item(bytes32 key, address recipient) internal view returns (Batch.Item memory) {
        return _signed(key, bytes16(0), ALICE, recipient, END);
    }

    function _signed(bytes32 key, bytes16 holder, address payer, address recipient, uint64 end)
        internal
        view
        returns (Batch.Item memory)
    {
        bytes32 digest = holder == bytes16(0)
            ? market.mintDigest(key, address(helper), address(0), PRICE, end)
            : market.holderMintDigest(key, holder, address(helper), address(0), PRICE, end);
        return
            Batch.Item(key, holder, recipient, end, _sig(digest), _sig(helper.deliveryDigest(digest, payer, recipient)));
    }

    function _one(Batch.Item memory item) internal pure returns (Batch.Item[] memory items) {
        items = new Batch.Item[](1);
        items[0] = item;
    }

    function _register(Batch.Item[] memory items) internal returns (uint256) {
        vm.prank(ALICE);
        return helper.register{value: items.length * PRICE}(items);
    }

    function _empty(bytes32 key) internal view {
        (address owner,,,,,,,) = market.lookup(key);
        assertEq(owner, address(0), "unminted");
        assertEq(market.mintNonce(key), 0, "nonce intact");
    }
}

contract UplinkBatchRegistrarTest is BatchFixture {
    event Registered(bytes32 indexed nameKey, address indexed payer, address indexed recipient, uint256 index);
    event Skipped(bytes32 indexed nameKey, address indexed payer, address indexed recipient, uint256 index);
    event BatchSettled(address indexed payer, uint256 minted, uint256 refunded);

    function test_sharedDeliveryAndCalldataVectors() public {
        address shared = 0x2222222222222222222222222222222222222222;
        extra.etch(shared, address(helper).code);
        bytes32 checkout = 0x1111111111111111111111111111111111111111111111111111111111111111;
        address payer = 0x3333333333333333333333333333333333333333;
        address recipient = 0x4444444444444444444444444444444444444444;
        assertEq(
            Batch(shared).deliveryDigest(checkout, payer, recipient),
            0x819bc5a98ebfbf9e22953a596ea429fcb3a03f2ab993a29f1d52557f7d824aed,
            "Delivery digest"
        );
        bytes memory voucher = new bytes(65);
        bytes memory delivery = new bytes(65);
        for (uint256 i; i < 65; ++i) {
            voucher[i] = 0x66;
            delivery[i] = 0x77;
        }
        Batch.Item memory item =
            Batch.Item(checkout, 0x55555555555555555555555555555555, recipient, END, voucher, delivery);
        bytes memory payload = abi.encodeCall(Batch.register, (_one(item)));
        assertEq(payload.length, 548, "calldata length");
        assertEq(keccak256(payload), 0x6e640370ac93b0e93d41335acd49697847efb2b361bc7d051c43e26f5b351c99, "calldata");
    }

    function test_existingCollectionOwnsTheNamespaceAndSettlesSalesAsBefore() public {
        assertEq(address(helper.collection()), address(market), "pinned collection");
        assertEq(directory.registrar(), address(market), "no replacement registrar");
        assertEq(directory.pendingRegistrar(), address(0), "no pending handover");
        assertEq(_register(_one(_item(FIRST, ALICE))), 1, "minted");
        (address owner, bytes16 id, uint256 epoch, uint256 revision,,,,) = market.lookup(FIRST);
        assertEq(owner, ALICE, "final wallet owns it");
        assertEq(bytes32(id), 0, "no automatic binding");
        assertEq(epoch, 2, "mint then safe handoff");
        assertEq(revision, 2, "fresh revision");
        assertEq(market.balanceOf(address(helper)), 0, "no inventory");
        assertEq(market.mintNonce(FIRST), 1, "one mint");
        assertEq(address(helper).balance, 0, "no retained MON");
        assertEq(TREASURY.balance, PRICE, "one MON");
        vm.prank(ALICE);
        market.list(FIRST, BOB, address(0), 2 ether, END);
        vm.prank(BOB);
        market.buy{value: 2 ether}(FIRST, revision + 1, address(0), 2 ether);
        assertEq(market.ownerOf(uint256(FIRST)), BOB, "buyer");
        assertEq(TREASURY.balance, 1.06 ether, "unchanged three percent");
        assertEq(ALICE.balance, 100.94 ether, "seller proceeds");
    }

    function test_mixedBatchGiftTakenDuplicateAndProtectedReconciles() public {
        bytes32 blocked = sha256("ghost-name v1|support");
        bytes32 taken = sha256("ghost-name v1|taken");
        Batch.Item[] memory items = new Batch.Item[](5);
        items[0] = _item(FIRST, ALICE);
        items[1] = _item(blocked, ALICE);
        items[2] = _item(FIRST, BOB);
        items[3] = _item(taken, ALICE);
        items[4] = _item(SECOND, BOB);
        // A separate, previously authorized single-name checkout wins the race.
        bytes memory prior = _sig(market.mintDigest(taken, BOB, address(0), PRICE, END));
        vm.prank(BOB);
        market.mint{value: PRICE}(taken, address(0), PRICE, END, prior);

        vm.expectEmit(true, true, true, true, address(helper));
        emit Registered(FIRST, ALICE, ALICE, 0);
        vm.expectEmit(true, true, true, true, address(helper));
        emit Skipped(blocked, ALICE, ALICE, 1);
        vm.expectEmit(true, true, true, true, address(helper));
        emit Skipped(FIRST, ALICE, BOB, 2);
        vm.expectEmit(true, true, true, true, address(helper));
        emit Skipped(taken, ALICE, ALICE, 3);
        vm.expectEmit(true, true, true, true, address(helper));
        emit Registered(SECOND, ALICE, BOB, 4);
        vm.expectEmit(true, false, false, true, address(helper));
        emit BatchSettled(ALICE, 2, 3 ether);

        assertEq(_register(items), 2, "partial success");
        assertEq(ALICE.balance, 98 ether, "exactly three refunds");
        assertEq(BOB.balance, 99 ether, "no gift charge");
        assertEq(TREASURY.balance, 3 ether, "prior and two batch mints");
        assertEq(market.ownerOf(uint256(taken)), BOB, "prior ownership");
        assertEq(market.ownerOf(uint256(FIRST)), ALICE, "duplicate cannot redirect");
        assertEq(market.ownerOf(uint256(SECOND)), BOB, "gift");
        _empty(blocked);
        assertEq(_register(items), 0, "replay skipped");
        assertEq(ALICE.balance, 98 ether, "replay refunded");
        assertEq(address(helper).balance, 0, "settled");
    }

    function test_holderPriorityDoesNotOpenPublicMintOrConsumeExistingFreeRecord() public {
        // Use an account-bound checkout only for the unoccupied name.
        vm.warp(END - 11 minutes);
        uint64 deadline = END - 1 minutes;
        (uint256 px, uint256 py) = vm.publicKeyP256(1);
        bytes memory request = directory.signedBytes(1, FIRST, 3, bytes32(px), directory.nonceOf(HOLDER), deadline);
        (bytes32 r, bytes32 s) = vm.signP256(1, sha256(request));
        vm.prank(issuer);
        market.claim(FIRST, bytes32(px), bytes32(py), deadline, r, s);

        Batch.Item[] memory items = new Batch.Item[](3);
        items[0] = _signed(FIRST, HOLDER, ALICE, ALICE, deadline);
        items[1] = _signed(SECOND, bytes16(0), ALICE, ALICE, deadline);
        items[2] = _signed(SECOND, HOLDER, ALICE, BOB, deadline);
        assertEq(_register(items), 1, "only the account-bound mint");
        assertEq(market.ownerOf(uint256(SECOND)), BOB, "approved gift");
        assertEq(directory.nameOf(HOLDER), FIRST, "holder keeps the original");
        assertEq(directory.nonceOf(HOLDER), 1, "no release");
        assertEq(ALICE.balance, 99 ether, "only one MON");
    }

    function test_expiredTooEarlyAndVoidedCheckoutsSkip() public {
        Batch.Item[] memory items = new Batch.Item[](3);
        items[0] = _signed(FIRST, HOLDER, ALICE, BOB, END - 10 minutes);
        items[1] = _signed(FIRST, bytes16(0), ALICE, BOB, END + 1);
        items[2] = _item(SECOND, BOB);
        vm.prank(issuer);
        market.voidMint(SECOND);
        assertEq(_register(items), 0, "no valid hold");
        _empty(FIRST);
        assertEq(market.mintNonce(SECOND), 1, "voided");
        assertEq(ALICE.balance, 100 ether, "no charge");
    }

    function test_redirectsWrongPayerWrongHelperAndRawVouchersHaveNoEffect() public {
        Batch.Item memory item = _item(FIRST, BOB);
        Batch.Item[] memory items = _one(item);
        vm.prank(BOB);
        assertEq(helper.register{value: PRICE}(items), 0, "stolen from Alice");
        assertEq(BOB.balance, 100 ether, "copied request refunded");
        Batch alternate = new Batch(market);
        vm.prank(ALICE);
        assertEq(alternate.register{value: PRICE}(items), 0, "another helper");
        item.recipient = ALICE;
        assertEq(_register(_one(item)), 0, "changed destination");
        item.recipient = BOB;
        item.holder = HOLDER;
        assertEq(_register(_one(item)), 0, "changed route");
        item.holder = bytes16(0);
        item.deadline--;
        assertEq(_register(_one(item)), 0, "changed deadline");
        item.deadline++;
        item.delivery = item.voucher;
        assertEq(_register(_one(item)), 0, "no delivery approval");
        item = _item(FIRST, BOB);
        item.voucher = item.delivery;
        assertEq(_register(_one(item)), 0, "no collection approval");
        item.voucher = new bytes(1025);
        assertEq(_register(_one(item)), 0, "oversized");
        assertEq(TREASURY.balance, 0, "no payment");
        _empty(FIRST);
        assertEq(_register(_one(_item(FIRST, BOB))), 1, "original authorization still works");
    }

    function test_directEntryAndUnsolicitedSafeDepositsFail() public {
        Batch.Item memory item = _item(FIRST, ALICE);
        vm.expectRevert(Batch.OnlySelf.selector);
        helper.deliver(item, ALICE);
        vm.expectRevert(Batch.BadDelivery.selector);
        helper.onERC721Received(address(helper), address(0), uint256(FIRST), "");
        assertEq(_register(_one(item)), 1, "normal path");
        vm.expectRevert(Batch.BadDelivery.selector);
        vm.prank(ALICE);
        market.safeTransferFrom(ALICE, address(helper), uint256(FIRST));
        assertEq(market.ownerOf(uint256(FIRST)), ALICE, "original remains");
    }

    function test_zeroSelfAndCollectionRecipientsSkip() public {
        Batch.Item[] memory items = new Batch.Item[](3);
        items[0] = _item(FIRST, address(0));
        items[1] = _item(FIRST, address(helper));
        items[2] = _item(FIRST, address(market));
        assertEq(_register(items), 0, "invalid recipients");
        _empty(FIRST);
    }

    function test_invalidConfigurationOrDisabledCollectionFailsClosed() public {
        Batch.Item[] memory items = _one(_item(FIRST, ALICE));
        vm.expectRevert(Batch.BadCollection.selector);
        new Batch(UplinkCollectiblesMainnet(address(0)));
        vm.chainId(10143);
        vm.expectRevert(Batch.BadCollection.selector);
        new Batch(market);
        vm.expectRevert(Batch.Inactive.selector);
        _register(items);
        vm.chainId(143);
        vm.prank(GUARDIAN);
        directory.pause();
        vm.expectRevert(Batch.Inactive.selector);
        _register(items);
        directory.unpause();
        market.setSigner(address(0));
        vm.expectRevert(Batch.Inactive.selector);
        _register(items);
        vm.expectRevert(Batch.BadCollection.selector);
        new Batch(market);
        _empty(FIRST);
    }

    function test_rejectsEmptyOversizedUnderpaidOverpaidAndInsufficientGasBatches() public {
        vm.expectRevert(Batch.BadCount.selector);
        _register(new Batch.Item[](0));
        vm.expectRevert(Batch.BadCount.selector);
        _register(new Batch.Item[](51));
        Batch.Item[] memory items = _one(_item(FIRST, ALICE));
        vm.expectRevert(Batch.BadPayment.selector);
        vm.prank(ALICE);
        helper.register{value: PRICE - 1}(items);
        vm.expectRevert(Batch.BadPayment.selector);
        vm.prank(ALICE);
        helper.register{value: PRICE + 1}(items);
        vm.expectRevert(Batch.InsufficientGas.selector);
        vm.prank(ALICE);
        helper.register{value: PRICE, gas: 390_000}(items);
        _empty(FIRST);
    }
}

/// @dev Simulate rejecting, expensive and reentrant wallets. A callback triggering a nested
/// mint or direct delivery must fail at the gate before any nested item is inspected.
contract BatchReceiver is IERC721Receiver {
    enum Mode {
        Reject,
        Exhaust,
        LargeRevert,
        Forward,
        Reenter
    }
    Mode internal immutable mode;
    Batch internal immutable helper;
    uint256 public calls;

    constructor(Batch helper_, Mode mode_) {
        helper = helper_;
        mode = mode_;
    }

    function _probe() private {
        Batch.Item[] memory empty = new Batch.Item[](0);
        try helper.register(empty) {
            revert();
        } catch (bytes memory why) {
            require(bytes4(why) == ReentrancyGuard.ReentrancyGuardReentrantCall.selector);
        }
        Batch.Item memory invalid;
        try helper.deliver(invalid, address(this)) {
            revert();
        } catch (bytes memory why) {
            require(bytes4(why) == Batch.OnlySelf.selector);
        }
        ++calls;
    }

    receive() external payable {
        require(msg.sender == address(helper) && mode == Mode.Reenter);
        _probe();
    }

    function onERC721Received(address, address, uint256 tokenId, bytes calldata) external returns (bytes4) {
        if (mode == Mode.Reject) revert();
        if (mode == Mode.Exhaust) {
            assembly {
                invalid()
            }
        }
        if (mode == Mode.LargeRevert) {
            assembly {
                revert(0, 0x20000)
            }
        }
        if (mode == Mode.Forward) {
            UplinkCollectiblesMainnet(msg.sender).transferFrom(address(this), address(0xDEAD), tokenId);
        }
        if (mode == Mode.Reenter) _probe();
        return IERC721Receiver.onERC721Received.selector;
    }
}

contract UplinkBatchIsolationTest is BatchFixture {
    function test_receiverRevertLargeReturndataOrForwardCannotKeepTheTokenOrFee() public {
        for (uint256 i; i < uint256(BatchReceiver.Mode.Reenter); ++i) {
            BatchReceiver receiver = new BatchReceiver(helper, BatchReceiver.Mode(i));
            assertEq(_register(_one(_item(FIRST, address(receiver)))), 0, "skipped");
            _empty(FIRST);
            assertEq(market.balanceOf(address(helper)), 0, "no stuck inventory");
            assertEq(market.balanceOf(address(0xDEAD)), 0, "no redirected token");
            assertEq(ALICE.balance, 100 ether, "refund");
            assertEq(TREASURY.balance, 0, "no leaked fee");
        }
        assertEq(_register(_one(_item(FIRST, ALICE))), 1, "can still mint safely");
    }

    function test_callbackAndRefundCannotReenterOrInvokeIsolatedDelivery() public {
        BatchReceiver receiver = new BatchReceiver(helper, BatchReceiver.Mode.Reenter);
        address wallet = address(receiver);
        extra.deal(wallet, 2 ether);
        Batch.Item[] memory items = new Batch.Item[](2);
        items[0] = _signed(FIRST, HOLDER, wallet, wallet, END);
        items[1] = _signed(SECOND, HOLDER, wallet, address(0), END);
        vm.prank(wallet);
        uint256 minted = helper.register{value: 2 ether}(items);
        assertEq(minted, 1, "one successful mint");
        assertEq(receiver.calls(), 2, "both callbacks probed");
        assertEq(market.ownerOf(uint256(FIRST)), wallet, "safe delivery");
        _empty(SECOND);
        assertEq(wallet.balance, 1 ether, "refund received");
        assertEq(TREASURY.balance, 1 ether, "one charge");
    }

    function test_refundRefusalRollsBackEntireBatch() public {
        address wallet = address(new BatchReceiver(helper, BatchReceiver.Mode.Reject));
        extra.deal(wallet, 2 ether);
        Batch.Item[] memory items = new Batch.Item[](2);
        items[0] = _signed(FIRST, HOLDER, wallet, BOB, END);
        items[1] = _signed(SECOND, HOLDER, wallet, address(0), END);
        vm.expectRevert(Batch.RefundFailed.selector);
        vm.prank(wallet);
        helper.register{value: 2 ether}(items);
        _empty(FIRST);
        _empty(SECOND);
        assertEq(wallet.balance, 2 ether, "payer whole");
        assertEq(TREASURY.balance, 0, "no fees paid");
        assertEq(address(helper).balance, 0, "no stranded refund");
    }

    function test_maximumBatchAllValidAndFreshRecipients() public {
        Batch.Item[] memory items = new Batch.Item[](50);
        for (uint256 i; i < items.length; ++i) {
            items[i] = _signed(bytes32(i + 1), HOLDER, ALICE, address(uint160(0xC000 + i)), END);
        }
        vm.prank(ALICE);
        uint256 minted = helper.register{value: 50 ether, gas: 23_425_000}(items);
        assertEq(minted, 50, "every recipient");
        for (uint256 i; i < items.length; ++i) {
            assertEq(market.ownerOf(i + 1), items[i].recipient, "delivered");
        }
        assertEq(TREASURY.balance, 50 ether, "fifty registrations");
        assertEq(ALICE.balance, 50 ether, "exact payment");
        assertEq(address(helper).balance, 0, "no retained payment");
    }

    function test_maximumBatchMaliciousRecipientsCannotStarveLastMintOrRefund() public {
        address burner = address(new BatchReceiver(helper, BatchReceiver.Mode.Exhaust));
        Batch.Item[] memory items = new Batch.Item[](50);
        for (uint256 i; i < 49; ++i) {
            items[i] = _signed(bytes32(i + 1), HOLDER, ALICE, burner, END);
        }
        items[49] = _item(SECOND, BOB);
        vm.prank(ALICE);
        uint256 minted = helper.register{value: 50 ether, gas: 23_425_000}(items);
        assertEq(minted, 1, "last mint still succeeds");
        for (uint256 i; i < 49; ++i) {
            _empty(bytes32(i + 1));
        }
        assertEq(market.ownerOf(uint256(SECOND)), BOB, "last recipient");
        assertEq(TREASURY.balance, 1 ether, "only one fee");
        assertEq(ALICE.balance, 99 ether, "all other fees returned");
    }

    function testFuzz_invalidRecipientsNeverChangeOtherDeliveries(uint8 mask) public {
        uint256 expected;
        Batch.Item[] memory items = new Batch.Item[](8);
        for (uint256 i; i < items.length; ++i) {
            bool gift = mask & (1 << i) != 0;
            items[i] = _item(bytes32(i + 1), gift ? BOB : address(0));
            if (gift) ++expected;
        }
        assertEq(_register(items), expected, "count");
        assertEq(market.balanceOf(BOB), expected, "inventory");
        assertEq(ALICE.balance, 100 ether - expected * PRICE, "payer balance");
        assertEq(TREASURY.balance, expected * PRICE, "treasury balance");
        assertEq(address(helper).balance, 0, "no retained refund");
        assertEq(market.balanceOf(address(helper)), 0, "no retained names");
    }
}
