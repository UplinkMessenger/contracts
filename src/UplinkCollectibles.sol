// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {IERC20} from "@openzeppelin/contracts/token/ERC20/IERC20.sol";
import {IERC20Metadata} from "@openzeppelin/contracts/token/ERC20/extensions/IERC20Metadata.sol";
import {SafeERC20} from "@openzeppelin/contracts/token/ERC20/utils/SafeERC20.sol";
import {ERC721} from "@openzeppelin/contracts/token/ERC721/ERC721.sol";
import {EIP712} from "@openzeppelin/contracts/utils/cryptography/EIP712.sol";
import {P256} from "@openzeppelin/contracts/utils/cryptography/P256.sol";
import {SignatureChecker} from "@openzeppelin/contracts/utils/cryptography/SignatureChecker.sol";
import {ReentrancyGuard} from "@openzeppelin/contracts/utils/ReentrancyGuard.sol";

import {UplinkNames} from "./UplinkNames.sol";

/// @title Uplink Collectibles, Monad testnet
/// @notice A wallet owns an optional alias. Binding requires both its wallet and an Uplink identity.
/// A sale, gift or operator transfer clears that link. No chat identity, keys or trust are sold.
///
/// This contract must first be appointed registrar of the existing UplinkNames. It forwards the relay's
/// usual signed claims and moves, excluding minted aliases. A checkout cannot displace an existing record.
/// A registrar voucher attests to the relay's off-chain availability, moderation and reservation checks.
contract UplinkCollectibles is ERC721, EIP712, ReentrancyGuard {
    using SafeERC20 for IERC20;

    struct Listing {
        address buyer; // Zero opens the sale to anyone.
        address currency; // Zero is MON.
        uint256 price; // Smallest units of the currency.
        uint64 deadline; // First second when the sale is no longer valid.
    }

    uint256 public constant MAX_CHECKOUT = 10 minutes;
    uint256 public constant MAX_BINDING = 15 minutes;
    bytes32 public constant MINT_TYPEHASH =
        keccak256("Mint(bytes32 nameKey,address buyer,address currency,uint256 price,uint256 nonce,uint64 deadline)");

    UplinkNames public immutable directory;
    // The network and Circle token are fixed by each contract's code, never by caller input.
    address public immutable usdc;
    address public signer;
    address public pendingSigner;
    uint256 public pendingSignerAt;
    mapping(address => bool) private _retiredSigners;
    address public immutable treasury;

    mapping(bytes32 => bool) public protectedName;
    mapping(bytes32 => uint256) public mintNonce;
    mapping(bytes32 => uint256) public bindingNonce;

    mapping(bytes32 => uint256) private _epoch;
    mapping(bytes32 => uint256) private _revision;
    mapping(bytes32 => bytes16) private _bound;
    mapping(bytes32 => Listing) private _sales;

    event SignerProposed(address indexed next, uint256 at);
    event SignerChanged(address indexed previous, address indexed next);
    event MintVoided(bytes32 indexed nameKey, uint256 nextNonce);
    event Minted(bytes32 indexed nameKey, address indexed buyer, address currency, uint256 price);
    event BindingChanged(bytes32 indexed nameKey, bytes16 indexed id, uint256 epoch);
    event Listed(
        bytes32 indexed nameKey,
        address indexed seller,
        address indexed buyer,
        address currency,
        uint256 price,
        uint64 deadline,
        uint256 revision
    );
    event Cancelled(bytes32 indexed nameKey, uint256 revision);
    event Sold(
        bytes32 indexed nameKey,
        address indexed seller,
        address indexed buyer,
        address currency,
        uint256 price,
        uint256 revision
    );

    error BadConfiguration();
    error Inactive();
    error Unauthorized();
    error Unavailable();
    error BadDeadline();
    error BadSignature();
    error UnsupportedCurrency();
    error BadPayment();
    error InvalidSale();

    /// @param directory_ The existing UplinkNames contract. It remains the source of free-name records.
    /// @param signer_ The relay's names payer key, also authorizing each checkout.
    /// @param treasury_ Recipient of mint proceeds and any marketplace fee.
    constructor(UplinkNames directory_, address signer_, address treasury_)
        ERC721("Uplink Collectibles", "UPNAME")
        EIP712("Uplink Collectibles", "1")
    {
        (uint256 network, address token) = _network();
        if (
            block.chainid != network || address(directory_).code.length == 0 || signer_ == address(0)
                || signer_ == directory_.owner() || signer_ == directory_.guardian() || treasury_ == address(0)
                || treasury_ == address(this)
        ) revert BadConfiguration();
        if (token.code.length == 0 || IERC20Metadata(token).decimals() != 6) revert BadConfiguration();
        usdc = token;
        directory = directory_;
        signer = signer_;
        treasury = treasury_;
        emit SignerChanged(address(0), signer_);

        // Fixed baseline from the directory and Uplink's publisher policy. The registrar also checks
        // dynamic admin protections, moderation, valid spelling and the existing off-chain holder.
        string[21] memory words = [
            "admin",
            "administrator",
            "uplink",
            "ghost",
            "ghostmessaging",
            "ghost_messaging",
            "support",
            "help",
            "official",
            "staff",
            "moderator",
            "mod",
            "system",
            "root",
            "security",
            "team",
            "everyone",
            "here",
            "null",
            "undefined",
            "matt"
        ];
        for (uint256 i; i < words.length; ++i) {
            protectedName[sha256(abi.encodePacked("ghost-name v1|", words[i]))] = true;
        }
    }

    function _network() internal pure virtual returns (uint256, address) {
        return (10143, 0x534b2f3A21130d7a60830c2Df862319e593943A3);
    }

    function _validSigner(address candidate) internal view virtual returns (bool) {
        return candidate != address(0) && candidate != address(this) && candidate != directory.owner()
            && candidate != directory.guardian();
    }

    /// @notice Rotate the relay key without replacing the ERC-721 or disturbing the directory.
    /// Only the directory owner can propose a signer or immediately turn off issuance and forwarding.
    function setSigner(address next) external {
        if (msg.sender != directory.owner()) revert Unauthorized();
        if (next == address(0)) {
            _replaceSigner(next);
            return;
        }
        if (next == signer || !_validSigner(next) || _retiredSigners[next]) revert BadConfiguration();
        pendingSigner = next;
        pendingSignerAt = block.timestamp + 7 days;
        emit SignerProposed(next, pendingSignerAt);
    }

    function acceptSigner() external {
        address next = pendingSigner;
        if (next == address(0) || block.timestamp < pendingSignerAt || block.timestamp > pendingSignerAt + 30 days) {
            revert BadDeadline();
        }
        if (!_validSigner(next)) revert BadConfiguration();
        _replaceSigner(next);
    }

    function _replaceSigner(address next) private {
        if (signer != address(0)) _retiredSigners[signer] = true;
        emit SignerChanged(signer, next);
        signer = next;
        delete pendingSigner;
        delete pendingSignerAt;
    }

    /// @notice A pending registrar change freezes issuance and trading before the handover.
    function active() public view virtual returns (bool) {
        return
            directory.registrar() == address(this) && directory.pendingRegistrar() == address(0) && !directory.paused();
    }

    /// @notice Called by the usual names payer. The identity still signs for UplinkNames, which verifies
    /// and stores the claim as before. A subsequent release must never revive a previous mint authorization.
    function claim(bytes32 nameKey, bytes32 x, bytes32 y, uint64 deadline, bytes32 r, bytes32 s) external nonReentrant {
        if (msg.sender != signer || !_validSigner(signer)) revert Unauthorized();
        if (_ownerOf(uint256(nameKey)) != address(0)) revert Unavailable();
        _voidMint(nameKey);
        directory.claim(nameKey, x, y, deadline, r, s);
    }

    /// @notice Existing identity rotation only. An NFT transfer never calls this function.
    function move(UplinkNames.Move calldata statement) external nonReentrant {
        if (msg.sender != signer || !_validSigner(signer)) revert Unauthorized();
        directory.move(statement);
    }

    /// @notice Invalidate an outstanding checkout before its hold can be released early.
    function voidMint(bytes32 nameKey) external nonReentrant {
        if (msg.sender != signer && msg.sender != directory.owner()) revert Unauthorized();
        _voidMint(nameKey);
    }

    function _voidMint(bytes32 nameKey) private {
        emit MintVoided(nameKey, ++mintNonce[nameKey]);
    }

    /// @notice What the registrar signs after reserving a specific username for the buyer.
    function mintDigest(bytes32 nameKey, address buyer, address currency, uint256 price, uint64 deadline)
        public
        view
        returns (bytes32)
    {
        return _hashTypedDataV4(
            keccak256(abi.encode(MINT_TYPEHASH, nameKey, buyer, currency, price, mintNonce[nameKey], deadline))
        );
    }

    /// @notice Token id is uint256(sha256("ghost-name v1|" + canonical name)).
    /// The buyer submits their own transaction. A third party cannot redirect a checkout or spend an allowance.
    function mint(bytes32 nameKey, address currency, uint256 price, uint64 deadline, bytes calldata signature)
        external
        payable
        nonReentrant
    {
        _checkPublicMint();
        _checkout(
            nameKey, currency, price, deadline, signature, mintDigest(nameKey, msg.sender, currency, price, deadline)
        );
    }

    function _checkPublicMint() internal view virtual {}

    /// @notice Upgrade a free record with the identity holder's signed approval in the same transaction.
    /// The preview and mainnet directories use different authorizations.
    function upgrade(
        bytes32 nameKey,
        address currency,
        uint256 price,
        uint64 deadline,
        bytes calldata signature,
        bytes32 y,
        uint64 releaseDeadline,
        bytes32 r,
        bytes32 s
    ) external payable nonReentrant {
        bytes32 digest = mintDigest(nameKey, msg.sender, currency, price, deadline);
        _consumeUpgrade(nameKey, digest, deadline, y, releaseDeadline, r, s);
        _checkout(nameKey, currency, price, deadline, signature, digest);
    }

    function _consumeUpgrade(bytes32 nameKey, bytes32, uint64, bytes32 y, uint64 deadline, bytes32 r, bytes32 s)
        internal
        virtual
    {
        directory.release(nameKey, y, deadline, r, s);
    }

    function _checkout(
        bytes32 nameKey,
        address currency,
        uint256 price,
        uint64 deadline,
        bytes calldata signature,
        bytes32 digest
    ) internal {
        _requireOpen(nameKey);
        if (signer == address(0)) revert Inactive();
        if (nameKey == bytes32(0) || protectedName[nameKey] || _ownerOf(uint256(nameKey)) != address(0)) {
            revert Unavailable();
        }
        _checkDeadline(deadline, MAX_CHECKOUT);
        _checkMintTerms(currency, price);
        if (!SignatureChecker.isValidSignatureNow(signer, digest, signature)) revert BadSignature();

        ++mintNonce[nameKey];
        _safeMint(msg.sender, uint256(nameKey));
        _pay(treasury, currency, price, 0);
        emit Minted(nameKey, msg.sender, currency, price);
    }

    /// @notice The account signs the SHA-256 of these bytes. Rebinding or giving the token away and
    /// later getting it back invalidates the previous authorization.
    function bindingBytes(bytes32 nameKey, uint64 deadline) public view returns (bytes memory) {
        return abi.encodePacked(
            "uplink-collectible-bind v1\n",
            block.chainid,
            address(this),
            nameKey,
            ownerOf(uint256(nameKey)),
            _epoch[nameKey],
            bindingNonce[nameKey],
            deadline
        );
    }

    function bind(bytes32 nameKey, bytes32 x, bytes32 y, uint64 deadline, bytes32 r, bytes32 s) external nonReentrant {
        _onlyHolder(nameKey);
        _requireOpen(nameKey);
        _checkDeadline(deadline, MAX_BINDING);
        // Uplink identity signatures may use either form of s. P256.verify expects the low form.
        uint256 scalar = uint256(s);
        if (scalar >= P256.N) revert BadSignature();
        if (scalar > P256.N / 2) scalar = P256.N - scalar;
        if (!P256.verify(sha256(bindingBytes(nameKey, deadline)), r, bytes32(scalar), x, y)) revert BadSignature();
        bytes16 id = directory.idOf(uint256(y) & 1 == 1 ? 3 : 2, x);
        if (id == bytes16(0) || directory.retired(id)) revert Unauthorized();
        ++bindingNonce[nameKey];
        _bound[nameKey] = id;
        emit BindingChanged(nameKey, id, _epoch[nameKey]);
    }

    /// @notice The wallet may withdraw a binding or cancel an outstanding proof at any time.
    function unbind(bytes32 nameKey) external nonReentrant {
        _onlyHolder(nameKey);
        _clearBinding(nameKey);
    }

    function _clearBinding(bytes32 nameKey) private {
        ++bindingNonce[nameKey];
        if (_bound[nameKey] != bytes16(0)) {
            delete _bound[nameKey];
            emit BindingChanged(nameKey, bytes16(0), _epoch[nameKey]);
        }
    }

    /// @notice Read in one call at a finalized block. Zero owner means unminted, zero id means unbound.
    /// Expired listings are hidden. A paused, displaced or conflicted registry cannot answer a live lookup.
    function lookup(bytes32 nameKey)
        external
        view
        returns (
            address owner,
            bytes16 id,
            uint256 epoch,
            uint256 revision,
            address buyer,
            address currency,
            uint256 price,
            uint64 deadline
        )
    {
        owner = _ownerOf(uint256(nameKey));
        if (owner != address(0)) {
            _requireOpen(nameKey);
            id = _bound[nameKey];
            if (id != bytes16(0) && directory.retired(id)) id = bytes16(0);
            epoch = _epoch[nameKey];
            revision = _revision[nameKey];
            Listing storage sale = _sales[nameKey];
            if (block.timestamp < sale.deadline) {
                buyer = sale.buyer;
                currency = sale.currency;
                price = sale.price;
                deadline = sale.deadline;
            }
        }
    }

    /// @notice Sell publicly (zero buyer) or only to one wallet. Use safeTransferFrom for a gift.
    function list(bytes32 nameKey, address buyer, address currency, uint256 price, uint64 deadline)
        external
        nonReentrant
    {
        _onlyHolder(nameKey);
        _requireOpen(nameKey);
        _checkCurrency(currency);
        if (buyer == msg.sender || buyer == address(this) || price < _minimumSalePrice() || block.timestamp >= deadline)
        {
            revert InvalidSale();
        }
        _sales[nameKey] = Listing(buyer, currency, price, deadline);
        emit Listed(nameKey, msg.sender, buyer, currency, price, deadline, ++_revision[nameKey]);
    }

    function cancel(bytes32 nameKey) external nonReentrant {
        _onlyHolder(nameKey);
        if (_sales[nameKey].price == 0) revert InvalidSale();
        delete _sales[nameKey];
        emit Cancelled(nameKey, ++_revision[nameKey]);
    }

    /// @notice Buyers sign the exact displayed listing revision, currency and price. Repricing, cancellation,
    /// transfer or a failed payout can never result in a different purchase.
    function buy(bytes32 nameKey, uint256 revision, address currency, uint256 price) external payable nonReentrant {
        _requireOpen(nameKey);
        address seller = ownerOf(uint256(nameKey));
        Listing memory sale = _sales[nameKey];
        if (
            seller == msg.sender || _revision[nameKey] != revision || sale.currency != currency || sale.price != price
                || block.timestamp >= sale.deadline || (sale.buyer != address(0) && msg.sender != sale.buyer)
        ) {
            revert InvalidSale();
        }
        _safeTransfer(seller, msg.sender, uint256(nameKey));
        _settle(nameKey, seller, currency, price);
        emit Sold(nameKey, seller, msg.sender, currency, price, revision);
    }

    function _minimumSalePrice() internal pure virtual returns (uint256) {
        return 1;
    }

    function _settle(bytes32, address seller, address currency, uint256 price) internal virtual {
        _pay(seller, currency, price, 0);
    }

    /// @dev Both payments come out of the one approved total. A failed leg rolls back the whole sale.
    function _pay(address recipient, address currency, uint256 price, uint256 fee) internal {
        if (msg.value != (currency == address(0) ? price : 0)) revert BadPayment();
        if (fee != 0) _send(treasury, currency, fee);
        if (price != 0) _send(recipient, currency, price - fee);
    }

    function _send(address recipient, address currency, uint256 amount) private {
        if (currency == address(0)) {
            (bool ok,) = payable(recipient).call{value: amount}("");
            if (!ok) revert BadPayment();
        } else {
            IERC20 token = IERC20(currency);
            uint256 before = token.balanceOf(recipient);
            token.safeTransferFrom(msg.sender, recipient, amount);
            // When the treasury buys an alias its own share is a self-transfer.
            uint256 expected = recipient == msg.sender ? before : before + amount;
            if (token.balanceOf(recipient) != expected) revert BadPayment();
        }
    }

    function _checkMintTerms(address currency, uint256) internal view virtual {
        _checkCurrency(currency);
    }

    function _checkCurrency(address currency) private view {
        if (currency != address(0) && currency != usdc) revert UnsupportedCurrency();
    }

    function _checkDeadline(uint64 deadline, uint256 window) private view {
        if (block.timestamp >= deadline || deadline > block.timestamp + window) revert BadDeadline();
    }

    function _onlyHolder(bytes32 nameKey) private view {
        if (ownerOf(uint256(nameKey)) != msg.sender) revert Unauthorized();
    }

    function _requireOpen(bytes32 nameKey) private view {
        if (!active()) revert Inactive();
        (, bytes16 id,) = directory.holderOf(nameKey);
        if (id != bytes16(0)) revert Unavailable();
    }

    /// @dev Block a callback during mint or settlement from moving the token a second time.
    function transferFrom(address from, address to, uint256 tokenId) public override nonReentrant {
        _requireOpen(bytes32(tokenId));
        super.transferFrom(from, to, tokenId);
    }

    /// @dev Every ERC-721 transfer, including transfers by approved operators, goes through this hook.
    function _update(address to, uint256 tokenId, address auth) internal virtual override returns (address from) {
        if (to == address(this)) revert ERC721InvalidReceiver(to);
        from = super._update(to, tokenId, auth);
        bytes32 nameKey = bytes32(tokenId);
        ++_epoch[nameKey];
        ++_revision[nameKey];
        if (from != address(0)) {
            delete _sales[nameKey];
            _clearBinding(nameKey);
        }
    }
}
