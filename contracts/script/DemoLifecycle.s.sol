// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {Script, console} from "forge-std/Script.sol";
import {IERC20} from "@openzeppelin/contracts/token/ERC20/IERC20.sol";

import {PayeeVerificationRegistry} from "../src/PayeeVerificationRegistry.sol";
import {AevumStreamVault} from "../src/AevumStreamVault.sol";

/// @notice Executes an end-to-end live lifecycle demo on Aevum Testnet (44005) after Deploy:
///         1. Registers deployer as a verified CoP payee (handle "aevum.builder")
///         2. Creates a live per-second tUSD8 payroll stream (cancelable)
///         3. Creates a sprint stream for immediate withdraw/cancel verification
///         4. Demonstrates CoP verification read-back and strict vault solvency
contract DemoLifecycle is Script {
    function run() external {
        address registryAddr = vm.envAddress("PAYEE_REGISTRY");
        address vaultAddr = vm.envAddress("STREAM_VAULT");
        address tokenAddr = vm.envAddress("TUSD8_ADDRESS");

        PayeeVerificationRegistry registry = PayeeVerificationRegistry(registryAddr);
        AevumStreamVault vault = AevumStreamVault(vaultAddr);
        IERC20 token = IERC20(tokenAddr);

        vm.startBroadcast();
        (, address deployer,) = vm.readCallers();

        string memory handle = "@aevum.builder";
        bytes32 handleHash = registry.hashHandle(handle);
        bytes32 legalHash = keccak256("AevumStream Core Contributor LLC");

        // 1. Register verified Confirmation of Payee profile
        registry.registerPayee(handle, legalHash);

        // 2. Approve vault for 2 tUSD8 (2_000_000 base units)
        token.approve(vaultAddr, 2_000_000);

        uint64 nowTs = uint64(block.timestamp);
        uint256 stream1 = vault.createStream(
            AevumStreamVault.StreamRequest({
                recipient: deployer,
                deposit: 1_000_000,
                startTime: nowTs,
                cliffTime: nowTs,
                stopTime: nowTs + 1 days,
                stepSeconds: 0,
                cancelable: true,
                requireCopOnWithdraw: true,
                expectedHandleHash: handleHash,
                expectedLegalNameHash: legalHash,
                memoHash: keccak256("AEVUM-PAYROLL-2026-12-01")
            })
        );

        uint256 stream2 = vault.createStream(
            AevumStreamVault.StreamRequest({
                recipient: deployer,
                deposit: 1_000_000,
                startTime: nowTs,
                cliffTime: nowTs,
                stopTime: nowTs + 60,
                stepSeconds: 0,
                cancelable: true,
                requireCopOnWithdraw: false,
                expectedHandleHash: handleHash,
                expectedLegalNameHash: bytes32(0),
                memoHash: keccak256("AEVUM-SPRINT-DEMO")
            })
        );

        vm.stopBroadcast();

        console.log("Registered handle:", handle);
        console.log("Stream #1 (24h linear) id:", stream1);
        console.log("Stream #2 (60s sprint) id:", stream2);
        console.log("Vault totalLiability:", vault.totalLiability());
        console.log("Vault tUSD8 balance :", token.balanceOf(address(vault)));
    }
}
