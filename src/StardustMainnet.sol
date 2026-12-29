// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {StardustV2} from "./StardustV2.sol";

/// @notice Stardust v2 with a single constructor-only import of the finalized
/// testnet ledger. Each balance includes all 18 decimals. No importer role.
contract StardustMainnet is StardustV2 {
    address public constant SOURCE = 0xaeeA20c8B730bE209a62D8D82375662ac8A1D7ab;
    uint256 public immutable snapshotBlock;
    bytes32 public immutable snapshotBlockHash;
    uint256 public immutable snapshotSupply;
    bytes32 public immutable snapshotHash;

    error BadSnapshot();
    error WrongNetworkOrRoles();

    constructor(
        address safe,
        address emergency,
        uint256 height,
        bytes32 blockHash,
        uint256 supply,
        address[] memory holders,
        uint256[] memory amounts,
        bytes32 commitment
    ) StardustV2("Stardust", "SDUST", 1_000_000_000 ether, safe, emergency) {
        if (block.chainid != 143 || safe.code.length == 0 || emergency == safe || emergency == msg.sender || safe == msg.sender) {
            revert WrongNetworkOrRoles();
        }
        if (height < 86764027 || blockHash == 0 || supply == 0 || holders.length != amounts.length) revert BadSnapshot();
        snapshotBlock = height;
        snapshotBlockHash = blockHash;
        snapshotSupply = supply;
        snapshotHash = keccak256(abi.encode(uint256(10143), SOURCE, height, blockHash, supply, holders, amounts));
        if (commitment != snapshotHash) revert BadSnapshot();
        address last;
        for (uint256 i; i < holders.length; ++i) {
            if (holders[i] <= last || holders[i] == address(this) || amounts[i] == 0) revert BadSnapshot();
            last = holders[i];
            _mint(last, amounts[i]);
        }
        if (totalSupply() != supply) revert BadSnapshot();
    }
}
