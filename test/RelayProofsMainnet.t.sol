// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {RelayProofs} from "../src/RelayProofs.sol";
import {RelayProofsMainnet} from "../src/RelayProofsMainnet.sol";
import {TestBase} from "./Vm.sol";

interface ImportVm {
    function etch(address where, bytes calldata code) external;
    function readFile(string calldata path) external view returns (string memory);
    function toString(uint256 n) external pure returns (string memory);
    function parseJsonAddressArray(string calldata text, string calldata path) external pure returns (address[] memory);
    function parseJsonBytes32(string calldata text, string calldata path) external pure returns (bytes32);
    function parseJsonUint(string calldata text, string calldata path) external pure returns (uint256);
}

contract RelayProofsMainnetTest is TestBase {
    ImportVm private constant imports = ImportVm(address(vm));
    address private constant SAFE = 0x39fe23CbFaB7DF7Df07940749596Dc210BAE6D06;
    address private constant PAYER = 0xE960525a3073300df4918Dc6883EffF60aE99B0d;
    uint32 private constant FIRST = 20800;
    uint32 private constant LIVE = 20817;

    function setUp() public {
        vm.chainId(143);
        vm.warp(uint256(LIVE) * 1 days + 1 hours);
        imports.etch(SAFE, hex"00");
    }

    function fixture() internal view returns (address[] memory watchers, RelayProofs.Day[] memory days_) {
        string memory text = imports.readFile("deployments/relay-proofs-import.json");
        watchers = imports.parseJsonAddressArray(text, ".watchers");
        days_ = new RelayProofs.Day[](LIVE - FIRST);
        for (uint32 i; i < days_.length; ++i) {
            string memory prefix = string.concat(".days[", imports.toString(i), "]");
            days_[i] = RelayProofs.Day(
                imports.parseJsonBytes32(text, string.concat(prefix, "[0]")),
                imports.parseJsonBytes32(text, string.concat(prefix, "[1]")),
                uint32(imports.parseJsonUint(text, string.concat(prefix, "[2]"))),
                uint32(imports.parseJsonUint(text, string.concat(prefix, "[3]"))),
                uint64(imports.parseJsonUint(text, string.concat(prefix, "[4]"))),
                uint64(imports.parseJsonUint(text, string.concat(prefix, "[5]")))
            );
        }
    }

    function testExactHistoryAndRoles() public {
        (address[] memory watchers, RelayProofs.Day[] memory days_) = fixture();
        RelayProofsMainnet p = new RelayProofsMainnet(watchers, days_);
        assertEq(p.owner(), SAFE, "Safe");
        assertEq(p.keeper(), PAYER, "payer");
        assertEq(p.quorum(), 5, "quorum");
        assertEq(p.lastDay(), LIVE - 1, "posting floor");
        for (uint32 i; i < days_.length; ++i) {
            assertEq(keccak256(abi.encode(p.dayOf(FIRST + i))), keccak256(abi.encode(days_[i])), "daily records");
        }
        for (uint256 i; i < watchers.length; ++i) {
            assertTrue(p.activeOn(watchers[i], FIRST) && p.activeOn(watchers[i], LIVE), "activation");
            assertTrue(!p.activeOn(watchers[i], FIRST - 1), "no earlier watcher");
        }
    }

    function testNoPriorDayReplayAndFirstNewDayCanPost() public {
        (address[] memory watchers, RelayProofs.Day[] memory days_) = fixture();
        RelayProofsMainnet p = new RelayProofsMainnet(watchers, days_);
        RelayProofs.SignedRoot[] memory empty = new RelayProofs.SignedRoot[](0);
        vm.startPrank(PAYER);
        vm.expectRevert(abi.encodeWithSelector(RelayProofs.DayPostedAlready.selector, LIVE - 1));
        p.postDay(LIVE - 1, empty, bytes32(0), 0, 0);
        vm.warp(uint256(LIVE + 1) * 1 days);
        p.postDay(LIVE, empty, bytes32(0), 0, 0);
        vm.stopPrank();
        assertEq(p.lastDay(), LIVE, "first day after migration");
    }

    function testTamperRejected() public {
        (address[] memory watchers, RelayProofs.Day[] memory days_) = fixture();
        ++days_[1].total;
        vm.expectRevert(RelayProofsMainnet.InvalidHistory.selector);
        new RelayProofsMainnet(watchers, days_);
        --days_[1].total;
        watchers[0] = address(0x222);
        vm.expectRevert(RelayProofsMainnet.InvalidHistory.selector);
        new RelayProofsMainnet(watchers, days_);
    }

    function testRejectsWrongNetworkMissingOwnerAndUnreconciledDay() public {
        (address[] memory watchers, RelayProofs.Day[] memory days_) = fixture();
        vm.chainId(10143);
        vm.expectRevert(RelayProofsMainnet.WrongNetworkOrDay.selector);
        new RelayProofsMainnet(watchers, days_);
        vm.chainId(143);
        imports.etch(SAFE, "");
        vm.expectRevert(RelayProofsMainnet.WrongNetworkOrDay.selector);
        new RelayProofsMainnet(watchers, days_);
        imports.etch(SAFE, hex"00");
        vm.warp(uint256(LIVE + 1) * 1 days);
        vm.expectRevert(RelayProofsMainnet.WrongNetworkOrDay.selector);
        new RelayProofsMainnet(watchers, days_);
    }
}
