// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {RelayProofs} from "./RelayProofs.sol";

/// @notice One-time import of the finalized observation and payout commitments.
/// The source signatures retain their original domain. postDay accepts only
/// new days signed for this deployment, with the original watcher roster.
contract RelayProofsMainnet is RelayProofs {
    address public constant SOURCE = 0xd6498684ACa291db64aF242a1A6F1A7Da0588F70;
    uint256 public constant SOURCE_BLOCK = 92499881;
    bytes32 public constant SOURCE_BLOCK_HASH = 0x33c49393a6546b3b690c0366783eca12bf211d109a01c2aadc798b07b8cff0a9;
    bytes32 public constant HISTORY_HASH = 0x79e7105b8e2d56e6ef12dec7532abda60fba6e24074e6f3519998e98357b5722;
    uint32 public constant FIRST_IMPORTED_DAY = 20800;
    uint32 public constant FIRST_MAINNET_DAY = 20817;
    address public constant INITIAL_OWNER = 0x39fe23CbFaB7DF7Df07940749596Dc210BAE6D06;
    address public constant INITIAL_KEEPER = 0xE960525a3073300df4918Dc6883EffF60aE99B0d;

    error WrongNetworkOrDay();
    error InvalidHistory();
    event HistoryImported(bytes32 indexed commitment, uint32 first, uint32 last);

    constructor(address[] memory initialWatchers, Day[] memory history)
        RelayProofs(INITIAL_OWNER, INITIAL_KEEPER, 5, initialWatchers)
    {
        if (block.chainid != 143 || INITIAL_OWNER.code.length == 0 || _today() != FIRST_MAINNET_DAY) {
            revert WrongNetworkOrDay();
        }
        if (
            initialWatchers.length != 20 || history.length != FIRST_MAINNET_DAY - FIRST_IMPORTED_DAY
                || keccak256(abi.encode(initialWatchers, history)) != HISTORY_HASH
        ) revert InvalidHistory();
        // Source watchers were all active from the beginning and remained so.
        for (uint256 i; i < initialWatchers.length; ++i) {
            watchers[initialWatchers[i]].fromDay = FIRST_IMPORTED_DAY;
        }
        for (uint32 i; i < history.length; ++i) {
            _days[FIRST_IMPORTED_DAY + i] = history[i];
        }
        lastDay = FIRST_MAINNET_DAY - 1;
        // Importing evidence never creates a new DayPosted or payment event.
        emit HistoryImported(HISTORY_HASH, FIRST_IMPORTED_DAY, lastDay);
    }
}
