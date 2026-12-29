// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {UplinkNames} from "./UplinkNames.sol";

/// @notice Mainnet identity directory. An ordinary release remains a distinct, holder-signed operation.
contract UplinkNamesMainnet is UplinkNames {
    string private constant UPGRADE_WORDS = "uplink-collectible-upgrade v1\n";
    bytes32 public constant UPGRADE_DOMAIN = keccak256(bytes(UPGRADE_WORDS));
    error BadConfiguration();

    constructor(address owner_, address guardian_) UplinkNames(owner_, guardian_) {
        if (block.chainid != 143 || owner_.code.length == 0 || owner_ == guardian_) revert BadConfiguration();
    }

    /// @notice The current holder signs the SHA-256 of these bytes with their Uplink identity.
    function upgradeBytes(bytes32 nameKey, address buyer, bytes32 checkoutDigest, uint64 deadline)
        public
        view
        returns (bytes memory)
    {
        Record storage rec = _records[nameKey];
        if (rec.id == bytes16(0)) revert NotHeld(nameKey);
        return abi.encodePacked(
            abi.encodePacked(UPGRADE_WORDS, block.chainid, address(this), registrar, nameKey),
            abi.encodePacked(rec.prefix, rec.x, nonceOf[rec.id], buyer, checkoutDigest, deadline)
        );
    }

    /// @notice Called by the appointed adapter as part of the buyer's single checkout.
    function consumeUpgrade(
        bytes32 nameKey,
        bytes32 y,
        address buyer,
        bytes32 checkoutDigest,
        uint64 deadline,
        bytes32 r,
        bytes32 s
    ) external whenNotPaused {
        if (msg.sender != registrar || msg.sender.code.length == 0 || pendingRegistrar != address(0)) {
            revert NotRegistrar(msg.sender);
        }
        if (block.timestamp >= deadline) revert Expired(deadline);
        if (buyer == address(0) || checkoutDigest == bytes32(0)) revert BadConfiguration();
        bytes memory statement = upgradeBytes(nameKey, buyer, checkoutDigest, deadline);
        Record memory rec = _records[nameKey];
        if (_prefix(rec.x, y) != rec.prefix) revert BadKey();
        _check(statement, r, s, rec.x, y);
        ++nonceOf[rec.id];
        _drop(nameKey, rec.id);
    }
}
