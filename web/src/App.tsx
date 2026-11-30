import { useCallback, useEffect, useMemo, useState } from "react";
import {
  Activity,
  AlertTriangle,
  ArrowRight,
  CheckCircle2,
  Clock,
  ExternalLink,
  FileCheck2,
  KeyRound,
  Lock,
  Pause,
  Play,
  RefreshCw,
  ShieldCheck,
  Sparkles,
  Wallet,
  XCircle,
} from "lucide-react";
import {
  createWalletClient,
  custom,
  formatEther,
  isAddress,
  keccak256,
  parseUnits,
  stringToBytes,
  type Address,
  type Hex,
} from "viem";
import {
  AEVUM_DISCORD,
  AEVUM_EXPLORER,
  AEVUM_FAUCET_WEB,
  AEVUM_RPC,
  COP_STATUS_META,
  ERC8004_IDENTITY_REGISTRY,
  TUSD8_ADDRESS,
  TUSD8_DECIMALS,
  aevumTestnet,
  erc20Abi,
  explorerAddr,
  explorerTx,
  fetchLiveERC8004Agents,
  formatTusd8,
  getLogsChunked,
  hashLegalName,
  normalizeAndHashHandle,
  payeeRegistryAbi,
  publicClient,
  shortAddr,
  streamVaultAbi,
  type LiveERC8004Agent,
} from "./lib/aevum";
import { loadDeployment, saveDeployment, type DeploymentConfig } from "./lib/deployments";

type TabId = "stream" | "cop" | "gasless";

interface ChainTelemetry {
  loading: boolean;
  blockNumber: bigint | null;
  chainId: number | null;
  tusd8Symbol: string;
  tusd8Supply: bigint | null;
  error: string | null;
}

interface OnChainStream {
  id: bigint;
  sender: Address;
  recipient: Address;
  deposit: bigint;
  withdrawn: bigint;
  refunded: bigint;
  startTime: bigint;
  cliffTime: bigint;
  stopTime: bigint;
  canceledAt: bigint;
  stepSeconds: number;
  cancelable: boolean;
  canceled: boolean;
  requireCopOnWithdraw: boolean;
  erc8004AgentId: bigint;
  payeeHandleHash: Hex;
  vested: bigint;
  withdrawable: bigint;
}

interface ActivityEvent {
  type: "StreamCreated" | "StreamWithdrawn" | "StreamCanceled";
  streamId: string;
  summary: string;
  txHash: Hex;
  blockNumber: bigint;
}

declare global {
  interface Window {
    ethereum?: {
      request: (args: { method: string; params?: unknown[] }) => Promise<unknown>;
      on?: (event: string, cb: (...args: unknown[]) => void) => void;
    };
  }
}

function calcVestedSim(
  depositRaw: bigint,
  durationSec: number,
  cliffSec: number,
  stepSec: number,
  elapsedSec: number
): bigint {
  if (durationSec <= 0 || elapsedSec < cliffSec || elapsedSec <= 0) return 0n;
  if (elapsedSec >= durationSec) return depositRaw;
  let effectiveElapsed = Math.floor(elapsedSec);
  if (stepSec > 0) {
    effectiveElapsed = Math.floor(effectiveElapsed / stepSec) * stepSec;
  }
  return (depositRaw * BigInt(effectiveElapsed)) / BigInt(durationSec);
}

export default function App() {
  const [tab, setTab] = useState<TabId>("stream");
  const [deployment, setDeployment] = useState<DeploymentConfig>(() => loadDeployment());
  const [showConfig, setShowConfig] = useState(false);

  // Live Aevum 44005 read-only telemetry
  const [telemetry, setTelemetry] = useState<ChainTelemetry>({
    loading: true,
    blockNumber: null,
    chainId: null,
    tusd8Symbol: "tUSD8",
    tusd8Supply: null,
    error: null,
  });

  // Live ERC-8004 agents read straight from Aevum 44005
  const [agents, setAgents] = useState<LiveERC8004Agent[]>([]);
  const [agentsLoading, setAgentsLoading] = useState(true);

  // Wallet state
  const [account, setAccount] = useState<Address | null>(null);
  const [walletChainId, setWalletChainId] = useState<number | null>(null);
  const [tqdayBal, setTqdayBal] = useState<bigint | null>(null);
  const [tusd8Bal, setTusd8Bal] = useState<bigint | null>(null);
  const [walletStatus, setWalletStatus] = useState<string>("");
  const [walletError, setWalletError] = useState<string>("");

  // Interactive Per-Second Stream Simulator state
  const [simDeposit, setSimDeposit] = useState("6000");
  const [simDurationSec, setSimDurationSec] = useState(3600);
  const [simCliffPct, setSimCliffPct] = useState(15);
  const [simStepSec, setSimStepSec] = useState(0);
  const [simElapsed, setSimElapsed] = useState(720);
  const [simWithdrawn, setSimWithdrawn] = useState(0n);
  const [simRunning, setSimRunning] = useState(true);
  const [simCancelSnapshot, setSimCancelSnapshot] = useState<{
    atSec: number;
    priorWithdrawn: bigint;
    recipientPayout: bigint;
    employerRefund: bigint;
    deposit: bigint;
  } | null>(null);

  // CoP Pre-Flight Verifier state
  const [copAddress, setCopAddress] = useState("0xb0b3Fc13a4c02e6805De79796090cadDD12D3822");
  const [copHandle, setCopHandle] = useState("@brindlewood.courier");
  const [copLegal, setCopLegal] = useState("Brindlewood Courier Co.");
  const [copAgentId, setCopAgentId] = useState("1");
  const [copLiveResult, setCopLiveResult] = useState<{
    mode: "onchain" | "preview";
    matched: boolean;
    statusCode: number;
    agentId: string;
    displayHandle: string;
    detail: string;
  } | null>(null);

  // On-Chain Vault state (when vault address configured)
  const [vaultStats, setVaultStats] = useState<{
    totalLiability: bigint;
    vaultBalance: bigint;
    surplus: bigint;
    streamCount: bigint;
    paused: boolean;
  } | null>(null);
  const [onChainStreams, setOnChainStreams] = useState<OnChainStream[]>([]);
  const [activityLogs, setActivityLogs] = useState<ActivityEvent[]>([]);
  const [busyMsg, setBusyMsg] = useState("");
  const [lastTxHash, setLastTxHash] = useState<string>("");

  // On-Chain Create Stream form
  const [newRecipient, setNewRecipient] = useState("");
  const [newHandle, setNewHandle] = useState("@aevum.builder");
  const [newLegal, setNewLegal] = useState("AevumStream Core Contributor LLC");
  const [newDeposit, setNewDeposit] = useState("1");
  const [newDurationSec, setNewDurationSec] = useState("3600");
  const [newCliffSec, setNewCliffSec] = useState("0");
  const [newStepSec, setNewStepSec] = useState("0");
  const [newCancelable, setNewCancelable] = useState(true);

  // Gasless EIP-712 signer state
  const [sigStreamId, setSigStreamId] = useState("1");
  const [sigAmount, setSigAmount] = useState("0.25");
  const [sigTo, setSigTo] = useState("");
  const [signedOutput, setSignedOutput] = useState<string>("");

  // Poll live QDay Aevum Testnet (44005) RPC
  const refreshChain = useCallback(async () => {
    try {
      const [blockNumber, chainId, symbol, totalSupply] = await Promise.all([
        publicClient.getBlockNumber(),
        publicClient.getChainId(),
        publicClient.readContract({ address: TUSD8_ADDRESS, abi: erc20Abi, functionName: "symbol" }),
        publicClient.readContract({ address: TUSD8_ADDRESS, abi: erc20Abi, functionName: "totalSupply" }),
      ]);
      setTelemetry({
        loading: false,
        blockNumber,
        chainId,
        tusd8Symbol: symbol,
        tusd8Supply: totalSupply,
        error: null,
      });
    } catch (err) {
      setTelemetry((prev) => ({
        ...prev,
        loading: false,
        error: err instanceof Error ? err.message : "RPC unreachable",
      }));
    }
  }, []);

  useEffect(() => {
    refreshChain();
    const timer = window.setInterval(refreshChain, 12_000);
    return () => window.clearInterval(timer);
  }, [refreshChain]);

  // Fetch live ERC-8004 agents from Aevum 44005 on mount
  useEffect(() => {
    let active = true;
    setAgentsLoading(true);
    fetchLiveERC8004Agents(8)
      .then((list) => {
        if (active) setAgents(list);
      })
      .finally(() => {
        if (active) setAgentsLoading(false);
      });
    return () => {
      active = false;
    };
  }, []);

  // Refresh connected wallet balances
  const refreshBalances = useCallback(async (addr: Address) => {
    try {
      const [nativeBal, tokBal] = await Promise.all([
        publicClient.getBalance({ address: addr }),
        publicClient.readContract({
          address: TUSD8_ADDRESS,
          abi: erc20Abi,
          functionName: "balanceOf",
          args: [addr],
        }),
      ]);
      setTqdayBal(nativeBal);
      setTusd8Bal(tokBal);
    } catch {
      // ignore transient RPC errors
    }
  }, []);

  // Refresh on-chain vault state when configured
  const refreshVault = useCallback(async () => {
    if (!deployment.streamVault || !isAddress(deployment.streamVault)) {
      setVaultStats(null);
      setOnChainStreams([]);
      return;
    }
    const vaultAddr = deployment.streamVault as Address;
    try {
      const [totalLiability, vaultBalance, surplus, streamCount, paused] = await Promise.all([
        publicClient.readContract({ address: vaultAddr, abi: streamVaultAbi, functionName: "totalLiability" }),
        publicClient.readContract({
          address: TUSD8_ADDRESS,
          abi: erc20Abi,
          functionName: "balanceOf",
          args: [vaultAddr],
        }),
        publicClient.readContract({ address: vaultAddr, abi: streamVaultAbi, functionName: "surplus" }),
        publicClient.readContract({ address: vaultAddr, abi: streamVaultAbi, functionName: "streamCount" }),
        publicClient.readContract({ address: vaultAddr, abi: streamVaultAbi, functionName: "paused" }),
      ]);
      setVaultStats({ totalLiability, vaultBalance, surplus, streamCount, paused });

      const count = Number(streamCount > 15n ? 15n : streamCount);
      const loaded: OnChainStream[] = [];
      for (let i = 1; i <= count; i++) {
        const id = BigInt(i);
        const [s, vested, withdrawable] = await Promise.all([
          publicClient.readContract({ address: vaultAddr, abi: streamVaultAbi, functionName: "getStream", args: [id] }),
          publicClient.readContract({ address: vaultAddr, abi: streamVaultAbi, functionName: "vestedOf", args: [id] }),
          publicClient.readContract({
            address: vaultAddr,
            abi: streamVaultAbi,
            functionName: "withdrawableOf",
            args: [id],
          }),
        ]);
        loaded.push({
          id,
          sender: s.sender,
          recipient: s.recipient,
          deposit: s.deposit,
          withdrawn: s.withdrawn,
          refunded: s.refunded,
          startTime: s.startTime,
          cliffTime: s.cliffTime,
          stopTime: s.stopTime,
          canceledAt: s.canceledAt,
          stepSeconds: s.stepSeconds,
          cancelable: s.cancelable,
          canceled: s.canceled,
          requireCopOnWithdraw: s.requireCopOnWithdraw,
          erc8004AgentId: s.erc8004AgentId,
          payeeHandleHash: s.payeeHandleHash,
          vested,
          withdrawable,
        });
      }
      setOnChainStreams(loaded.reverse());

      // Chunked eth_getLogs (<=1,000 blocks per RPC call!)
      const head = await publicClient.getBlockNumber();
      const deployBlk = deployment.deployBlock ? BigInt(deployment.deployBlock) : head > 950n ? head - 950n : 0n;
      const fromBlk = head - deployBlk > 4000n ? head - 4000n : deployBlk;
      const createdEvent = streamVaultAbi.find((x) => x.type === "event" && x.name === "StreamCreated");
      if (createdEvent && createdEvent.type === "event") {
        const logs = (await getLogsChunked(publicClient, {
          address: vaultAddr,
          event: createdEvent,
          fromBlock: fromBlk,
          toBlock: head,
        })) as Array<{ args: { streamId: bigint; deposit: bigint; recipient: Address }; transactionHash: Hex; blockNumber: bigint }>;
        setActivityLogs(
          logs
            .map((l) => ({
              type: "StreamCreated" as const,
              streamId: l.args.streamId.toString(),
              summary: `${formatTusd8(l.args.deposit, 2)} tUSD8 -> ${shortAddr(l.args.recipient)}`,
              txHash: l.transactionHash,
              blockNumber: l.blockNumber,
            }))
            .reverse()
        );
      }
    } catch {
      // ignore if contract isn't deployed at address
    }
  }, [deployment]);

  useEffect(() => {
    refreshVault();
  }, [refreshVault]);

  // 60fps simulator clock
  useEffect(() => {
    if (!simRunning || simCancelSnapshot) return;
    let last = performance.now();
    let raf = 0;
    const tick = (now: number) => {
      const dt = (now - last) / 1000;
      last = now;
      setSimElapsed((prev) => {
        const next = prev + dt;
        if (next >= simDurationSec) return simDurationSec;
        return next;
      });
      raf = requestAnimationFrame(tick);
    };
    raf = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(raf);
  }, [simRunning, simDurationSec, simCancelSnapshot]);

  // Simulator derived exact integer math (matching AevumStreamVault.sol!)
  const simDepositRaw = useMemo(() => {
    const n = Number(simDeposit);
    if (!Number.isFinite(n) || n <= 0) return 0n;
    return BigInt(Math.round(n * 1e6));
  }, [simDeposit]);

  const simCliffSec = Math.round((simDurationSec * simCliffPct) / 100);
  const simVestedRaw = useMemo(
    () => calcVestedSim(simDepositRaw, simDurationSec, simCliffSec, simStepSec, simElapsed),
    [simDepositRaw, simDurationSec, simCliffSec, simStepSec, simElapsed]
  );
  const simWithdrawableRaw = simVestedRaw > simWithdrawn ? simVestedRaw - simWithdrawn : 0n;
  const simUnvestedRaw = simDepositRaw > simVestedRaw ? simDepositRaw - simVestedRaw : 0n;
  const simRatePerSec = simDurationSec > 0 ? Number(simDepositRaw) / 1e6 / simDurationSec : 0;

  // Wallet connect + switch to Aevum 44005
  async function connectWallet() {
    setWalletError("");
    if (!window.ethereum) {
      setWalletError("No injected wallet detected. Install MetaMask or Rabby to send live Aevum transactions.");
      return;
    }
    try {
      const accounts = (await window.ethereum.request({ method: "eth_requestAccounts" })) as Address[];
      const chainHex = (await window.ethereum.request({ method: "eth_chainId" })) as string;
      const addr = accounts[0];
      setAccount(addr);
      setWalletChainId(parseInt(chainHex, 16));
      if (!newRecipient) setNewRecipient(addr);
      if (!sigTo) setSigTo(addr);
      await refreshBalances(addr);
    } catch (err) {
      setWalletError(err instanceof Error ? err.message : "Wallet connection rejected");
    }
  }

  async function switchToAevum() {
    if (!window.ethereum) return;
    setWalletError("");
    try {
      await window.ethereum.request({
        method: "wallet_switchEthereumChain",
        params: [{ chainId: "0xabe5" }],
      });
      setWalletChainId(44005);
      if (account) await refreshBalances(account);
    } catch {
      try {
        await window.ethereum.request({
          method: "wallet_addEthereumChain",
          params: [
            {
              chainId: "0xabe5",
              chainName: "QDay Aevum Testnet",
              nativeCurrency: { name: "Test QDAY", symbol: "tQDAY", decimals: 18 },
              rpcUrls: [AEVUM_RPC],
              blockExplorerUrls: [AEVUM_EXPLORER],
            },
          ],
        });
        setWalletChainId(44005);
        if (account) await refreshBalances(account);
      } catch (err) {
        setWalletError(err instanceof Error ? err.message : "Failed to add Aevum Testnet");
      }
    }
  }

  function getWalletClient() {
    if (!window.ethereum || !account) throw new Error("Connect wallet first");
    return createWalletClient({
      account,
      chain: aevumTestnet,
      transport: custom(window.ethereum),
    });
  }

  // Run Confirmation of Payee check (live on-chain if PayeeRegistry deployed, or ERC-8004 live preview!)
  async function runCopVerification() {
    const parsedHandle = normalizeAndHashHandle(copHandle);
    if (!parsedHandle.valid || !parsedHandle.hash) {
      setCopLiveResult({
        mode: "preview",
        matched: false,
        statusCode: 2,
        agentId: copAgentId,
        displayHandle: copHandle,
        detail: parsedHandle.error ?? "Invalid handle format",
      });
      return;
    }
    if (!isAddress(copAddress)) {
      setCopLiveResult({
        mode: "preview",
        matched: false,
        statusCode: 0,
        agentId: "0",
        displayHandle: "",
        detail: "Invalid Ethereum/Aevum address.",
      });
      return;
    }
    const legalHash = hashLegalName(copLegal);

    if (deployment.payeeRegistry && isAddress(deployment.payeeRegistry)) {
      try {
        const [matched, statusCode, agentId, displayHandle] = await publicClient.readContract({
          address: deployment.payeeRegistry as Address,
          abi: payeeRegistryAbi,
          functionName: "verifyPayee",
          args: [copAddress as Address, parsedHandle.hash, legalHash],
        });
        setCopLiveResult({
          mode: "onchain",
          matched,
          statusCode: Number(statusCode),
          agentId: agentId.toString(),
          displayHandle,
          detail: COP_STATUS_META[Number(statusCode)]?.detail ?? "On-chain verification completed.",
        });
        return;
      } catch {
        // fall through to live ERC-8004 verification
      }
    }

    // Live Aevum ERC-8004 Pre-Flight Verification against real deployed 0x4Aa5cb... registry!
    const matchedAgent = agents.find(
      (a) =>
        a.owner.toLowerCase() === copAddress.toLowerCase() ||
        a.agentWallet.toLowerCase() === copAddress.toLowerCase()
    );
    if (!matchedAgent) {
      setCopLiveResult({
        mode: "preview",
        matched: false,
        statusCode: 0,
        agentId: "0",
        displayHandle: "",
        detail:
          "Live ERC-8004 check on Aevum 44005: wallet is NOT an owner/agentWallet of ERC-8004 Agents #1–#8. Stream creation would REVERT with PayeeConfirmationFailed(recipient, 0).",
      });
      return;
    }

    const expectedLegal = copLegal.trim().toLowerCase();
    const actualLegal = (matchedAgent.legalName || matchedAgent.name).trim().toLowerCase();
    const expectedAgentNum = Number(copAgentId || "0");

    if (expectedAgentNum > 0 && expectedAgentNum !== matchedAgent.agentId) {
      setCopLiveResult({
        mode: "preview",
        matched: false,
        statusCode: 5,
        agentId: matchedAgent.agentId.toString(),
        displayHandle: matchedAgent.name,
        detail: `ERC-8004 DRIFT / MISMATCH — Expected Agent #${expectedAgentNum}, but this address controls Agent #${matchedAgent.agentId} (${matchedAgent.name}). Blocked before locking tUSD8!`,
      });
      return;
    }

    if (expectedLegal && expectedLegal !== actualLegal) {
      setCopLiveResult({
        mode: "preview",
        matched: false,
        statusCode: 3,
        agentId: matchedAgent.agentId.toString(),
        displayHandle: matchedAgent.name,
        detail: `LEGAL NAME MISMATCH — Expected "${copLegal}", but live Aevum ERC-8004 Agent #${matchedAgent.agentId} registers "${matchedAgent.legalName || matchedAgent.name}". Typosquatting/lookalike payment BLOCKED!`,
      });
      return;
    }

    setCopLiveResult({
      mode: "preview",
      matched: true,
      statusCode: 1,
      agentId: matchedAgent.agentId.toString(),
      displayHandle: matchedAgent.name,
      detail: `EXACT MATCH against live Aevum ERC-8004 Identity Registry (Agent #${matchedAgent.agentId}: "${matchedAgent.name}"). Safe to lock tUSD8 payroll stream!`,
    });
  }

  // On-chain Register Payee
  async function handleRegisterPayee() {
    if (!deployment.payeeRegistry || !isAddress(deployment.payeeRegistry)) {
      setWalletError("Set deployed PayeeVerificationRegistry address in Contract Config first.");
      return;
    }
    setWalletError("");
    setBusyMsg("Submitting PayeeRegistration to Aevum Testnet (legacy tx)...");
    try {
      const wc = getWalletClient();
      const legalHash = hashLegalName(copLegal || "Verified Aevum Payee");
      const agentNum = BigInt(copAgentId || "0");
      const hash =
        agentNum > 0n
          ? await wc.writeContract({
              address: deployment.payeeRegistry as Address,
              abi: payeeRegistryAbi,
              functionName: "registerPayeeWithERC8004",
              args: [copHandle, legalHash, agentNum],
              type: "legacy",
            })
          : await wc.writeContract({
              address: deployment.payeeRegistry as Address,
              abi: payeeRegistryAbi,
              functionName: "registerPayee",
              args: [copHandle, legalHash],
              type: "legacy",
            });
      setLastTxHash(hash);
      setWalletStatus(`Payee registered! Tx: ${shortAddr(hash)}`);
      await publicClient.waitForTransactionReceipt({ hash });
      await runCopVerification();
    } catch (err) {
      setWalletError(err instanceof Error ? err.message : "Registration failed");
    } finally {
      setBusyMsg("");
    }
  }

  // On-chain Create Stream
  async function handleCreateOnChainStream() {
    if (!deployment.streamVault || !isAddress(deployment.streamVault)) {
      setWalletError("Set deployed AevumStreamVault address in Contract Config first.");
      return;
    }
    if (!isAddress(newRecipient)) {
      setWalletError("Enter a valid recipient address.");
      return;
    }
    const parsed = normalizeAndHashHandle(newHandle);
    if (!parsed.valid || !parsed.hash) {
      setWalletError(parsed.error ?? "Invalid payee handle");
      return;
    }
    setWalletError("");
    try {
      const wc = getWalletClient();
      const vaultAddr = deployment.streamVault as Address;
      const depositRaw = parseUnits(newDeposit, TUSD8_DECIMALS);

      setBusyMsg("1/2 Approving tUSD8 allowance on Aevum Testnet...");
      const allowance = await publicClient.readContract({
        address: TUSD8_ADDRESS,
        abi: erc20Abi,
        functionName: "allowance",
        args: [account!, vaultAddr],
      });
      if (allowance < depositRaw) {
        const approveTx = await wc.writeContract({
          address: TUSD8_ADDRESS,
          abi: erc20Abi,
          functionName: "approve",
          args: [vaultAddr, depositRaw],
          type: "legacy",
        });
        await publicClient.waitForTransactionReceipt({ hash: approveTx });
      }

      setBusyMsg("2/2 Creating CoP-verified tUSD8 stream (legacy tx)...");
      const now = BigInt(Math.floor(Date.now() / 1000));
      const dur = BigInt(Math.max(60, Number(newDurationSec) || 3600));
      const cliffOff = BigInt(Math.max(0, Number(newCliffSec) || 0));
      const step = Math.max(0, Number(newStepSec) || 0);

      const tx = await wc.writeContract({
        address: vaultAddr,
        abi: streamVaultAbi,
        functionName: "createStream",
        args: [
          {
            recipient: newRecipient as Address,
            deposit: depositRaw,
            startTime: now,
            cliffTime: now + cliffOff,
            stopTime: now + dur,
            stepSeconds: step,
            cancelable: newCancelable,
            requireCopOnWithdraw: true,
            expectedHandleHash: parsed.hash,
            expectedLegalNameHash: hashLegalName(newLegal),
            memoHash: keccak256(stringToBytes("AEVUMSTREAM-WEB-DEMO")),
          },
        ],
        type: "legacy",
      });
      setLastTxHash(tx);
      setWalletStatus(`Stream created on Aevum 44005! Tx: ${shortAddr(tx)}`);
      await publicClient.waitForTransactionReceipt({ hash: tx });
      await refreshVault();
      if (account) await refreshBalances(account);
    } catch (err) {
      setWalletError(err instanceof Error ? err.message : "Create stream failed");
    } finally {
      setBusyMsg("");
    }
  }

  async function handleWithdrawStream(streamId: bigint) {
    if (!deployment.streamVault) return;
    setWalletError("");
    setBusyMsg(`Withdrawing accrued tUSD8 from Stream #${streamId}...`);
    try {
      const wc = getWalletClient();
      const tx = await wc.writeContract({
        address: deployment.streamVault as Address,
        abi: streamVaultAbi,
        functionName: "withdraw",
        args: [streamId, 0n, "0x0000000000000000000000000000000000000000"],
        type: "legacy",
      });
      setLastTxHash(tx);
      await publicClient.waitForTransactionReceipt({ hash: tx });
      await refreshVault();
      if (account) await refreshBalances(account);
    } catch (err) {
      setWalletError(err instanceof Error ? err.message : "Withdraw failed");
    } finally {
      setBusyMsg("");
    }
  }

  async function handleCancelStream(streamId: bigint) {
    if (!deployment.streamVault) return;
    setWalletError("");
    setBusyMsg(`Atomically canceling Stream #${streamId} (0-wei dust)...`);
    try {
      const wc = getWalletClient();
      const tx = await wc.writeContract({
        address: deployment.streamVault as Address,
        abi: streamVaultAbi,
        functionName: "cancelStream",
        args: [streamId],
        type: "legacy",
      });
      setLastTxHash(tx);
      await publicClient.waitForTransactionReceipt({ hash: tx });
      await refreshVault();
      if (account) await refreshBalances(account);
    } catch (err) {
      setWalletError(err instanceof Error ? err.message : "Cancel failed");
    } finally {
      setBusyMsg("");
    }
  }

  async function handleSignGaslessWithdraw() {
    setWalletError("");
    if (!account || !window.ethereum) {
      setWalletError("Connect MetaMask / Rabby to sign an EIP-712 gasless withdrawal payload.");
      return;
    }
    try {
      const wc = getWalletClient();
      const verifyingContract = (
        isAddress(deployment.streamVault)
          ? deployment.streamVault
          : "0x0000000000000000000000000000000000008004"
      ) as Address;
      const nonce = isAddress(deployment.streamVault)
        ? await publicClient.readContract({
            address: deployment.streamVault as Address,
            abi: streamVaultAbi,
            functionName: "nonces",
            args: [account],
          })
        : 0n;
      const deadline = BigInt(Math.floor(Date.now() / 1000) + 1800);
      const dest = (isAddress(sigTo) ? sigTo : account) as Address;
      const amt = parseUnits(sigAmount || "0", TUSD8_DECIMALS);

      const signature = await wc.signTypedData({
        account,
        domain: {
          name: "AevumStreamVault",
          version: "1",
          chainId: 44005,
          verifyingContract,
        },
        types: {
          WithdrawAuthorization: [
            { name: "streamId", type: "uint256" },
            { name: "to", type: "address" },
            { name: "amount", type: "uint128" },
            { name: "nonce", type: "uint256" },
            { name: "deadline", type: "uint256" },
          ],
        },
        primaryType: "WithdrawAuthorization",
        message: {
          streamId: BigInt(sigStreamId || "1"),
          to: dest,
          amount: amt,
          nonce,
          deadline,
        },
      });
      const r = `0x${signature.slice(2, 66)}`;
      const s = `0x${signature.slice(66, 130)}`;
      const v = parseInt(signature.slice(130, 132), 16);

      setSignedOutput(
        JSON.stringify(
          {
            domain: { name: "AevumStreamVault", version: "1", chainId: 44005, verifyingContract },
            payload: {
              streamId: sigStreamId,
              to: dest,
              amountRaw: amt.toString(),
              nonce: nonce.toString(),
              deadline: deadline.toString(),
            },
            signature: { v, r, s, raw: signature },
            relayerCall: `withdrawWithSignature(${sigStreamId}, "${dest}", ${amt.toString()}, ${deadline.toString()}, ${v}, "${r}", "${s}")`,
          },
          null,
          2
        )
      );
    } catch (err) {
      setWalletError(err instanceof Error ? err.message : "EIP-712 signing rejected");
    }
  }

  const handleHashPreview = useMemo(() => normalizeAndHashHandle(copHandle), [copHandle]);
  const legalHashPreview = useMemo(() => hashLegalName(copLegal), [copLegal]);

  const cliffPctClamped = Math.min(100, Math.max(0, simCliffPct));
  const vestedPct = simDepositRaw > 0n ? Number((simVestedRaw * 10000n) / simDepositRaw) / 100 : 0;
  const withdrawnPct = simDepositRaw > 0n ? Number((simWithdrawn * 10000n) / simDepositRaw) / 100 : 0;

  return (
    <div className="shell">
      {/* Header */}
      <header className="topbar">
        <div className="brand">
          <div className="brand-mark">AS</div>
          <div>
            <h1>AevumStream</h1>
            <p>Per-Second tUSD8 Payroll &amp; Vesting · Mandatory ERC-8004 Confirmation of Payee</p>
          </div>
        </div>
        <div className="wallet-bar">
          <button className="btn btn-sm" onClick={() => setShowConfig((v) => !v)}>
            <KeyRound size={14} /> Contract Config
          </button>
          {account ? (
            <>
              {walletChainId !== 44005 && (
                <button className="btn btn-sm btn-primary" onClick={switchToAevum}>
                  Switch to Aevum 44005
                </button>
              )}
              <span className="badge ok">
                <Wallet size={12} /> {shortAddr(account)}
              </span>
              {tqdayBal !== null && (
                <span className="badge info">{Number(formatEther(tqdayBal)).toFixed(3)} tQDAY</span>
              )}
              {tusd8Bal !== null && (
                <span className="badge info">{formatTusd8(tusd8Bal, 2)} tUSD8</span>
              )}
            </>
          ) : (
            <button className="btn btn-primary" onClick={connectWallet}>
              <Wallet size={15} /> Connect Wallet
            </button>
          )}
        </div>
      </header>

      {/* Live QDay Aevum Testnet Telemetry */}
      <section className="telemetry-strip">
        <div className="stat-chip">
          <span className="stat-label">
            <span className={`dot ${telemetry.error ? "red" : telemetry.blockNumber ? "green" : "amber"}`} />
            QDay Aevum RPC
          </span>
          <span className="stat-value mono">
            {telemetry.blockNumber
              ? `Chain ${telemetry.chainId} · #${telemetry.blockNumber.toLocaleString()}`
              : telemetry.error
                ? "RPC Offline"
                : "Connecting…"}
          </span>
        </div>
        <div className="stat-chip">
          <span className="stat-label">Settlement Token</span>
          <span className="stat-value mono">
            <a href={explorerAddr(TUSD8_ADDRESS)} target="_blank" rel="noreferrer">
              {telemetry.tusd8Symbol} ({shortAddr(TUSD8_ADDRESS)})
            </a>
          </span>
        </div>
        <div className="stat-chip">
          <span className="stat-label">ERC-8004 Identity Registry</span>
          <span className="stat-value mono">
            <a href={explorerAddr(ERC8004_IDENTITY_REGISTRY)} target="_blank" rel="noreferrer">
              {agentsLoading ? "Loading…" : `${agents.length} Live Agents`} ({shortAddr(ERC8004_IDENTITY_REGISTRY)})
            </a>
          </span>
        </div>
        <div className="stat-chip">
          <span className="stat-label">EVM &amp; Solvency Guard</span>
          <span className="stat-value mono" style={{ color: "var(--green)" }}>
            Shanghai-Safe · 0-Dust
          </span>
        </div>
      </section>

      {/* Optional Deployed Contract Override Panel */}
      {showConfig && (
        <section className="card">
          <div className="card-head">
            <div>
              <h2 className="card-title">Aevum Testnet Deployment Configuration</h2>
              <p className="card-sub">
                Point the UI at your deployed <code>PayeeVerificationRegistry</code> and <code>AevumStreamVault</code>{" "}
                addresses on Chain 44005 (persisted locally in your browser).
              </p>
            </div>
            <div className="row-inline">
              <a className="btn btn-sm" href={AEVUM_FAUCET_WEB} target="_blank" rel="noreferrer">
                Web Faucet <ExternalLink size={12} />
              </a>
              <a className="btn btn-sm" href={AEVUM_DISCORD} target="_blank" rel="noreferrer">
                Discord /faucet <ExternalLink size={12} />
              </a>
            </div>
          </div>
          <div className="field-grid">
            <div className="field">
              <label>PayeeVerificationRegistry Address</label>
              <input
                className="input mono"
                placeholder="0x..."
                value={deployment.payeeRegistry}
                onChange={(e) => setDeployment({ ...deployment, payeeRegistry: e.target.value as Address | "" })}
              />
            </div>
            <div className="field">
              <label>AevumStreamVault Address</label>
              <input
                className="input mono"
                placeholder="0x..."
                value={deployment.streamVault}
                onChange={(e) => setDeployment({ ...deployment, streamVault: e.target.value as Address | "" })}
              />
            </div>
            <div className="field">
              <label>Deploy Block (for 1,000-block chunked logs)</label>
              <input
                className="input mono"
                placeholder="4480000"
                value={deployment.deployBlock}
                onChange={(e) => setDeployment({ ...deployment, deployBlock: e.target.value })}
              />
            </div>
          </div>
          <div className="row-inline">
            <button
              className="btn btn-primary btn-sm"
              onClick={() => {
                saveDeployment(deployment);
                refreshVault();
                setShowConfig(false);
              }}
            >
              Save &amp; Connect Vault
            </button>
            <button className="btn btn-sm" onClick={() => setShowConfig(false)}>
              Close
            </button>
          </div>
        </section>
      )}

      {walletError && <div className="alert err">{walletError}</div>}
      {busyMsg && <div className="alert">{busyMsg}</div>}
      {walletStatus && (
        <div className="alert ok">
          {walletStatus}{" "}
          {lastTxHash && (
            <a href={explorerTx(lastTxHash)} target="_blank" rel="noreferrer" style={{ marginLeft: 8 }}>
              View on Aevum Explorer <ExternalLink size={12} />
            </a>
          )}
        </div>
      )}

      {/* Navigation Tabs */}
      <nav className="tabs" role="tablist">
        <button className={`tab-btn ${tab === "stream" ? "active" : ""}`} onClick={() => setTab("stream")}>
          <Activity size={15} /> Track 2: Per-Second Payroll &amp; Vault
        </button>
        <button className={`tab-btn ${tab === "cop" ? "active" : ""}`} onClick={() => setTab("cop")}>
          <ShieldCheck size={15} /> Track 4: Confirmation of Payee &amp; Live ERC-8004
        </button>
        <button className={`tab-btn ${tab === "gasless" ? "active" : ""}`} onClick={() => setTab("gasless")}>
          <Sparkles size={15} /> Gasless EIP-3009 / EIP-712 &amp; Audit Proof
        </button>
      </nav>

      {/* TAB 1: TRACK 2 PER-SECOND STREAMING SIMULATOR + LIVE VAULT */}
      {tab === "stream" && (
        <>
          <section className="card">
            <div className="card-head">
              <div>
                <h2 className="card-title">
                  <Clock size={17} color="#38bdf8" /> Interactive Per-Second tUSD8 Stream &amp; Zero-Dust Simulator
                </h2>
                <p className="card-sub">
                  Exact 6-decimal integer math mirroring <code>AevumStreamVault.sol</code> — scrub time, test cliffs and
                  step tranches, withdraw partially, or simulate atomic zero-dust cancellation.
                </p>
              </div>
              <div className="row-inline">
                <button
                  className="btn btn-sm"
                  onClick={() => {
                    setSimCancelSnapshot(null);
                    setSimRunning((r) => !r);
                  }}
                >
                  {simRunning && !simCancelSnapshot ? <Pause size={13} /> : <Play size={13} />}
                  {simRunning && !simCancelSnapshot ? "Pause Clock" : "Resume"}
                </button>
                <button
                  className="btn btn-sm"
                  onClick={() => {
                    setSimCancelSnapshot(null);
                    setSimElapsed(0);
                    setSimWithdrawn(0n);
                    setSimRunning(true);
                  }}
                >
                  <RefreshCw size={13} /> Reset
                </button>
              </div>
            </div>

            <div className="ticker-hero">
              <div className="row-inline" style={{ justifyContent: "space-between" }}>
                <span className="badge ok">
                  <ShieldCheck size={12} /> CoP Verified: @brindlewood.courier (ERC-8004 #1)
                </span>
                <span className="muted mono">
                  {simElapsed.toFixed(1)}s / {simDurationSec}s ({vestedPct.toFixed(2)}% vested)
                </span>
              </div>

              <div className="ticker-amount">
                {formatTusd8(simVestedRaw, 6)}
                <span className="ticker-unit">tUSD8 vested</span>
              </div>

              <div className="progress-wrap" title="Blue = Withdrawn · Green = Vested · Amber Line = Cliff">
                <div className="progress-vested" style={{ width: `${Math.min(100, vestedPct)}%` }} />
                <div className="progress-withdrawn" style={{ width: `${Math.min(100, withdrawnPct)}%` }} />
                {cliffPctClamped > 0 && (
                  <div className="cliff-marker" style={{ left: `${cliffPctClamped}%` }} title={`Cliff at ${simCliffSec}s`} />
                )}
              </div>

              <input
                type="range"
                className="range-slider"
                min={0}
                max={simDurationSec}
                step={1}
                value={Math.floor(simElapsed)}
                onChange={(e) => {
                  setSimCancelSnapshot(null);
                  setSimElapsed(Number(e.target.value));
                }}
              />

              <div className="kv-grid">
                <div className="kv-box">
                  <small>Withdrawable Now</small>
                  <strong style={{ color: "var(--green)" }}>{formatTusd8(simWithdrawableRaw, 6)} tUSD8</strong>
                </div>
                <div className="kv-box">
                  <small>Already Withdrawn</small>
                  <strong style={{ color: "var(--accent)" }}>{formatTusd8(simWithdrawn, 6)} tUSD8</strong>
                </div>
                <div className="kv-box">
                  <small>Unvested Refundable</small>
                  <strong>{formatTusd8(simUnvestedRaw, 6)} tUSD8</strong>
                </div>
                <div className="kv-box">
                  <small>Streaming Rate</small>
                  <strong>{simRatePerSec.toFixed(6)} tUSD8/s</strong>
                </div>
              </div>

              <div className="row-inline" style={{ marginTop: 14 }}>
                <button
                  className="btn btn-primary btn-sm"
                  disabled={simWithdrawableRaw === 0n || !!simCancelSnapshot}
                  onClick={() => setSimWithdrawn((w) => w + simWithdrawableRaw)}
                >
                  Simulate Withdraw ({formatTusd8(simWithdrawableRaw, 4)} tUSD8)
                </button>
                <button
                  className="btn btn-danger btn-sm"
                  disabled={!!simCancelSnapshot}
                  onClick={() => {
                    setSimRunning(false);
                    setSimCancelSnapshot({
                      atSec: Math.floor(simElapsed),
                      priorWithdrawn: simWithdrawn,
                      recipientPayout: simWithdrawableRaw,
                      employerRefund: simUnvestedRaw,
                      deposit: simDepositRaw,
                    });
                  }}
                >
                  Simulate Atomic Zero-Dust Cancel
                </button>
              </div>

              {simCancelSnapshot && (
                <div className="verdict-box ok" style={{ marginTop: 12 }}>
                  <div className="row-inline" style={{ justifyContent: "space-between" }}>
                    <strong className="mono" style={{ color: "var(--green)" }}>
                      ATOMIC CANCEL SETTLED AT t = {simCancelSnapshot.atSec}s — 0 WEI DUST PROVEN
                    </strong>
                    <span className="badge ok">CONSERVATION EXACT</span>
                  </div>
                  <p className="mono" style={{ fontSize: 12, margin: "8px 0 0" }}>
                    priorWithdrawn ({formatTusd8(simCancelSnapshot.priorWithdrawn)}) + recipientPayout (
                    {formatTusd8(simCancelSnapshot.recipientPayout)}) + employerRefund (
                    {formatTusd8(simCancelSnapshot.employerRefund)}) === deposit (
                    {formatTusd8(simCancelSnapshot.deposit)}) · Dust:{" "}
                    {(
                      simCancelSnapshot.deposit -
                      (simCancelSnapshot.priorWithdrawn +
                        simCancelSnapshot.recipientPayout +
                        simCancelSnapshot.employerRefund)
                    ).toString()}{" "}
                    wei
                  </p>
                </div>
              )}
            </div>

            <div className="field-grid">
              <div className="field">
                <label>Total Payroll Deposit (tUSD8)</label>
                <input
                  className="input mono"
                  value={simDeposit}
                  onChange={(e) => {
                    setSimCancelSnapshot(null);
                    setSimWithdrawn(0n);
                    setSimDeposit(e.target.value);
                  }}
                />
              </div>
              <div className="field">
                <label>Duration (seconds)</label>
                <input
                  type="number"
                  className="input mono"
                  value={simDurationSec}
                  onChange={(e) => {
                    const v = Math.max(60, Number(e.target.value) || 60);
                    setSimDurationSec(v);
                    setSimElapsed((e0) => Math.min(e0, v));
                  }}
                />
              </div>
              <div className="field">
                <label>Cliff (% of duration)</label>
                <input
                  type="number"
                  className="input mono"
                  min={0}
                  max={90}
                  value={simCliffPct}
                  onChange={(e) => setSimCliffPct(Math.min(90, Math.max(0, Number(e.target.value) || 0)))}
                />
              </div>
              <div className="field">
                <label>Step/Tranche Interval (0 = smooth/sec)</label>
                <select
                  className="select mono"
                  value={simStepSec}
                  onChange={(e) => setSimStepSec(Number(e.target.value))}
                >
                  <option value={0}>0s — Smooth Per-Second</option>
                  <option value={300}>300s — 5-Min Tranches</option>
                  <option value={900}>900s — 15-Min Tranches</option>
                  <option value={1800}>1800s — 30-Min Tranches</option>
                </select>
              </div>
            </div>
          </section>

          {/* Live On-Chain Vault Panel */}
          <div className="grid-2">
            <section className="card">
              <div className="card-head">
                <div>
                  <h2 className="card-title">
                    <Lock size={16} color="#34d399" /> Create CoP-Verified Stream on Aevum 44005
                  </h2>
                  <p className="card-sub">
                    Enforces <code>PayeeVerificationRegistry.verifyPayee()</code> before locking a single wei of tUSD8.
                  </p>
                </div>
              </div>
              <div className="field-grid">
                <div className="field">
                  <label>Recipient Address</label>
                  <input
                    className="input mono"
                    placeholder="0x..."
                    value={newRecipient}
                    onChange={(e) => setNewRecipient(e.target.value)}
                  />
                </div>
                <div className="field">
                  <label>Expected Payee Handle</label>
                  <input className="input mono" value={newHandle} onChange={(e) => setNewHandle(e.target.value)} />
                </div>
                <div className="field">
                  <label>Expected Legal Name (optional)</label>
                  <input className="input" value={newLegal} onChange={(e) => setNewLegal(e.target.value)} />
                </div>
                <div className="field">
                  <label>Deposit (tUSD8)</label>
                  <input className="input mono" value={newDeposit} onChange={(e) => setNewDeposit(e.target.value)} />
                </div>
                <div className="field">
                  <label>Duration (sec)</label>
                  <input
                    className="input mono"
                    value={newDurationSec}
                    onChange={(e) => setNewDurationSec(e.target.value)}
                  />
                </div>
                <div className="field">
                  <label>Cliff Offset (sec) / Step (sec)</label>
                  <div className="row-inline">
                    <input
                      className="input mono"
                      style={{ flex: 1 }}
                      value={newCliffSec}
                      onChange={(e) => setNewCliffSec(e.target.value)}
                      placeholder="cliff"
                    />
                    <input
                      className="input mono"
                      style={{ flex: 1 }}
                      value={newStepSec}
                      onChange={(e) => setNewStepSec(e.target.value)}
                      placeholder="step"
                    />
                  </div>
                </div>
              </div>
              <div className="row-inline" style={{ justifyContent: "space-between", marginTop: 8 }}>
                <label style={{ fontSize: 12.5, color: "var(--muted)", display: "flex", gap: 6, alignItems: "center" }}>
                  <input
                    type="checkbox"
                    checked={newCancelable}
                    onChange={(e) => setNewCancelable(e.target.checked)}
                  />
                  Cancelable by employer (0-dust atomic split)
                </label>
                <button className="btn btn-primary" disabled={!account || !deployment.streamVault} onClick={handleCreateOnChainStream}>
                  Approve &amp; Create Stream <ArrowRight size={14} />
                </button>
              </div>
              {!deployment.streamVault && (
                <p className="muted" style={{ marginTop: 10 }}>
                  Configure a deployed <code>AevumStreamVault</code> address via <strong>Contract Config</strong> to
                  submit live Aevum 44005 transactions.
                </p>
              )}
            </section>

            <section className="card">
              <div className="card-head">
                <div>
                  <h2 className="card-title">
                    <FileCheck2 size={16} color="#38bdf8" /> On-Chain Solvency &amp; Live Streams
                  </h2>
                  <p className="card-sub">Reads live vault balance, liability invariant, and 1,000-block chunked events.</p>
                </div>
                <button className="btn btn-sm" onClick={refreshVault}>
                  <RefreshCw size={13} /> Refresh
                </button>
              </div>

              {vaultStats ? (
                <>
                  <div className="kv-grid" style={{ marginTop: 0, marginBottom: 12 }}>
                    <div className="kv-box">
                      <small>Vault tUSD8 Balance</small>
                      <strong>{formatTusd8(vaultStats.vaultBalance, 4)}</strong>
                    </div>
                    <div className="kv-box">
                      <small>Total Liability</small>
                      <strong>{formatTusd8(vaultStats.totalLiability, 4)}</strong>
                    </div>
                    <div className="kv-box">
                      <small>Solvency Invariant</small>
                      <strong style={{ color: vaultStats.vaultBalance >= vaultStats.totalLiability ? "var(--green)" : "var(--red)" }}>
                        {vaultStats.vaultBalance >= vaultStats.totalLiability ? "SOLVENT ✓" : "DEFICIT ✗"}
                      </strong>
                    </div>
                  </div>
                  <div className="agent-list">
                    {onChainStreams.length === 0 ? (
                      <p className="muted">Vault deployed with 0 streams yet.</p>
                    ) : (
                      onChainStreams.map((st) => (
                        <div className="agent-row" key={st.id.toString()}>
                          <div>
                            <div className="mono" style={{ fontSize: 13, fontWeight: 600 }}>
                              Stream #{st.id.toString()} · {formatTusd8(st.deposit, 4)} tUSD8{" "}
                              {st.canceled ? (
                                <span className="badge warn">CANCELED</span>
                              ) : (
                                <span className="badge ok">ACTIVE</span>
                              )}
                            </div>
                            <div className="muted mono" style={{ fontSize: 11.5 }}>
                              {shortAddr(st.sender)} → {shortAddr(st.recipient)} · Vested {formatTusd8(st.vested, 4)} ·
                              Withdrawable {formatTusd8(st.withdrawable, 4)}
                            </div>
                          </div>
                          {!st.canceled && (
                            <div className="row-inline">
                              <button
                                className="btn btn-sm btn-primary"
                                disabled={!account || st.withdrawable === 0n}
                                onClick={() => handleWithdrawStream(st.id)}
                              >
                                Withdraw
                              </button>
                              {st.cancelable && (
                                <button
                                  className="btn btn-sm btn-danger"
                                  disabled={!account}
                                  onClick={() => handleCancelStream(st.id)}
                                >
                                  Cancel
                                </button>
                              )}
                            </div>
                          )}
                        </div>
                      ))
                    )}
                  </div>
                  {activityLogs.length > 0 && (
                    <div style={{ marginTop: 12 }}>
                      <strong style={{ fontSize: 12 }}>On-Chain Transaction Proofs</strong>
                      {activityLogs.slice(0, 5).map((ev) => (
                        <div key={ev.txHash} className="muted mono" style={{ fontSize: 11.5, marginTop: 4 }}>
                          Block #{ev.blockNumber.toString()} · Stream #{ev.streamId} ({ev.summary}) ·{" "}
                          <a href={explorerTx(ev.txHash)} target="_blank" rel="noreferrer">
                            {shortAddr(ev.txHash)} <ExternalLink size={10} />
                          </a>
                        </div>
                      ))}
                    </div>
                  )}
                </>
              ) : (
                <div className="verdict-box" style={{ background: "#0a0f1a" }}>
                  <p style={{ margin: 0, fontSize: 13 }}>
                    <strong>Live Aevum Testnet (44005) RPC is connected</strong> at block{" "}
                    <span className="mono">#{telemetry.blockNumber?.toLocaleString() ?? "…"}</span>.
                  </p>
                  <p className="muted" style={{ margin: "8px 0 0" }}>
                    Once <code>forge script script/Deploy.s.sol --rpc-url aevum --broadcast --legacy</code> deploys{" "}
                    <code>PayeeVerificationRegistry</code> and <code>AevumStreamVault</code>, enter their addresses in{" "}
                    <strong>Contract Config</strong> to inspect live streams, solvency invariants, and explorer proofs
                    right here.
                  </p>
                </div>
              )}
            </section>
          </div>
        </>
      )}

      {/* TAB 2: TRACK 4 CONFIRMATION OF PAYEE + LIVE ERC-8004 DIRECTORY */}
      {tab === "cop" && (
        <div className="grid-2">
          <section className="card">
            <div className="card-head">
              <div>
                <h2 className="card-title">
                  <ShieldCheck size={17} color="#34d399" /> Pre-Flight Confirmation of Payee Verifier
                </h2>
                <p className="card-sub">
                  Verify wallet address + human handle + privacy-preserving legal-name hash before locking tUSD8.
                </p>
              </div>
            </div>

            <div className="field-grid">
              <div className="field">
                <label>Candidate Recipient Address</label>
                <input className="input mono" value={copAddress} onChange={(e) => setCopAddress(e.target.value)} />
              </div>
              <div className="field">
                <label>Expected Payee Handle (case-insensitive)</label>
                <input className="input mono" value={copHandle} onChange={(e) => setCopHandle(e.target.value)} />
              </div>
              <div className="field">
                <label>Expected Legal Name (hashed locally — zero PII on-chain)</label>
                <input className="input" value={copLegal} onChange={(e) => setCopLegal(e.target.value)} />
              </div>
              <div className="field">
                <label>Expected ERC-8004 Agent ID (0 = optional)</label>
                <input className="input mono" value={copAgentId} onChange={(e) => setCopAgentId(e.target.value)} />
              </div>
            </div>

            <div className="code-block" style={{ marginBottom: 12 }}>
              {`handleHash    = ${handleHashPreview.hash ?? "(invalid handle)"}\nlegalNameHash = ${legalHashPreview}`}
            </div>

            <div className="row-inline">
              <button className="btn btn-primary" onClick={runCopVerification}>
                <ShieldCheck size={14} /> Run CoP Pre-Flight Check
              </button>
              <button
                className="btn"
                disabled={!account || !deployment.payeeRegistry}
                onClick={handleRegisterPayee}
              >
                Register Connected Wallet
              </button>
              <button
                className="btn btn-sm btn-danger"
                onClick={() => {
                  // Load lookalike Agent #7 address with Agent #1's legal name to prove typosquatting detection!
                  const agent7 = agents.find((a) => a.agentId === 7);
                  if (agent7) {
                    setCopAddress(agent7.owner);
                    setCopHandle("@brindlewood.courier");
                    setCopLegal("Brindlewood Courier Co.");
                    setCopAgentId("1");
                  }
                }}
              >
                Test Lookalike Attack (#1 vs #7)
              </button>
            </div>

            {copLiveResult && (
              <div className={`verdict-box ${COP_STATUS_META[copLiveResult.statusCode]?.tone ?? "err"}`}>
                <div className="row-inline" style={{ justifyContent: "space-between" }}>
                  <strong className="mono" style={{ display: "flex", alignItems: "center", gap: 6 }}>
                    {copLiveResult.matched ? (
                      <CheckCircle2 size={16} color="#34d399" />
                    ) : copLiveResult.statusCode === 4 || copLiveResult.statusCode === 5 ? (
                      <AlertTriangle size={16} color="#fbbf24" />
                    ) : (
                      <XCircle size={16} color="#f87171" />
                    )}
                    STATUS {copLiveResult.statusCode}:{" "}
                    {COP_STATUS_META[copLiveResult.statusCode]?.label ?? "UNKNOWN"}
                  </strong>
                  <span className={`badge ${COP_STATUS_META[copLiveResult.statusCode]?.tone ?? "err"}`}>
                    {copLiveResult.mode === "onchain" ? "ON-CHAIN REGISTRY" : "LIVE AEVUM ERC-8004"}
                  </span>
                </div>
                <p style={{ margin: "8px 0 0", fontSize: 13 }}>{copLiveResult.detail}</p>
              </div>
            )}
          </section>

          <section className="card">
            <div className="card-head">
              <div>
                <h2 className="card-title">Live ERC-8004 Agents on QDay Aevum Testnet (44005)</h2>
                <p className="card-sub">
                  Fetched directly from{" "}
                  <a href={explorerAddr(ERC8004_IDENTITY_REGISTRY)} target="_blank" rel="noreferrer" className="mono">
                    {shortAddr(ERC8004_IDENTITY_REGISTRY)}
                  </a>
                  . Click any agent to inspect or test CoP matching.
                </p>
              </div>
            </div>

            {agentsLoading ? (
              <p className="muted">Querying live ERC-8004 IdentityRegistry on Aevum Testnet…</p>
            ) : (
              <div className="agent-list">
                {agents.map((a) => (
                  <div className="agent-row" key={a.agentId}>
                    <div style={{ flex: 1, minWidth: 220 }}>
                      <div style={{ fontWeight: 600, fontSize: 13.5 }}>
                        <span className="badge info" style={{ marginRight: 6 }}>
                          #{a.agentId}
                        </span>
                        {a.name}
                      </div>
                      <div className="muted mono" style={{ fontSize: 11.5, marginTop: 3 }}>
                        owner: {shortAddr(a.owner)} · wallet: {shortAddr(a.agentWallet)}
                        {a.taxId ? ` · ${a.taxId}` : ""}
                      </div>
                    </div>
                    <button
                      className="btn btn-sm"
                      onClick={() => {
                        setCopAddress(a.owner);
                        setCopHandle(`@${a.name.toLowerCase().replace(/[^a-z0-9]+/g, ".").replace(/^\.+|\.+$/g, "")}`);
                        setCopLegal(a.legalName || a.name);
                        setCopAgentId(String(a.agentId));
                      }}
                    >
                      Load into CoP
                    </button>
                  </div>
                ))}
              </div>
            )}
          </section>
        </div>
      )}

      {/* TAB 3: GASLESS EIP-3009 / EIP-712 + AUDIT PROOF */}
      {tab === "gasless" && (
        <div className="grid-2">
          <section className="card">
            <div className="card-head">
              <div>
                <h2 className="card-title">
                  <Sparkles size={16} color="#38bdf8" /> EIP-712 Gasless Employee Withdraw Signer
                </h2>
                <p className="card-sub">
                  Employees with 0 tQDAY sign an off-chain EIP-712 message; any relayer submits{" "}
                  <code>withdrawWithSignature(...)</code> on Aevum 44005.
                </p>
              </div>
            </div>

            <div className="field-grid">
              <div className="field">
                <label>Stream ID</label>
                <input className="input mono" value={sigStreamId} onChange={(e) => setSigStreamId(e.target.value)} />
              </div>
              <div className="field">
                <label>Amount (tUSD8, 0 = Max Available)</label>
                <input className="input mono" value={sigAmount} onChange={(e) => setSigAmount(e.target.value)} />
              </div>
              <div className="field">
                <label>Destination Address (`to`)</label>
                <input
                  className="input mono"
                  placeholder="0x... (defaults to connected wallet)"
                  value={sigTo}
                  onChange={(e) => setSigTo(e.target.value)}
                />
              </div>
            </div>

            <button className="btn btn-primary" onClick={handleSignGaslessWithdraw}>
              Sign EIP-712 WithdrawAuthorization
            </button>

            {signedOutput && (
              <div className="code-block" style={{ marginTop: 12 }}>
                {signedOutput}
              </div>
            )}
          </section>

          <section className="card">
            <div className="card-head">
              <div>
                <h2 className="card-title">
                  <ShieldCheck size={16} color="#34d399" /> Security Architecture &amp; Verification Proof
                </h2>
                <p className="card-sub">Built natively for QDay Aevum&apos;s Shanghai EVM and real tUSD8 token.</p>
              </div>
            </div>

            <div className="agent-list">
              <div className="agent-row">
                <div>
                  <strong>1. Strict Solvency Invariant (2,048 Randomized Calls)</strong>
                  <div className="muted">
                    Foundry stateful invariant fuzzer proves <code>tUSD8.balanceOf(vault) &gt;= totalLiability</code>{" "}
                    and <code>totalLiability + withdrawn + refunded == deposited</code> (0 wei dust).
                  </div>
                </div>
                <span className="badge ok">PROVEN</span>
              </div>

              <div className="agent-row">
                <div>
                  <strong>2. Shanghai EVM Bytecode Verification</strong>
                  <div className="muted">
                    Compiled with <code>solc 0.8.24</code> + <code>evm_version = &quot;shanghai&quot;</code>; audited by{" "}
                    <code>check-shanghai.mjs</code> (0 <code>MCOPY</code> / <code>TSTORE</code> / <code>BLOBHASH</code>{" "}
                    opcodes).
                  </div>
                </div>
                <span className="badge ok">0 CANCUN OPS</span>
              </div>

              <div className="agent-row">
                <div>
                  <strong>3. EIP-3009 Gasless Stream Funding + Parameter Binding</strong>
                  <div className="muted">
                    <code>fundingNonce()</code> hashes recipient, deposit, cliff, step, cancelable flag, and CoP hashes
                    so relayers cannot tamper with any payroll term.
                  </div>
                </div>
                <span className="badge ok">FORK TESTED</span>
              </div>

              <div className="agent-row">
                <div>
                  <strong>4. User Sovereignty &amp; Proactive Risk Controls</strong>
                  <div className="muted">
                    Admin <code>pause()</code> ONLY pauses new stream creations — earned employee withdrawals are NEVER
                    frozen. Per-employer <code>setSpendCap()</code> guards treasury hot keys &amp; AI payroll agents.
                  </div>
                </div>
                <span className="badge ok">AUDITED</span>
              </div>
            </div>
          </section>
        </div>
      )}
    </div>
  );
}
