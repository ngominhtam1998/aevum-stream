// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {Script, console} from "forge-std/Script.sol";
import {IERC20} from "@openzeppelin/contracts/token/ERC20/IERC20.sol";

import {PayeeVerificationRegistry} from "../src/PayeeVerificationRegistry.sol";
import {AevumStreamVault} from "../src/AevumStreamVault.sol";
import {MockUSD8} from "../src/mocks/MockUSD8.sol";
import {MockERC8004Registry} from "../src/mocks/MockERC8004Registry.sol";

/// @notice Deploys PayeeVerificationRegistry + AevumStreamVault.
///         - On QDay Aevum Testnet (44005) & local Aevum fork (440050): wires directly to real
///           tUSD8 (0x456569838f1d43009A91ebA4263147Afd7233483) and live ERC-8004 IdentityRegistry
///           (0x4Aa5cb072f836ed0Bc7fb69E2861F13862B7Ba6b).
///         - On bare local anvil (31337): deploys MockUSD8 + MockERC8004Registry for offline demos.
contract Deploy is Script {
    address public constant AEVUM_TUSD8 = 0x456569838f1d43009A91ebA4263147Afd7233483;
    address public constant AEVUM_ERC8004_IDENTITY = 0x4Aa5cb072f836ed0Bc7fb69E2861F13862B7Ba6b;
    uint256 public constant ANVIL_CHAIN_ID = 31337;

    function run()
        external
        returns (PayeeVerificationRegistry registry, AevumStreamVault vault, address token, address erc8004)
    {
        vm.startBroadcast();
        (, address deployer,) = vm.readCallers();

        if (AEVUM_TUSD8.code.length > 0) {
            token = AEVUM_TUSD8;
            erc8004 = AEVUM_ERC8004_IDENTITY.code.length > 0 ? AEVUM_ERC8004_IDENTITY : address(0);
        } else {
            require(
                block.chainid == ANVIL_CHAIN_ID,
                "tUSD8 not found on this chain. Use Aevum testnet RPC (chainId 44005)."
            );
            MockUSD8 mockToken = new MockUSD8();
            mockToken.mint(deployer, 100_000e6);
            MockERC8004Registry mock8004 = new MockERC8004Registry();
            token = address(mockToken);
            erc8004 = address(mock8004);
        }

        registry = new PayeeVerificationRegistry(erc8004);
        vault = new AevumStreamVault(IERC20(token), registry, deployer);

        vm.stopBroadcast();

        console.log("=== AevumStream Deployment ===");
        console.log("chainId                  :", block.chainid);
        console.log("deployer                 :", deployer);
        console.log("tUSD8                    :", token);
        console.log("ERC8004 IdentityRegistry :", erc8004);
        console.log("PayeeVerificationRegistry:", address(registry));
        console.log("AevumStreamVault         :", address(vault));
    }
}
