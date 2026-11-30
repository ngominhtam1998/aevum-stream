// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {Test} from "forge-std/Test.sol";
import {IERC20} from "@openzeppelin/contracts/token/ERC20/IERC20.sol";

import {PayeeVerificationRegistry} from "../src/PayeeVerificationRegistry.sol";
import {AevumStreamVault} from "../src/AevumStreamVault.sol";
import {MockUSD8} from "../src/mocks/MockUSD8.sol";
import {MockERC8004Registry} from "../src/mocks/MockERC8004Registry.sol";

/// @notice Stateful handler driving randomized payroll creation, withdrawals, cancellations,
///         time warps, surplus donations, and sweeps to verify solvency invariants.
contract StreamVaultHandler is Test {
    MockUSD8 public immutable token;
    PayeeVerificationRegistry public immutable registry;
    AevumStreamVault public immutable vault;
    address public immutable owner;

    address[3] public employers;
    address[3] public payees;
    bytes32[3] public handleHashes;
    bytes32[3] public legalHashes;

    uint256[] public createdIds;
    uint256 public ghostTotalDeposited;
    uint256 public ghostTotalWithdrawn;
    uint256 public ghostTotalRefunded;

    constructor(MockUSD8 token_, PayeeVerificationRegistry registry_, AevumStreamVault vault_, address owner_) {
        token = token_;
        registry = registry_;
        vault = vault_;
        owner = owner_;

        string[3] memory handles = ["@emp.alice", "@emp.bob", "@emp.carol"];
        string[3] memory legals = ["Alice Legal", "Bob Legal", "Carol Legal"];

        for (uint256 i = 0; i < 3; ++i) {
            employers[i] = makeAddr(string.concat("employer-", vm.toString(i)));
            payees[i] = makeAddr(string.concat("payee-", vm.toString(i)));
            handleHashes[i] = registry.hashHandle(handles[i]);
            legalHashes[i] = keccak256(bytes(legals[i]));

            vm.prank(payees[i]);
            registry.registerPayee(handles[i], legalHashes[i]);

            token.mint(employers[i], 10_000_000e6);
            vm.prank(employers[i]);
            token.approve(address(vault), type(uint256).max);
        }
    }

    function createStream(
        uint256 empSeed,
        uint256 payeeSeed,
        uint128 deposit,
        uint32 duration,
        uint32 cliffOffset,
        uint32 stepSeconds,
        bool cancelable
    ) external {
        address emp = employers[empSeed % 3];
        uint256 pIdx = payeeSeed % 3;
        deposit = uint128(bound(deposit, 1, 50_000e6));
        duration = uint32(bound(duration, 10, 30 days));
        cliffOffset = uint32(bound(cliffOffset, 0, duration));
        stepSeconds = uint32(bound(stepSeconds, 0, duration));

        uint64 start = uint64(block.timestamp);
        AevumStreamVault.StreamRequest memory req = AevumStreamVault.StreamRequest({
            recipient: payees[pIdx],
            deposit: deposit,
            startTime: start,
            cliffTime: start + cliffOffset,
            stopTime: start + duration,
            stepSeconds: stepSeconds,
            cancelable: cancelable,
            requireCopOnWithdraw: false,
            expectedHandleHash: handleHashes[pIdx],
            expectedLegalNameHash: legalHashes[pIdx],
            memoHash: keccak256("INVARIANT")
        });

        vm.prank(emp);
        uint256 id = vault.createStream(req);
        createdIds.push(id);
        ghostTotalDeposited += deposit;
    }

    function withdrawStream(uint256 idSeed, uint128 rawAmount) external {
        if (createdIds.length == 0) return;
        uint256 id = createdIds[idSeed % createdIds.length];
        uint128 avail = vault.withdrawableOf(id);
        if (avail == 0) return;

        uint128 amt = rawAmount % 2 == 0 ? 0 : uint128(bound(rawAmount, 1, avail));
        AevumStreamVault.Stream memory s = vault.getStream(id);

        vm.prank(s.recipient);
        uint128 paid = vault.withdraw(id, amt, address(0));
        ghostTotalWithdrawn += paid;
    }

    function cancelStream(uint256 idSeed) external {
        if (createdIds.length == 0) return;
        uint256 id = createdIds[idSeed % createdIds.length];
        AevumStreamVault.Stream memory s = vault.getStream(id);
        if (!s.cancelable || s.canceled || s.withdrawn == s.deposit) return;

        vm.prank(s.sender);
        (uint128 recPayout, uint128 empRefund) = vault.cancelStream(id);
        ghostTotalWithdrawn += recPayout;
        ghostTotalRefunded += empRefund;
    }

    function warpTime(uint32 delta) external {
        delta = uint32(bound(delta, 1, 10 days));
        vm.warp(block.timestamp + delta);
    }

    function donateSurplus(uint128 extra) external {
        extra = uint128(bound(extra, 1, 1_000e6));
        token.mint(address(vault), extra);
    }

    function sweepSurplus() external {
        if (vault.surplus() == 0) return;
        vm.prank(owner);
        vault.sweepSurplus(owner);
    }

    function streamCount() external view returns (uint256) {
        return createdIds.length;
    }
}

contract AevumStreamInvariantTest is Test {
    MockUSD8 internal token;
    MockERC8004Registry internal erc8004;
    PayeeVerificationRegistry internal registry;
    AevumStreamVault internal vault;
    StreamVaultHandler internal handler;
    address internal owner = makeAddr("owner");

    function setUp() public {
        token = new MockUSD8();
        erc8004 = new MockERC8004Registry();
        registry = new PayeeVerificationRegistry(address(erc8004));
        vault = new AevumStreamVault(IERC20(address(token)), registry, owner);
        handler = new StreamVaultHandler(token, registry, vault, owner);

        targetContract(address(handler));
    }

    /// @notice Vault's tUSD8 balance must ALWAYS cover its aggregate stream liability.
    function invariant_solvency() public view {
        assertGe(token.balanceOf(address(vault)), vault.totalLiability());
    }

    /// @notice Aggregate `totalLiability` must equal exact sum of per-stream remaining balances.
    function invariant_exactLiabilitySum() public view {
        uint256 count = handler.streamCount();
        uint256 sumRemaining = 0;
        for (uint256 i = 1; i <= count; ++i) {
            sumRemaining += vault.remainingOf(i);
        }
        assertEq(vault.totalLiability(), sumRemaining);
    }

    /// @notice Strict zero-dust conservation of funds across all created, withdrawn, and canceled streams.
    function invariant_zeroDustConservation() public view {
        assertEq(
            vault.totalLiability() + handler.ghostTotalWithdrawn() + handler.ghostTotalRefunded(),
            handler.ghostTotalDeposited()
        );
    }
}
