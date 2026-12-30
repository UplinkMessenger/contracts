// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {ReentrancyGuard} from "@openzeppelin/contracts/utils/ReentrancyGuard.sol";
import {StardustBridgeV2} from "./StardustBridgeV2.sol";
import {StardustV2} from "./StardustV2.sol";
import {StardustSale} from "./StardustSale.sol";

/// @notice Stage up to ten million separately from the live pilot. No mint role,
/// buyer funds, arbitrary payment destination or private signing keys here.
/// Only the existing bridge can mint. A Safe approval cannot sign a voucher.
contract StardustReserve is ReentrancyGuard {
    uint256 public constant OPENING = 10_000_000 ether;
    uint256 public constant LOW = 500_000 ether;
    uint256 public constant DELIVERY = 1_500_000 ether;
    uint256 public constant REWARDS = 5_000_000 ether;
    uint256 public constant PER_CLAIM = 500_000 ether;
    uint256 public constant MAX_MONTH = 31 * DELIVERY;
    address public constant TREASURY = 0xBEb2836305Ef8a5D8968200e344C8CC709252A45;
    StardustV2 public constant token = StardustV2(0x6Dea2DbD05C2d5d535C861dEcc7d3C13263f93FD);
    StardustBridgeV2 public immutable bridge;
    StardustSale public immutable sale;
    uint256 public month;
    uint256 public expires;
    uint256 public remaining;
    uint256 public readyAt;
    uint256 public issued;
    bool public stopped;
    bool public retired;

    error Unauthorized();
    error NotReady();
    error BadTerms();
    error BadDelivery();

    event Approved(uint256 indexed month, uint256 until, uint256 budget);
    event Halted(bool retired);
    event Funded(uint256 indexed first, uint256 amount, uint256 delivered);

    constructor(StardustBridgeV2 replacement) {
        bridge = replacement;
        if (
            address(bridge.token()) != address(token) || bridge.owner() != token.owner()
                || bridge.guardian() != token.guardian() || bridge.hardDailyCap() != REWARDS + DELIVERY
                || bridge.maxPerClaim() != PER_CLAIM || bridge.dailyMintCap() != REWARDS + DELIVERY
        ) revert BadTerms();
        sale = new StardustSale(TREASURY, 2_000, DELIVERY);
    }

    modifier owner() {
        if (msg.sender != token.owner() || msg.sender.code.length == 0) revert Unauthorized();
        _;
    }

    function _limits() private view returns (bool) {
        return block.chainid == 143 && !retired && !token.paused() && !bridge.paused()
            && token.minter() == address(bridge) && token.owner() == bridge.owner() && bridge.maxPerClaim() == PER_CLAIM
            && bridge.dailyMintCap() == REWARDS + DELIVERY && bridge.pendingLimitsAt() == 0 && sale.rate() == 2_000
            && sale.pendingRate() == 0;
    }

    /// @dev One non-renewable budget per UTC month. No reset of the 24-hour interval.
    function approveMonth(uint256 period, uint256 budget) external owner {
        if (!_limits() || period <= month || budget == 0 || budget > MAX_MONTH || budget % PER_CLAIM != 0) {
            revert BadTerms();
        }
        expires = _monthEnd(period);
        month = period;
        remaining = budget;
        // The first tranche can be signed once the token has switched minter and the month is approved.
        if (readyAt == 0) readyAt = block.timestamp;
        emit Approved(period, expires, budget);
    }

    function _monthEnd(uint256 period) private view returns (uint256 end) {
        uint256 y = period / 100;
        uint256 m = period % 100;
        if (y < 1970 || y > 9999 || m == 0 || m > 12) revert BadTerms();
        uint256 prior = y - 1;
        uint256 jan = (y - 1970) * 365 + prior / 4 - prior / 100 + prior / 400 - 477;
        uint256[13] memory daysBefore = [uint256(0), 31, 59, 90, 120, 151, 181, 212, 243, 273, 304, 334, 365];
        bool leap = y % 4 == 0 && (y % 100 != 0 || y % 400 == 0);
        uint256 start = (jan + daysBefore[m - 1] + (leap && m > 2 ? 1 : 0)) * 1 days;
        end = (jan + daysBefore[m] + (leap && m >= 2 ? 1 : 0)) * 1 days;
        if (block.timestamp < start || block.timestamp >= end) revert BadTerms();
    }

    function halt() external {
        if (msg.sender != token.guardian() && msg.sender != token.owner()) revert Unauthorized();
        stopped = true;
        emit Halted(false);
    }

    function resume() external owner {
        if (!_limits()) revert BadTerms();
        stopped = false;
    }

    /// @notice A recovery ends this reserve permanently. Repeating it can recover late transfers only.
    function retire() external owner nonReentrant {
        if (!stopped || !sale.paused()) revert NotReady();
        retired = true;
        uint256 amount = token.balanceOf(address(this));
        if (amount != 0 && !token.transfer(msg.sender, amount)) revert BadDelivery();
        emit Halted(true);
    }

    function voucherId(uint256 index) public view returns (bytes32) {
        return keccak256(abi.encode("Uplink.Stardust.Reserve.v1", block.chainid, address(this), index));
    }

    /// @notice Zero when no allocation is due. Use actual stock, never the rolling sale allowance.
    function due() public view returns (uint256) {
        if (stopped || readyAt == 0 || block.timestamp < readyAt || block.timestamp >= expires || !_limits()) return 0;
        uint256 amount = DELIVERY;
        if (issued < OPENING) {
            // The owner may open once the first tranche is ready. A pause after opening stops issuance.
            if (sale.activated() && sale.paused()) return 0;
            if (OPENING - issued < amount) amount = OPENING - issued;
        } else if (sale.paused() || token.balanceOf(address(sale)) >= LOW) {
            return 0;
        }
        if (remaining < amount) return 0;
        return amount;
    }

    /// @notice A single relay call per round. Each existing bridge voucher pays this
    /// reserve exactly 500,000. Individual vouchers redeemed directly still pay only
    /// this reserve and cannot be redeemed a second time.
    function fund(uint256 first, uint64 deadline, bytes calldata signatures) external nonReentrant {
        uint256 amount = due();
        uint256 n = amount / PER_CLAIM;
        if (
            amount == 0 || first != issued / PER_CLAIM || signatures.length != n * 65 || block.timestamp > deadline
                || deadline >= expires || deadline > block.timestamp + 10 minutes
        ) {
            revert NotReady();
        }
        issued += amount;
        remaining -= amount;
        readyAt = block.timestamp + 1 days;
        for (uint256 i; i < n; ++i) {
            bytes32 id = voucherId(first + i);
            if (bridge.statusOf(id) == bridge.CLAIMED()) continue;
            bridge.claim(
                StardustBridgeV2.Voucher(address(this), PER_CLAIM, id, deadline), signatures[65 * i:65 * (i + 1)]
            );
        }
        if (
            bridge.mintable() < REWARDS || token.cap() - token.totalSupply() < REWARDS
                || token.balanceOf(address(this)) < amount
        ) revert BadDelivery();
        uint256 before = token.balanceOf(address(sale));
        if (!token.transfer(address(sale), amount) || token.balanceOf(address(sale)) != before + amount) {
            revert BadDelivery();
        }
        emit Funded(first, amount, amount);
    }
}
