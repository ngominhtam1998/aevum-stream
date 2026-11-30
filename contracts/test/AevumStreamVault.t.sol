// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {Test} from "forge-std/Test.sol";
import {IERC20} from "@openzeppelin/contracts/token/ERC20/IERC20.sol";

import {PayeeVerificationRegistry} from "../src/PayeeVerificationRegistry.sol";
import {AevumStreamVault} from "../src/AevumStreamVault.sol";
import {MockUSD8} from "../src/mocks/MockUSD8.sol";
import {MockERC8004Registry} from "../src/mocks/MockERC8004Registry.sol";

contract AevumStreamVaultTest is Test {
    bytes32 internal constant RECEIVE_TYPEHASH = keccak256(
        "ReceiveWithAuthorization(address from,address to,uint256 value,uint256 validAfter,uint256 validBefore,bytes32 nonce)"
    );

    MockUSD8 internal token;
    MockERC8004Registry internal erc8004;
    PayeeVerificationRegistry internal registry;
    AevumStreamVault internal vault;

    address internal owner = makeAddr("owner");
    address internal employer;
    uint256 internal employerPk;
    address internal alice;
    uint256 internal alicePk;
    address internal bob = makeAddr("bob");
    address internal relayer = makeAddr("relayer");
    address internal attacker = makeAddr("attacker");

    bytes32 internal aliceHandleHash;
    bytes32 internal aliceLegalHash = keccak256("Alice Nguyen");
    bytes32 internal bobHandleHash;
    bytes32 internal bobLegalHash = keccak256("Bob Tran");

    function setUp() public {
        (employer, employerPk) = makeAddrAndKey("employer");
        (alice, alicePk) = makeAddrAndKey("alice");

        token = new MockUSD8();
        erc8004 = new MockERC8004Registry();
        registry = new PayeeVerificationRegistry(address(erc8004));
        vault = new AevumStreamVault(IERC20(address(token)), registry, owner);

        vm.prank(alice);
        uint256 agentId = erc8004.register("data:application/json;base64,eyJuYW1lIjoiQWxpY2UifQ==");
        vm.prank(alice);
        registry.registerPayeeWithERC8004("@alice.eng", aliceLegalHash, agentId);
        aliceHandleHash = registry.hashHandle("@alice.eng");

        vm.prank(bob);
        registry.registerPayee("@bob.design", bobLegalHash);
        bobHandleHash = registry.hashHandle("@bob.design");

        token.mint(employer, 1_000_000e6);
        vm.prank(employer);
        token.approve(address(vault), type(uint256).max);
    }

    function _req(address recipient, uint128 deposit, uint64 start, uint64 cliff, uint64 stop, uint32 step)
        internal
        view
        returns (AevumStreamVault.StreamRequest memory)
    {
        bytes32 hh = recipient == alice ? aliceHandleHash : bobHandleHash;
        bytes32 lh = recipient == alice ? aliceLegalHash : bobLegalHash;
        return AevumStreamVault.StreamRequest({
            recipient: recipient,
            deposit: deposit,
            startTime: start,
            cliffTime: cliff,
            stopTime: stop,
            stepSeconds: step,
            cancelable: true,
            requireCopOnWithdraw: false,
            expectedHandleHash: hh,
            expectedLegalNameHash: lh,
            memoHash: keccak256("PAYROLL-DEC-2026")
        });
    }

    function test_LinearPerSecondStreamAndWithdrawals() public {
        uint64 start = uint64(block.timestamp);
        uint64 stop = start + 1000;
        uint128 deposit = 1000e6; // 1 tUSD8/sec

        vm.prank(employer);
        uint256 id = vault.createStream(_req(alice, deposit, start, start, stop, 0));

        assertEq(vault.totalLiability(), deposit);
        assertEq(token.balanceOf(address(vault)), deposit);
        assertEq(vault.vestedOf(id), 0);
        assertEq(vault.withdrawableOf(id), 0);
        assertEq(vault.ratePerSecondX18(id), 1e6 * 1e18);

        // Warp 250 seconds -> exact 250 tUSD8
        vm.warp(start + 250);
        assertEq(vault.vestedOf(id), 250e6);
        assertEq(vault.withdrawableOf(id), 250e6);

        // Partial withdrawal of 100 tUSD8
        vm.prank(alice);
        uint128 paid1 = vault.withdraw(id, 100e6, address(0));
        assertEq(paid1, 100e6);
        assertEq(token.balanceOf(alice), 100e6);
        assertEq(vault.withdrawableOf(id), 150e6);
        assertEq(vault.totalLiability(), 900e6);

        // Warp past stopTime -> remaining 900 tUSD8 withdrawable with 0 wei dust
        vm.warp(stop + 500);
        assertEq(vault.vestedOf(id), deposit);
        assertEq(vault.withdrawableOf(id), 900e6);

        vm.prank(alice);
        uint128 paid2 = vault.withdraw(id, 0, bob); // redirect to custom `to`
        assertEq(paid2, 900e6);
        assertEq(token.balanceOf(bob), 900e6);
        assertEq(vault.totalLiability(), 0);
        assertEq(token.balanceOf(address(vault)), 0);
    }

    function test_CliffVestingUnlock() public {
        uint64 start = uint64(block.timestamp);
        uint64 cliff = start + 300;
        uint64 stop = start + 1000;

        vm.prank(employer);
        uint256 id = vault.createStream(_req(alice, 1000e6, start, cliff, stop, 0));

        // 1 second before cliff: 0 vested, withdraw reverts
        vm.warp(cliff - 1);
        assertEq(vault.vestedOf(id), 0);
        vm.prank(alice);
        vm.expectRevert(AevumStreamVault.NothingToWithdraw.selector);
        vault.withdraw(id, 0, address(0));

        // Exact cliff timestamp: 300 tUSD8 unlocked immediately
        vm.warp(cliff);
        assertEq(vault.vestedOf(id), 300e6);
        vm.prank(alice);
        assertEq(vault.withdraw(id, 0, address(0)), 300e6);
    }

    function test_StepTrancheVesting() public {
        uint64 start = uint64(block.timestamp);
        uint64 stop = start + 1000;
        // Tranches every 300 seconds (300, 600, 900, then full 1000 at stop)
        vm.prank(employer);
        uint256 id = vault.createStream(_req(alice, 1000e6, start, start, stop, 300));

        vm.warp(start + 299);
        assertEq(vault.vestedOf(id), 0);

        vm.warp(start + 300);
        assertEq(vault.vestedOf(id), 300e6);

        vm.warp(start + 599);
        assertEq(vault.vestedOf(id), 300e6);

        vm.warp(start + 950);
        assertEq(vault.vestedOf(id), 900e6);

        // Exact full unlock at stopTime (0 wei dust even though 1000 % 300 != 0)
        vm.warp(stop);
        assertEq(vault.vestedOf(id), 1000e6);
    }

    function test_ConfirmationOfPayeeBlocksWrongAddressOrMismatch() public {
        uint64 start = uint64(block.timestamp);
        uint64 stop = start + 1000;

        // 1. Wrong address (bob's address with alice's handle) -> HANDLE_MISMATCH (2)
        AevumStreamVault.StreamRequest memory bad = _req(alice, 500e6, start, start, stop, 0);
        bad.recipient = bob;
        vm.prank(employer);
        vm.expectRevert(abi.encodeWithSelector(AevumStreamVault.PayeeConfirmationFailed.selector, bob, 2));
        vault.createStream(bad);

        // 2. Unregistered address -> NOT_REGISTERED (0)
        bad.recipient = attacker;
        vm.prank(employer);
        vm.expectRevert(abi.encodeWithSelector(AevumStreamVault.PayeeConfirmationFailed.selector, attacker, 0));
        vault.createStream(bad);

        // 3. Wrong legal name hash -> LEGAL_NAME_MISMATCH (3)
        AevumStreamVault.StreamRequest memory badLegal = _req(alice, 500e6, start, start, stop, 0);
        badLegal.expectedLegalNameHash = keccak256("Fake Shell Corp");
        vm.prank(employer);
        vm.expectRevert(abi.encodeWithSelector(AevumStreamVault.PayeeConfirmationFailed.selector, alice, 3));
        vault.createStream(badLegal);

        // 4. RequireCoPOnWithdraw catches mid-stream revocation or ERC-8004 drift
        AevumStreamVault.StreamRequest memory strictReq = _req(alice, 500e6, start, start, stop, 0);
        strictReq.requireCopOnWithdraw = true;
        vm.prank(employer);
        uint256 id = vault.createStream(strictReq);

        vm.warp(start + 500);
        vm.prank(alice);
        registry.revokePayee();

        vm.prank(alice);
        vm.expectRevert(abi.encodeWithSelector(AevumStreamVault.PayeeConfirmationFailed.selector, alice, 4));
        vault.withdraw(id, 0, address(0));

        vm.prank(alice);
        registry.reactivatePayee();
        vm.prank(alice);
        assertEq(vault.withdraw(id, 0, address(0)), 250e6);
    }

    function test_BatchPayrollCreationAndAtomicCoPRevert() public {
        uint64 start = uint64(block.timestamp);
        uint64 stop = start + 30 days;

        AevumStreamVault.StreamRequest[] memory batch = new AevumStreamVault.StreamRequest[](2);
        batch[0] = _req(alice, 5_000e6, start, start, stop, 0);
        batch[1] = _req(bob, 3_500e6, start, start + 7 days, stop, 1 days);

        vm.prank(employer);
        uint256[] memory ids = vault.createBatchStreams(batch);
        assertEq(ids.length, 2);
        assertEq(vault.totalLiability(), 8_500e6);
        assertEq(vault.getSenderStreams(employer).length, 2);
        assertEq(vault.getRecipientStreams(alice).length, 1);
        assertEq(vault.getRecipientStreams(bob).length, 1);

        // If 1 recipient in a batch fails CoP, ENTIRE batch reverts atomically
        batch[1].expectedHandleHash = registry.hashHandle("@wrong.handle");
        vm.prank(employer);
        vm.expectRevert(abi.encodeWithSelector(AevumStreamVault.PayeeConfirmationFailed.selector, bob, 2));
        vault.createBatchStreams(batch);
    }

    function test_ZeroDustCancelBeforeStart() public {
        uint64 start = uint64(block.timestamp) + 100;
        uint64 cliff = start + 200;
        uint64 stop = start + 777;
        uint128 deposit = 999_999_997;

        vm.prank(employer);
        uint256 idA = vault.createStream(_req(alice, deposit, start, cliff, stop, 0));
        vm.prank(employer);
        (uint128 pA, uint128 rA) = vault.cancelStream(idA);
        assertEq(pA, 0);
        assertEq(rA, deposit);
        assertEq(vault.totalLiability(), 0);
    }

    function test_ZeroDustCancelMidStreamAndIrrevocable() public {
        uint64 start = uint64(block.timestamp) + 100;
        uint64 cliff = start + 200;
        uint64 stop = start + 777; // prime duration to stress integer division!
        uint128 deposit = 999_999_997; // prime deposit!

        vm.prank(employer);
        uint256 idB = vault.createStream(_req(alice, deposit, start, cliff, stop, 0));
        vm.warp(start + 333);
        vm.prank(alice);
        uint128 w1 = vault.withdraw(idB, 123_456_789, address(0));

        vm.warp(start + 555);
        uint256 employerBefore = token.balanceOf(employer);
        uint256 aliceBefore = token.balanceOf(alice);
        vm.prank(employer);
        (uint128 pB, uint128 rB) = vault.cancelStream(idB);

        assertEq(uint256(w1) + uint256(pB) + uint256(rB), uint256(deposit), "zero dust violated");
        assertEq(token.balanceOf(alice) - aliceBefore, pB);
        assertEq(token.balanceOf(employer) - employerBefore, rB);
        assertEq(vault.totalLiability(), 0);
        assertEq(token.balanceOf(address(vault)), 0);
        assertEq(vault.withdrawableOf(idB), 0);
    }

    function test_IrrevocableStreamCannotBeCanceled() public {
        uint64 start = uint64(block.timestamp) + 100;
        uint64 stop = start + 777;
        AevumStreamVault.StreamRequest memory irrev = _req(alice, 100e6, start, start, stop, 0);
        irrev.cancelable = false;
        vm.prank(employer);
        uint256 idC = vault.createStream(irrev);
        vm.prank(employer);
        vm.expectRevert(abi.encodeWithSelector(AevumStreamVault.StreamNotCancelable.selector, idC));
        vault.cancelStream(idC);
    }

    function _signEIP3009(
        uint256 pk,
        address from,
        uint256 value,
        uint256 validBefore,
        bytes32 nonce
    ) internal view returns (uint8 v, bytes32 r, bytes32 s) {
        bytes32 structHash = keccak256(
            abi.encode(RECEIVE_TYPEHASH, from, address(vault), value, uint256(0), validBefore, nonce)
        );
        bytes32 digest = keccak256(abi.encodePacked("\x19\x01", token.DOMAIN_SEPARATOR(), structHash));
        return vm.sign(pk, digest);
    }

    function test_EIP3009GaslessStreamFunding() public {
        // Fresh employer with ZERO allowance to vault!
        (address gaslessEmployer, uint256 pk) = makeAddrAndKey("gaslessEmployer");
        token.mint(gaslessEmployer, 1000e6);
        assertEq(token.allowance(gaslessEmployer, address(vault)), 0);

        uint64 start = uint64(block.timestamp);
        AevumStreamVault.StreamRequest memory req = _req(alice, 400e6, start, start, start + 1000, 0);
        bytes32 salt = keccak256("batch-salt-1");
        uint256 validBefore = block.timestamp + 1 hours;
        (uint8 v, bytes32 r, bytes32 s) =
            _signEIP3009(pk, gaslessEmployer, 400e6, validBefore, vault.fundingNonce(gaslessEmployer, req, salt));

        // Relayer cannot tamper with any stream parameter (nonce changes -> InvalidSignature)
        req.cancelable = false;
        vm.prank(relayer);
        vm.expectRevert(MockUSD8.InvalidSignature.selector);
        vault.createStreamWithAuthorization(req, gaslessEmployer, 0, validBefore, salt, v, r, s);

        // Restore exact signed parameters -> honest relayer submits gaslessly
        req.cancelable = true;
        vm.prank(relayer);
        uint256 id = vault.createStreamWithAuthorization(req, gaslessEmployer, 0, validBefore, salt, v, r, s);
        assertEq(id, 1);
        assertEq(vault.totalLiability(), 400e6);
        assertEq(token.balanceOf(gaslessEmployer), 600e6);
        assertEq(vault.getStream(id).sender, gaslessEmployer);
    }

    function test_EIP712GaslessEmployeeWithdrawal() public {
        uint64 start = uint64(block.timestamp);
        uint64 stop = start + 1000;
        vm.prank(employer);
        uint256 id = vault.createStream(_req(alice, 1000e6, start, start, stop, 0));

        vm.warp(start + 600); // 600 tUSD8 vested

        uint256 deadline = block.timestamp + 300;
        uint256 nonce = vault.nonces(alice);
        bytes32 digest = vault.withdrawDigest(id, alice, 400e6, nonce, deadline);
        (uint8 v, bytes32 r, bytes32 s) = vm.sign(alicePk, digest);

        // Relayer submits gasless withdrawal for Alice (Alice pays 0 gas!)
        vm.prank(relayer);
        uint128 paid = vault.withdrawWithSignature(id, alice, 400e6, deadline, v, r, s);
        assertEq(paid, 400e6);
        assertEq(token.balanceOf(alice), 400e6);
        assertEq(vault.nonces(alice), 1);

        // Replay must fail (nonce incremented -> wrong recovered signer)
        vm.prank(relayer);
        vm.expectRevert(AevumStreamVault.InvalidSignature.selector);
        vault.withdrawWithSignature(id, alice, 400e6, deadline, v, r, s);

        // Expired deadline fails
        vm.warp(deadline + 1);
        vm.prank(relayer);
        vm.expectRevert(AevumStreamVault.SignatureExpired.selector);
        vault.withdrawWithSignature(id, alice, 100e6, deadline, v, r, s);
    }

    function test_SpendCapPauseSovereigntyAndSurplusSweep() public {
        uint64 start = uint64(block.timestamp);
        uint64 stop = start + 1000;

        // Per-employer spend cap
        vm.prank(employer);
        vault.setSpendCap(500e6);

        vm.prank(employer);
        vm.expectRevert(abi.encodeWithSelector(AevumStreamVault.ExceedsSpendCap.selector, 600e6, 500e6));
        vault.createStream(_req(alice, 600e6, start, start, stop, 0));

        vm.prank(employer);
        uint256 id = vault.createStream(_req(alice, 500e6, start, start, stop, 0));

        // Accidental direct transfer of 77 tUSD8 to vault
        vm.prank(employer);
        token.transfer(address(vault), 77e6);
        assertEq(vault.surplus(), 77e6);

        // Owner sweeps ONLY surplus, totalLiability stays untouched
        vm.prank(owner);
        uint256 swept = vault.sweepSurplus(owner);
        assertEq(swept, 77e6);
        assertEq(token.balanceOf(address(vault)), vault.totalLiability());

        // Owner pauses vault -> new streams blocked, BUT employee withdraw STILL WORKS (user sovereignty!)
        vm.prank(owner);
        vault.pause();

        vm.prank(employer);
        vm.expectRevert();
        vault.createStream(_req(bob, 100e6, start, start, stop, 0));

        vm.warp(start + 500);
        vm.prank(alice);
        assertEq(vault.withdraw(id, 0, address(0)), 250e6);
    }

    function testFuzz_ZeroDustConservationAndSolvency(
        uint128 deposit,
        uint32 duration,
        uint32 cliffOffset,
        uint32 cancelOffset,
        uint32 stepSeconds
    ) public {
        deposit = uint128(bound(deposit, 1, 100_000e6));
        duration = uint32(bound(duration, 1, 365 days));
        cliffOffset = uint32(bound(cliffOffset, 0, duration));
        cancelOffset = uint32(bound(cancelOffset, 0, duration + 1000));
        stepSeconds = uint32(bound(stepSeconds, 0, duration));

        uint64 start = uint64(block.timestamp) + 10;
        uint64 cliff = start + cliffOffset;
        uint64 stop = start + duration;

        vm.prank(employer);
        uint256 id = vault.createStream(_req(alice, deposit, start, cliff, stop, stepSeconds));

        vm.warp(start + cancelOffset);
        uint128 availBefore = vault.withdrawableOf(id);
        uint128 withdrawnBefore = 0;
        if (availBefore > 1) {
            vm.prank(alice);
            withdrawnBefore = vault.withdraw(id, availBefore / 2, address(0));
        }

        vm.prank(employer);
        (uint128 recipientPayout, uint128 employerRefund) = vault.cancelStream(id);

        assertEq(
            uint256(withdrawnBefore) + uint256(recipientPayout) + uint256(employerRefund),
            uint256(deposit),
            "conservation violated"
        );
        assertEq(vault.totalLiability(), 0);
        assertGe(token.balanceOf(address(vault)), vault.totalLiability());
    }
}
