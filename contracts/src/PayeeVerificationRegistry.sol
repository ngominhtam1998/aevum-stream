// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {IERC8004IdentityRegistry} from "./interfaces/IERC8004IdentityRegistry.sol";
import {IPayeeVerificationRegistry} from "./interfaces/IPayeeVerificationRegistry.sol";

/// @title PayeeVerificationRegistry
/// @notice Track 4 Confirmation of Payee (CoP) registry integrated with the live ERC-8004
///         Trustless Agents Identity Registry on QDay Aevum testnet.
/// @dev Prevents misdirected payroll transfers by binding each payee wallet to a unique,
///      case-normalized human-readable handle, a privacy-preserving legal-name commitment
///      hash (zero PII stored on-chain), and an optional ERC-8004 agentId whose live
///      ownership / agentWallet control is re-verified dynamically at query time.
contract PayeeVerificationRegistry is IPayeeVerificationRegistry {
    uint8 public constant STATUS_NOT_REGISTERED = 0;
    uint8 public constant STATUS_EXACT_MATCH = 1;
    uint8 public constant STATUS_HANDLE_MISMATCH = 2;
    uint8 public constant STATUS_LEGAL_NAME_MISMATCH = 3;
    uint8 public constant STATUS_REVOKED = 4;
    uint8 public constant STATUS_ERC8004_DRIFT = 5;

    uint256 public constant MIN_HANDLE_LENGTH = 2;
    uint256 public constant MAX_HANDLE_LENGTH = 64;

    /// @notice Optional live ERC-8004 Identity Registry (on Aevum 44005:
    ///         0x4Aa5cb072f836ed0Bc7fb69E2861F13862B7Ba6b). May be address(0) on bare chains.
    IERC8004IdentityRegistry public immutable erc8004Registry;

    mapping(address payee => PayeeRecord) private _payees;
    mapping(bytes32 handleHash => address owner) public handleOwner;
    mapping(uint256 agentId => address boundPayee) public agentIdPayee;

    uint256 public totalRegisteredPayees;

    event PayeeRegistered(
        address indexed payee,
        bytes32 indexed handleHash,
        bytes32 legalNameHash,
        uint256 indexed erc8004AgentId,
        string displayHandle
    );
    event PayeeRevoked(address indexed payee, bytes32 indexed handleHash);
    event PayeeReactivated(address indexed payee, bytes32 indexed handleHash);
    event HandleReleased(address indexed payee, bytes32 indexed handleHash);

    error InvalidHandle();
    error HandleAlreadyClaimed(bytes32 handleHash, address currentOwner);
    error ZeroLegalNameHash();
    error ERC8004RegistryNotConfigured();
    error InvalidAgentId();
    error NotERC8004AgentController(uint256 agentId, address caller);
    error AgentIdAlreadyBound(uint256 agentId, address currentPayee);
    error NotRegistered();
    error AlreadyRevoked();
    error AlreadyActive();

    constructor(address erc8004Registry_) {
        erc8004Registry = IERC8004IdentityRegistry(erc8004Registry_);
    }

    /// @notice Register or update caller's Confirmation of Payee profile without ERC-8004 binding.
    /// @param handle Unique human-readable handle (2..64 printable non-whitespace ASCII bytes).
    /// @param legalNameHash Privacy-preserving keccak256 commitment of payee's legal name.
    function registerPayee(string calldata handle, bytes32 legalNameHash) external {
        _register(msg.sender, handle, legalNameHash, 0);
    }

    /// @notice Register or update caller's Confirmation of Payee profile bound to a live
    ///         ERC-8004 Identity Registry NFT (`ownerOf(agentId)` or `getAgentWallet(agentId)`).
    /// @param handle Unique human-readable handle (2..64 printable non-whitespace ASCII bytes).
    /// @param legalNameHash Privacy-preserving keccak256 commitment of payee's legal name.
    /// @param agentId ERC-8004 agent NFT tokenId controlled by `msg.sender`.
    function registerPayeeWithERC8004(string calldata handle, bytes32 legalNameHash, uint256 agentId) external {
        if (address(erc8004Registry) == address(0)) revert ERC8004RegistryNotConfigured();
        if (agentId == 0) revert InvalidAgentId();
        if (!_holdsERC8004Identity(msg.sender, agentId)) {
            revert NotERC8004AgentController(agentId, msg.sender);
        }
        address existing = agentIdPayee[agentId];
        if (existing != address(0) && existing != msg.sender) {
            // Allow takeover only if previous bound address lost ERC-8004 ownership/control.
            if (_holdsERC8004Identity(existing, agentId)) {
                revert AgentIdAlreadyBound(agentId, existing);
            }
            _payees[existing].erc8004AgentId = 0;
        }
        _register(msg.sender, handle, legalNameHash, agentId);
    }

    /// @notice Immediately pause caller's CoP profile (for example if a key is suspected compromised).
    /// @dev Keeps the handle reserved so an attacker cannot immediately hijack the handle.
    function revokePayee() external {
        PayeeRecord storage rec = _payees[msg.sender];
        if (rec.handleHash == bytes32(0)) revert NotRegistered();
        if (!rec.active) revert AlreadyRevoked();
        rec.active = false;
        rec.updatedAt = uint64(block.timestamp);
        emit PayeeRevoked(msg.sender, rec.handleHash);
    }

    /// @notice Re-enable a previously revoked CoP profile.
    function reactivatePayee() external {
        PayeeRecord storage rec = _payees[msg.sender];
        if (rec.handleHash == bytes32(0)) revert NotRegistered();
        if (rec.active) revert AlreadyActive();
        if (rec.erc8004AgentId != 0 && !_holdsERC8004Identity(msg.sender, rec.erc8004AgentId)) {
            revert NotERC8004AgentController(rec.erc8004AgentId, msg.sender);
        }
        rec.active = true;
        rec.updatedAt = uint64(block.timestamp);
        emit PayeeReactivated(msg.sender, rec.handleHash);
    }

    /// @notice Permanently surrender caller's handle and clear their CoP registration.
    function releaseHandle() external {
        PayeeRecord storage rec = _payees[msg.sender];
        bytes32 oldHandle = rec.handleHash;
        if (oldHandle == bytes32(0)) revert NotRegistered();
        uint256 oldAgent = rec.erc8004AgentId;
        if (oldAgent != 0 && agentIdPayee[oldAgent] == msg.sender) {
            delete agentIdPayee[oldAgent];
        }
        delete handleOwner[oldHandle];
        delete _payees[msg.sender];
        unchecked {
            totalRegisteredPayees -= 1;
        }
        emit HandleReleased(msg.sender, oldHandle);
    }

    /// @notice Pre-flight Confirmation of Payee check returning structured match status.
    /// @param payee Candidate recipient wallet address.
    /// @param expectedHandleHash Case-normalized keccak256 hash of expected handle (required).
    /// @param expectedLegalNameHash Optional legal name commitment (pass bytes32(0) to match handle only).
    function verifyPayee(address payee, bytes32 expectedHandleHash, bytes32 expectedLegalNameHash)
        public
        view
        returns (bool matched, uint8 statusCode, uint256 erc8004AgentId, string memory displayHandle)
    {
        PayeeRecord storage rec = _payees[payee];
        if (rec.handleHash == bytes32(0)) {
            return (false, STATUS_NOT_REGISTERED, 0, "");
        }
        erc8004AgentId = rec.erc8004AgentId;
        displayHandle = rec.displayHandle;

        if (!rec.active) {
            return (false, STATUS_REVOKED, erc8004AgentId, displayHandle);
        }
        if (erc8004AgentId != 0 && !_holdsERC8004Identity(payee, erc8004AgentId)) {
            return (false, STATUS_ERC8004_DRIFT, erc8004AgentId, displayHandle);
        }
        if (expectedHandleHash == bytes32(0) || rec.handleHash != expectedHandleHash) {
            return (false, STATUS_HANDLE_MISMATCH, erc8004AgentId, displayHandle);
        }
        if (expectedLegalNameHash != bytes32(0) && rec.legalNameHash != expectedLegalNameHash) {
            return (false, STATUS_LEGAL_NAME_MISMATCH, erc8004AgentId, displayHandle);
        }
        return (true, STATUS_EXACT_MATCH, erc8004AgentId, displayHandle);
    }

    /// @notice Boolean shortcut for smart contracts gating transfers on Confirmation of Payee.
    function isVerifiedPayee(address payee, bytes32 expectedHandleHash, bytes32 expectedLegalNameHash)
        external
        view
        returns (bool)
    {
        (bool matched,,,) = verifyPayee(payee, expectedHandleHash, expectedLegalNameHash);
        return matched;
    }

    /// @notice Resolve a human-readable handle to its registered wallet and live status.
    function resolveHandle(string calldata handle)
        external
        view
        returns (address payee, bool active, uint256 erc8004AgentId)
    {
        bytes32 h = hashHandle(handle);
        payee = handleOwner[h];
        if (payee == address(0)) return (address(0), false, 0);
        PayeeRecord storage rec = _payees[payee];
        erc8004AgentId = rec.erc8004AgentId;
        active = rec.active && (erc8004AgentId == 0 || _holdsERC8004Identity(payee, erc8004AgentId));
    }

    /// @notice Inspect any live ERC-8004 Identity Registry agent directly on-chain.
    function inspectERC8004Agent(address candidateWallet, uint256 agentId)
        external
        view
        returns (bool controlledByWallet, address owner, address agentWallet, string memory uri)
    {
        if (address(erc8004Registry) == address(0) || agentId == 0) {
            return (false, address(0), address(0), "");
        }
        try erc8004Registry.ownerOf(agentId) returns (address o) {
            owner = o;
        } catch {
            return (false, address(0), address(0), "");
        }
        try erc8004Registry.getAgentWallet(agentId) returns (address w) {
            agentWallet = w;
        } catch {
            agentWallet = address(0);
        }
        try erc8004Registry.tokenURI(agentId) returns (string memory u) {
            uri = u;
        } catch {
            uri = "";
        }
        controlledByWallet = (candidateWallet != address(0))
            && (candidateWallet == owner || (agentWallet != address(0) && candidateWallet == agentWallet));
    }

    function getPayee(address payee) external view returns (PayeeRecord memory) {
        return _payees[payee];
    }

    /// @notice Case-normalize (ASCII A-Z -> a-z) and validate a handle, returning its keccak256 hash.
    function hashHandle(string calldata handle) public pure returns (bytes32) {
        bytes calldata raw = bytes(handle);
        uint256 len = raw.length;
        if (len < MIN_HANDLE_LENGTH || len > MAX_HANDLE_LENGTH) revert InvalidHandle();
        bytes memory lowered = new bytes(len);
        for (uint256 i = 0; i < len; ++i) {
            bytes1 c = raw[i];
            // Printable non-whitespace ASCII only (0x21 '!' .. 0x7E '~')
            if (c < 0x21 || c > 0x7e) revert InvalidHandle();
            if (c >= 0x41 && c <= 0x5a) {
                lowered[i] = bytes1(uint8(c) + 32);
            } else {
                lowered[i] = c;
            }
        }
        return keccak256(lowered);
    }

    /// @notice Helper to compute privacy-preserving legal-name commitment from canonical string.
    function hashLegalName(string calldata canonicalLegalName) external pure returns (bytes32) {
        if (bytes(canonicalLegalName).length == 0) revert ZeroLegalNameHash();
        return keccak256(bytes(canonicalLegalName));
    }

    function _register(address payee, string calldata handle, bytes32 legalNameHash, uint256 agentId) private {
        if (legalNameHash == bytes32(0)) revert ZeroLegalNameHash();
        bytes32 h = hashHandle(handle);

        address currentHandleOwner = handleOwner[h];
        if (currentHandleOwner != address(0) && currentHandleOwner != payee) {
            revert HandleAlreadyClaimed(h, currentHandleOwner);
        }

        PayeeRecord storage rec = _payees[payee];
        bool isNew = rec.handleHash == bytes32(0);

        if (!isNew && rec.handleHash != h) {
            delete handleOwner[rec.handleHash];
        }
        if (rec.erc8004AgentId != 0 && rec.erc8004AgentId != agentId && agentIdPayee[rec.erc8004AgentId] == payee) {
            delete agentIdPayee[rec.erc8004AgentId];
        }

        handleOwner[h] = payee;
        if (agentId != 0) {
            agentIdPayee[agentId] = payee;
        }

        uint64 nowTs = uint64(block.timestamp);
        if (isNew) {
            rec.registeredAt = nowTs;
            unchecked {
                totalRegisteredPayees += 1;
            }
        }
        rec.handleHash = h;
        rec.legalNameHash = legalNameHash;
        rec.erc8004AgentId = agentId;
        rec.updatedAt = nowTs;
        rec.active = true;
        rec.displayHandle = handle;

        emit PayeeRegistered(payee, h, legalNameHash, agentId, handle);
    }

    function _holdsERC8004Identity(address candidate, uint256 agentId) private view returns (bool) {
        if (address(erc8004Registry) == address(0) || candidate == address(0) || agentId == 0) {
            return false;
        }
        try erc8004Registry.ownerOf(agentId) returns (address owner) {
            if (owner == candidate) return true;
        } catch {
            return false;
        }
        try erc8004Registry.getAgentWallet(agentId) returns (address wallet) {
            if (wallet != address(0) && wallet == candidate) return true;
        } catch {
            // Some ERC-8004 deployments may omit getAgentWallet; ownerOf check already ran.
        }
        return false;
    }
}
