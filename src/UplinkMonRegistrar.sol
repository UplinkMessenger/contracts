// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {IERC721Receiver} from "@openzeppelin/contracts/token/ERC721/IERC721Receiver.sol";
import {EIP712} from "@openzeppelin/contracts/utils/cryptography/EIP712.sol";
import {P256} from "@openzeppelin/contracts/utils/cryptography/P256.sol";
import {SignatureChecker} from "@openzeppelin/contracts/utils/cryptography/SignatureChecker.sol";
import {Pausable} from "@openzeppelin/contracts/utils/Pausable.sol";
import {ReentrancyGuard} from "@openzeppelin/contracts/utils/ReentrancyGuard.sol";

import {UplinkCollectiblesMainnet} from "./UplinkCollectiblesMainnet.sol";

/// @notice Optional issuer-quoted native MON checkout. The original collection remains
/// the registrar. Its immutable mint charge is included in the buyer's signed total.
/// @dev A sale requires the collection voucher for this helper, a separate signed quote
/// for the exact payer and recipient, and the buyer's own transaction. No ERC-20s or reserves.
contract UplinkMonRegistrar is EIP712, IERC721Receiver, Pausable, ReentrancyGuard {
    struct Order {
        bytes32 nameKey;
        bytes16 holder;
        uint8 mode; // 0 public, 1 account-bound holder, 2 on-chain free name upgrade
        address buyer;
        address recipient;
        uint256 total; // MON base units, including the collection charge
        uint64 deadline; // exclusive collection deadline, Unix seconds
        uint64 quotedAt;
        uint64 priceExpiry; // exclusive
    }

    uint256 public constant PRICE = 1 ether;
    uint256 public constant MAX_TOTAL = 1_000 ether;
    uint256 public constant MAX_QUOTE_AGE = 2 minutes;
    bytes32 public constant QUOTE_TYPEHASH = keccak256(
        "Quote(bytes32 checkout,uint8 mode,address buyer,address recipient,address treasury,uint256 total,uint64 quotedAt,uint64 priceExpiry)"
    );
    UplinkCollectiblesMainnet public immutable collection;
    address public immutable treasury;

    event Registered(
        bytes32 indexed nameKey, address indexed buyer, address indexed recipient, bytes32 quote, uint256 total
    );

    error BadConfiguration();
    error Inactive();
    error Unauthorized();
    error BadOrder();
    error BadPayment();
    error BadDeadline();
    error BadSignature();
    error BadDelivery();
    error BadProof();

    constructor(UplinkCollectiblesMainnet collection_) EIP712("Uplink MON Registrar", "1") {
        if (
            block.chainid != 143 || address(collection_).code.length == 0 || !collection_.active()
                || collection_.signer() == address(0) || collection_.MINT_PRICE() != PRICE
                || collection_.treasury() == address(this) || collection_.treasury() == address(0)
        ) revert BadConfiguration();
        collection = collection_;
        treasury = collection_.treasury();
        _pause();
    }

    function pause() external {
        if (msg.sender != collection.directory().owner() && msg.sender != collection.directory().guardian()) {
            revert Unauthorized();
        }
        _pause();
    }

    function unpause() external {
        if (msg.sender != collection.directory().owner()) revert Unauthorized();
        _checkActive();
        _unpause();
    }

    function _checkActive() private view {
        if (
            block.chainid != 143 || !collection.active() || collection.signer() == address(0)
                || collection.signer() == address(this)
        ) revert Inactive();
    }

    /// @notice The nested collection digest commits to this helper, the chain, collection, name,
    /// holder (where applicable), current name nonce, 1 MON, native currency and collection deadline.
    function quoteDigest(Order calldata order) public view returns (bytes32) {
        if (
            order.mode > 2 || (order.mode == 1) != (order.holder != bytes16(0)) || order.nameKey == bytes32(0)
                || order.buyer == address(0) || order.buyer == treasury || order.buyer == address(this)
                || order.buyer == address(collection) || order.recipient == address(0)
                || order.recipient == address(this) || order.recipient == address(collection)
                || order.recipient == address(collection.directory()) || order.recipient == collection.usdc()
        ) revert BadOrder();
        bytes32 checkout = order.mode == 1
            ? collection.holderMintDigest(order.nameKey, order.holder, address(this), address(0), PRICE, order.deadline)
            : collection.mintDigest(order.nameKey, address(this), address(0), PRICE, order.deadline);
        return _hashTypedDataV4(
            keccak256(
                abi.encode(
                    QUOTE_TYPEHASH,
                    checkout,
                    order.mode,
                    order.buyer,
                    order.recipient,
                    treasury,
                    order.total,
                    order.quotedAt,
                    order.priceExpiry
                )
            )
        );
    }

    /// @param voucher Collection authorization from the live issuer, naming this contract as buyer.
    /// @param authorization The same issuer's signature of quoteDigest(order).
    /// @param proof Empty for public and holder mints. Upgrades require the holder's two authorizations.
    function register(Order calldata order, bytes calldata voucher, bytes calldata authorization, bytes calldata proof)
        external
        payable
        nonReentrant
        whenNotPaused
    {
        _checkActive();
        if (msg.sender != order.buyer) revert Unauthorized();
        if (order.total < PRICE || order.total > MAX_TOTAL || msg.value != order.total) revert BadPayment();
        if (
            order.quotedAt > block.timestamp || block.timestamp >= order.priceExpiry
                || order.priceExpiry > order.quotedAt + MAX_QUOTE_AGE || order.priceExpiry > order.deadline
                || order.deadline > block.timestamp + collection.MAX_CHECKOUT()
        ) revert BadDeadline();

        bytes32 quote = quoteDigest(order);
        if (!SignatureChecker.isValidSignatureNow(collection.signer(), quote, authorization)) revert BadSignature();
        if (order.mode == 2) {
            _upgrade(order, voucher, proof, quote);
        } else {
            if (proof.length != 0) revert BadProof();
            if (order.mode == 1) {
                collection.holderMint{value: PRICE}(
                    order.nameKey, order.holder, address(0), PRICE, order.deadline, voucher
                );
            } else {
                collection.mint{value: PRICE}(order.nameKey, address(0), PRICE, order.deadline, voucher);
            }
        }

        // The collection already forwarded PRICE to the same immutable treasury.
        uint256 remainder = order.total - PRICE;
        if (remainder != 0) {
            (bool sent,) = treasury.call{value: remainder}("");
            if (!sent) revert BadPayment();
        }
        uint256 id = uint256(order.nameKey);
        collection.safeTransferFrom(address(this), order.recipient, id);
        if (collection.ownerOf(id) != order.recipient) revert BadDelivery();
        emit Registered(order.nameKey, order.buyer, order.recipient, quote, order.total);
    }

    function _upgrade(Order calldata order, bytes calldata voucher, bytes calldata proof, bytes32 quote) private {
        (bytes32 y, bytes32 r, bytes32 s) = _upgradeProof(order.nameKey, proof, quote);
        _consume(order.nameKey, order.deadline, voucher, y, r, s);
    }

    function _consume(bytes32 key, uint64 end, bytes calldata voucher, bytes32 y, bytes32 r, bytes32 s) private {
        collection.upgrade{value: PRICE}(key, address(0), PRICE, end, voucher, y, end, r, s);
    }

    /// @dev The directory checks the ordinary release to this helper. A second signature from the
    /// same identity separately binds the exact buyer, final recipient and price to this checkout.
    function _upgradeProof(bytes32 key, bytes calldata proof, bytes32 quote)
        private
        view
        returns (bytes32 y, bytes32 r, bytes32 s)
    {
        if (proof.length != 160) revert BadProof();
        (bytes memory compressed,,) = collection.directory().holderOf(key);
        if (compressed.length != 33) revert BadProof();
        bytes32 x;
        assembly ("memory-safe") {
            x := mload(add(compressed, 33))
        }
        bytes32 deliveryR;
        bytes32 deliveryS;
        (y, r, s, deliveryR, deliveryS) = abi.decode(proof, (bytes32, bytes32, bytes32, bytes32, bytes32));
        uint256 scalar = uint256(deliveryS);
        if (scalar >= P256.N) revert BadProof();
        if (scalar > P256.N / 2) scalar = P256.N - scalar;
        bytes32 digest = sha256(abi.encodePacked("uplink-mon-delivery v1\n", quote));
        if (!P256.verify(digest, deliveryR, bytes32(scalar), x, y)) revert BadProof();
    }

    function onERC721Received(address operator, address from, uint256, bytes calldata) external view returns (bytes4) {
        if (
            msg.sender != address(collection) || operator != address(this) || from != address(0)
                || !_reentrancyGuardEntered()
        ) revert BadDelivery();
        return IERC721Receiver.onERC721Received.selector;
    }
}
