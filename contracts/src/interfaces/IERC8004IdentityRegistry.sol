// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

/// @title IERC8004IdentityRegistry
/// @notice Minimal interface to the ERC-8004 Trustless Agents Identity Registry
///         deployed on QDay Aevum testnet (0x4Aa5cb072f836ed0Bc7fb69E2861F13862B7Ba6b).
interface IERC8004IdentityRegistry {
    function ownerOf(uint256 agentId) external view returns (address);

    function tokenURI(uint256 agentId) external view returns (string memory);

    function getAgentWallet(uint256 agentId) external view returns (address);

    function getMetadata(uint256 agentId, string memory metadataKey) external view returns (bytes memory);
}
