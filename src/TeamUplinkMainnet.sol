// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {TeamUplink} from "./TeamUplink.sol";

/// The production marketplace roster starts with the two reviewers recorded at
/// SOURCE_BLOCK. The premium username Safe owns it from deployment. The Safe
/// and the deployer receive no reviewer privileges.
contract TeamUplinkMainnet is TeamUplink {
    address public constant SOURCE = 0xd6748B835132Fb58c0cbf7f154BB92f930Cd35af;
    uint256 public constant SOURCE_BLOCK = 92499883;
    bytes32 public constant SOURCE_HASH = 0x657e8875c156aeae35fbd679b210db84ebe478d864577c188da893fdbe711c29;
    address public constant SAFE = 0x39fe23CbFaB7DF7Df07940749596Dc210BAE6D06;

    error WrongNetworkOrOwner();

    constructor() TeamUplink(SAFE, 0x4Da0e2113680004e1E2589eaA4Fd0Fb4E7105b14) {
        if (block.chainid != 143 || SAFE.code.length == 0) revert WrongNetworkOrOwner();
        _add(0xcF7925847590b58331147569B6c1d703EDFDAF95);
    }
}
