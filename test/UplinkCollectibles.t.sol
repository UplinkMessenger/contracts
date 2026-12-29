// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {ERC20} from "@openzeppelin/contracts/token/ERC20/ERC20.sol";
import {IERC721Receiver} from "@openzeppelin/contracts/token/ERC721/IERC721Receiver.sol";
import {ReentrancyGuard} from "@openzeppelin/contracts/utils/ReentrancyGuard.sol";
import {UplinkCollectibles} from "../src/UplinkCollectibles.sol";
import {UplinkNames} from "../src/UplinkNames.sol";
import {StardustV2} from "../src/StardustV2.sol";
import {TestBase} from "./Vm.sol";

interface CollectiblesVm {
    function deal(address account, uint256 amount) external;
    function etch(address target, bytes calldata code) external;
}

contract TestDollars is ERC20 {
    bool public charge;

    constructor() ERC20("Mock USDC", "USDC") {}

    // The local launcher installs runtime code directly at the testnet address.
    function name() public pure override returns (string memory) {
        return "Local test USDC";
    }

    function symbol() public pure override returns (string memory) {
        return "USDC";
    }

    function decimals() public pure override returns (uint8) {
        return 6;
    }

    function fund(address buyer, uint256 amount) external {
        _mint(buyer, amount);
    }

    function chargeFee() external {
        charge = true;
    }

    function _update(address from, address to, uint256 amount) internal override {
        if (charge && from != address(0) && amount > 0) {
            super._update(from, address(0), 1);
            --amount;
        }
        super._update(from, to, amount);
    }
}

/// @notice Only for the --local-admin fixture on a fresh loopback node. The real testnet
/// token has different bytecode, so this contract cannot be constructed against it.
contract LocalAdminCollectibles is UplinkCollectibles {
    bytes32 private constant MATT = 0x8447b2b98167f944b326bc5c66f58dd588f642cbd0ae02824c5b7f55d36bb9ee;
    address private immutable localAdmin;

    constructor(UplinkNames directory_, address signer_, address treasury_, address admin_)
        UplinkCollectibles(directory_, signer_, treasury_)
    {
        if (usdc.codehash != keccak256(type(TestDollars).runtimeCode) || admin_ == address(0)) {
            revert BadConfiguration();
        }
        localAdmin = admin_;
        delete protectedName[MATT];
    }

    function _update(address to, uint256 tokenId, address auth) internal override returns (address) {
        if (bytes32(tokenId) == MATT && to != localAdmin) revert Unauthorized();
        return super._update(to, tokenId, auth);
    }
}

/// @notice Accepts an NFT but rejects a MON payout. Can also attempt to forward an NFT during settlement.
contract Receiver is IERC721Receiver {
    bool public forward;

    function tryForward() external {
        forward = true;
    }

    function onERC721Received(address, address, uint256 id, bytes calldata) external returns (bytes4) {
        if (forward) UplinkCollectibles(msg.sender).transferFrom(address(this), address(0xD00D), id);
        return this.onERC721Received.selector;
    }
}

contract UplinkCollectiblesTest is TestBase {
    CollectiblesVm internal constant extra = CollectiblesVm(address(vm));
    uint64 internal constant END = 1767225600;
    uint256 internal constant PAYER = 2;
    uint256 internal constant IDENTITY = 0xA11CE;
    address internal constant ALICE = 0x7E5F4552091A69125d5DfCb7b8C2659029395Bdf;
    address internal constant BOB = address(0xB0B);
    address internal constant EVE = address(0xE0E);
    address internal constant OWNER = address(0xA0);
    address internal constant TREASURY = address(0xFEE);
    address internal constant GUARDIAN = address(0xDA);
    address internal constant MON = address(0);
    address internal constant USDC = 0x534b2f3A21130d7a60830c2Df862319e593943A3;
    bytes32 internal constant KEY = 0x7424c70d1e57abcbec308bfb95f77ffecad755e0ab10acc47f0f881404982a4c;
    uint256 internal constant ID = uint256(KEY);

    address internal payer;
    UplinkNames internal names;
    UplinkCollectibles internal market;
    TestDollars internal usd;
    StardustV2 internal dust;

    function setUp() public {
        vm.chainId(10143);
        vm.warp(END - 10 minutes);
        payer = vm.addr(PAYER);
        names = new UplinkNames(OWNER, GUARDIAN);
        extra.etch(USDC, address(new TestDollars()).code);
        usd = TestDollars(USDC);
        dust = new StardustV2("Stardust", "SDUST", 1e30, OWNER, GUARDIAN);
        market = new UplinkCollectibles(names, payer, TREASURY);
        vm.prank(OWNER);
        names.setRegistrar(address(market));
        extra.deal(ALICE, 100 ether);
        extra.deal(BOB, 100 ether);
        extra.deal(EVE, 100 ether);
    }

    function _voucher(bytes32 key, address buyer, address currency, uint256 price, uint64 deadline)
        private
        view
        returns (bytes memory)
    {
        (uint8 v, bytes32 r, bytes32 s) = vm.sign(PAYER, market.mintDigest(key, buyer, currency, price, deadline));
        return abi.encodePacked(r, s, v);
    }

    function _mint() private {
        bytes memory sig = _voucher(KEY, ALICE, MON, 1 ether, END);
        vm.prank(ALICE);
        market.mint{value: 1 ether}(KEY, MON, 1 ether, END, sig);
    }

    function _userKey(uint256 secret) private pure returns (bytes32 x, bytes32 y, bytes16 id) {
        (uint256 px, uint256 py) = vm.publicKeyP256(secret);
        x = bytes32(px);
        y = bytes32(py);
        id = bytes16(sha256(abi.encodePacked(uint8(2 + (py & 1)), x)));
    }

    function _claim(address caller) private {
        (bytes32 x, bytes32 y, bytes16 id) = _userKey(IDENTITY);
        bytes memory msgBytes = names.signedBytes(1, KEY, uint8(2 + (uint256(y) & 1)), x, names.nonceOf(id), END);
        (bytes32 r, bytes32 s) = vm.signP256(IDENTITY, sha256(msgBytes));
        vm.prank(caller);
        market.claim(KEY, x, y, END, r, s);
    }

    function _release() private {
        (bytes32 x, bytes32 y, bytes16 id) = _userKey(IDENTITY);
        bytes memory msgBytes = names.signedBytes(2, KEY, uint8(2 + (uint256(y) & 1)), x, names.nonceOf(id), END);
        (bytes32 r, bytes32 s) = vm.signP256(IDENTITY, sha256(msgBytes));
        names.release(KEY, y, END, r, s);
    }

    function _bind(address wallet) private {
        _bindKey(wallet, KEY);
    }

    function _bindKey(address wallet, bytes32 key) private {
        (bytes32 x, bytes32 y,) = _userKey(IDENTITY);
        (bytes32 r, bytes32 s) = vm.signP256(IDENTITY, sha256(market.bindingBytes(key, END)));
        vm.prank(wallet);
        market.bind(key, x, y, END, r, s);
    }

    function _bound() private view returns (bytes16 id) {
        (, id,,,,,,) = market.lookup(KEY);
    }

    function _list(address buyer, address currency, uint256 price) private {
        vm.prank(ALICE);
        market.list(KEY, buyer, currency, price, END);
    }

    function test_sharedVector() public {
        // Hold the actual bytecode to the relay and Rust vector at a fixed verifying contract.
        address shared = 0x5FbDB2315678afecb367f032d93F642f64180aa3;
        address usdc = 0x1111111111111111111111111111111111111111;
        extra.etch(shared, address(market).code);
        market = UplinkCollectibles(shared);
        vm.warp(END - 10 minutes - 7 days);
        vm.startPrank(OWNER);
        names.setRegistrar(shared);
        market.setSigner(payer);
        vm.stopPrank();
        vm.warp(END - 10 minutes);
        names.acceptRegistrar();
        market.acceptSigner();
        assertEq(KEY, sha256("ghost-name v1|alice"), "nameKey");
        assertEq(
            market.mintDigest(KEY, ALICE, usdc, 1000000, END),
            0x39fd8d28e11779b616a0f101a4efd81ece7a060fa98d4dfbb078ed99ae52dec0,
            "EIP-712 checkout"
        );
        _mint();
        assertEq(
            sha256(market.bindingBytes(KEY, END)),
            0xe23db02ec1a12959ded6ee17b74bd6f43050b418f35d563ee86fae23a956e829,
            "binding"
        );
    }

    function test_networkAndTokenUnitsArePinned() public {
        vm.chainId(143);
        vm.expectRevert(UplinkCollectibles.BadConfiguration.selector);
        new UplinkCollectibles(names, payer, TREASURY);
        vm.chainId(10143);
        extra.etch(USDC, address(dust).code);
        vm.expectRevert(UplinkCollectibles.BadConfiguration.selector);
        new UplinkCollectibles(names, payer, TREASURY);
    }

    function test_newAdapterNeedsTheRegistrarsAppointment() public {
        UplinkCollectibles other = new UplinkCollectibles(names, payer, TREASURY);
        assertTrue(!other.active(), "disconnected by default");
        vm.prank(ALICE);
        vm.expectRevert(UplinkCollectibles.Inactive.selector);
        other.mint(KEY, MON, 0, END, "");
    }

    function test_displacedAdapterFailsClosedAndCancellationStillWorks() public {
        _mint();
        _bind(ALICE);
        _list(BOB, MON, 1 ether);
        vm.prank(OWNER);
        names.setRegistrar(EVE);
        vm.expectRevert(UplinkCollectibles.Inactive.selector);
        market.lookup(KEY);
        vm.prank(BOB);
        vm.expectRevert(UplinkCollectibles.Inactive.selector);
        market.buy{value: 1 ether}(KEY, 2, MON, 1 ether);
        vm.prank(ALICE);
        market.cancel(KEY);
        vm.warp(block.timestamp + 7 days);
        names.acceptRegistrar();
        vm.prank(ALICE);
        market.unbind(KEY);
        vm.prank(ALICE);
        vm.expectRevert(UplinkCollectibles.Inactive.selector);
        market.transferFrom(ALICE, BOB, ID);
        assertEq(market.ownerOf(ID), ALICE, "intact");
    }

    function test_pauseFreezesValueAndBinding() public {
        _mint();
        vm.prank(GUARDIAN);
        names.pause();
        vm.prank(ALICE);
        vm.expectRevert(UplinkCollectibles.Inactive.selector);
        market.list(KEY, BOB, MON, 1 ether, END);
        vm.prank(ALICE);
        vm.expectRevert(UplinkCollectibles.Inactive.selector);
        market.bind(KEY, 0, 0, END, 0, 0);
        vm.prank(OWNER);
        names.unpause();
        _bind(ALICE);
    }

    function test_existingNameRequiresReleaseAndFreshVoucher() public {
        bytes memory stale = _voucher(KEY, ALICE, MON, 0, END);
        _claim(payer);
        bytes memory valid = _voucher(KEY, ALICE, MON, 0, END);
        vm.prank(ALICE);
        vm.expectRevert(UplinkCollectibles.Unavailable.selector);
        market.mint(KEY, MON, 0, END, valid);
        _release();
        vm.prank(ALICE);
        vm.expectRevert(UplinkCollectibles.BadSignature.selector);
        market.mint(KEY, MON, 0, END, stale);
        _mint();
        (, bytes16 id,) = names.holderOf(KEY);
        assertEq(bytes32(id), bytes32(0), "legacy empty");
    }

    function test_mintedNameBlocksAnyOrdinaryClaim() public {
        _mint();
        vm.prank(payer);
        vm.expectRevert(UplinkCollectibles.Unavailable.selector);
        market.claim(KEY, 0, 0, END, 0, 0);
        vm.prank(payer);
        vm.expectRevert(abi.encodeWithSelector(UplinkNames.NotRegistrar.selector, payer));
        names.claim(KEY, 0, 0, END, 0, 0);
    }

    function test_atomicUpgradeRequiresTheOldHolderAndSuccessfulPayment() public {
        _claim(payer);
        (bytes32 x, bytes32 y, bytes16 id) = _userKey(IDENTITY);
        bytes memory releaseBytes = names.signedBytes(2, KEY, uint8(2 + (uint256(y) & 1)), x, names.nonceOf(id), END);
        (bytes32 r, bytes32 s) = vm.signP256(IDENTITY, sha256(releaseBytes));
        bytes memory sig = _voucher(KEY, ALICE, MON, 1 ether, END);
        vm.startPrank(ALICE);
        vm.expectRevert(UplinkNames.BadSignature.selector);
        market.upgrade{value: 1 ether}(KEY, MON, 1 ether, END, sig, y, END, r, 0);
        vm.expectRevert(UplinkCollectibles.BadPayment.selector);
        market.upgrade(KEY, MON, 1 ether, END, sig, y, END, r, s);
        assertEq(names.nameOf(id), KEY, "failed upgrade kept the old name");
        market.upgrade{value: 1 ether}(KEY, MON, 1 ether, END, sig, y, END, r, s);
        vm.stopPrank();
        assertEq(names.nameOf(id), bytes32(0), "released");
        assertEq(market.ownerOf(ID), ALICE, "minted");
        assertEq(bytes32(_bound()), bytes32(0), "binding is separate");
        assertTrue(!names.retired(id), "identity intact");
    }

    function test_directoryOwnerCanRotatePayerWithoutReplacingMarket() public {
        _mint();
        vm.prank(EVE);
        vm.expectRevert(UplinkCollectibles.Unauthorized.selector);
        market.setSigner(EVE);
        vm.prank(OWNER);
        market.setSigner(address(0));
        assertTrue(market.active(), "sales stay active");
        vm.prank(ALICE);
        market.safeTransferFrom(ALICE, BOB, ID);
        vm.prank(OWNER);
        vm.expectRevert(UplinkCollectibles.BadConfiguration.selector);
        market.setSigner(payer);
        vm.prank(OWNER);
        market.setSigner(EVE);
        vm.expectRevert(UplinkCollectibles.BadDeadline.selector);
        market.acceptSigner();
        vm.warp(block.timestamp + 7 days);
        market.acceptSigner();
        assertEq(market.signer(), EVE, "new signer");
        assertEq(market.ownerOf(ID), BOB, "token intact");
    }

    function test_ordinaryRelayCannotBeImpersonated() public {
        vm.prank(EVE);
        vm.expectRevert(UplinkCollectibles.Unauthorized.selector);
        market.claim(KEY, 0, 0, END, 0, 0);
        UplinkNames.Move memory statement;
        vm.prank(EVE);
        vm.expectRevert(UplinkCollectibles.Unauthorized.selector);
        market.move(statement);
        vm.prank(EVE);
        vm.expectRevert(UplinkCollectibles.Unauthorized.selector);
        market.voidMint(KEY);
    }

    function test_protectedEvenIfRegistrarApproves() public {
        bytes32[4] memory keys =
            [bytes32(0), sha256("ghost-name v1|matt"), sha256("ghost-name v1|admin"), sha256("ghost-name v1|support")];
        for (uint256 i; i < keys.length; ++i) {
            bytes memory sig = _voucher(keys[i], ALICE, MON, 0, END);
            vm.prank(ALICE);
            vm.expectRevert(UplinkCollectibles.Unavailable.selector);
            market.mint(keys[i], MON, 0, END, sig);
        }
    }

    function test_checkoutBindsNameBuyerPriceTokenDeadlineAndContract() public {
        bytes memory sig = _voucher(KEY, ALICE, MON, 1 ether, END);
        vm.prank(BOB);
        vm.expectRevert(UplinkCollectibles.BadSignature.selector);
        market.mint{value: 1 ether}(KEY, MON, 1 ether, END, sig);
        vm.startPrank(ALICE);
        vm.expectRevert(UplinkCollectibles.BadSignature.selector);
        market.mint(KEY, MON, 0, END, sig);
        vm.expectRevert(UplinkCollectibles.BadSignature.selector);
        market.mint(KEY, address(usd), 1 ether, END, sig);
        vm.expectRevert(UplinkCollectibles.BadSignature.selector);
        market.mint{value: 1 ether}(KEY, MON, 1 ether, END - 1, sig);
        vm.expectRevert(UplinkCollectibles.BadSignature.selector);
        market.mint{value: 1 ether}(
            0xe5b631a8fd2cecc0314ee70bd6d3b4024cd1a640a687d78e0dc056c8f76e782c, MON, 1 ether, END, sig
        );
        vm.expectRevert(UplinkCollectibles.BadSignature.selector);
        market.mint(KEY, MON, 0, END, hex"abcd");
        vm.stopPrank();
        UplinkCollectibles other = new UplinkCollectibles(names, payer, TREASURY);
        assertTrue(
            market.mintDigest(KEY, ALICE, MON, 1 ether, END) != other.mintDigest(KEY, ALICE, MON, 1 ether, END),
            "domain"
        );
    }

    function test_voidOrExpiredCheckoutFails() public {
        bytes memory sig = _voucher(KEY, ALICE, MON, 0, END);
        vm.prank(payer);
        market.voidMint(KEY);
        vm.prank(ALICE);
        vm.expectRevert(UplinkCollectibles.BadSignature.selector);
        market.mint(KEY, MON, 0, END, sig);
        sig = _voucher(KEY, ALICE, MON, 0, END);
        vm.prank(ALICE);
        vm.expectRevert(UplinkCollectibles.BadDeadline.selector);
        market.mint(KEY, MON, 0, END + 1 days, sig);
        vm.warp(END);
        vm.prank(ALICE);
        vm.expectRevert(UplinkCollectibles.BadDeadline.selector);
        market.mint(KEY, MON, 0, END, sig);
    }

    function test_mintPaysExactlyAndOnlyOnce() public {
        bytes memory sig = _voucher(KEY, ALICE, MON, 1 ether, END);
        vm.startPrank(ALICE);
        vm.expectRevert(UplinkCollectibles.BadPayment.selector);
        market.mint{value: 2 ether}(KEY, MON, 1 ether, END, sig);
        vm.expectRevert(UplinkCollectibles.BadPayment.selector);
        market.mint(KEY, MON, 1 ether, END, sig);
        market.mint{value: 1 ether}(KEY, MON, 1 ether, END, sig);
        vm.expectRevert(UplinkCollectibles.Unavailable.selector);
        market.mint{value: 1 ether}(KEY, MON, 1 ether, END, sig);
        vm.stopPrank();
        assertEq(TREASURY.balance, 1 ether, "mint proceeds");
        assertEq(market.mintNonce(KEY), 1, "used once");
        (address owner, bytes16 id, uint256 epoch, uint256 rev,,,,) = market.lookup(KEY);
        assertEq(owner, ALICE, "owner");
        assertEq(bytes32(id), bytes32(0), "no identity");
        assertEq(epoch, 1, "epoch");
        assertEq(rev, 1, "revision");
    }

    function test_bindRequiresWalletAndIdentityAndFreshConsent() public {
        _mint();
        (bytes32 x, bytes32 y, bytes16 id) = _userKey(IDENTITY);
        (bytes32 r, bytes32 s) = vm.signP256(IDENTITY, sha256(market.bindingBytes(KEY, END)));
        vm.prank(BOB);
        vm.expectRevert(UplinkCollectibles.Unauthorized.selector);
        market.bind(KEY, x, y, END, r, s);
        vm.startPrank(ALICE);
        vm.expectRevert(UplinkCollectibles.BadSignature.selector);
        market.bind(KEY, x, y, END - 1, r, s);
        market.bind(KEY, x, y, END, r, s);
        assertEq(bytes32(_bound()), bytes32(id), "P-256 identity");
        market.unbind(KEY);
        assertEq(bytes32(_bound()), bytes32(0), "unbound");
        vm.expectRevert(UplinkCollectibles.BadSignature.selector);
        market.bind(KEY, x, y, END, r, s);
        vm.stopPrank();
    }

    function test_roundTripGiftInvalidatesUnusedProofAndOldSale() public {
        _mint();
        _bind(ALICE);
        (bytes32 x, bytes32 y, bytes16 id) = _userKey(IDENTITY);
        (bytes32 r, bytes32 s) = vm.signP256(IDENTITY, sha256(market.bindingBytes(KEY, END)));
        _list(BOB, MON, 2 ether);
        vm.prank(ALICE);
        market.safeTransferFrom(ALICE, BOB, ID);
        assertEq(bytes32(_bound()), bytes32(0), "gift clears identity");
        assertTrue(!names.retired(id), "identity never retired");
        vm.prank(BOB);
        market.safeTransferFrom(BOB, ALICE, ID);
        vm.prank(ALICE);
        vm.expectRevert(UplinkCollectibles.BadSignature.selector);
        market.bind(KEY, x, y, END, r, s);
        vm.prank(BOB);
        vm.expectRevert(UplinkCollectibles.InvalidSale.selector);
        market.buy{value: 2 ether}(KEY, 2, MON, 2 ether);
        (,, uint256 epoch, uint256 rev,,, uint256 price,) = market.lookup(KEY);
        assertEq(epoch, 3, "two transfers");
        assertEq(rev, 4, "list and two transfers");
        assertEq(price, 0, "delisted");
    }

    function test_multipleAliasesAndAnUnrelatedFreeNameCanCoexist() public {
        _claim(payer);
        bytes32 a = sha256("ghost-name v1|alice1");
        bytes32 b = sha256("ghost-name v1|alice2");
        bytes memory aSig = _voucher(a, ALICE, MON, 1 ether, END);
        bytes memory bSig = _voucher(b, ALICE, MON, 1 ether, END);
        vm.startPrank(ALICE);
        market.mint{value: 1 ether}(a, MON, 1 ether, END, aSig);
        market.mint{value: 1 ether}(b, MON, 1 ether, END, bSig);
        vm.stopPrank();
        _bindKey(ALICE, a);
        _bindKey(ALICE, b);
        (, bytes16 id,) = names.holderOf(KEY);
        (, bytes16 first,,,,,,) = market.lookup(a);
        (, bytes16 second,,,,,,) = market.lookup(b);
        assertEq(bytes32(first), bytes32(id), "first alias");
        assertEq(bytes32(second), bytes32(id), "second alias");
        assertEq(market.balanceOf(ALICE), 2, "two names");
        vm.prank(ALICE);
        market.safeTransferFrom(ALICE, BOB, uint256(a));
        (, bytes16 stillBound,,,,,,) = market.lookup(b);
        assertEq(bytes32(stillBound), bytes32(id), "other alias unaffected");
        assertEq(names.nameOf(id), KEY, "original free record");
    }

    function test_forwardedIdentityMoveRetiresBindingWithoutMovingTheNFT() public {
        _claim(payer);
        bytes32 key = sha256("ghost-name v1|second");
        bytes memory sig = _voucher(key, ALICE, MON, 1 ether, END);
        vm.prank(ALICE);
        market.mint{value: 1 ether}(key, MON, 1 ether, END, sig);
        _bindKey(ALICE, key);

        UplinkNames.Move memory m;
        (m.okX, m.okY, m.o) = _userKey(IDENTITY);
        (m.nkX, m.nkY, m.n) = _userKey(IDENTITY + 1);
        m.t = uint64(block.timestamp * 1000);
        bytes memory original = names.moveBytes(m);
        (m.soR, m.soS) = vm.signP256(IDENTITY, sha256(original));
        (m.snR, m.snS) = vm.signP256(IDENTITY + 1, sha256(abi.encodePacked(original, m.soR, m.soS)));
        vm.prank(payer);
        market.move(m);
        assertTrue(names.retired(m.o), "old id retired");
        assertEq(names.nameOf(m.n), KEY, "free name follows key move");
        (address owner, bytes16 id,,,,,,) = market.lookup(key);
        assertEq(owner, ALICE, "same wallet");
        assertEq(bytes32(id), bytes32(0), "retired id hidden");
        (bytes32 r, bytes32 s) = vm.signP256(IDENTITY, sha256(market.bindingBytes(key, END)));
        vm.prank(ALICE);
        vm.expectRevert(UplinkCollectibles.Unauthorized.selector);
        market.bind(key, m.okX, m.okY, END, r, s);
    }

    function test_approvedOperatorCanTransferButCannotBindOrList() public {
        _mint();
        _bind(ALICE);
        _list(BOB, MON, 2 ether);
        vm.prank(ALICE);
        market.approve(EVE, ID);
        vm.startPrank(EVE);
        vm.expectRevert(UplinkCollectibles.Unauthorized.selector);
        market.list(KEY, EVE, MON, 1, END);
        vm.expectRevert(UplinkCollectibles.Unauthorized.selector);
        market.bind(KEY, 0, 0, END, 0, 0);
        market.transferFrom(ALICE, BOB, ID);
        vm.stopPrank();
        assertEq(market.getApproved(ID), address(0), "approval cleared");
        assertEq(bytes32(_bound()), bytes32(0), "binding cleared");
        _bind(BOB);
    }

    function test_targetedSaleIsAtomicAndPaysSellerInFull() public {
        _mint();
        _bind(ALICE);
        _list(BOB, MON, 2 ether);
        vm.prank(EVE);
        vm.expectRevert(UplinkCollectibles.InvalidSale.selector);
        market.buy{value: 2 ether}(KEY, 2, MON, 2 ether);
        vm.startPrank(BOB);
        vm.expectRevert(UplinkCollectibles.BadPayment.selector);
        market.buy{value: 1 ether}(KEY, 2, MON, 2 ether);
        vm.expectRevert(UplinkCollectibles.InvalidSale.selector);
        market.buy{value: 2 ether}(KEY, 2, MON, 1);
        vm.expectRevert(UplinkCollectibles.InvalidSale.selector);
        market.buy(KEY, 2, address(usd), 2 ether);
        assertEq(market.ownerOf(ID), ALICE, "unsold");
        assertTrue(_bound() != bytes16(0), "binding preserved");
        market.buy{value: 2 ether}(KEY, 2, MON, 2 ether);
        vm.stopPrank();
        assertEq(market.ownerOf(ID), BOB, "delivered");
        assertEq(ALICE.balance, 101 ether, "one out, two in");
        assertEq(BOB.balance, 98 ether, "two out");
        assertEq(TREASURY.balance, 1 ether, "no sale fee");
        assertEq(address(market).balance, 0, "no custody");
        assertEq(bytes32(_bound()), bytes32(0), "buyer must bind");
        _bind(BOB);
    }

    function test_cancelRelistAndExpiryInvalidateOldCheckouts() public {
        _mint();
        _list(address(0), MON, 2 ether);
        vm.prank(ALICE);
        market.cancel(KEY);
        _list(address(0), MON, 2 ether);
        vm.prank(BOB);
        vm.expectRevert(UplinkCollectibles.InvalidSale.selector);
        market.buy{value: 2 ether}(KEY, 2, MON, 2 ether);
        vm.warp(END);
        vm.prank(BOB);
        vm.expectRevert(UplinkCollectibles.InvalidSale.selector);
        market.buy{value: 2 ether}(KEY, 4, MON, 2 ether);
        (,,, uint256 rev,,, uint256 price,) = market.lookup(KEY);
        assertEq(rev, 4, "relisted revision");
        assertEq(price, 0, "expired hidden");
    }

    function test_noZeroPriceOrSelfSale() public {
        _mint();
        vm.startPrank(ALICE);
        vm.expectRevert(UplinkCollectibles.InvalidSale.selector);
        market.list(KEY, BOB, MON, 0, END);
        vm.expectRevert(UplinkCollectibles.InvalidSale.selector);
        market.list(KEY, ALICE, MON, 1 ether, END);
        market.list(KEY, address(0), MON, 1 ether, END);
        vm.expectRevert(UplinkCollectibles.InvalidSale.selector);
        market.buy{value: 1 ether}(KEY, 2, MON, 1 ether);
        vm.stopPrank();
    }

    function test_usdcMintAndPublicSaleUseExactSixDecimalUnits() public {
        bytes memory sig = _voucher(KEY, ALICE, address(usd), 1000000, END);
        usd.fund(ALICE, 1000000);
        vm.startPrank(ALICE);
        usd.approve(address(market), 1000000);
        market.mint(KEY, address(usd), 1000000, END, sig);
        market.list(KEY, address(0), address(usd), 1500001, END);
        vm.stopPrank();
        assertEq(usd.balanceOf(TREASURY), 1000000, "treasury");
        usd.fund(BOB, 1500001);
        vm.startPrank(BOB);
        vm.expectRevert();
        market.buy(KEY, 2, address(usd), 1500001);
        usd.approve(address(market), 1500001);
        vm.expectRevert(UplinkCollectibles.BadPayment.selector);
        market.buy{value: 1}(KEY, 2, address(usd), 1500001);
        market.buy(KEY, 2, address(usd), 1500001);
        vm.stopPrank();
        assertEq(usd.balanceOf(ALICE), 1500001, "seller paid");
        assertEq(usd.allowance(BOB, address(market)), 0, "no allowance left");
        assertEq(market.ownerOf(ID), BOB, "buyer owns token");
    }

    function test_shortTokenPaymentRevertsEverything() public {
        _mint();
        _list(BOB, address(usd), 1000000);
        usd.fund(BOB, 1000000);
        usd.chargeFee();
        vm.startPrank(BOB);
        usd.approve(address(market), 1000000);
        vm.expectRevert(UplinkCollectibles.BadPayment.selector);
        market.buy(KEY, 2, address(usd), 1000000);
        vm.stopPrank();
        assertEq(market.ownerOf(ID), ALICE, "unchanged NFT");
        assertEq(usd.balanceOf(BOB), 1000000, "unchanged funds");
    }

    function test_unapprovedTokenIncludingStardustIsRefused() public {
        bytes memory sig = _voucher(KEY, ALICE, address(dust), 1 ether, END);
        vm.prank(ALICE);
        vm.expectRevert(UplinkCollectibles.UnsupportedCurrency.selector);
        market.mint(KEY, address(dust), 1 ether, END, sig);
        _mint();
        vm.prank(ALICE);
        vm.expectRevert(UplinkCollectibles.UnsupportedCurrency.selector);
        market.list(KEY, BOB, address(dust), 1, END);
    }

    function test_refusingSellerCannotStrandPaymentOrNFT() public {
        Receiver seller = new Receiver();
        _mint();
        vm.prank(ALICE);
        market.safeTransferFrom(ALICE, address(seller), ID);
        vm.prank(address(seller));
        market.list(KEY, BOB, MON, 2 ether, END);
        vm.prank(BOB);
        vm.expectRevert(UplinkCollectibles.BadPayment.selector);
        market.buy{value: 2 ether}(KEY, 3, MON, 2 ether);
        assertEq(market.ownerOf(ID), address(seller), "still seller's");
        assertEq(BOB.balance, 100 ether, "buyer keeps funds");
    }

    function test_purchaseCallbackCannotReenterTransfer() public {
        Receiver buyer = new Receiver();
        buyer.tryForward();
        extra.deal(address(buyer), 2 ether);
        _mint();
        _list(address(buyer), MON, 2 ether);
        vm.prank(address(buyer));
        vm.expectRevert(ReentrancyGuard.ReentrancyGuardReentrantCall.selector);
        market.buy{value: 2 ether}(KEY, 2, MON, 2 ether);
        assertEq(market.ownerOf(ID), ALICE, "no sale");
        assertEq(address(buyer).balance, 2 ether, "payment returned");
    }

    function testFuzz_wrongRevisionCannotSettle(uint256 revision) public {
        if (revision == 2) return;
        _mint();
        _list(BOB, MON, 2 ether);
        vm.prank(BOB);
        vm.expectRevert(UplinkCollectibles.InvalidSale.selector);
        market.buy{value: 2 ether}(KEY, revision, MON, 2 ether);
    }
}

/// @notice Local-only exemption never applies to the default deployment or any other recipient.
contract LocalAdminCollectiblesTest is TestBase {
    CollectiblesVm internal constant extra = CollectiblesVm(address(vm));
    address internal constant BUYER = address(0xB0B);
    address internal constant OTHER = address(0xE0E);
    address internal constant USDC = 0x534b2f3A21130d7a60830c2Df862319e593943A3;
    bytes32 internal constant MATT = 0x8447b2b98167f944b326bc5c66f58dd588f642cbd0ae02824c5b7f55d36bb9ee;
    uint64 internal constant END = 1767225600;
    UplinkNames internal directory;
    LocalAdminCollectibles internal market;

    function setUp() public {
        vm.chainId(10143);
        vm.warp(END - 5 minutes);
        extra.etch(USDC, address(new TestDollars()).code);
        directory = new UplinkNames(address(this), address(0xDA));
        market = new LocalAdminCollectibles(directory, vm.addr(2), address(this), BUYER);
        directory.setRegistrar(address(market));
    }

    function _sig(address buyer) private view returns (bytes memory) {
        bytes32 digest = market.mintDigest(MATT, buyer, address(0), 0, END);
        (uint8 v, bytes32 r, bytes32 s) = vm.sign(2, digest);
        return abi.encodePacked(r, s, v);
    }

    function test_onlyLocalBuyerCanMintAndNoTransferCanGiveItAway() public {
        assertEq(MATT, sha256("ghost-name v1|matt"), "fixture key");
        assertTrue(market.protectedName(sha256("ghost-name v1|admin")), "other protections unchanged");
        bytes memory wrong = _sig(OTHER);
        vm.prank(OTHER);
        vm.expectRevert(UplinkCollectibles.Unauthorized.selector);
        market.mint(MATT, address(0), 0, END, wrong);
        bytes memory right = _sig(BUYER);
        vm.startPrank(BUYER);
        market.mint(MATT, address(0), 0, END, right);
        vm.expectRevert(UplinkCollectibles.Unauthorized.selector);
        market.safeTransferFrom(BUYER, OTHER, uint256(MATT));
        market.list(MATT, OTHER, address(0), 1, END);
        vm.stopPrank();
        extra.deal(OTHER, 1);
        vm.prank(OTHER);
        vm.expectRevert(UplinkCollectibles.Unauthorized.selector);
        market.buy{value: 1}(MATT, 2, address(0), 1);
        assertEq(OTHER.balance, 1, "no payment");
        assertEq(market.ownerOf(uint256(MATT)), BUYER, "still with the demo wallet");
    }

    function test_evenAnotherSixDecimalTokenCannotActivateTheFixture() public {
        // Appending one unreachable byte changes runtime code identity while retaining decimals().
        extra.etch(USDC, abi.encodePacked(USDC.code, hex"00"));
        assertEq(TestDollars(USDC).decimals(), 6, "six decimals");
        address signer = vm.addr(2);
        vm.expectRevert(UplinkCollectibles.BadConfiguration.selector);
        new LocalAdminCollectibles(directory, signer, address(this), BUYER);
    }
}
