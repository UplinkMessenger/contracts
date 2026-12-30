// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {IERC20} from "@openzeppelin/contracts/token/ERC20/IERC20.sol";
import {StardustSale} from "../src/StardustSale.sol";
import {StardustV2} from "../src/StardustV2.sol";
import {TestBase} from "./Vm.sol";

interface ForkVm {
    struct Log {
        bytes32[] topics;
        bytes data;
        address emitter;
    }

    function envOr(string calldata name, uint256 fallbackValue) external view returns (uint256);
    function activeFork() external view returns (uint256);
    function skip(bool skipTest) external;
    function cool(address target) external;
    function recordLogs() external;
    function getRecordedLogs() external returns (Log[] memory);
}

interface CirclePilotToken is IERC20 {
    function masterMinter() external view returns (address);
    function configureMinter(address minter, uint256 allowance) external returns (bool);
    function mint(address to, uint256 amount) external returns (bool);
}

/// @dev Optional local-only Foundry fork. No private keys or broadcasting.
/// UPLINK_PILOT_MONTH=202612 forge test --match-contract StardustSaleForkTest \
///   --fork-url https://rpc.monad.xyz --fork-block-number 135368246 -vv
/// The token and proxy code are unmodified. The fork simulates role calls to
/// create synthetic balances and approve the pilot, without testing Safe signatures.
contract StardustSaleForkTest is TestBase {
    ForkVm private constant fork = ForkVm(address(vm));
    address private constant TREASURY = 0xBEb2836305Ef8a5D8968200e344C8CC709252A45;
    address private constant SAFE = 0x39fe23CbFaB7DF7Df07940749596Dc210BAE6D06;
    address private constant BUYER = address(uint160(uint256(keccak256("synthetic pilot buyer"))));
    uint256 private constant PAYMENT = 2_500_000;
    uint256 private constant RECEIVED = 5_000 ether;
    bytes32 private constant APPROVAL = keccak256("Approval(address,address,uint256)");
    bytes32 private constant TRANSFER = keccak256("Transfer(address,address,uint256)");
    bytes32 private constant PURCHASE = keccak256("Purchased(address,uint256,uint256)");

    StardustSale private sale;
    CirclePilotToken private usd;
    StardustV2 private dust;
    uint256 private treasuryBefore;
    uint256 private issued;

    event log_named_uint(string key, uint256 val);
    event log_named_bytes32(string key, bytes32 val);

    function setUp() public {
        uint256 month = fork.envOr("UPLINK_PILOT_MONTH", uint256(0));
        if (month == 0) return;
        fork.activeFork();
        assertEq(block.chainid, 143, "require a separate Monad mainnet fork");
        sale = new StardustSale(TREASURY, 2_000, 2_000_000 ether);
        usd = CirclePilotToken(address(sale.usdc()));
        dust = sale.token();
        assertEq(dust.owner(), SAFE, "current Safe");
        assertEq(usd.balanceOf(BUYER), 0, "synthetic buyer USDC");
        assertEq(dust.balanceOf(BUYER), 0, "synthetic buyer SDUST");
        treasuryBefore = usd.balanceOf(TREASURY);
        vm.prank(SAFE);
        sale.approvePilot(month);
        uint256 stock = sale.PILOT_AMOUNT();
        vm.prank(dust.minter());
        dust.mint(address(this), stock);
        issued = dust.totalSupply();
        assertTrue(dust.transfer(address(sale), stock), "local stock");
        vm.prank(SAFE);
        sale.unpause();
        vm.prank(usd.masterMinter());
        assertTrue(usd.configureMinter(address(this), PAYMENT), "local test issuer");
        assertTrue(usd.mint(BUYER, PAYMENT), "local test balance");
    }

    function test_forkCircleApprovalAndPilotCheckout() public {
        if (address(sale) == address(0)) {
            fork.skip(true);
            return;
        }
        emit log_named_bytes32("Sale runtime hash", address(sale).codehash);
        assertEq(sale.quote(PAYMENT), RECEIVED, "exact quote");
        _cool();
        fork.recordLogs();
        vm.prank(BUYER);
        uint256 before = gasleft();
        bool ok = usd.approve(address(sale), PAYMENT);
        uint256 approvalCost = before - gasleft();
        assertTrue(ok, "Circle approval");
        ForkVm.Log[] memory approval = fork.getRecordedLogs();
        _gas("USDC approval with envelope and 15% buffer", approvalCost, 160_000);
        assertEq(approval.length, 1, "approval event");
        _erc20(approval[0], address(usd), APPROVAL, BUYER, address(sale), PAYMENT);
        _cool();
        fork.recordLogs();
        vm.prank(BUYER);
        before = gasleft();
        uint256 out = sale.buy(PAYMENT, RECEIVED, block.timestamp + 300);
        uint256 cost = before - gasleft();
        ForkVm.Log[] memory logs = fork.getRecordedLogs();
        _gas("Purchase with envelope and 15% buffer", cost, 400_000);
        assertEq(out, RECEIVED, "exact delivery");
        _receipt(logs);
        assertEq(usd.balanceOf(TREASURY), treasuryBefore + PAYMENT, "treasury credited");
        assertEq(usd.balanceOf(BUYER), 0, "exact debit");
        assertEq(usd.allowance(BUYER, address(sale)), 0, "allowance consumed");
        assertEq(dust.balanceOf(BUYER), RECEIVED, "buyer credited");
        assertEq(sale.available(), 45_000 ether, "remaining inventory");
        assertEq(sale.pilotRemaining(), 45_000 ether, "remaining allocation");
        assertEq(dust.totalSupply(), issued, "no issuance by sale");
    }

    function _cool() private {
        // This fork's Circle delegate target must also be cold so the approval
        // does not make an independent purchase look cheaper than it is.
        fork.cool(0xbd520ea8CbB4F81b62aFF3c3FfE7AfFD69800b6d);
        fork.cool(address(usd));
        fork.cool(address(dust));
        fork.cool(address(sale));
    }

    function _gas(string memory label, uint256 cost, uint256 limit) private {
        uint256 padded = ((cost + 25_000) * 115 + 99) / 100;
        emit log_named_uint(label, padded);
        assertTrue(padded <= limit, "Rust review gas limit");
    }

    function _erc20(ForkVm.Log memory item, address token, bytes32 eventId, address from, address to, uint256 amount)
        private
        pure
    {
        assertEq(item.emitter, token, "token event emitter");
        assertEq(item.topics.length, 3, "ERC-20 indexed fields");
        assertEq(item.topics[0], eventId, "ERC-20 event signature");
        assertEq(item.topics[1], bytes32(uint256(uint160(from))), "token owner");
        assertEq(item.topics[2], bytes32(uint256(uint160(to))), "counterparty");
        assertEq(keccak256(item.data), keccak256(abi.encode(amount)), "token event amount");
    }

    function _receipt(ForkVm.Log[] memory logs) private {
        emit log_named_uint("Purchase logs", logs.length);
        uint256 step;
        for (uint256 i; i < logs.length; ++i) {
            ForkVm.Log memory item = logs[i];
            if (item.topics[0] == APPROVAL) {
                _erc20(item, address(usd), APPROVAL, BUYER, address(sale), 0);
                continue;
            }
            if (step == 0) {
                _erc20(item, address(usd), TRANSFER, BUYER, TREASURY, PAYMENT);
            } else if (step == 1) {
                _erc20(item, address(dust), TRANSFER, address(sale), BUYER, RECEIVED);
            } else {
                assertEq(item.emitter, address(sale), "sale emitter");
                assertEq(item.topics.length, 2, "only buyer indexed");
                assertEq(item.topics[0], PURCHASE, "Purchased signature");
                assertEq(item.topics[1], bytes32(uint256(uint160(BUYER))), "payer");
                assertEq(keccak256(item.data), keccak256(abi.encode(PAYMENT, RECEIVED)), "registered amounts");
            }
            ++step;
        }
        assertEq(step, 3, "USDC transfer then SDUST transfer then purchase");
    }
}
