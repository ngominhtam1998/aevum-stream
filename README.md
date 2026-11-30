# AevumStream

**Non-custodial, per-second `tUSD8` payroll & vesting infrastructure on QDay Aevum Testnet (`44005`) with mandatory ERC-8004 Confirmation of Payee, EIP-3009 gasless funding, EIP-712 gasless employee withdrawals, and mathematically proven zero-dust solvency.**

Built for **DoraHacks — QDay Aevum Builder Challenge #1** combining **Track 2 (`Payroll and Vesting`)** and **Track 4 (`Confirmation of Payee` via live ERC-8004)**.

---

## Live Deployment on QDay Aevum Testnet (`Chain ID 44005`, Block `#4482887`)

- **Live Web App:** https://ngominhtam1998.github.io/aevum-stream/
- **`PayeeVerificationRegistry` (Track 4 CoP):** [`0xCa01Cd1D56C5157Bd1158531514aEC3170C87dAF`](https://explorer-test.qday.info/address/0xCa01Cd1D56C5157Bd1158531514aEC3170C87dAF) ([Deploy TX](https://explorer-test.qday.info/tx/0x6649e190a7e8eb757ca3b8315c814da190c8f461107ffa0c6c875bc76e2edb83))
- **`AevumStreamVault` (Track 2 Payroll & Vesting):** [`0x7426399bF8D085164488bb25982845D3d6B48b8F`](https://explorer-test.qday.info/address/0x7426399bF8D085164488bb25982845D3d6B48b8F) ([Deploy TX](https://explorer-test.qday.info/tx/0x6d2ec9b7513422cef00e2dfd1c9a3e6701037816cd39ab196d57229b65799223))
- **Wired Official Contracts:** `tUSD8` [`0x456569838f1d43009A91ebA4263147Afd7233483`](https://explorer-test.qday.info/address/0x456569838f1d43009A91ebA4263147Afd7233483) · ERC-8004 Identity Registry [`0x4Aa5cb072f836ed0Bc7fb69E2861F13862B7Ba6b`](https://explorer-test.qday.info/address/0x4Aa5cb072f836ed0Bc7fb69E2861F13862B7Ba6b)
- **Live On-Chain Proof Transactions (5/5 Confirmed on `explorer-test.qday.info`):**
  1. Mint Live Official **ERC-8004 Identity Agent `#12`**: [`0x8e17b1...d3ee33`](https://explorer-test.qday.info/tx/0x8e17b10c7d515258d706ed13d4e59495eede07252032b8acb283951b3ad3ee33)
  2. Live CoP + ERC-8004 Binding (`aevumstream.treasury` → Agent `#12`, `verifyPayee() == (true, EXACT_MATCH, 12)`): [`0xa51b07...8393fef`](https://explorer-test.qday.info/tx/0xa51b07accf7b0578c01c672d1f2ffb1141f4965dbaa7e64679a50d8f88393fef)
  3. Live Vault `setSpendCap(10,000 tUSD8)`: [`0x6ef180...39926c`](https://explorer-test.qday.info/tx/0x6ef180209d159a8a5d5b478957bebc0820df17eeafdf176a70981d83cb39926c)

---

## Problem Statement

Corporate stablecoin payroll suffers from two critical failure modes that prevent real-world adoption:

1. **Irreversible Wrong-Address & Lookalike Transfers**: Sending a $50,000 payroll stream to a mistyped hex address or a typosquatted vendor wallet (e.g., *Brindlewood Courier Company* vs. *Brindlewood Courier Co.*) causes permanent loss.
2. **Gas Friction & Custody Risk**: Traditional vesting locks funds behind opaque admin keys, forces employees to hold native gas tokens just to claim salaries, and leaves rounding "dust" on mid-stream cancellations.

**AevumStream solves both at the smart-contract layer** by wiring `AevumStreamVault` directly into `PayeeVerificationRegistry` (bridged to QDay Aevum's live **ERC-8004 Identity Registry**), supporting **EIP-3009** gasless stream funding on native **`tUSD8`**, **EIP-712** gasless employee claims, per-employer spend caps, and atomic zero-dust cancellation.

---

## System Architecture

```mermaid
flowchart LR
    EMP["Employer / AI Payroll Agent"] -->|"1. Pre-flight CoP check"| REG["PayeeVerificationRegistry\n(Track 4 CoP)"]
    REG <-->|"Live ownerOf / getAgentWallet"| ERC8004["QDay Aevum Live\nERC-8004 Identity Registry\n0x4Aa5...Ba6b"]
    EMP -->|"2a. approve + createStream / createBatchStreams\n2b. Gasless EIP-3009 receiveWithAuthorization"| VAULT["AevumStreamVault\n(Track 2 Per-Second / Cliff / Step)"]
    VAULT -->|"Enforces verifyPayee == EXACT_MATCH"| REG
    VAULT <-->|"Locks & settles 6-dec tUSD8\nInvariant: balance >= totalLiability"| TUSD8["Aevum Native tUSD8\n0x4565...3483"]
    VAULT -->|"3a. withdraw()\n3b. Gasless EIP-712 withdrawWithSignature()"| PAYEE["Verified Employee / Vendor\n(0 tQDAY needed)"]
    EMP -->|"4. Atomic cancelStream()\n0 wei dust conservation"| VAULT
```

---

## Core Smart Contracts (Shanghai EVM Verified)

| Contract | Track | Runtime Size | Responsibilities |
|---|---|---|---|
| [`PayeeVerificationRegistry.sol`](contracts/src/PayeeVerificationRegistry.sol) | Track 4 (Confirmation of Payee) | `6,547 B` | Case-insensitive unique human handles (`@alice.eng`), zero-PII `keccak256` legal-name commitments, live binding to QDay's ERC-8004 Identity Registry (`ownerOf` + `getAgentWallet`), instant self-revocation (`revokePayee`), and 6 structured CoP status codes (`NOT_REGISTERED`, `EXACT_MATCH`, `HANDLE_MISMATCH`, `LEGAL_NAME_MISMATCH`, `REVOKED`, `ERC8004_DRIFT`). |
| [`AevumStreamVault.sol`](contracts/src/AevumStreamVault.sol) | Track 2 (Payroll & Vesting) | `13,382 B` | Per-second linear streaming, optional cliffs, optional discrete step/tranche intervals, atomic batch payroll (`createBatchStreams`, up to 50 recipients in 1 transfer), EIP-3009 gasless funding (`createStreamWithAuthorization`), EIP-712 gasless claims (`withdrawWithSignature`), per-employer spend caps (`setSpendCap`), atomic zero-dust cancellation (`cancelStream`), surplus sweep (`sweepSurplus`), and user-sovereign `pause()` (blocks only new stream creation — never freezes employee withdrawals!). |

### QDay Aevum Platform Integration (Chain `44005`)

| Platform Constraint / Primitive | How AevumStream Integrates It |
|---|---|
| **Shanghai EVM** (`evm_version = "shanghai"`) | Compiled with `solc 0.8.24` (`evm_version = "shanghai"`), standard storage `ReentrancyGuard` (zero `TSTORE`/`TLOAD`/`MCOPY`/`BLOBHASH`), verified via `node tools/check-shanghai.mjs` (`✓ 8 bytecode blobs checked: Shanghai-safe`). |
| **Native `tUSD8` (`0x456569838f1d43009A91ebA4263147Afd7233483`)** | Full 6-decimal accounting + native EIP-3009 `receiveWithAuthorization` with parameter-bound deterministic `fundingNonce()` preventing relayer tampering. Fork-tested live against Aevum `44005`. |
| **Live ERC-8004 Identity Registry (`0x4Aa5cb072f836ed0Bc7fb69E2861F13862B7Ba6b`)** | Dynamically verifies `ownerOf(agentId)` and `getAgentWallet(agentId)` on-chain (catching live NFT transfers via `STATUS_ERC8004_DRIFT`). Fork-tested live against Aevum ERC-8004 Agent #1 (*Brindlewood Courier Co.*) and browsable live in the Web App! |
| **1,000-block `eth_getLogs` limit** | Frontend implements `getLogsChunked()` stepping strictly `<= 1,000` blocks per HTTPS RPC call. |
| **HTTPS-only RPC & Legacy Tx** | Pure HTTPS polling (`https://rpc-test.qday.info`) and type-0 legacy transactions (`--legacy` / `type: "legacy"`). |

---

## Verification & Test Results

All tests pass 100% locally and on a live fork of **QDay Aevum Testnet (`44005`)**:

- **Unit Tests — `PayeeVerificationRegistryTest`**: `5 / 5 PASS` (case-insensitive handles, anti-squatting, all 6 CoP status codes, self-revocation, ERC-8004 owner + delegated `agentWallet` binding, live `STATUS_ERC8004_DRIFT` detection)
- **Unit + Fuzz Tests — `AevumStreamVaultTest`**: `12 / 12 PASS` (linear per-second, cliff unlock, step tranches, batch payroll + atomic CoP revert, wrong-address & lookalike rejection, zero-dust prime-number cancel, irrevocable streams, EIP-3009 gasless funding + tamper rejection, EIP-712 gasless withdrawal + replay/expiry rejection, per-employer spend caps, pause sovereignty, surplus sweep, plus `256`-run zero-dust conservation fuzz test)
- **Stateful Invariant Tests — `AevumStreamInvariantTest`**: `3 / 3 INVARIANTS PASS` across **`64 runs × 32 depth = 2,048 randomized calls` (`0` reverts)**:
  1. `invariant_solvency`: `tUSD8.balanceOf(vault) >= vault.totalLiability()`
  2. `invariant_exactLiabilitySum`: `vault.totalLiability() == sum(remainingOf(streamId))`
  3. `invariant_zeroDustConservation`: `totalLiability + totalWithdrawn + totalRefunded == totalDeposited` (`0` wei dust)
- **Live Aevum Testnet (`44005`) Fork Integration Tests — `AevumForkTest`**: `2 / 2 PASS` against real `tUSD8` (`0x4565...3483`) and real ERC-8004 Agent #1 (`0x4Aa5...Ba6b`) with EIP-3009 gasless stream creation + zero-dust cancel
- **Shanghai Bytecode Audit**: `✓ 8 bytecode blobs checked: Shanghai-safe.`
- **Frontend Production Build (`web/`)**: `tsc -b && vite build` clean (`0` TypeScript errors, static bundle ready for GitHub Pages / Vercel)

---

## Quickstart & Reproduction

### 1. Run Smart Contract Tests & Shanghai Audit

```bash
cd contracts
forge build
forge test --no-match-path 'test/fork/*' -vv

# Live fork test against real Aevum Testnet tUSD8 & ERC-8004 (no funds required)
forge test --match-path 'test/fork/*' --fork-url aevum --evm-version shanghai -vv

# Verify zero Cancun opcodes
cd ..
node tools/check-shanghai.mjs contracts/out
```

### 2. Run the Web Application Locally

```bash
cd web
npm install
npm run dev       # http://localhost:5173
npm run build     # static GitHub Pages / Vercel bundle in web/dist/
```

The Web App connects **read-only to live QDay Aevum Testnet (`44005`)** immediately on load (displaying live block height, live `tUSD8` metadata, and live on-chain ERC-8004 Agents #1–#8), includes a 60fps per-second stream + zero-dust cancel simulator, a live Confirmation of Payee lookalike-attack tester (*Agent #1 vs. Agent #7*), and MetaMask / Rabby wallet integration with 1-click Aevum network switching and EIP-712 gasless withdrawal signing.

### 3. Deploy to QDay Aevum Testnet (`44005`)

1. Fund your throwaway testnet deployer address via either:
   - **QDay Web Faucet**: https://faucet.qday.info/en (Cloudflare Turnstile protected; 1 human click -> `5 tQDAY` + `tUSD8`)
   - **QDay Discord Faucet**: join https://discord.gg/bYPhjmrSfK, verify, and run `/faucet <YOUR_TESTNET_ADDRESS>` (`1 tQDAY` + `5 tUSD8`)
2. Deploy both contracts + execute live payroll lifecycle transactions:
   ```powershell
   .\scripts\deploy-aevum.ps1
   ```
   Or directly with Foundry:
   ```bash
   cd contracts
   forge script script/Deploy.s.sol --rpc-url aevum --broadcast --legacy --account <foundry-keystore>
   ```

---

## QDay Judging Criteria Alignment

| # | Judging Criterion | Delivered Evidence |
|---|---|---|
| 1 | **UX & Presentation** | Responsive dark financial dashboard (`web/`), zero-wallet read-only Aevum telemetry, 1-click MetaMask Aevum network switch, plain-language CoP status verdicts. |
| 2 | **Clear & Verifiable Demo** | Live 60fps per-second streaming simulator, 1-click lookalike CoP attack test (*Brindlewood #1 vs #7*), live on-chain solvency inspector, chunked explorer tx proofs. |
| 3 | **Comprehensive Documentation** | Turnkey Foundry + Vite reproduction commands, Mermaid architecture, exact Aevum `44005` addresses, third-party `NOTICE.md`, and automated deploy script. |
| 4 | **Innovation & Originality** | Unites Track 2 streaming payroll with Track 4 ERC-8004 Confirmation of Payee + live ownership drift detection + gasless EIP-3009 funding & EIP-712 claims. |
| 5 | **Technical Quality & Platform Integration** | 100% Shanghai-safe bytecode, real `tUSD8` EIP-3009 + real Aevum ERC-8004 fork-verified, 20/20 passing Foundry tests including 2,048-call stateful invariants. |
| 6 | **Real-World Utility** | Directly solves wrong-address corporate payroll risk and employee gas friction for Web3 DAOs, global contractors, and autonomous AI agent payroll treasuries. |
| 7 | **Safety, Trust & Controls** | Per-employer spend caps (`setSpendCap`), zero-PII legal name hashing, instant payee `revokePayee()`, strict `balance >= totalLiability` solvency, and user-sovereign `pause()`. |

---

## Credits & License

MIT Licensed — see [LICENSE](LICENSE) and [NOTICE.md](NOTICE.md). Based on network tooling and Shanghai verification patterns from [Aevum Starter Kit](https://github.com/qday-io/aevum-starter-kit) (MIT, © 2026 PQA Labs).
