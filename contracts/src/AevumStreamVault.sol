// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {IERC20} from "@openzeppelin/contracts/token/ERC20/IERC20.sol";
import {SafeERC20} from "@openzeppelin/contracts/token/ERC20/utils/SafeERC20.sol";
import {Ownable} from "@openzeppelin/contracts/access/Ownable.sol";
import {Pausable} from "@openzeppelin/contracts/utils/Pausable.sol";
import {ReentrancyGuard} from "@openzeppelin/contracts/utils/ReentrancyGuard.sol";
import {EIP712} from "@openzeppelin/contracts/utils/cryptography/EIP712.sol";
import {ECDSA} from "@openzeppelin/contracts/utils/cryptography/ECDSA.sol";
import {Math} from "@openzeppelin/contracts/utils/math/Math.sol";

import {IERC3009} from "./interfaces/IERC3009.sol";
import {IPayeeVerificationRegistry} from "./interfaces/IPayeeVerificationRegistry.sol";

/// @title AevumStreamVault
/// @notice Non-custodial, per-second & step-vesting tUSD8 payroll vault on QDay Aevum testnet
///         with mandatory Confirmation of Payee (Track 4 / ERC-8004), EIP-3009 gasless funding,
///         EIP-712 gasless employee withdrawals, per-employer spend caps, and zero-dust cancellation.
/// @dev Strictly Shanghai-EVM compatible (no transient storage / MCOPY / blob opcodes).
///      Core solvency invariant: `token.balanceOf(address(this)) >= totalLiability` at all times.
///      User sovereignty: `pause()` ONLY pauses new stream creations; earned employee withdrawals
///      and active stream cancellations are NEVER blocked.
contract AevumStreamVault is Ownable, Pausable, ReentrancyGuard, EIP712 {
    using SafeERC20 for IERC20;

    uint256 public constant MAX_BATCH_SIZE = 50;

    bytes32 public constant WITHDRAW_AUTHORIZATION_TYPEHASH = keccak256(
        "WithdrawAuthorization(uint256 streamId,address to,uint128 amount,uint256 nonce,uint256 deadline)"
    );

    struct StreamRequest {
        address recipient;
        uint128 deposit;
        uint64 startTime;
        uint64 cliffTime;
        uint64 stopTime;
        uint32 stepSeconds;
        bool cancelable;
        bool requireCopOnWithdraw;
        bytes32 expectedHandleHash;
        bytes32 expectedLegalNameHash;
        bytes32 memoHash;
    }

    struct Stream {
        address sender;
        address recipient;
        uint128 deposit;
        uint128 withdrawn;
        uint128 refunded;
        uint64 startTime;
        uint64 cliffTime;
        uint64 stopTime;
        uint64 canceledAt;
        uint32 stepSeconds;
        bool cancelable;
        bool canceled;
        bool requireCopOnWithdraw;
        uint256 erc8004AgentId;
        bytes32 payeeHandleHash;
        bytes32 payeeLegalNameHash;
        bytes32 memoHash;
    }

    IERC20 public immutable token;
    IPayeeVerificationRegistry public immutable payeeRegistry;

    uint256 public nextStreamId = 1;
    uint256 public totalLiability;

    mapping(uint256 streamId => Stream) private _streams;
    mapping(address recipient => uint256 nonce) public nonces;
    mapping(address employer => uint128 maxPerTxDeposit) public employerSpendCap;
    mapping(address sender => uint256[] streamIds) private _senderStreams;
    mapping(address recipient => uint256[] streamIds) private _recipientStreams;

    event StreamCreated(
        uint256 indexed streamId,
        address indexed sender,
        address indexed recipient,
        uint128 deposit,
        uint64 startTime,
        uint64 cliffTime,
        uint64 stopTime,
        uint32 stepSeconds,
        bool cancelable,
        uint256 erc8004AgentId,
        bytes32 payeeHandleHash,
        bytes32 memoHash
    );
    event BatchStreamsCreated(address indexed sender, uint256[] streamIds, uint256 totalDeposit);
    event StreamWithdrawn(
        uint256 indexed streamId,
        address indexed recipient,
        address indexed to,
        uint128 amount,
        bool gasless
    );
    event StreamCanceled(
        uint256 indexed streamId,
        address indexed sender,
        address indexed recipient,
        uint128 recipientPayout,
        uint128 employerRefund
    );
    event EmployerSpendCapUpdated(address indexed employer, uint128 maxPerTxDeposit);
    event SurplusSwept(address indexed to, uint256 amount);

    error ZeroAddress();
    error ZeroDeposit();
    error InvalidTimeRange();
    error InvalidCliffTime();
    error InvalidStepInterval();
    error MissingPayeeConfirmation();
    error PayeeConfirmationFailed(address recipient, uint8 statusCode);
    error ExceedsSpendCap(uint256 attempted, uint128 cap);
    error InvalidBatchSize();
    error UnexpectedTransferAmount(uint256 expected, uint256 actual);
    error StreamNotFound(uint256 streamId);
    error Unauthorized();
    error StreamNotCancelable(uint256 streamId);
    error StreamAlreadyCanceled(uint256 streamId);
    error StreamAlreadySettled(uint256 streamId);
    error NothingToWithdraw();
    error ExceedsWithdrawable(uint128 requested, uint128 available);
    error SignatureExpired();
    error InvalidSignature();
    error NoSurplus();

    constructor(IERC20 token_, IPayeeVerificationRegistry payeeRegistry_, address initialOwner)
        Ownable(initialOwner)
        EIP712("AevumStreamVault", "1")
    {
        if (address(token_) == address(0) || address(payeeRegistry_) == address(0) || initialOwner == address(0)) {
            revert ZeroAddress();
        }
        token = token_;
        payeeRegistry = payeeRegistry_;
    }

    // -------------------------------------------------------------------------
    // Safety Controls
    // -------------------------------------------------------------------------

    /// @notice Employer self-imposed per-transaction spend cap (0 = uncapped).
    ///         Guards treasury hot keys and autonomous payroll agents against runaway streams.
    function setSpendCap(uint128 maxPerTxDeposit) external {
        employerSpendCap[msg.sender] = maxPerTxDeposit;
        emit EmployerSpendCapUpdated(msg.sender, maxPerTxDeposit);
    }

    /// @notice Pause new stream creations only. Withdrawals and cancellations remain open.
    function pause() external onlyOwner {
        _pause();
    }

    function unpause() external onlyOwner {
        _unpause();
    }

    /// @notice Recover tokens sent directly to the vault strictly in excess of `totalLiability`.
    function sweepSurplus(address to) external nonReentrant onlyOwner returns (uint256 amount) {
        if (to == address(0)) revert ZeroAddress();
        amount = surplus();
        if (amount == 0) revert NoSurplus();
        token.safeTransfer(to, amount);
        emit SurplusSwept(to, amount);
    }

    // -------------------------------------------------------------------------
    // Stream Creation (Standard, Batch, and EIP-3009 Gasless)
    // -------------------------------------------------------------------------

    /// @notice Create a single tUSD8 payroll/vesting stream after enforcing Confirmation of Payee.
    function createStream(StreamRequest calldata req)
        external
        nonReentrant
        whenNotPaused
        returns (uint256 streamId)
    {
        _checkSpendCap(msg.sender, req.deposit);
        streamId = _recordStream(msg.sender, req);
        totalLiability += req.deposit;
        _pullStandard(msg.sender, req.deposit);
    }

    /// @notice Atomically create up to 50 payroll streams in a single tUSD8 transferFrom.
    ///         Enforces Confirmation of Payee for every single recipient before moving funds.
    function createBatchStreams(StreamRequest[] calldata requests)
        external
        nonReentrant
        whenNotPaused
        returns (uint256[] memory streamIds)
    {
        uint256 count = requests.length;
        if (count == 0 || count > MAX_BATCH_SIZE) revert InvalidBatchSize();

        streamIds = new uint256[](count);
        uint256 totalDeposit = 0;
        for (uint256 i = 0; i < count; ++i) {
            StreamRequest calldata req = requests[i];
            streamIds[i] = _recordStream(msg.sender, req);
            totalDeposit += req.deposit;
        }

        _checkSpendCap(msg.sender, totalDeposit);
        totalLiability += totalDeposit;
        _pullStandard(msg.sender, totalDeposit);

        emit BatchStreamsCreated(msg.sender, streamIds, totalDeposit);
    }

    /// @notice Create a stream funded gaslessly via tUSD8's EIP-3009 `receiveWithAuthorization`.
    ///         The authorization nonce cryptographically binds every stream parameter + `salt`,
    ///         preventing a relayer from altering recipient, cliff, or CoP constraints.
    function createStreamWithAuthorization(
        StreamRequest calldata req,
        address sender,
        uint256 validAfter,
        uint256 validBefore,
        bytes32 salt,
        uint8 v,
        bytes32 r,
        bytes32 s
    ) external nonReentrant whenNotPaused returns (uint256 streamId) {
        if (sender == address(0)) revert ZeroAddress();
        _checkSpendCap(sender, req.deposit);
        streamId = _recordStream(sender, req);
        totalLiability += req.deposit;

        bytes32 nonce = fundingNonce(sender, req, salt);
        uint256 balBefore = token.balanceOf(address(this));
        IERC3009(address(token)).receiveWithAuthorization(
            sender, address(this), req.deposit, validAfter, validBefore, nonce, v, r, s
        );
        uint256 received = token.balanceOf(address(this)) - balBefore;
        if (received != req.deposit) revert UnexpectedTransferAmount(req.deposit, received);
    }

    // -------------------------------------------------------------------------
    // Withdrawals (Direct and EIP-712 Gasless Meta-Transaction)
    // -------------------------------------------------------------------------

    /// @notice Withdraw vested tUSD8 from `streamId`. Pass `amount == 0` to withdraw all available.
    /// @param streamId Target stream ID.
    /// @param amount Amount to withdraw (0 = full currently withdrawable balance).
    /// @param to Destination address (address(0) defaults to `stream.recipient`).
    function withdraw(uint256 streamId, uint128 amount, address to)
        external
        nonReentrant
        returns (uint128 payout)
    {
        Stream storage s = _requireStream(streamId);
        if (msg.sender != s.recipient) revert Unauthorized();
        payout = _executeWithdraw(streamId, s, amount, to, false);
    }

    /// @notice Gasless EIP-712 withdrawal signed off-chain by `stream.recipient` and submitted by any relayer.
    ///         Enables employees with 0 tQDAY gas to claim streamed tUSD8 salaries.
    function withdrawWithSignature(
        uint256 streamId,
        address to,
        uint128 amount,
        uint256 deadline,
        uint8 v,
        bytes32 r,
        bytes32 sSig
    ) external nonReentrant returns (uint128 payout) {
        if (block.timestamp > deadline) revert SignatureExpired();
        Stream storage s = _requireStream(streamId);

        uint256 nonce = nonces[s.recipient];
        bytes32 digest = withdrawDigest(streamId, to, amount, nonce, deadline);
        address recovered = ECDSA.recover(digest, v, r, sSig);
        if (recovered != s.recipient) revert InvalidSignature();

        nonces[s.recipient] = nonce + 1;
        payout = _executeWithdraw(streamId, s, amount, to, true);
    }

    // -------------------------------------------------------------------------
    // Atomic Zero-Dust Cancellation
    // -------------------------------------------------------------------------

    /// @notice Atomically cancel a cancelable stream, conserving `withdrawn + recipientPayout + employerRefund == deposit`
    ///         with strictly 0 wei dust.
    function cancelStream(uint256 streamId)
        external
        nonReentrant
        returns (uint128 recipientPayout, uint128 employerRefund)
    {
        Stream storage s = _requireStream(streamId);
        if (msg.sender != s.sender) revert Unauthorized();
        if (!s.cancelable) revert StreamNotCancelable(streamId);
        if (s.canceled) revert StreamAlreadyCanceled(streamId);
        if (s.withdrawn == s.deposit) revert StreamAlreadySettled(streamId);

        uint128 accrued = _vestedOf(s, block.timestamp);
        recipientPayout = accrued - s.withdrawn;
        employerRefund = s.deposit - accrued;
        uint128 settled = recipientPayout + employerRefund; // == s.deposit - s.withdrawn

        s.canceled = true;
        s.canceledAt = uint64(block.timestamp);
        s.withdrawn = accrued;
        s.refunded = employerRefund;
        totalLiability -= settled;

        emit StreamCanceled(streamId, s.sender, s.recipient, recipientPayout, employerRefund);

        if (recipientPayout > 0) {
            token.safeTransfer(s.recipient, recipientPayout);
        }
        if (employerRefund > 0) {
            token.safeTransfer(s.sender, employerRefund);
        }
    }

    // -------------------------------------------------------------------------
    // View Helpers & Cryptographic Nonce / Digest Builders
    // -------------------------------------------------------------------------

    /// @notice Exact vested amount at `block.timestamp` (0 before cliff, exact `deposit` at/after `stopTime`).
    function vestedOf(uint256 streamId) public view returns (uint128) {
        Stream storage s = _requireStream(streamId);
        if (s.canceled) return s.withdrawn;
        return _vestedOf(s, block.timestamp);
    }

    /// @notice Exact withdrawable amount right now (0 if already canceled and settled).
    function withdrawableOf(uint256 streamId) public view returns (uint128) {
        Stream storage s = _requireStream(streamId);
        if (s.canceled) return 0;
        uint128 vested = _vestedOf(s, block.timestamp);
        return vested > s.withdrawn ? vested - s.withdrawn : 0;
    }

    /// @notice Remaining liability held in the vault for `streamId` (0 if canceled).
    function remainingOf(uint256 streamId) external view returns (uint128) {
        Stream storage s = _requireStream(streamId);
        if (s.canceled) return 0;
        return s.deposit - s.withdrawn;
    }

    /// @notice Effective streaming rate scaled by 1e18 (tUSD8 base units per second * 1e18).
    function ratePerSecondX18(uint256 streamId) external view returns (uint256) {
        Stream storage s = _requireStream(streamId);
        return Math.mulDiv(s.deposit, 1e18, uint256(s.stopTime - s.startTime));
    }

    /// @notice Excess tUSD8 held above `totalLiability`.
    function surplus() public view returns (uint256) {
        uint256 bal = token.balanceOf(address(this));
        return bal > totalLiability ? bal - totalLiability : 0;
    }

    function getStream(uint256 streamId) external view returns (Stream memory) {
        return _requireStream(streamId);
    }

    function getSenderStreams(address sender) external view returns (uint256[] memory) {
        return _senderStreams[sender];
    }

    function getRecipientStreams(address recipient) external view returns (uint256[] memory) {
        return _recipientStreams[recipient];
    }

    function streamCount() external view returns (uint256) {
        return nextStreamId - 1;
    }

    /// @notice Deterministic EIP-3009 nonce binding all stream parameters + caller salt.
    function fundingNonce(address sender, StreamRequest calldata req, bytes32 salt) public view returns (bytes32) {
        bytes32 timingHash = keccak256(
            abi.encode(req.startTime, req.cliffTime, req.stopTime, req.stepSeconds, req.cancelable, req.requireCopOnWithdraw)
        );
        bytes32 copHash = keccak256(abi.encode(req.expectedHandleHash, req.expectedLegalNameHash, req.memoHash));
        return keccak256(abi.encode(address(this), block.chainid, sender, req.recipient, req.deposit, timingHash, copHash, salt));
    }

    /// @notice EIP-712 digest signed by `stream.recipient` for `withdrawWithSignature`.
    function withdrawDigest(uint256 streamId, address to, uint128 amount, uint256 nonce, uint256 deadline)
        public
        view
        returns (bytes32)
    {
        bytes32 structHash = keccak256(
            abi.encode(WITHDRAW_AUTHORIZATION_TYPEHASH, streamId, to, amount, nonce, deadline)
        );
        return _hashTypedDataV4(structHash);
    }

    // solhint-disable-next-line func-name-mixedcase
    function DOMAIN_SEPARATOR() external view returns (bytes32) {
        return _domainSeparatorV4();
    }

    // -------------------------------------------------------------------------
    // Internal Logic
    // -------------------------------------------------------------------------

    function _recordStream(address sender, StreamRequest calldata req) private returns (uint256 streamId) {
        if (req.recipient == address(0)) revert ZeroAddress();
        if (req.deposit == 0) revert ZeroDeposit();
        if (req.stopTime <= req.startTime) revert InvalidTimeRange();

        uint64 cliffTime = req.cliffTime == 0 ? req.startTime : req.cliffTime;
        if (cliffTime < req.startTime || cliffTime > req.stopTime) revert InvalidCliffTime();

        uint64 duration = req.stopTime - req.startTime;
        if (req.stepSeconds > duration) revert InvalidStepInterval();

        if (req.expectedHandleHash == bytes32(0)) revert MissingPayeeConfirmation();

        (bool matched, uint8 statusCode, uint256 agentId,) =
            payeeRegistry.verifyPayee(req.recipient, req.expectedHandleHash, req.expectedLegalNameHash);
        if (!matched) revert PayeeConfirmationFailed(req.recipient, statusCode);

        streamId = nextStreamId++;
        Stream storage s = _streams[streamId];
        s.sender = sender;
        s.recipient = req.recipient;
        s.deposit = req.deposit;
        s.startTime = req.startTime;
        s.cliffTime = cliffTime;
        s.stopTime = req.stopTime;
        s.stepSeconds = req.stepSeconds;
        s.cancelable = req.cancelable;
        s.requireCopOnWithdraw = req.requireCopOnWithdraw;
        s.erc8004AgentId = agentId;
        s.payeeHandleHash = req.expectedHandleHash;
        s.payeeLegalNameHash = req.expectedLegalNameHash;
        s.memoHash = req.memoHash;

        _senderStreams[sender].push(streamId);
        _recipientStreams[req.recipient].push(streamId);

        _emitStreamCreated(streamId, sender, cliffTime, agentId, req);
    }

    function _emitStreamCreated(
        uint256 streamId,
        address sender,
        uint64 cliffTime,
        uint256 agentId,
        StreamRequest calldata req
    ) private {
        emit StreamCreated(
            streamId,
            sender,
            req.recipient,
            req.deposit,
            req.startTime,
            cliffTime,
            req.stopTime,
            req.stepSeconds,
            req.cancelable,
            agentId,
            req.expectedHandleHash,
            req.memoHash
        );
    }

    function _executeWithdraw(uint256 streamId, Stream storage s, uint128 amount, address to, bool gasless)
        private
        returns (uint128 payout)
    {
        if (s.canceled) revert StreamAlreadyCanceled(streamId);
        if (s.requireCopOnWithdraw) {
            (bool matched, uint8 statusCode,,) =
                payeeRegistry.verifyPayee(s.recipient, s.payeeHandleHash, s.payeeLegalNameHash);
            if (!matched) revert PayeeConfirmationFailed(s.recipient, statusCode);
        }

        uint128 vested = _vestedOf(s, block.timestamp);
        uint128 available = vested > s.withdrawn ? vested - s.withdrawn : 0;
        if (available == 0) revert NothingToWithdraw();

        if (amount == 0) {
            payout = available;
        } else {
            if (amount > available) revert ExceedsWithdrawable(amount, available);
            payout = amount;
        }

        address dest = to == address(0) ? s.recipient : to;
        s.withdrawn += payout;
        totalLiability -= payout;

        emit StreamWithdrawn(streamId, s.recipient, dest, payout, gasless);
        token.safeTransfer(dest, payout);
    }

    function _pullStandard(address sender, uint256 amount) private {
        uint256 balBefore = token.balanceOf(address(this));
        token.safeTransferFrom(sender, address(this), amount);
        uint256 received = token.balanceOf(address(this)) - balBefore;
        if (received != amount) revert UnexpectedTransferAmount(amount, received);
    }

    function _checkSpendCap(address sender, uint256 amount) private view {
        uint128 cap = employerSpendCap[sender];
        if (cap != 0 && amount > cap) revert ExceedsSpendCap(amount, cap);
    }

    function _vestedOf(Stream storage s, uint256 timestamp) private view returns (uint128) {
        if (timestamp < s.cliffTime || timestamp <= s.startTime) {
            return 0;
        }
        if (timestamp >= s.stopTime) {
            return s.deposit;
        }
        uint256 elapsed = timestamp - s.startTime;
        if (s.stepSeconds > 0) {
            elapsed = (elapsed / s.stepSeconds) * s.stepSeconds;
        }
        uint256 duration = uint256(s.stopTime - s.startTime);
        return uint128(Math.mulDiv(s.deposit, elapsed, duration));
    }

    function _requireStream(uint256 streamId) private view returns (Stream storage s) {
        s = _streams[streamId];
        if (s.sender == address(0)) revert StreamNotFound(streamId);
    }
}
