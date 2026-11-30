# AevumStream — DoraHacks QDay Aevum Builder Challenge #1 Submission Pack

> **Hackathon:** QDay — Aevum Builder Challenge #1 (`Chain ID 44005`)  
> **Tracks:** `Track 2: Payroll and Vesting` + `Track 4: Confirmation of Payee (ERC-8004)`  
> **Deadline:** `2026-12-11`  
> **License:** 100% Open-Source MIT · Shanghai EVM Verified · Zero Paid API Dependencies  
> **Contact:** Telegram `@tamngo225`

---

## Copy-Paste DoraHacks BUIDL Fields

### Project Name
`AevumStream`

### Tagline (89 chars — strictly <= 100 chars)
`Per-second tUSD8 payroll & vesting with ERC-8004 Confirmation of Payee & 0-dust solvency.`

### Track
`Track 2: Payroll and Vesting` + `Track 4: Confirmation of Payee (ERC-8004)`

### Contact
- **Telegram:** `@tamngo225`
- **GitHub:** `https://github.com/ngominhtam1998`

### Live Links
- **GitHub Repository:** `https://github.com/ngominhtam1998/aevum-stream`
- **Live Interactive Web App (GitHub Pages):** `https://ngominhtam1998.github.io/aevum-stream/`
- **Demo Video (90s 1080p Broadcast MP4):** https://qu.ax/UjTBQ (direct 105s 1080p MP4; mirror: https://github.com/ngominhtam1998/aevum-stream/releases/download/v1.0.0/aevum_stream_demo_90s.mp4)

---

## Problem

Corporate stablecoin payroll and DAO vesting suffer from two critical failure modes that stall real-world adoption:
1. **Irreversible Wrong-Address & Lookalike Vendor Exploits:** Sending a `$50,000` payroll stream to a mistyped hex wallet or a typosquatted vendor (*Brindlewood Courier Company* vs. *Brindlewood Courier Co.*) results in permanent, unrecoverable capital loss.
2. **Employee Gas Friction, Custody Risk & Cancellation Rounding Dust:** Traditional vesting contracts force employees to acquire native gas tokens just to claim salaries, allow admin pause keys to freeze already-earned pay, and leak rounding dust on mid-stream cancellations.

---

## Solution

**AevumStream** unites **Track 2 (`Payroll & Vesting`)** and **Track 4 (`Confirmation of Payee`)** natively at the smart-contract layer on **QDay Aevum Testnet (`44005`)**:

1. **Mandatory On-Chain Confirmation of Payee (`PayeeVerificationRegistry.sol` — `6,547 B`):**
   - Registers unique case-insensitive human handles (`@alice.eng`, `@brindlewood.courier`) and privacy-preserving `keccak256` legal-name commitments (**zero PII on-chain**).
   - Binds payees live to QDay Aevum's deployed **ERC-8004 Identity Registry (`0x4Aa5cb072f836ed0Bc7fb69E2861F13862B7Ba6b`)** via dynamic `ownerOf(agentId)` + `getAgentWallet(agentId)` verification.
   - Returns **6 deterministic CoP status codes**: `NOT_REGISTERED`, `EXACT_MATCH`, `HANDLE_MISMATCH`, `LEGAL_NAME_MISMATCH`, `REVOKED`, and `ERC8004_DRIFT` (immediately catches live ERC-8004 NFT ownership transfers!).
   - Instant payee self-revocation (`revokePayee()`) protects compromised recipient wallets immediately.
2. **Zero-Dust Per-Second Payroll & Vesting Vault (`AevumStreamVault.sol` — `13,382 B`):**
   - Enforces `verifyPayee() == EXACT_MATCH` **before locking a single wei of `tUSD8`**, blocking wrong-address and typosquatted payroll streams atomically.
   - Supports **smooth per-second linear streaming**, **optional cliffs**, **discrete step/tranche intervals**, and **atomic batch payroll (`createBatchStreams`, up to 50 recipients in 1 transfer)**.
   - **Gasless End-to-End UX:** Native `tUSD8` **EIP-3009** gasless stream funding (`createStreamWithAuthorization` with parameter-bound deterministic `fundingNonce()` preventing relayer tampering) + **EIP-712** gasless employee claims (`withdrawWithSignature` — employees need **`0 tQDAY`** to receive salary!).
   - **Proactive Treasury Safety & User Sovereignty:** Per-employer `setSpendCap()` protects hot keys & AI payroll agents; `pause()` **only halts new stream creation and NEVER freezes employee withdrawals**; `cancelStream()` settles with mathematically proven **0 wei dust** (`totalLiability + totalWithdrawn + totalRefunded == totalDeposited`).

---

## Technical Architecture

| Layer | Files | Responsibilities |
|---|---|---|
| **Track 4 CoP Registry** | `contracts/src/PayeeVerificationRegistry.sol` | Unique case-insensitive handles, zero-PII `keccak256` legal commitments, live ERC-8004 `ownerOf` / `getAgentWallet` drift verification, 6 CoP status codes, self-revocation. |
| **Track 2 Streaming Vault** | `contracts/src/AevumStreamVault.sol` | 6-decimal `tUSD8` linear/cliff/step streaming, atomic 50-recipient batch payroll, EIP-3009 gasless funding, EIP-712 gasless claims, spend caps, atomic 0-dust cancel, user-sovereign pause, surplus sweep. |
| **Shanghai EVM Auditor** | `tools/check-shanghai.mjs` | Static bytecode scanner verifying zero Cancun opcodes (`MCOPY`, `TSTORE`, `TLOAD`, `BLOBHASH`) across all compiled Foundry artifacts (`evm_version = "shanghai"`). |
| **Interactive Web App** | `web/src/{App.tsx,lib/aevum.ts,lib/deployments.ts}` | React + Vite + Viem dashboard live on GitHub Pages: live read-only QDay Aevum `44005` telemetry & live ERC-8004 Agents `#1–#8`, 60fps per-second + 0-dust cancel simulator, 1-click CoP Lookalike Attack Tester (*Agent #1 vs #7*), 1,000-block chunked `eth_getLogs`, legacy tx MetaMask/Rabby signer, and EIP-712 gasless withdrawal signer. |
| **Dynamic Demo Generator** | `scripts/build_demo_video.py` | Dynamically reads `deployments.json` and `web/src/lib/deployments.ts` + captures live dashboard states to render a broadcast-ready 90s 1080p MP4 with real explorer addresses and TX proofs. |

---

## Verified Test Matrix

| Suite | Command | Result | Scope & Mathematical Proofs |
|---|---|---|---|
| **CoP Registry Unit Tests** | `forge test --no-match-path 'test/fork/*' -vv` | **5 / 5 PASS** | Case-insensitive handle hashing, anti-squatting, all 6 CoP status codes, self-revocation, ERC-8004 owner + delegated `agentWallet` binding, live `STATUS_ERC8004_DRIFT` detection. |
| **Vault Unit + Fuzz Tests** | `forge test --no-match-path 'test/fork/*' -vv` | **12 / 12 PASS** | Per-second linear, cliff unlock, step tranches, batch payroll + atomic CoP revert, wrong-address & lookalike rejection, prime-number 0-dust cancel, irrevocable streams, EIP-3009 funding + tamper rejection, EIP-712 withdrawal + replay/expiry rejection, spend caps, pause sovereignty, surplus sweep, plus `256`-run zero-dust conservation fuzz. |
| **Stateful Invariant Fuzzer** | `forge test --no-match-path 'test/fork/*' -vv` | **3 / 3 PASS (2,048 calls)** | `64 runs × 32 depth = 2,048 randomized calls` (`0` reverts): `invariant_solvency` (`balance >= totalLiability`), `invariant_exactLiabilitySum`, `invariant_zeroDustConservation` (`0` wei dust). |
| **Live Aevum `44005` Fork** | `forge test --match-path 'test/fork/*' --fork-url aevum --evm-version shanghai -vv` | **2 / 2 PASS** | Verified live against real Aevum `tUSD8` (`0x4565...3483`) EIP-3009 domain + real live ERC-8004 Agent `#1` (*Brindlewood Courier Co.*, `0x4Aa5...Ba6b`) with full gasless funding + zero-dust cancel. |
| **Shanghai Opcode Audit** | `node tools/check-shanghai.mjs contracts/out` | **8 / 8 PASS** | `✓ 8 bytecode blobs checked: Shanghai-safe.` (zero Cancun opcodes). |
| **Frontend Build** | `cd web && npm run build` | **0 ERRORS** | Clean `tsc -b && vite build` static bundle live on GitHub Pages. |

---

## Deployment Addresses & On-Chain TX Proofs (`deployments.json` / `web/src/lib/deployments.ts`)

### QDay Aevum Testnet (`Chain ID 44005`) — Live Platform Contracts Integrated
- **RPC (HTTPS-only):** `https://rpc-test.qday.info` · **Explorer:** `https://explorer-test.qday.info`
- **Native `tUSD8` (6 dec, EIP-3009):** `0x456569838f1d43009A91ebA4263147Afd7233483`
- **Live ERC-8004 Identity Registry:** `0x4Aa5cb072f836ed0Bc7fb69E2861F13862B7Ba6b`
- **Multicall3:** `0xcA11bde05977b3631167028862bE2a173976CA11`

### AevumStream Deployed Contracts & Live Explorer Proof Transactions (`Chain 44005` — DEPLOYED LIVE AT BLOCK `#4482887`, `5/5` TXs CONFIRMED)
- **Deployer Address:** `0x2ae55a1EaaACadb38b826b00fAc08256Ea29C49B` · **Deploy Block:** `#4482887` (`2026-11-30T03:29:47Z`) · **Live ERC-8004 Agent ID:** `#12`
- **Live Deployed Contract Addresses (`Chain 44005`, Shanghai EVM verified):**
  - **`PayeeVerificationRegistry` (Track 4 CoP):** [`0xCa01Cd1D56C5157Bd1158531514aEC3170C87dAF`](https://explorer-test.qday.info/address/0xCa01Cd1D56C5157Bd1158531514aEC3170C87dAF)
  - **`AevumStreamVault` (Track 2 Payroll & Vesting):** [`0x7426399bF8D085164488bb25982845D3d6B48b8F`](https://explorer-test.qday.info/address/0x7426399bF8D085164488bb25982845D3d6B48b8F)
- **Live Confirmed Explorer Proof Transactions (`explorer-test.qday.info`):**
  - **Deploy `PayeeVerificationRegistry` (Shanghai-safe, `--legacy`):** [`0x6649e190a7e8eb757ca3b8315c814da190c8f461107ffa0c6c875bc76e2edb83`](https://explorer-test.qday.info/tx/0x6649e190a7e8eb757ca3b8315c814da190c8f461107ffa0c6c875bc76e2edb83)
  - **Deploy `AevumStreamVault` (wired to real `tUSD8` + `PayeeVerificationRegistry`):** [`0x6d2ec9b7513422cef00e2dfd1c9a3e6701037816cd39ab196d57229b65799223`](https://explorer-test.qday.info/tx/0x6d2ec9b7513422cef00e2dfd1c9a3e6701037816cd39ab196d57229b65799223)
  - **Mint Official ERC-8004 Identity Agent `#12` on `0x4Aa5...Ba6b`:** [`0x8e17b10c7d515258d706ed13d4e59495eede07252032b8acb283951b3ad3ee33`](https://explorer-test.qday.info/tx/0x8e17b10c7d515258d706ed13d4e59495eede07252032b8acb283951b3ad3ee33)
  - **Bind `aevumstream.treasury` → ERC-8004 Agent `#12` (`verifyPayee() == (true, EXACT_MATCH, 12)`):** [`0xa51b07accf7b0578c01c672d1f2ffb1141f4965dbaa7e64679a50d8f88393fef`](https://explorer-test.qday.info/tx/0xa51b07accf7b0578c01c672d1f2ffb1141f4965dbaa7e64679a50d8f88393fef)
  - **Vault `setSpendCap(10,000 tUSD8)`:** [`0x6ef180209d159a8a5d5b478957bebc0820df17eeafdf176a70981d83cb39926c`](https://explorer-test.qday.info/tx/0x6ef180209d159a8a5d5b478957bebc0820df17eeafdf176a70981d83cb39926c)

---

## Broadcast Demo Video (`demo/aevum_stream_demo_90s.mp4`)

- **Generator:** `python scripts/build_demo_video.py` (dynamically reads `deployments.json` + `web/src/lib/deployments.ts` + captures live `https://ngominhtam1998.github.io/aevum-stream/` screenshots across all 3 interactive tabs)
- **Format:** `1920×1080` · `30fps` · `H.264 High yuv420p bt709` / `AAC 48kHz stereo` · `+faststart` · 2-pass linear `-14.0 ± 0.5 LUFS` · Peak `<= -1.0 dBFS`
- **Verified Render Telemetry:** `94.27s` (`2,830` frames @ `30fps`) · `22.48 MiB` · `1920×1080` `h264` High `yuv420p` `bt709` / `aac 48kHz` stereo · `|video_dur - audio_dur| = 0.0000s` · `-14.0 LUFS` integrated · `-1.5 dBFS` true peak · Frame 0 bright & sharp (`demo/qa/frame0.jpg`) + 9-panel visual QA verified (`demo/qa/contact_sheet.jpg`).
