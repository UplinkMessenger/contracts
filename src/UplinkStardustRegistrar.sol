// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {IERC20} from "@openzeppelin/contracts/token/ERC20/IERC20.sol";
import {SafeERC20} from "@openzeppelin/contracts/token/ERC20/utils/SafeERC20.sol";
import {Nonces} from "@openzeppelin/contracts/utils/Nonces.sol";
import {Math} from "@openzeppelin/contracts/utils/math/Math.sol";
import {IERC721Receiver} from "@openzeppelin/contracts/token/ERC721/IERC721Receiver.sol";
import {Pausable} from "@openzeppelin/contracts/utils/Pausable.sol";
import {ReentrancyGuard} from "@openzeppelin/contracts/utils/ReentrancyGuard.sol";
import {EIP712} from "@openzeppelin/contracts/utils/cryptography/EIP712.sol";
import {P256} from "@openzeppelin/contracts/utils/cryptography/P256.sol";
import {SignatureChecker} from "@openzeppelin/contracts/utils/cryptography/SignatureChecker.sol";

import {StardustV2} from "./StardustV2.sol";
import {UplinkCollectiblesMainnet} from "./UplinkCollectiblesMainnet.sol";

/// @notice Optional Stardust checkout for sponsored registration and resale on Monad. The original
/// collection remains the directory registrar and receives its usual 1 MON per checkout.
/// @dev No token roles. A registration needs issuer and buyer signatures. A sale needs seller
/// and buyer signatures. Both consume an exact ERC-20 allowance and pay the collection treasury.
contract UplinkStardustRegistrar is EIP712, IERC721Receiver, Pausable, ReentrancyGuard, Nonces {
    using SafeERC20 for IERC20;

    struct Order {
        bytes32 nameKey;
        bytes16 holder; // Nonzero only for a holder mint.
        uint8 mode; // 0 public mint, 1 holder mint, 2 upgrade an existing directory name.
        address buyer; // Stardust signer, final NFT owner and only recipient of link gas.
        uint64 deadline; // Unix seconds, exclusive, shared by all signatures.
        uint256 nonce; // Router buyer nonce. The collection digest includes its own name nonce.
    }

    struct Listing {
        bytes32 nameKey;
        address seller;
        address buyer; // Zero opens the listing to any eligible buyer.
        uint256 price; // Gross price in SDUST base units.
        uint256 epoch;
        uint256 revision;
        uint256 nonce; // The seller can invalidate signatures by cancelling this name.
        uint64 deadline;
    }

    uint256 public constant SALE_FEE_BPS = 300;
    uint256 public constant PRICE = 1 ether;
    uint256 public constant COST = 5_000 ether;
    uint256 public constant MIN_SALE_PRICE = COST;
    uint256 public constant MAX_LINK_GAS_CREDIT = 0.05 ether;
    uint256 public constant MAX_DAILY_LIMIT = 1_000;
    bytes32 public constant PURCHASE_TYPEHASH = keccak256(
        "Purchase(bytes32 registration,address token,address treasury,uint256 amount,address buyer,uint256 nonce,uint64 deadline)"
    );
    bytes32 public constant LISTING_TYPEHASH = keccak256(
        "Listing(bytes32 nameKey,address seller,address buyer,uint256 price,uint256 epoch,uint256 revision,uint256 nonce,uint64 deadline)"
    );
    bytes32 public constant BUY_TYPEHASH =
        keccak256("Buy(bytes32 listing,address buyer,uint256 nonce,uint64 deadline)");
    bytes32 public constant CANCEL_TYPEHASH =
        keccak256("Cancel(bytes32 nameKey,address seller,uint256 epoch,uint256 nonce,uint64 deadline)");
    bytes32 public constant REGISTRATION_TYPEHASH =
        keccak256("Registration(bytes32 checkout,uint8 mode,address buyer,uint256 nonce)");

    UplinkCollectiblesMainnet public immutable collection;
    StardustV2 public immutable token;
    address public immutable payer;
    address public immutable treasury;
    mapping(bytes32 => uint256) public listingNonces;
    uint256 public immutable dailyLimit;
    uint256 public immutable linkGasCredit;
    uint256 private _day;
    uint256 private _count;

    event Registered(bytes32 indexed nameKey, address indexed buyer, bytes32 indexed purchase, uint256 nonce);
    event Sold(
        bytes32 indexed nameKey,
        address indexed seller,
        address indexed buyer,
        uint256 price,
        uint256 fee,
        bytes32 listing,
        uint256 nonce
    );
    event Cancelled(bytes32 indexed nameKey, address indexed seller, uint256 nonce);
    event NonceUsed(address indexed buyer, uint256 nonce);
    event Funded(address indexed sender, uint256 amount);
    event Withdrawn(address indexed owner, uint256 amount);

    error BadConfiguration();
    error Unauthorized();
    error Inactive();
    error BadAllowance();
    error BadSignature();
    error BadListing();
    error BadDeadline();
    error BadOrder();
    error BadDelivery();
    error BadProof();
    error LimitReached();
    error InsufficientReserve();
    error PaymentFailed();

    /// @dev Deployment leaves the Stardust spender, directory and collection unchanged.
    /// The token owner enables this contract after its configuration has been verified.
    constructor(
        UplinkCollectiblesMainnet collection_,
        StardustV2 token_,
        address payer_,
        uint256 dailyLimit_,
        uint256 linkGasCredit_
    ) EIP712("Uplink Stardust Registrar", "1") {
        if (
            block.chainid != 143 || address(collection_).code.length == 0 || address(token_).code.length == 0
                || collection_.MINT_PRICE() != PRICE || !collection_.active() || collection_.signer() == address(0)
                || token_.WHOLE() != 1 ether || token_.decimals() != 18 || token_.owner().code.length == 0
                || payer_ == address(0) || payer_ == token_.owner() || payer_ == token_.guardian()
                || payer_ == collection_.signer() || payer_ == collection_.treasury() || dailyLimit_ == 0
                || dailyLimit_ > MAX_DAILY_LIMIT || linkGasCredit_ > MAX_LINK_GAS_CREDIT
        ) revert BadConfiguration();
        collection = collection_;
        token = token_;
        payer = payer_;
        treasury = collection_.treasury();
        dailyLimit = dailyLimit_;
        linkGasCredit = linkGasCredit_;
        _pause();
    }

    modifier onlyPayer() {
        if (msg.sender != payer) revert Unauthorized();
        _;
    }

    function pause() external {
        if (msg.sender != token.guardian() && msg.sender != token.owner()) revert Unauthorized();
        _pause();
    }

    function unpause() external {
        if (msg.sender != token.owner()) revert Unauthorized();
        _checkActive();
        _unpause();
    }

    /// @notice Fund the sponsor reserve explicitly. Plain MON transfers are rejected.
    function fund() external payable {
        if (msg.value == 0) revert InsufficientReserve();
        emit Funded(msg.sender, msg.value);
    }

    /// @notice Return unused MON to the token owner while sponsorship is off.
    function withdraw(uint256 amount) external nonReentrant whenPaused {
        if (msg.sender != token.owner()) revert Unauthorized();
        if (amount == 0 || amount > address(this).balance) revert InsufficientReserve();
        emit Withdrawn(msg.sender, amount);
        (bool ok,) = msg.sender.call{value: amount}("");
        if (!ok) revert PaymentFailed();
    }

    /// @notice Number of sponsored purchases left in the current UTC day, independent of funding.
    function remainingToday() public view returns (uint256) {
        return _day == block.timestamp / 1 days ? dailyLimit - _count : dailyLimit;
    }

    /// @notice The issuer authorizes the exact delivery in addition to its collection voucher.
    function registrationDigest(Order calldata order) public view returns (bytes32) {
        bool bound = order.mode == 1;
        if (
            order.mode > 2 || bound != (order.holder != bytes16(0)) || order.nameKey == bytes32(0)
                || order.buyer == address(0) || order.buyer == address(this) || order.buyer == address(collection)
                || order.buyer == address(token) || order.buyer == treasury
        ) revert BadOrder();
        bytes32 checkout = bound
            ? collection.holderMintDigest(order.nameKey, order.holder, address(this), address(0), PRICE, order.deadline)
            : collection.mintDigest(order.nameKey, address(this), address(0), PRICE, order.deadline);
        return
            _hashTypedDataV4(
                keccak256(abi.encode(REGISTRATION_TYPEHASH, checkout, order.mode, order.buyer, order.nonce))
            );
    }

    /// @notice The wallet signs a router-specific purchase. No ordinary token Spend is requested.
    function purchaseDigest(Order calldata order) external view returns (bytes32) {
        return _purchase(order, registrationDigest(order));
    }

    function _purchase(Order calldata order, bytes32 registration) private view returns (bytes32) {
        return _hashTypedDataV4(
            keccak256(
                abi.encode(
                    PURCHASE_TYPEHASH,
                    registration,
                    address(token),
                    treasury,
                    COST,
                    order.buyer,
                    order.nonce,
                    order.deadline
                )
            )
        );
    }

    function _checkActive() private view {
        if (
            block.chainid != 143 || token.paused() || !collection.active() || collection.signer() == address(0)
                || collection.signer() == payer
        ) revert Inactive();
    }

    function _deadline(uint64 end) private view {
        if (block.timestamp >= end || end > block.timestamp + 10 minutes) revert BadDeadline();
    }

    function _reserve(uint256 amount) private {
        _checkActive();
        if (address(this).balance < amount + linkGasCredit) revert InsufficientReserve();
        uint256 day = block.timestamp / 1 days;
        if (_day != day) {
            _day = day;
            _count = 0;
        }
        if (_count >= dailyLimit) revert LimitReached();
        ++_count;
    }

    function _authorize(address buyer, uint256 nonce, uint256 total, bytes32 digest, bytes calldata signature) private {
        if (token.allowance(buyer, address(this)) != total) revert BadAllowance();
        if (!SignatureChecker.isValidSignatureNow(buyer, digest, signature)) revert BadSignature();
        _useCheckedNonce(buyer, nonce);
    }

    function _pay(address buyer, address recipient, uint256 amount) private {
        uint256 before = token.balanceOf(recipient);
        IERC20(address(token)).safeTransferFrom(buyer, recipient, amount);
        if (token.balanceOf(recipient) != before + amount) revert PaymentFailed();
    }

    /// @notice Pay exactly 5,000 SDUST to the treasury and 1 MON from the reserve. Any failure,
    /// including a rejected delivery or link credit, undoes payment and nonce consumption.
    /// @param proof Empty unless upgrading, then abi.encode(y, r, s, deliveryR, deliveryS) as five bytes32.
    function register(
        Order calldata order,
        bytes calldata voucher,
        bytes calldata delivery,
        bytes calldata purchaseSignature,
        bytes calldata proof
    ) external nonReentrant onlyPayer whenNotPaused {
        _deadline(order.deadline);
        _reserve(PRICE);
        bytes32 registration = registrationDigest(order);
        if (!SignatureChecker.isValidSignatureNow(collection.signer(), registration, delivery)) revert BadDelivery();
        bytes32 purchase = _purchase(order, registration);
        _authorize(order.buyer, order.nonce, COST, purchase, purchaseSignature);
        _pay(order.buyer, treasury, COST);
        _mint(order, voucher, proof, registration);
        _deliver(address(this), order.buyer, order.nameKey);
        emit Registered(order.nameKey, order.buyer, purchase, order.nonce);
    }

    function listingDigest(Listing calldata listing) public view returns (bytes32) {
        return _hashTypedDataV4(keccak256(abi.encode(LISTING_TYPEHASH, listing)));
    }

    function buyDigest(Listing calldata listing, address buyer, uint256 nonce, uint64 deadline)
        public
        view
        returns (bytes32)
    {
        return _hashTypedDataV4(keccak256(abi.encode(BUY_TYPEHASH, listingDigest(listing), buyer, nonce, deadline)));
    }

    function saleFee(uint256 price) public pure returns (uint256) {
        return Math.mulDiv(price, SALE_FEE_BPS, 10_000);
    }

    /// @notice Only the approved token can change hands. The seller and treasury together receive
    /// the gross price authorized by the buyer. The wallet that signs always receives the name.
    function buy(
        Listing calldata listing,
        address buyer,
        uint256 nonce,
        uint64 deadline,
        bytes calldata sellerSignature,
        bytes calldata buyerSignature
    ) external nonReentrant onlyPayer whenNotPaused {
        _deadline(deadline);
        _reserve(0);
        if (
            deadline > listing.deadline || buyer == address(0) || buyer == treasury || buyer == listing.seller
                || buyer == address(this) || buyer == address(token) || buyer == address(collection)
                || (listing.buyer != address(0) && buyer != listing.buyer)
        ) revert BadListing();
        _checkListing(listing, sellerSignature);
        _authorize(buyer, nonce, listing.price, buyDigest(listing, buyer, nonce, deadline), buyerSignature);
        ++listingNonces[listing.nameKey];
        uint256 fee = saleFee(listing.price);
        _pay(buyer, treasury, fee);
        _pay(buyer, listing.seller, listing.price - fee);
        _deliver(listing.seller, buyer, listing.nameKey);
        emit Sold(listing.nameKey, listing.seller, buyer, listing.price, fee, listingDigest(listing), nonce);
    }

    function _checkListing(Listing calldata listing, bytes calldata signature) private view {
        (address owner,, uint256 epoch, uint256 revision,,,,) = collection.lookup(listing.nameKey);
        if (
            owner == address(0) || listing.seller != owner || listing.epoch != epoch || listing.revision != revision
                || listing.nonce != listingNonces[listing.nameKey] || listing.price < MIN_SALE_PRICE
                || collection.getApproved(uint256(listing.nameKey)) != address(this)
        ) revert BadListing();
        if (!SignatureChecker.isValidSignatureNow(owner, listingDigest(listing), signature)) revert BadSignature();
    }

    function cancelDigest(bytes32 nameKey, address seller, uint256 epoch, uint256 nonce, uint64 deadline)
        public
        view
        returns (bytes32)
    {
        return _hashTypedDataV4(keccak256(abi.encode(CANCEL_TYPEHASH, nameKey, seller, epoch, nonce, deadline)));
    }

    /// @notice Void the current buyer authorization without changing SDUST allowances.
    function useNonce() external nonReentrant {
        emit NonceUsed(msg.sender, _useNonce(msg.sender));
    }

    /// @notice An owner can invalidate every outstanding SDUST offer on this name even when paused.
    function cancel(bytes32 nameKey) external nonReentrant {
        if (collection.ownerOf(uint256(nameKey)) != msg.sender) revert Unauthorized();
        emit Cancelled(nameKey, msg.sender, listingNonces[nameKey]++);
    }

    /// @notice Sponsored cancellation is independent of the purchase pause, credit and daily limits.
    function cancelWithSig(
        bytes32 nameKey,
        address seller,
        uint256 epoch,
        uint256 nonce,
        uint64 deadline,
        bytes calldata signature
    ) external nonReentrant onlyPayer {
        _deadline(deadline);
        (address owner,, uint256 current,,,,,) = collection.lookup(nameKey);
        if (owner == address(0) || seller != owner || current != epoch || listingNonces[nameKey] != nonce) {
            revert BadListing();
        }
        if (!SignatureChecker.isValidSignatureNow(
                owner, cancelDigest(nameKey, seller, epoch, nonce, deadline), signature
            )) {
            revert BadSignature();
        }
        ++listingNonces[nameKey];
        emit Cancelled(nameKey, seller, nonce);
    }

    function _deliver(address seller, address buyer, bytes32 nameKey) private {
        uint256 id = uint256(nameKey);
        collection.safeTransferFrom(seller, buyer, id);
        if (linkGasCredit != 0) {
            (bool ok,) = buyer.call{value: linkGasCredit, gas: 30_000}("");
            if (!ok) revert PaymentFailed();
        }
        // A receiver or native payment callback may have forwarded the NFT.
        if (collection.ownerOf(id) != buyer) revert BadDelivery();
    }

    function _mint(Order calldata order, bytes calldata voucher, bytes calldata proof, bytes32 registration) private {
        bytes32 key = order.nameKey;
        uint64 deadline = order.deadline;
        if (order.mode == 2) {
            (bytes32 y, bytes32 r, bytes32 s) = _upgradeProof(key, proof, registration);
            _upgrade(key, deadline, voucher, y, r, s);
        } else {
            if (proof.length != 0) revert BadProof();
            if (order.mode == 1) {
                collection.holderMint{value: PRICE}(key, order.holder, address(0), PRICE, deadline, voucher);
            } else {
                collection.mint{value: PRICE}(key, address(0), PRICE, deadline, voucher);
            }
        }
    }

    function _upgrade(bytes32 key, uint64 deadline, bytes calldata voucher, bytes32 y, bytes32 r, bytes32 s) private {
        collection.upgrade{value: PRICE}(key, address(0), PRICE, deadline, voucher, y, deadline, r, s);
    }

    /// @dev The directory checks the ordinary upgrade authorization naming this router. Without
    /// this second holder proof, that authorization would not commit to the final buyer's wallet.
    function _upgradeProof(bytes32 key, bytes calldata proof, bytes32 registration)
        private
        view
        returns (bytes32 y, bytes32 r, bytes32 s)
    {
        if (proof.length != 160) revert BadProof();
        (bytes memory compressed,,) = collection.directory().holderOf(key);
        if (compressed.length != 33) revert BadProof();
        bytes32 x;
        assembly ("memory-safe") {
            // Skip the memory length word and compressed-key prefix.
            x := mload(add(compressed, 33))
        }
        bytes32 deliveryR;
        bytes32 deliveryS;
        (y, r, s, deliveryR, deliveryS) = abi.decode(proof, (bytes32, bytes32, bytes32, bytes32, bytes32));
        uint256 scalar = uint256(deliveryS);
        if (scalar >= P256.N) revert BadProof();
        if (scalar > P256.N / 2) scalar = P256.N - scalar;
        bytes32 digest = sha256(abi.encodePacked("uplink-stardust-delivery v1\n", registration));
        if (!P256.verify(digest, deliveryR, bytes32(scalar), x, y)) revert BadProof();
    }

    /// @dev Accept only safe mints from the configured collection during checkout.
    function onERC721Received(address operator, address from, uint256, bytes calldata) external view returns (bytes4) {
        if (
            msg.sender != address(collection) || operator != address(this) || from != address(0)
                || !_reentrancyGuardEntered()
        ) revert BadDelivery();
        return IERC721Receiver.onERC721Received.selector;
    }
}
