// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

/// @title IPayeeVerificationRegistry
/// @notice Confirmation of Payee (CoP) interface enforced by AevumStreamVault prior to locking
///         or releasing tUSD8 payroll funds.
interface IPayeeVerificationRegistry {
    struct PayeeRecord {
        bytes32 handleHash;
        bytes32 legalNameHash;
        uint256 erc8004AgentId;
        uint64 registeredAt;
        uint64 updatedAt;
        bool active;
        string displayHandle;
    }

    function verifyPayee(address payee, bytes32 expectedHandleHash, bytes32 expectedLegalNameHash)
        external
        view
        returns (bool matched, uint8 statusCode, uint256 erc8004AgentId, string memory displayHandle);

    function isVerifiedPayee(address payee, bytes32 expectedHandleHash, bytes32 expectedLegalNameHash)
        external
        view
        returns (bool);

    function resolveHandle(string calldata handle)
        external
        view
        returns (address payee, bool active, uint256 erc8004AgentId);

    function hashHandle(string calldata handle) external pure returns (bytes32);

    function getPayee(address payee) external view returns (PayeeRecord memory);
}
