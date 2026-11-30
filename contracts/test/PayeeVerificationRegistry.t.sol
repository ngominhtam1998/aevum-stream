// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {Test} from "forge-std/Test.sol";
import {PayeeVerificationRegistry} from "../src/PayeeVerificationRegistry.sol";
import {MockERC8004Registry} from "../src/mocks/MockERC8004Registry.sol";

contract PayeeVerificationRegistryTest is Test {
    MockERC8004Registry internal erc8004;
    PayeeVerificationRegistry internal registry;

    address internal alice = makeAddr("alice");
    address internal bob = makeAddr("bob");
    address internal charlie = makeAddr("charlie");

    bytes32 internal aliceLegal = keccak256("Alice Nguyen LLC");
    bytes32 internal bobLegal = keccak256("Bob Tran Studio");

    function setUp() public {
        erc8004 = new MockERC8004Registry();
        registry = new PayeeVerificationRegistry(address(erc8004));
    }

    function test_RegisterAndVerifyExactMatchCaseInsensitive() public {
        vm.prank(alice);
        registry.registerPayee("@Alice.Dev", aliceLegal);

        bytes32 lowerHash = registry.hashHandle("@alice.dev");
        bytes32 mixedHash = registry.hashHandle("@ALICE.dEv");
        assertEq(lowerHash, mixedHash);

        (bool matched, uint8 code, uint256 agentId, string memory display) =
            registry.verifyPayee(alice, lowerHash, aliceLegal);
        assertTrue(matched);
        assertEq(code, registry.STATUS_EXACT_MATCH());
        assertEq(agentId, 0);
        assertEq(display, "@Alice.Dev");
        assertTrue(registry.isVerifiedPayee(alice, lowerHash, bytes32(0)));

        (address resolved, bool active, uint256 resolvedAgent) = registry.resolveHandle("@alice.dev");
        assertEq(resolved, alice);
        assertTrue(active);
        assertEq(resolvedAgent, 0);
        assertEq(registry.totalRegisteredPayees(), 1);
    }

    function test_VerifyPayeeAllFailureStatusCodes() public {
        // 0: NOT_REGISTERED
        (bool m0, uint8 c0,,) = registry.verifyPayee(alice, registry.hashHandle("@alice"), bytes32(0));
        assertFalse(m0);
        assertEq(c0, registry.STATUS_NOT_REGISTERED());

        vm.prank(alice);
        registry.registerPayee("@alice.dev", aliceLegal);

        // 2: HANDLE_MISMATCH
        (bool m2, uint8 c2,,) = registry.verifyPayee(alice, registry.hashHandle("@bob.dev"), aliceLegal);
        assertFalse(m2);
        assertEq(c2, registry.STATUS_HANDLE_MISMATCH());

        // 3: LEGAL_NAME_MISMATCH
        (bool m3, uint8 c3,,) = registry.verifyPayee(alice, registry.hashHandle("@alice.dev"), bobLegal);
        assertFalse(m3);
        assertEq(c3, registry.STATUS_LEGAL_NAME_MISMATCH());

        // 4: REVOKED
        vm.prank(alice);
        registry.revokePayee();
        (bool m4, uint8 c4,,) = registry.verifyPayee(alice, registry.hashHandle("@alice.dev"), aliceLegal);
        assertFalse(m4);
        assertEq(c4, registry.STATUS_REVOKED());

        // Handle remains protected against hijacking while revoked!
        vm.prank(bob);
        vm.expectRevert(
            abi.encodeWithSelector(
                PayeeVerificationRegistry.HandleAlreadyClaimed.selector, registry.hashHandle("@alice.dev"), alice
            )
        );
        registry.registerPayee("@alice.dev", bobLegal);

        // Reactivate restores EXACT_MATCH
        vm.prank(alice);
        registry.reactivatePayee();
        (bool m1, uint8 c1,,) = registry.verifyPayee(alice, registry.hashHandle("@alice.dev"), aliceLegal);
        assertTrue(m1);
        assertEq(c1, registry.STATUS_EXACT_MATCH());
    }

    function test_HandleValidationAndUpdateAndRelease() public {
        vm.startPrank(alice);
        vm.expectRevert(PayeeVerificationRegistry.InvalidHandle.selector);
        registry.registerPayee("a", aliceLegal); // too short

        vm.expectRevert(PayeeVerificationRegistry.InvalidHandle.selector);
        registry.registerPayee("@alice dev", aliceLegal); // space rejected

        vm.expectRevert(PayeeVerificationRegistry.ZeroLegalNameHash.selector);
        registry.registerPayee("@alice.dev", bytes32(0));

        registry.registerPayee("@alice.v1", aliceLegal);
        // Updating handle releases old handle cleanly
        registry.registerPayee("@alice.v2", aliceLegal);
        vm.stopPrank();

        assertEq(registry.totalRegisteredPayees(), 1);
        (address oldResolved,,) = registry.resolveHandle("@alice.v1");
        assertEq(oldResolved, address(0));

        // Bob can now claim @alice.v1
        vm.prank(bob);
        registry.registerPayee("@alice.v1", bobLegal);
        assertEq(registry.totalRegisteredPayees(), 2);

        // Alice releases @alice.v2 permanently
        vm.prank(alice);
        registry.releaseHandle();
        assertEq(registry.totalRegisteredPayees(), 1);
        (bool matched, uint8 code,,) = registry.verifyPayee(alice, registry.hashHandle("@alice.v2"), aliceLegal);
        assertFalse(matched);
        assertEq(code, registry.STATUS_NOT_REGISTERED());
    }

    function test_ERC8004BindingAndLiveDriftDetection() public {
        // Alice mints ERC-8004 agent #1
        vm.prank(alice);
        uint256 agentId = erc8004.register("data:application/json;base64,eyJuYW1lIjoiQWxpY2UgRGV2In0=");
        assertEq(agentId, 1);

        // Unauthorized Bob cannot bind Alice's ERC-8004 agentId
        vm.prank(bob);
        vm.expectRevert(
            abi.encodeWithSelector(PayeeVerificationRegistry.NotERC8004AgentController.selector, agentId, bob)
        );
        registry.registerPayeeWithERC8004("@spoof", bobLegal, agentId);

        // Alice binds successfully
        vm.prank(alice);
        registry.registerPayeeWithERC8004("@alice.8004", aliceLegal, agentId);

        (bool matched, uint8 code, uint256 boundId,) =
            registry.verifyPayee(alice, registry.hashHandle("@alice.8004"), aliceLegal);
        assertTrue(matched);
        assertEq(code, registry.STATUS_EXACT_MATCH());
        assertEq(boundId, agentId);

        // Inspect direct ERC-8004 helper
        (bool ctrl, address owner, address wallet, string memory uri) = registry.inspectERC8004Agent(alice, agentId);
        assertTrue(ctrl);
        assertEq(owner, alice);
        assertEq(wallet, alice);
        assertGt(bytes(uri).length, 0);

        // Alice transfers ERC-8004 NFT to Charlie -> live CoP check automatically flags STATUS_ERC8004_DRIFT!
        vm.prank(alice);
        erc8004.transferAgent(agentId, charlie);

        (bool mDrift, uint8 cDrift, uint256 driftAgent,) =
            registry.verifyPayee(alice, registry.hashHandle("@alice.8004"), aliceLegal);
        assertFalse(mDrift);
        assertEq(cDrift, registry.STATUS_ERC8004_DRIFT());
        assertEq(driftAgent, agentId);

        // New owner Charlie can take over binding for agentId #1 cleanly
        vm.prank(charlie);
        registry.registerPayeeWithERC8004("@charlie.8004", keccak256("Charlie Corp"), agentId);
        (bool mCharlie, uint8 cCharlie,,) =
            registry.verifyPayee(charlie, registry.hashHandle("@charlie.8004"), bytes32(0));
        assertTrue(mCharlie);
        assertEq(cCharlie, registry.STATUS_EXACT_MATCH());
    }

    function test_ERC8004DelegatedAgentWalletCanBind() public {
        vm.startPrank(alice);
        uint256 agentId = erc8004.register("ipfs://agent-1");
        erc8004.setAgentWallet(agentId, bob);
        vm.stopPrank();

        // Bob is the delegated payment wallet for agent #1, so Bob can bind
        vm.prank(bob);
        registry.registerPayeeWithERC8004("@agent1.pay", bobLegal, agentId);

        (bool matched, uint8 code, uint256 boundId,) =
            registry.verifyPayee(bob, registry.hashHandle("@agent1.pay"), bobLegal);
        assertTrue(matched);
        assertEq(code, registry.STATUS_EXACT_MATCH());
        assertEq(boundId, agentId);
    }
}
