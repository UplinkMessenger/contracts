// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {IERC20} from "@openzeppelin/contracts/token/ERC20/IERC20.sol";
import {IERC20Metadata} from "@openzeppelin/contracts/token/ERC20/extensions/IERC20Metadata.sol";
import {SafeERC20} from "@openzeppelin/contracts/token/ERC20/utils/SafeERC20.sol";
import {Pausable} from "@openzeppelin/contracts/utils/Pausable.sol";
import {ReentrancyGuard} from "@openzeppelin/contracts/utils/ReentrancyGuard.sol";
import {Math} from "@openzeppelin/contracts/utils/math/Math.sol";
import {SafeCast} from "@openzeppelin/contracts/utils/math/SafeCast.sol";

import {StardustV2} from "./StardustV2.sol";

/// @notice A one-way, prefunded sale of existing Stardust for native USDC on Monad.
/// @dev Fund with ordinary SDUST transfers. The sale has no token roles. Only the paying
/// wallet can initiate a purchase and that same wallet always receives the tokens.
contract StardustSale is Pausable, ReentrancyGuard {
    using SafeERC20 for IERC20;

    StardustV2 public constant token = StardustV2(0x6Dea2DbD05C2d5d535C861dEcc7d3C13263f93FD);
    IERC20 public constant usdc = IERC20(0x754704Bc059F8C67012fEd69BC8A327a5aafb603);
    uint256 private constant DOLLAR = 1e6;
    uint256 private constant WHOLE = 1e18;
    uint256 public constant MAX_PAYMENT = 1_000 * DOLLAR;
    uint256 public constant MAX_RATE = 1_000_000;
    uint256 public constant MAX_DAILY_LIMIT = 2_000_000 * WHOLE;
    uint256 public constant MAX_LIFETIME = 10 minutes;
    uint256 public constant RATE_DELAY = 2 days;
    uint256 public constant RATE_WINDOW = 7 days;
    // One ID across approvals, months and deployments. The bridge consumes it once.
    bytes32 public constant PILOT_ID = keccak256("Uplink.Stardust.Sale.Pilot.v1/143/50000");
    uint256 public constant PILOT_AMOUNT = 50_000 * WHOLE;
    address public constant PILOT_TREASURY = 0xBEb2836305Ef8a5D8968200e344C8CC709252A45;
    uint256 public constant PILOT_RATE = 2_000;

    address public immutable treasury;
    uint256 public immutable dailyLimit;
    uint256 public rate;
    uint256 public pendingRate;
    uint256 public pendingRateAt;
    uint256 public pilotMonth;
    uint256 public pilotRemaining;
    address public pilotRecipient;
    bool public activated;

    // Each slot packs its UTC hour above a 32-bit whole-token count. Include
    // the current hour and all 24 previous hours. A sale expires only when
    // its entire hour lies outside the window, at most an hour late.
    uint256 private constant HOURS = 25;
    uint64[HOURS] private _sales;

    event Configured(address indexed treasury, uint256 rate, uint256 dailyLimit);
    event RateScheduled(uint256 nextRate, uint256 readyAt);
    event RateCancelled(uint256 cancelledRate);
    event RateChanged(uint256 previousRate, uint256 newRate);
    event Withdrawn(address indexed owner, uint256 sdustAmount);
    event Purchased(address indexed buyer, uint256 usdcAmount, uint256 sdustAmount);
    event PilotApproved(uint256 indexed month, bytes32 indexed id, address indexed recipient, uint256 amount);

    error BadConfiguration();
    error Unauthorized();
    error Inactive();
    error BadAmount();
    error Unavailable();
    error QuoteChanged();
    error BadDeadline();
    error BadAllowance();
    error BadDelivery();
    error BadRate();
    error RateNotReady();
    error BadPilot();

    /// @param treasury_ Permanent USDC recipient.
    /// @param rate_ Whole SDUST per one USDC.
    /// @param dailyLimit_ Sale budget in SDUST base units. At full budget at least 1 USDC must fit.
    constructor(address treasury_, uint256 rate_, uint256 dailyLimit_) {
        if (
            block.chainid != 143 || address(usdc).code.length == 0 || address(token).code.length == 0
                || IERC20Metadata(address(usdc)).decimals() != 6 || token.decimals() != 18 || token.WHOLE() != WHOLE
                || token.owner().code.length == 0 || treasury_ == address(0) || treasury_ == address(this)
                || treasury_ == address(usdc) || treasury_ == address(token) || dailyLimit_ > MAX_DAILY_LIMIT
                || dailyLimit_ % WHOLE != 0
        ) revert BadConfiguration();
        treasury = treasury_;
        dailyLimit = dailyLimit_;
        _checkRate(rate_);
        rate = rate_;
        emit Configured(treasury_, rate_, dailyLimit_);
        _pause();
    }

    modifier onlyOwner() {
        if (msg.sender != token.owner() || msg.sender.code.length == 0) revert Unauthorized();
        _;
    }

    function pause() external nonReentrant {
        if (msg.sender != token.guardian() && msg.sender != token.owner()) revert Unauthorized();
        _pause();
    }

    function unpause() external nonReentrant onlyOwner {
        if (block.chainid != 143 || token.paused()) revert Inactive();
        if (pilotMonth != 0 && !activated) {
            if (pilotRecipient != msg.sender || token.balanceOf(address(this)) < PILOT_AMOUNT) revert BadPilot();
        }
        activated = true;
        _unpause();
    }

    /// @notice Authorize a single 50,000 SDUST pilot allocation to the token owner's Safe.
    /// @dev The monitored issuer must verify the current UTC month and consume PILOT_ID
    /// on the existing bridge. A later month renews that same ID, never a second allocation.
    /// Once approved, even unsolicited deposits cannot expand this sale's lifetime pilot cap.
    function approvePilot(uint256 month) external nonReentrant onlyOwner whenPaused {
        if (
            block.chainid != 143 || activated || token.paused() || token.balanceOf(address(this)) != 0
                || treasury != PILOT_TREASURY || dailyLimit != MAX_DAILY_LIMIT || rate != PILOT_RATE || pendingRate != 0
                || month <= pilotMonth || !_currentMonth(month)
        ) revert BadPilot();
        pilotMonth = month;
        pilotRecipient = msg.sender;
        pilotRemaining = PILOT_AMOUNT;
        emit PilotApproved(month, PILOT_ID, msg.sender, PILOT_AMOUNT);
    }

    /// @dev Calendar month YYYYMM, with half-open UTC bounds. There were 477 leap
    /// days in the proleptic Gregorian calendar before the Unix epoch.
    function _currentMonth(uint256 month) private view returns (bool) {
        uint256 year = month / 100;
        uint256 index = month % 100;
        if (year < 1970 || year > 9999 || index == 0 || index > 12) return false;
        uint256 prior = year - 1;
        uint256 january = (year - 1970) * 365 + prior / 4 - prior / 100 + prior / 400 - 477;
        uint256[13] memory offsets = [uint256(0), 31, 59, 90, 120, 151, 181, 212, 243, 273, 304, 334, 365];
        uint256 start = january + offsets[index - 1];
        uint256 end = january + offsets[index];
        if (year % 4 == 0 && (year % 100 != 0 || year % 400 == 0)) {
            if (index >= 3) ++start;
            if (index >= 2) ++end;
        }
        uint256 today = block.timestamp / 1 days;
        return start <= today && today < end;
    }

    /// @notice Recover unsold inventory to the token owner's multisig alone, including fractional dust.
    function withdraw(uint256 sdustAmount) external nonReentrant onlyOwner whenPaused {
        if (sdustAmount == 0 || token.balanceOf(address(this)) < sdustAmount) revert BadAmount();
        IERC20(address(token)).safeTransfer(msg.sender, sdustAmount);
        emit Withdrawn(msg.sender, sdustAmount);
    }

    /// @notice A new proposal restarts the notice period. The current rate remains in effect
    /// until the multisig explicitly applies the advertised rate during its execution window.
    function scheduleRate(uint256 nextRate) external nonReentrant onlyOwner {
        if (pilotMonth != 0) revert BadPilot();
        _checkRate(nextRate);
        if (nextRate == rate) revert BadRate();
        if (pendingRate != 0) _cancel();
        pendingRate = nextRate;
        pendingRateAt = block.timestamp + RATE_DELAY;
        emit RateScheduled(nextRate, pendingRateAt);
    }

    function cancelRate() external nonReentrant onlyOwner {
        if (pendingRate == 0) revert RateNotReady();
        _cancel();
    }

    function _cancel() private {
        emit RateCancelled(pendingRate);
        delete pendingRate;
        delete pendingRateAt;
    }

    function applyRate(uint256 expectedRate) external nonReentrant onlyOwner {
        if (
            pendingRate == 0 || expectedRate != pendingRate || block.timestamp < pendingRateAt
                || block.timestamp > pendingRateAt + RATE_WINDOW
        ) revert RateNotReady();
        uint256 previous = rate;
        rate = pendingRate;
        emit RateChanged(previous, rate);
        delete pendingRate;
        delete pendingRateAt;
    }

    function _checkRate(uint256 nextRate) private view {
        if (nextRate == 0 || nextRate > MAX_RATE || nextRate * WHOLE > dailyLimit) revert BadRate();
    }

    /// @notice SDUST base units, rounded down to whole tokens, subject to inventory and budget.
    /// A purchase remains charged for at least 24 hours. Neither funding nor a price change resets the window.
    function available() public view returns (uint256) {
        if (paused() || block.chainid != 143 || token.paused() || token.owner().code.length == 0) return 0;
        uint256 amount = Math.min(token.balanceOf(address(this)), dailyLimit - _recentSales());
        if (pilotMonth != 0) amount = Math.min(amount, pilotRemaining);
        return amount - amount % WHOLE;
    }

    function _recentSales() private view returns (uint256) {
        uint256 hour = block.timestamp / 1 hours;
        uint64[HOURS] memory history = _sales;
        uint256 sold;
        for (uint256 i = 0; i < HOURS; ++i) {
            uint256 entry = history[i];
            if ((entry >> 32) + HOURS > hour) sold += entry & type(uint32).max;
        }
        return sold * WHOLE;
    }

    function _record(uint256 amount) private {
        if (pilotMonth != 0) pilotRemaining -= amount;
        uint256 hour = block.timestamp / 1 hours;
        uint256 index = hour % HOURS;
        uint256 entry = _sales[index];
        uint256 sold = (entry >> 32) == hour ? entry & type(uint32).max : 0;
        // The preceding quote bounds the total by MAX_DAILY_LIMIT / WHOLE.
        _sales[index] = SafeCast.toUint64((hour << 32) | (sold + amount / WHOLE));
    }

    /// @notice Quote a USDC amount in its six-decimal base units. No rounding or partial fills.
    /// @return sdustAmount Exact output in SDUST's eighteen-decimal base units.
    function quote(uint256 usdcAmount) public view returns (uint256 sdustAmount) {
        if (usdcAmount == 0 || usdcAmount > MAX_PAYMENT) revert BadAmount();
        uint256 scaled = usdcAmount * rate;
        if (scaled % DOLLAR != 0) revert BadAmount();
        sdustAmount = scaled / DOLLAR * WHOLE;
        if (sdustAmount > available()) revert Unavailable();
    }

    /// @notice Approve exactly usdcAmount first. A failed purchase moves neither asset.
    /// @param deadline Exclusive Unix timestamp in seconds, no more than ten minutes ahead.
    function buy(uint256 usdcAmount, uint256 expectedSdust, uint256 deadline)
        external
        nonReentrant
        returns (uint256 sdustAmount)
    {
        if (msg.sender == treasury || msg.sender == address(this)) revert Unauthorized();
        if (deadline <= block.timestamp || deadline - block.timestamp > MAX_LIFETIME) revert BadDeadline();
        sdustAmount = quote(usdcAmount);
        if (sdustAmount != expectedSdust) revert QuoteChanged();
        if (usdc.allowance(msg.sender, address(this)) != usdcAmount) revert BadAllowance();

        _record(sdustAmount);
        uint256 paidBefore = usdc.balanceOf(msg.sender);
        uint256 receivedBefore = usdc.balanceOf(treasury);
        uint256 inventory = token.balanceOf(address(this));
        uint256 owned = token.balanceOf(msg.sender);

        usdc.safeTransferFrom(msg.sender, treasury, usdcAmount);
        IERC20(address(token)).safeTransfer(msg.sender, sdustAmount);
        if (
            usdc.allowance(msg.sender, address(this)) != 0 || usdc.balanceOf(msg.sender) + usdcAmount != paidBefore
                || usdc.balanceOf(treasury) != receivedBefore + usdcAmount
                || token.balanceOf(address(this)) + sdustAmount != inventory
                || token.balanceOf(msg.sender) != owned + sdustAmount
        ) revert BadDelivery();
        emit Purchased(msg.sender, usdcAmount, sdustAmount);
    }
}
