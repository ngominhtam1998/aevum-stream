import {
  createPublicClient,
  defineChain,
  formatUnits,
  http,
  keccak256,
  parseAbi,
  stringToBytes,
  type AbiEvent,
  type Address,
  type Hex,
  type PublicClient,
} from "viem";

/**
 * QDay Aevum Testnet (Chain 44005).
 * Shanghai EVM, HTTPS-only RPC, 1,000-block max eth_getLogs window, legacy tx recommended.
 */
export const aevumTestnet = defineChain({
  id: 44005,
  name: "QDay Aevum Testnet",
  nativeCurrency: { name: "Test QDAY", symbol: "tQDAY", decimals: 18 },
  rpcUrls: {
    default: { http: ["https://rpc-test.qday.info"] },
  },
  blockExplorers: {
    default: { name: "Aevum Explorer", url: "https://explorer-test.qday.info" },
  },
  contracts: {
    multicall3: { address: "0xcA11bde05977b3631167028862bE2a173976CA11" },
  },
  testnet: true,
});

export const AEVUM_RPC = "https://rpc-test.qday.info";
export const AEVUM_EXPLORER = "https://explorer-test.qday.info";
export const AEVUM_FAUCET_WEB = "https://faucet.qday.info/en";
export const AEVUM_DISCORD = "https://discord.gg/bYPhjmrSfK";

/** Live contracts already deployed on QDay Aevum Testnet (44005) */
export const TUSD8_ADDRESS: Address = "0x456569838f1d43009A91ebA4263147Afd7233483";
export const TUSD8_DECIMALS = 6;
export const ERC8004_IDENTITY_REGISTRY: Address = "0x4Aa5cb072f836ed0Bc7fb69E2861F13862B7Ba6b";
export const MAX_LOG_RANGE = 1000n;

export const publicClient = createPublicClient({
  chain: aevumTestnet,
  transport: http(AEVUM_RPC, { retryCount: 2, timeout: 15_000 }),
});

export const erc20Abi = parseAbi([
  "function name() view returns (string)",
  "function symbol() view returns (string)",
  "function decimals() view returns (uint8)",
  "function totalSupply() view returns (uint256)",
  "function balanceOf(address) view returns (uint256)",
  "function allowance(address owner, address spender) view returns (uint256)",
  "function approve(address spender, uint256 amount) returns (bool)",
]);

export const erc8004Abi = parseAbi([
  "function name() view returns (string)",
  "function symbol() view returns (string)",
  "function ownerOf(uint256 agentId) view returns (address)",
  "function tokenURI(uint256 agentId) view returns (string)",
  "function getAgentWallet(uint256 agentId) view returns (address)",
]);

export const payeeRegistryAbi = parseAbi([
  "function erc8004Registry() view returns (address)",
  "function totalRegisteredPayees() view returns (uint256)",
  "function hashHandle(string handle) pure returns (bytes32)",
  "function registerPayee(string handle, bytes32 legalNameHash)",
  "function registerPayeeWithERC8004(string handle, bytes32 legalNameHash, uint256 agentId)",
  "function revokePayee()",
  "function reactivatePayee()",
  "function verifyPayee(address payee, bytes32 expectedHandleHash, bytes32 expectedLegalNameHash) view returns (bool matched, uint8 statusCode, uint256 erc8004AgentId, string displayHandle)",
  "function resolveHandle(string handle) view returns (address payee, bool active, uint256 erc8004AgentId)",
  "function getPayee(address payee) view returns ((bytes32 handleHash, bytes32 legalNameHash, uint256 erc8004AgentId, uint64 registeredAt, uint64 updatedAt, bool active, string displayHandle))",
  "event PayeeRegistered(address indexed payee, bytes32 indexed handleHash, bytes32 legalNameHash, uint256 indexed erc8004AgentId, string displayHandle)",
]);

export const streamVaultAbi = parseAbi([
  "function token() view returns (address)",
  "function payeeRegistry() view returns (address)",
  "function nextStreamId() view returns (uint256)",
  "function streamCount() view returns (uint256)",
  "function totalLiability() view returns (uint256)",
  "function surplus() view returns (uint256)",
  "function paused() view returns (bool)",
  "function nonces(address recipient) view returns (uint256)",
  "function employerSpendCap(address employer) view returns (uint128)",
  "function setSpendCap(uint128 maxPerTxDeposit)",
  "function createStream((address recipient, uint128 deposit, uint64 startTime, uint64 cliffTime, uint64 stopTime, uint32 stepSeconds, bool cancelable, bool requireCopOnWithdraw, bytes32 expectedHandleHash, bytes32 expectedLegalNameHash, bytes32 memoHash) req) returns (uint256)",
  "function withdraw(uint256 streamId, uint128 amount, address to) returns (uint128)",
  "function withdrawWithSignature(uint256 streamId, address to, uint128 amount, uint256 deadline, uint8 v, bytes32 r, bytes32 s) returns (uint128)",
  "function cancelStream(uint256 streamId) returns (uint128 recipientPayout, uint128 employerRefund)",
  "function getStream(uint256 streamId) view returns ((address sender, address recipient, uint128 deposit, uint128 withdrawn, uint128 refunded, uint64 startTime, uint64 cliffTime, uint64 stopTime, uint64 canceledAt, uint32 stepSeconds, bool cancelable, bool canceled, bool requireCopOnWithdraw, uint256 erc8004AgentId, bytes32 payeeHandleHash, bytes32 payeeLegalNameHash, bytes32 memoHash))",
  "function vestedOf(uint256 streamId) view returns (uint128)",
  "function withdrawableOf(uint256 streamId) view returns (uint128)",
  "function remainingOf(uint256 streamId) view returns (uint128)",
  "function getSenderStreams(address sender) view returns (uint256[])",
  "function getRecipientStreams(address recipient) view returns (uint256[])",
  "event StreamCreated(uint256 indexed streamId, address indexed sender, address indexed recipient, uint128 deposit, uint64 startTime, uint64 cliffTime, uint64 stopTime, uint32 stepSeconds, bool cancelable, uint256 erc8004AgentId, bytes32 payeeHandleHash, bytes32 memoHash)",
  "event StreamWithdrawn(uint256 indexed streamId, address indexed recipient, address indexed to, uint128 amount, bool gasless)",
  "event StreamCanceled(uint256 indexed streamId, address indexed sender, address indexed recipient, uint128 recipientPayout, uint128 employerRefund)",
]);

export const COP_STATUS_META: Record<
  number,
  { code: number; label: string; tone: "ok" | "warn" | "err"; detail: string }
> = {
  0: {
    code: 0,
    label: "NOT_REGISTERED",
    tone: "err",
    detail: "Address has no verified Confirmation of Payee registration.",
  },
  1: {
    code: 1,
    label: "EXACT_MATCH",
    tone: "ok",
    detail: "Active payee matches expected handle, legal commitment, and ERC-8004 control.",
  },
  2: {
    code: 2,
    label: "HANDLE_MISMATCH",
    tone: "err",
    detail: "BLOCKED — Wallet is registered under a different handle (wrong address / lookalike).",
  },
  3: {
    code: 3,
    label: "LEGAL_NAME_MISMATCH",
    tone: "err",
    detail: "BLOCKED — Handle matches, but legal-name commitment hash does not match.",
  },
  4: {
    code: 4,
    label: "REVOKED",
    tone: "warn",
    detail: "BLOCKED — Payee self-revoked their Confirmation of Payee profile.",
  },
  5: {
    code: 5,
    label: "ERC8004_DRIFT",
    tone: "warn",
    detail: "BLOCKED — Linked ERC-8004 agent NFT ownership or agentWallet moved away from this address.",
  },
};

/** Exact mirror of PayeeVerificationRegistry.hashHandle(string) */
export function normalizeAndHashHandle(handle: string): { valid: boolean; normalized: string; hash: Hex | null; error?: string } {
  if (handle.length < 2 || handle.length > 64) {
    return { valid: false, normalized: "", hash: null, error: "Handle must be 2–64 printable ASCII characters." };
  }
  for (let i = 0; i < handle.length; i++) {
    const code = handle.charCodeAt(i);
    if (code < 0x21 || code > 0x7e) {
      return { valid: false, normalized: "", hash: null, error: "No spaces or non-ASCII characters allowed." };
    }
  }
  const normalized = handle.toLowerCase();
  return { valid: true, normalized, hash: keccak256(stringToBytes(normalized)) };
}

export function hashLegalName(legalName: string): Hex {
  const trimmed = legalName.trim();
  if (!trimmed) return "0x0000000000000000000000000000000000000000000000000000000000000000";
  return keccak256(stringToBytes(trimmed));
}

export function formatTusd8(raw: bigint, decimalsToShow = 6): string {
  const s = formatUnits(raw, TUSD8_DECIMALS);
  const [whole, frac = ""] = s.split(".");
  const formattedWhole = Number(whole).toLocaleString("en-US");
  if (decimalsToShow === 0) return formattedWhole;
  return `${formattedWhole}.${frac.padEnd(decimalsToShow, "0").slice(0, decimalsToShow)}`;
}

export function shortAddr(addr: string): string {
  if (!addr || addr.length < 12) return addr;
  return `${addr.slice(0, 6)}…${addr.slice(-4)}`;
}

export function explorerTx(hash: string): string {
  return `${AEVUM_EXPLORER}/tx/${hash}`;
}

export function explorerAddr(addr: string): string {
  return `${AEVUM_EXPLORER}/address/${addr}`;
}

/**
 * Chunked eth_getLogs strictly <= 1,000 blocks per RPC call (QDay Aevum RPC rule).
 */
export async function getLogsChunked<E extends AbiEvent>(
  client: PublicClient,
  params: { address: Address; event: E; fromBlock: bigint; toBlock?: bigint }
) {
  const end = params.toBlock ?? (await client.getBlockNumber());
  const results: unknown[] = [];
  for (let start = params.fromBlock; start <= end; start += MAX_LOG_RANGE) {
    const stop = start + MAX_LOG_RANGE - 1n > end ? end : start + MAX_LOG_RANGE - 1n;
    const chunk = await client.getLogs({
      address: params.address,
      event: params.event,
      fromBlock: start,
      toBlock: stop,
    });
    results.push(...chunk);
  }
  return results;
}

export interface LiveERC8004Agent {
  agentId: number;
  owner: Address;
  agentWallet: Address;
  name: string;
  description: string;
  legalName: string;
  role: string;
  taxId: string;
  settlementToken: string;
  rawUri: string;
}

export async function fetchLiveERC8004Agents(maxCount = 8): Promise<LiveERC8004Agent[]> {
  const out: LiveERC8004Agent[] = [];
  for (let i = 1; i <= maxCount; i++) {
    try {
      const id = BigInt(i);
      const [owner, agentWallet, uri] = await Promise.all([
        publicClient.readContract({
          address: ERC8004_IDENTITY_REGISTRY,
          abi: erc8004Abi,
          functionName: "ownerOf",
          args: [id],
        }),
        publicClient
          .readContract({
            address: ERC8004_IDENTITY_REGISTRY,
            abi: erc8004Abi,
            functionName: "getAgentWallet",
            args: [id],
          })
          .catch(() => "0x0000000000000000000000000000000000000000" as Address),
        publicClient.readContract({
          address: ERC8004_IDENTITY_REGISTRY,
          abi: erc8004Abi,
          functionName: "tokenURI",
          args: [id],
        }),
      ]);

      let name = `Agent #${i}`;
      let description = "";
      let legalName = "";
      let role = "agent";
      let taxId = "";
      let settlementToken = "tUSD8";

      if (uri.startsWith("data:application/json;base64,")) {
        const jsonStr = atob(uri.slice("data:application/json;base64,".length));
        const parsed = JSON.parse(jsonStr);
        name = parsed.name ?? name;
        description = parsed.description ?? "";
        legalName = parsed.quiry?.legalName ?? parsed.name ?? "";
        role = parsed.quiry?.role ?? "agent";
        taxId = parsed.quiry?.taxId ?? "";
        settlementToken = parsed.quiry?.settlementToken ?? "tUSD8";
      }

      out.push({
        agentId: i,
        owner,
        agentWallet,
        name,
        description,
        legalName,
        role,
        taxId,
        settlementToken,
        rawUri: uri,
      });
    } catch {
      break;
    }
  }
  return out;
}
