// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {Test} from "forge-std/Test.sol";
import {IERC20} from "@openzeppelin/contracts/token/ERC20/IERC20.sol";

import {IERC3009} from "../../src/interfaces/IERC3009.sol";
import {IERC8004IdentityRegistry} from "../../src/interfaces/IERC8004IdentityRegistry.sol";
import {PayeeVerificationRegistry} from "../../src/PayeeVerificationRegistry.sol";
import {AevumStreamVault} from "../../src/AevumStreamVault.sol";

/// @notice Runs AevumStream end-to-end against REAL tUSD8 AND REAL ERC-8004 IdentityRegistry
///         on a live fork of QDay Aevum Testnet (chain 44005). No testnet funds needed.
///         Run: forge test --match-path 'test/fork/*' --fork-url aevum --evm-version shanghai -vv
contract AevumForkTest is Test {
    address internal constant REAL_TUSD8 = 0x456569838f1d43009A91ebA4263147Afd7233483;
    address internal constant REAL_ERC8004 = 0x4Aa5cb072f836ed0Bc7fb69E2861F13862B7Ba6b;

    bytes32 internal constant RECEIVE_TYPEHASH = keccak256(
        "ReceiveWithAuthorization(address from,address to,uint256 value,uint256 validAfter,uint256 validBefore,bytes32 nonce)"
    );

    PayeeVerificationRegistry internal registry;
    AevumStreamVault internal vault;

    function setUp() public {
        registry = new PayeeVerificationRegistry(REAL_ERC8004);
        vault = new AevumStreamVault(IERC20(REAL_TUSD8), registry, address(this));
    }

    function test_LiveAevum_TUSD8DomainAndERC8004Agent1() public view {
        assertEq(block.chainid, 44005, "Run with --fork-url aevum");

        bytes32 expectedDomain = keccak256(
            abi.encode(
                keccak256("EIP712Domain(string name,string version,uint256 chainId,address verifyingContract)"),
                keccak256("tUSD8"),
                keccak256("2"),
                uint256(44005),
                REAL_TUSD8
            )
        );
        assertEq(IERC3009(REAL_TUSD8).DOMAIN_SEPARATOR(), expectedDomain);

        // Verify live ERC-8004 Agent #1 (Brindlewood Courier Co.) on Aevum Testnet
        address agent1Owner = IERC8004IdentityRegistry(REAL_ERC8004).ownerOf(1);
        assertTrue(agent1Owner != address(0));
        (bool ctrl, address owner,, string memory uri) = registry.inspectERC8004Agent(agent1Owner, 1);
        assertTrue(ctrl);
        assertEq(owner, agent1Owner);
        assertGt(bytes(uri).length, 0);
    }

    function _signRealTusd8(uint256 pk, address from, uint256 value, uint256 validBefore, bytes32 nonce)
        internal
        view
        returns (uint8 v, bytes32 r, bytes32 s)
    {
        bytes32 structHash = keccak256(
            abi.encode(RECEIVE_TYPEHASH, from, address(vault), value, uint256(0), validBefore, nonce)
        );
        bytes32 digest = keccak256(abi.encodePacked("\x19\x01", IERC3009(REAL_TUSD8).DOMAIN_SEPARATOR(), structHash));
        return vm.sign(pk, digest);
    }

    function test_LiveAevum_FullGaslessPayrollLifecycleWithRealERC8004AndTUSD8() public {
        address agent1Owner = IERC8004IdentityRegistry(REAL_ERC8004).ownerOf(1);
        bytes32 legalHash = keccak256("Brindlewood Courier Co.");

        vm.prank(agent1Owner);
        registry.registerPayeeWithERC8004("@brindlewood.courier", legalHash, 1);

        (address employer, uint256 empPk) = makeAddrAndKey("forkEmployer");
        deal(REAL_TUSD8, employer, 100e6);

        uint64 start = uint64(block.timestamp);
        uint256 id;
        {
            AevumStreamVault.StreamRequest memory req = AevumStreamVault.StreamRequest({
                recipient: agent1Owner,
                deposit: 50e6,
                startTime: start,
                cliffTime: start,
                stopTime: start + 1000,
                stepSeconds: 0,
                cancelable: true,
                requireCopOnWithdraw: true,
                expectedHandleHash: registry.hashHandle("@brindlewood.courier"),
                expectedLegalNameHash: legalHash,
                memoHash: keccak256("AEVUM-FORK-LIVE-PAYROLL")
            });

            bytes32 salt = keccak256("fork-salt");
            uint256 validBefore = block.timestamp + 1 hours;
            bytes32 nonce = vault.fundingNonce(employer, req, salt);
            (uint8 v, bytes32 r, bytes32 s) = _signRealTusd8(empPk, employer, 50e6, validBefore, nonce);

            vm.prank(makeAddr("relayer"));
            id = vault.createStreamWithAuthorization(req, employer, 0, validBefore, salt, v, r, s);
            assertTrue(IERC3009(REAL_TUSD8).authorizationState(employer, nonce));
        }

        assertEq(vault.totalLiability(), 50e6);
        assertEq(IERC20(REAL_TUSD8).balanceOf(address(vault)), 50e6);
        assertEq(vault.getStream(id).erc8004AgentId, 1);

        // Warp 400s -> 20 tUSD8 accrued -> cancel atomically with 0 wei dust
        vm.warp(start + 400);
        uint256 recBefore = IERC20(REAL_TUSD8).balanceOf(agent1Owner);
        uint256 empBefore = IERC20(REAL_TUSD8).balanceOf(employer);

        vm.prank(employer);
        (uint128 recPaid, uint128 empRefund) = vault.cancelStream(id);

        assertEq(recPaid, 20e6);
        assertEq(empRefund, 30e6);
        assertEq(IERC20(REAL_TUSD8).balanceOf(agent1Owner) - recBefore, 20e6);
        assertEq(IERC20(REAL_TUSD8).balanceOf(employer) - empBefore, 30e6);
        assertEq(vault.totalLiability(), 0);
        assertEq(IERC20(REAL_TUSD8).balanceOf(address(vault)), 0);
    }
}
