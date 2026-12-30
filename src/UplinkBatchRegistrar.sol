// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {IERC721Receiver} from "@openzeppelin/contracts/token/ERC721/IERC721Receiver.sol";
import {EIP712} from "@openzeppelin/contracts/utils/cryptography/EIP712.sol";
import {SignatureChecker} from "@openzeppelin/contracts/utils/cryptography/SignatureChecker.sol";
import {ReentrancyGuard} from "@openzeppelin/contracts/utils/ReentrancyGuard.sol";

import {UplinkCollectiblesMainnet} from "./UplinkCollectiblesMainnet.sol";

/// @notice Optional checkout for the existing Monad collection. The collection remains the
/// directory registrar. This contract cannot claim free names, bind identities or move old NFTs.
/// @dev The issuer signs both the collection checkout for this contract and a delivery authorizing
/// the exact payer and recipient. The payer then submits the entire batch in one transaction.
contract UplinkBatchRegistrar is EIP712, IERC721Receiver, ReentrancyGuard {
    struct Item {
        bytes32 nameKey;
        bytes16 holder; // Zero for public mint. Otherwise the identity on the account-bound hold.
        address recipient;
        uint64 deadline; // Exclusive, in seconds.
        bytes voucher; // Collection issuer signature with this helper as buyer.
        bytes delivery; // Issuer signature over Delivery with the original caller as payer.
    }

    UplinkCollectiblesMainnet public immutable collection;

    uint256 public constant MAX_ITEMS = 50;
    uint256 public constant PRICE = 1 ether;
    uint256 public constant MAX_SIGNATURE_BYTES = 1024;
    bytes32 public constant DELIVERY_TYPEHASH = keccak256("Delivery(bytes32 checkout,address payer,address recipient)");

    // Each attempt includes its recipient callback. Reserve gas for all rows so a receiver
    // cannot consume the rest of the batch and an underfunded simulation cannot quote all skips.
    uint256 public constant ITEM_GAS = 450_000;
    uint256 public constant ROW_OVERHEAD = 15_000;
    uint256 public constant BATCH_OVERHEAD = 100_000;
    uint256 public constant REFUND_GAS = 50_000;

    event Registered(bytes32 indexed nameKey, address indexed payer, address indexed recipient, uint256 index);
    event Skipped(bytes32 indexed nameKey, address indexed payer, address indexed recipient, uint256 index);
    event BatchSettled(address indexed payer, uint256 minted, uint256 refunded);

    error BadCollection();
    error Inactive();
    error BadCount();
    error BadPayment();
    error InsufficientGas();
    error OnlySelf();
    error BadDelivery();
    error RefundFailed();

    /// @param collection_ The existing UplinkCollectiblesMainnet address. Verify this immutable
    /// value independently before enabling issuance in the relay.
    constructor(UplinkCollectiblesMainnet collection_) EIP712("Uplink Batch Registrar", "1") {
        if (
            block.chainid != 143 || address(collection_).code.length == 0 || collection_.MINT_PRICE() != PRICE
                || !collection_.active() || collection_.signer() == address(0)
        ) revert BadCollection();
        collection = collection_;
    }

    /// @notice The checkout digest already commits to the collection, this helper, the name,
    /// optional holder, MON price, current name nonce, deadline and chain.
    function deliveryDigest(bytes32 checkout, address payer, address recipient) public view returns (bytes32) {
        return _hashTypedDataV4(keccak256(abi.encode(DELIVERY_TYPEHASH, checkout, payer, recipient)));
    }

    /// @notice Send exactly one MON per requested name. Failed rows consume gas but no mint fee.
    /// Indices are zero-based. If the payer cannot receive the refund, everything rolls back.
    function register(Item[] calldata items) external payable nonReentrant returns (uint256 minted) {
        uint256 count = items.length;
        if (count == 0 || count > MAX_ITEMS) revert BadCount();
        if (msg.value != count * PRICE) revert BadPayment();
        if (!collection.active() || collection.signer() == address(0)) revert Inactive();
        if (gasleft() < BATCH_OVERHEAD + count * (ITEM_GAS + ROW_OVERHEAD)) revert InsufficientGas();

        for (uint256 i; i < count; ++i) {
            Item calldata item = items[i];
            if (_attempt(item)) {
                ++minted;
                emit Registered(item.nameKey, msg.sender, item.recipient, i);
            } else {
                emit Skipped(item.nameKey, msg.sender, item.recipient, i);
            }
        }
        uint256 refund = (count - minted) * PRICE;
        if (refund != 0) {
            // Ignore returndata entirely, even if a smart wallet returns a large buffer.
            bool paid;
            assembly ("memory-safe") {
                paid := call(REFUND_GAS, caller(), refund, 0, 0, 0, 0)
            }
            if (!paid) revert RefundFailed();
        }
        emit BatchSettled(msg.sender, minted, refund);
    }

    function _attempt(Item calldata item) private returns (bool) {
        // Bound encoding costs even if a caller supplies oversized contract-wallet signatures.
        if (item.voucher.length > MAX_SIGNATURE_BYTES || item.delivery.length > MAX_SIGNATURE_BYTES) return false;
        try this.deliver{gas: ITEM_GAS}(item, msg.sender) {
            return true;
        } catch {
            // Neither bubble nor decode untrusted receiver errors.
            return false;
        }
    }

    /// @dev A separate call frame makes mint, treasury payment and safe delivery indivisible per
    /// name. Only the guarded loop can enter this function. Never accept a caller-supplied price,
    /// token ID, transfer approval or arbitrary target.
    function deliver(Item calldata item, address payer) external {
        if (msg.sender != address(this)) revert OnlySelf();
        address recipient = item.recipient;
        if (recipient == address(0) || recipient == address(this) || recipient == address(collection)) {
            revert BadDelivery();
        }
        bytes32 key = item.nameKey;
        uint64 deadline = item.deadline;
        bytes16 holder = item.holder;
        bytes32 checkout = holder == bytes16(0)
            ? collection.mintDigest(key, address(this), address(0), PRICE, deadline)
            : collection.holderMintDigest(key, holder, address(this), address(0), PRICE, deadline);
        if (!SignatureChecker.isValidSignatureNow(
                collection.signer(), deliveryDigest(checkout, payer, recipient), item.delivery
            )) revert BadDelivery();

        if (holder == bytes16(0)) {
            collection.mint{value: PRICE}(key, address(0), PRICE, deadline, item.voucher);
        } else {
            collection.holderMint{value: PRICE}(key, holder, address(0), PRICE, deadline, item.voucher);
        }
        collection.safeTransferFrom(address(this), recipient, uint256(key));
        // A receiver can forward an NFT inside its callback. Only report the authorized delivery.
        if (collection.ownerOf(uint256(key)) != recipient) revert BadDelivery();
    }

    /// @dev Accept only the original collection's safe mint inside this helper's own checkout.
    function onERC721Received(address operator, address from, uint256, bytes calldata) external view returns (bytes4) {
        if (
            msg.sender != address(collection) || operator != address(this) || from != address(0)
                || !_reentrancyGuardEntered()
        ) revert BadDelivery();
        return IERC721Receiver.onERC721Received.selector;
    }
}
