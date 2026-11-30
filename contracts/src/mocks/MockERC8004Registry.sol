// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {IERC8004IdentityRegistry} from "../interfaces/IERC8004IdentityRegistry.sol";

/// @title MockERC8004Registry
/// @notice Minimal Shanghai-safe ERC-8004 IdentityRegistry mock for local unit & invariant tests.
contract MockERC8004Registry is IERC8004IdentityRegistry {
    uint256 public nextAgentId = 1;

    mapping(uint256 agentId => address) private _owners;
    mapping(uint256 agentId => string) private _uris;
    mapping(uint256 agentId => address) private _wallets;
    mapping(uint256 agentId => mapping(string => bytes)) private _metadata;

    error NonexistentAgent(uint256 agentId);
    error NotOwner();

    function register(string calldata agentURI) external returns (uint256 agentId) {
        agentId = nextAgentId++;
        _owners[agentId] = msg.sender;
        _uris[agentId] = agentURI;
        _wallets[agentId] = msg.sender;
    }

    function setAgentWallet(uint256 agentId, address newWallet) external {
        if (_owners[agentId] != msg.sender) revert NotOwner();
        _wallets[agentId] = newWallet;
    }

    function transferAgent(uint256 agentId, address to) external {
        if (_owners[agentId] != msg.sender) revert NotOwner();
        _owners[agentId] = to;
        _wallets[agentId] = address(0);
    }

    function setMetadata(uint256 agentId, string calldata key, bytes calldata value) external {
        if (_owners[agentId] != msg.sender) revert NotOwner();
        _metadata[agentId][key] = value;
    }

    function ownerOf(uint256 agentId) external view returns (address) {
        address o = _owners[agentId];
        if (o == address(0)) revert NonexistentAgent(agentId);
        return o;
    }

    function tokenURI(uint256 agentId) external view returns (string memory) {
        if (_owners[agentId] == address(0)) revert NonexistentAgent(agentId);
        return _uris[agentId];
    }

    function getAgentWallet(uint256 agentId) external view returns (address) {
        if (_owners[agentId] == address(0)) revert NonexistentAgent(agentId);
        return _wallets[agentId];
    }

    function getMetadata(uint256 agentId, string memory metadataKey) external view returns (bytes memory) {
        return _metadata[agentId][metadataKey];
    }
}
