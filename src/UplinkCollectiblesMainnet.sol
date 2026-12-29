// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {IERC2981} from "@openzeppelin/contracts/interfaces/IERC2981.sol";
import {IERC165} from "@openzeppelin/contracts/utils/introspection/IERC165.sol";
import {ERC721} from "@openzeppelin/contracts/token/ERC721/ERC721.sol";
import {Math} from "@openzeppelin/contracts/utils/math/Math.sol";

import {UplinkCollectibles} from "./UplinkCollectibles.sol";
import {UplinkNames} from "./UplinkNames.sol";
import {UplinkNamesMainnet} from "./UplinkNamesMainnet.sol";

/// @notice Monad mainnet only. Appointing this adapter can preserve ordinary free-name forwarding
/// before collectible checkout is ready. The directory's contract owner must activate it separately.
contract UplinkCollectiblesMainnet is UplinkCollectibles, IERC2981 {
    uint256 public constant MINT_PRICE = 1 ether; // One native MON. No mutable price or payment token.
    uint256 public constant SALE_FEE_BPS = 300;
    // Smallest gross amount for which the rounded-down fee is at least one atomic unit.
    uint256 public constant MIN_SALE_PRICE = 34;
    uint256 public constant PRIORITY = 90 days;
    bytes32 public constant HOLDER_MINT_TYPEHASH = keccak256(
        "HolderMint(bytes32 nameKey,bytes16 holder,address buyer,address currency,uint256 price,uint256 nonce,uint64 deadline)"
    );
    bool public enabled;
    uint256 public priorityStartsAt;

    event HolderPriority(uint256 startsAt, uint256 endsAt);

    event Activated(address indexed owner);
    event SaleFeePaid(bytes32 indexed nameKey, address indexed treasury, address indexed currency, uint256 fee);

    constructor(UplinkNames directory_, address signer_, address treasury_)
        UplinkCollectibles(directory_, signer_, treasury_)
    {
        if (!_validSigner(signer_)) revert BadConfiguration();
        try UplinkNamesMainnet(address(directory_)).UPGRADE_DOMAIN() returns (bytes32 domain) {
            if (domain != keccak256("uplink-collectible-upgrade v1\n")) revert BadConfiguration();
        } catch {
            revert BadConfiguration();
        }
    }

    function _network() internal pure override returns (uint256, address) {
        return (143, 0x754704Bc059F8C67012fEd69BC8A327a5aafb603);
    }

    /// @notice The owner must be a contract. Verify the multisig, signers and threshold independently.
    /// A later owner or guardian change must keep every operational role separate.
    function _rolesValid(address issuer) private view returns (bool) {
        address owner = directory.owner();
        address guardian = directory.guardian();
        return owner.code.length != 0 && owner != guardian && owner != treasury && guardian != treasury
            && _canHoldRole(owner) && _canHoldRole(guardian) && _canHoldRole(treasury)
            && (issuer == address(0)
                || (_canHoldRole(issuer) && issuer != owner && issuer != guardian && issuer != treasury));
    }

    function _canHoldRole(address account) private view returns (bool) {
        return account != address(0) && account != address(this) && account != address(directory) && account != usdc;
    }

    function _validSigner(address candidate) internal view override returns (bool) {
        return candidate != address(0) && _rolesValid(candidate);
    }

    /// @notice One-time gate. The existing directory's emergency pause and registrar checks still apply.
    function activate() external {
        if (msg.sender != directory.owner()) revert Unauthorized();
        if (enabled || block.chainid != 143 || !super.active() || !_validSigner(signer) || pendingSigner != address(0)) revert Inactive();
        enabled = true;
        priorityStartsAt = block.timestamp;
        emit HolderPriority(block.timestamp, priorityEndsAt());
        emit Activated(msg.sender);
    }

    function active() public view override returns (bool) {
        return enabled && block.chainid == 143 && super.active() && _rolesValid(signer);
    }

    /// @notice First second when a plain mint may execute. No prior registration expires at this time.
    function priorityEndsAt() public view returns (uint256) {
        return enabled ? priorityStartsAt + PRIORITY : 0;
    }

    function _checkPublicMint() internal view override {
        if (block.timestamp < priorityEndsAt()) revert Unavailable();
    }

    /// @notice A signed registrar attestation for a pre-existing relay-only holder.
    /// Shares the mint nonce with all other checkout paths. No automatic account binding.
    function holderMintDigest(
        bytes32 nameKey,
        bytes16 holder,
        address buyer,
        address currency,
        uint256 price,
        uint64 deadline
    ) public view returns (bytes32) {
        return _hashTypedDataV4(
            keccak256(
                abi.encode(HOLDER_MINT_TYPEHASH, nameKey, holder, buyer, currency, price, mintNonce[nameKey], deadline)
            )
        );
    }

    function holderMint(
        bytes32 nameKey,
        bytes16 holder,
        address currency,
        uint256 price,
        uint64 deadline,
        bytes calldata signature
    ) external payable nonReentrant {
        if (holder == bytes16(0) || directory.retired(holder)) revert Unavailable();
        bytes32 digest = holderMintDigest(nameKey, holder, msg.sender, currency, price, deadline);
        _checkout(nameKey, currency, price, deadline, signature, digest);
    }

    /// @dev The holder authorizes exactly the same buyer and checkout as the registrar.
    function _consumeUpgrade(
        bytes32 nameKey,
        bytes32 digest,
        uint64 deadline,
        bytes32 y,
        uint64 approvalDeadline,
        bytes32 r,
        bytes32 s
    ) internal override {
        if (approvalDeadline != deadline) revert BadDeadline();
        if (block.timestamp < priorityEndsAt()) {
            (,, uint64 since) = directory.holderOf(nameKey);
            if (since > priorityStartsAt) revert Unavailable();
        }
        UplinkNamesMainnet(address(directory)).consumeUpgrade(nameKey, y, msg.sender, digest, deadline, r, s);
    }

    /// @notice The fee is included in the advertised gross price. Rounding favors the seller.
    function saleFee(uint256 price) public pure returns (uint256) {
        return Math.mulDiv(price, SALE_FEE_BPS, 10_000);
    }

    function _minimumSalePrice() internal pure override returns (uint256) {
        return MIN_SALE_PRICE;
    }

    function _settle(bytes32 nameKey, address seller, address currency, uint256 price) internal override {
        uint256 fee = saleFee(price);
        _pay(seller, currency, price, fee);
        emit SaleFeePaid(nameKey, treasury, currency, fee);
    }

    /// @notice External marketplaces may honor this quote. Our buy() already pays it once.
    function royaltyInfo(uint256, uint256 salePrice) external view override returns (address, uint256) {
        return (treasury, saleFee(salePrice));
    }

    function supportsInterface(bytes4 interfaceId) public view override(ERC721, IERC165) returns (bool) {
        return interfaceId == type(IERC2981).interfaceId || super.supportsInterface(interfaceId);
    }

    function _checkMintTerms(address currency, uint256 price) internal pure override {
        if (currency != address(0)) revert UnsupportedCurrency();
        if (price != MINT_PRICE) revert BadPayment();
    }
}
