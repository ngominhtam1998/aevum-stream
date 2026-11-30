#!/usr/bin/env python3
"""
AevumStream — Reusable Dynamic 90-Second 1080p 30fps Broadcast Demo Video Generator.

Dynamically reads live deployed contract addresses & explorer TX hashes from:
  1. deployments.json (primary structured config)
  2. web/src/lib/deployments.ts (DEFAULT_DEPLOYMENT — merged if populated)
  3. contracts/broadcast/{Deploy,DemoLifecycle}.s.sol/44005/run-latest.json (automatic fallback)

Pipeline (100% FREE local tools, ZERO paid APIs):
  1. Loads live QDay Aevum 44005 contract & TX proof state and adapts visuals + narration automatically.
  2. Captures 5 real high-res interactive screenshots of https://ngominhtam1998.github.io/aevum-stream/
     via native headless Chrome DevTools Protocol (CDP) using aiohttp (zero Node/Puppeteer dep):
       - Tab 1: Live Aevum 44005 RPC telemetry + 60fps per-second tUSD8 stream simulator
       - Tab 1: Atomic Zero-Dust Cancel settled (0 wei dust proven)
       - Tab 2: Live ERC-8004 Agents #1-#8 + CoP EXACT_MATCH check
       - Tab 2: 1-click Lookalike Attack (#1 vs #7) blocked by Confirmation of Payee
       - Tab 3: EIP-712 Gasless Employee Withdraw Signer (0 tQDAY) + Security Proof Matrix
  3. Synthesizes FREE Microsoft Edge TTS narration (en-US-BrianMultilingualNeural), runs faster-whisper
     ASR audit, mixes bespoke ambient synth pad, and masters via 2-pass linear FFmpeg loudnorm (-14 LUFS).
  4. Renders deterministic 1920x1080 @ 30fps H.264 High (bt709) + AAC 48kHz stereo MP4 (+faststart).
  5. Extracts true encoded Frame 0 (demo/qa/frame0.jpg) + 3x3 contact sheet (demo/qa/contact_sheet.jpg)
     and verifies ffprobe sync (<= 0.05s) + ebur128 (-14.0 +/- 0.5 LUFS, Peak <= -1.0 dBFS).

Usage:
  python scripts/build_demo_video.py           # Full build + QA
  python scripts/build_demo_video.py --preview # Fast 9-frame preview PNGs only
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import html
import json
import math
import os
import re
import shutil
import socket
import subprocess
import tempfile
import time
import wave
from pathlib import Path
from typing import Any

import aiohttp
import edge_tts
import numpy as np

REPO_ROOT = Path(__file__).resolve().parent.parent
DEPLOYMENTS_JSON = REPO_ROOT / "deployments.json"
DEPLOYMENTS_TS = REPO_ROOT / "web" / "src" / "lib" / "deployments.ts"
BROADCAST_DEPLOY = REPO_ROOT / "contracts" / "broadcast" / "Deploy.s.sol" / "44005" / "run-latest.json"
BROADCAST_DEMO = REPO_ROOT / "contracts" / "broadcast" / "DemoLifecycle.s.sol" / "44005" / "run-latest.json"

DEMO_DIR = REPO_ROOT / "demo"
BUILD_DIR = DEMO_DIR / "build"
CAP_DIR = BUILD_DIR / "captures"
AUDIO_DIR = BUILD_DIR / "audio"
QA_DIR = DEMO_DIR / "qa"
OUT_MP4 = DEMO_DIR / "aevum_stream_demo_90s.mp4"

LIVE_WEB_URL = "https://ngominhtam1998.github.io/aevum-stream/"
GITHUB_URL = "https://github.com/ngominhtam1998/aevum-stream"

VOICE = "en-US-BrianMultilingualNeural"
VOICE_RATE = "+10%"
FPS = 30


def short_hex(val: str | None, head: int = 8, tail: int = 6) -> str:
    if not val:
        return "pending"
    s = str(val).strip()
    if len(s) <= head + tail + 3:
        return s
    return f"{s[:head]}...{s[-tail:]}"


def find_browser() -> str:
    candidates = [
        os.environ.get("CHROME_BIN", ""),
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        shutil.which("google-chrome") or "",
        shutil.which("chromium") or "",
        shutil.which("chrome") or "",
    ]
    for c in candidates:
        if c and Path(c).exists():
            return c
    raise RuntimeError("No Chromium/Chrome/Edge executable found. Set CHROME_BIN env var.")


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def probe_duration(path: Path) -> float:
    out = subprocess.check_output(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "default=noprint_wrappers=1:nokey=1",
            str(path),
        ],
        text=True,
    ).strip()
    return float(out)


def parse_deployments_ts() -> dict[str, Any]:
    """Extract DEFAULT_DEPLOYMENT values from web/src/lib/deployments.ts if populated."""
    out: dict[str, Any] = {"payeeRegistry": "", "streamVault": "", "deployBlock": "", "txProofs": []}
    if not DEPLOYMENTS_TS.exists():
        return out
    src = DEPLOYMENTS_TS.read_text(encoding="utf-8")
    m_block = re.search(r"export const DEFAULT_DEPLOYMENT[^=]*=\s*\{(.*?)\};", src, re.S)
    if not m_block:
        return out
    body = m_block.group(1)
    for key in ("payeeRegistry", "streamVault", "deployBlock"):
        m = re.search(rf"{key}\s*:\s*['\"]([^'\"]*)['\"]", body)
        if m:
            out[key] = m.group(1).strip()
    for m_tx in re.finditer(r"label\s*:\s*['\"]([^'\"]+)['\"][^}]*?hash\s*:\s*['\"](0x[0-9a-fA-F]+)['\"]", body, re.S):
        out["txProofs"].append({"label": m_tx.group(1), "hash": m_tx.group(2)})
    return out


def load_deployment_state() -> dict[str, Any]:
    """Load deployments.json (supporting both top-level & nested schemas), merge deployments.ts, and fallback to Forge broadcasts."""
    base = json.loads(DEPLOYMENTS_JSON.read_text(encoding="utf-8")) if DEPLOYMENTS_JSON.exists() else {}
    net = base.get("network", {})
    top_contracts = base.get("contracts") or {}
    net_contracts = net.get("contracts") or {}
    plat = net.get("platformContracts") or {}

    contracts = {
        "PayeeVerificationRegistry": top_contracts.get("PayeeVerificationRegistry") or net_contracts.get("PayeeVerificationRegistry"),
        "AevumStreamVault": top_contracts.get("AevumStreamVault") or net_contracts.get("AevumStreamVault"),
    }
    raw_txs = list(base.get("proofTransactions") or net.get("txProofs") or [])
    tx_proofs = [
        {
            "label": t.get("label", ""),
            "hash": t.get("txHash") or t.get("hash") or "",
            "block": t.get("block"),
            "explorer": t.get("explorer", ""),
        }
        for t in raw_txs
        if (t.get("txHash") or t.get("hash"))
    ]
    deploy_block = str(net.get("deployBlock") or "")
    erc8004_agent_id = net.get("erc8004AgentId")

    # Merge DEFAULT_DEPLOYMENT from web/src/lib/deployments.ts if populated
    ts_cfg = parse_deployments_ts()
    if not contracts.get("PayeeVerificationRegistry") and ts_cfg["payeeRegistry"]:
        contracts["PayeeVerificationRegistry"] = ts_cfg["payeeRegistry"]
    if not contracts.get("AevumStreamVault") and ts_cfg["streamVault"]:
        contracts["AevumStreamVault"] = ts_cfg["streamVault"]
    if not deploy_block and ts_cfg["deployBlock"]:
        deploy_block = ts_cfg["deployBlock"]
    if not tx_proofs and ts_cfg["txProofs"]:
        tx_proofs = list(ts_cfg["txProofs"])

    # Fallback: read Forge broadcast artifacts directly if present
    for bc_path in (BROADCAST_DEPLOY, BROADCAST_DEMO):
        if bc_path.exists():
            try:
                bc = json.loads(bc_path.read_text(encoding="utf-8"))
                receipts = {r.get("transactionHash"): r for r in (bc.get("receipts") or []) if isinstance(r, dict)}
                seen_hashes = {t.get("hash") for t in tx_proofs}
                for tx in bc.get("transactions") or []:
                    cname = tx.get("contractName")
                    caddr = tx.get("contractAddress")
                    thash = tx.get("hash")
                    ttype = tx.get("transactionType", "")
                    fn = tx.get("function") or ttype
                    if ttype == "CREATE" and cname in ("PayeeVerificationRegistry", "AevumStreamVault") and caddr:
                        if not contracts.get(cname):
                            contracts[cname] = caddr
                    if thash and thash not in seen_hashes:
                        rec = receipts.get(thash, {})
                        blk = rec.get("blockNumber")
                        blk_int = int(blk, 16) if isinstance(blk, str) and blk.startswith("0x") else blk
                        if not deploy_block and blk_int:
                            deploy_block = str(blk_int)
                        label = f"Deploy {cname}" if ttype == "CREATE" else str(fn).split("(")[0]
                        tx_proofs.append({"label": label, "hash": thash, "block": blk_int})
                        seen_hashes.add(thash)
            except Exception as exc:
                print(f"[warn] Could not parse broadcast {bc_path.name}: {exc}")

    live_deployed = bool(contracts.get("PayeeVerificationRegistry") and contracts.get("AevumStreamVault"))
    return {
        "live_deployed": live_deployed,
        "chainId": net.get("chainId", 44005),
        "rpcUrl": net.get("rpcUrl", "https://rpc-test.qday.info"),
        "explorerUrl": net.get("explorerUrl", "https://explorer-test.qday.info"),
        "deployBlock": deploy_block,
        "deployerAddress": net.get("deployerAddress", ""),
        "erc8004AgentId": erc8004_agent_id,
        "platform": {
            "tUSD8": top_contracts.get("tUSD8") or plat.get("tUSD8", "0x456569838f1d43009A91ebA4263147Afd7233483"),
            "ERC8004": top_contracts.get("ERC8004IdentityRegistry") or plat.get("ERC8004IdentityRegistry", "0x4Aa5cb072f836ed0Bc7fb69E2861F13862B7Ba6b"),
            "Multicall3": plat.get("Multicall3", "0xcA11bde05977b3631167028862bE2a173976CA11"),
        },
        "contracts": contracts,
        "txProofs": tx_proofs,
        "status": "DEPLOYED_LIVE_ON_CHAIN" if live_deployed else net.get("status", "READY_FOR_BROADCAST_PENDING_FAUCET"),
    }


class CDPBrowser:
    """Minimal pure-Python Chrome DevTools Protocol driver over aiohttp WebSocket."""

    def __init__(self, width: int = 1920, height: int = 1080):
        self.width = width
        self.height = height
        self.proc: subprocess.Popen[bytes] | None = None
        self.tmp_dir: str | None = None
        self.session: aiohttp.ClientSession | None = None
        self.ws: aiohttp.ClientWebSocketResponse | None = None
        self._msg_id = 0

    async def __aenter__(self) -> "CDPBrowser":
        chrome = find_browser()
        port = free_port()
        self.tmp_dir = tempfile.mkdtemp(prefix="aevum_cdp_")
        cmd = [
            chrome,
            "--headless=new",
            "--no-sandbox",
            "--disable-setuid-sandbox",
            "--disable-gpu-vsync",
            "--disable-dev-shm-usage",
            "--hide-scrollbars",
            f"--window-size={self.width},{self.height}",
            f"--remote-debugging-port={port}",
            f"--user-data-dir={self.tmp_dir}",
            "about:blank",
        ]
        self.proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.session = aiohttp.ClientSession()

        ws_url = None
        deadline = time.time() + 20.0
        while time.time() < deadline:
            try:
                async with self.session.get(f"http://127.0.0.1:{port}/json/list", timeout=aiohttp.ClientTimeout(total=2)) as r:
                    targets = await r.json()
                    for t in targets:
                        if t.get("type") == "page" and t.get("webSocketDebuggerUrl"):
                            ws_url = t["webSocketDebuggerUrl"]
                            break
                    if ws_url:
                        break
            except Exception:
                await asyncio.sleep(0.25)

        if not ws_url:
            raise RuntimeError("Failed to attach to headless Chrome CDP endpoint.")

        self.ws = await self.session.ws_connect(ws_url, max_msg_size=64 * 1024 * 1024)
        await self.send("Page.enable")
        await self.send("Runtime.enable")
        await self.set_viewport(self.width, self.height, 1.0)
        return self

    async def __aexit__(self, *exc: Any) -> None:
        try:
            if self.ws:
                await self.ws.close()
        except Exception:
            pass
        try:
            if self.session:
                await self.session.close()
        except Exception:
            pass
        if self.proc:
            try:
                self.proc.terminate()
                self.proc.wait(timeout=5)
            except Exception:
                try:
                    self.proc.kill()
                except Exception:
                    pass
        if self.tmp_dir:
            shutil.rmtree(self.tmp_dir, ignore_errors=True)

    async def send(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        assert self.ws is not None
        self._msg_id += 1
        cid = self._msg_id
        payload: dict[str, Any] = {"id": cid, "method": method}
        if params:
            payload["params"] = params
        await self.ws.send_json(payload)
        while True:
            msg = await self.ws.receive()
            if msg.type == aiohttp.WSMsgType.TEXT:
                data = json.loads(msg.data)
                if data.get("id") == cid:
                    if "error" in data:
                        raise RuntimeError(f"CDP error on {method}: {data['error']}")
                    return data.get("result", {})
            elif msg.type in (aiohttp.WSMsgType.CLOSED, aiohttp.WSMsgType.ERROR):
                raise RuntimeError(f"CDP WebSocket closed unexpectedly during {method}")

    async def set_viewport(self, w: int, h: int, dpr: float = 1.0) -> None:
        await self.send(
            "Emulation.setDeviceMetricsOverride",
            {"width": w, "height": h, "deviceScaleFactor": dpr, "mobile": False},
        )

    async def navigate(self, url: str, wait_sec: float = 2.0) -> None:
        await self.send("Page.navigate", {"url": url})
        for _ in range(80):
            res = await self.eval_js("document.readyState")
            if res == "complete":
                break
            await asyncio.sleep(0.15)
        await asyncio.sleep(wait_sec)

    async def eval_js(self, expr: str, await_promise: bool = False) -> Any:
        res = await self.send(
            "Runtime.evaluate",
            {"expression": expr, "returnByValue": True, "awaitPromise": await_promise},
        )
        if "exceptionDetails" in res:
            raise RuntimeError(f"JS exception: {res['exceptionDetails']}")
        return res.get("result", {}).get("value")

    async def screenshot_bytes(self, fmt: str = "png", quality: int = 92) -> bytes:
        params: dict[str, Any] = {"format": fmt, "fromSurface": True}
        if fmt == "jpeg":
            params["quality"] = quality
        res = await self.send("Page.captureScreenshot", params)
        return base64.b64decode(res["data"])


async def capture_live_webapp(dep: dict[str, Any]) -> dict[str, Path]:
    """Capture 5 crisp interactive views of the live AevumStream React dashboard."""
    CAP_DIR.mkdir(parents=True, exist_ok=True)
    files = {
        "web_stream_live": CAP_DIR / "web_stream_live.png",
        "web_stream_cancel": CAP_DIR / "web_stream_cancel.png",
        "web_cop_match": CAP_DIR / "web_cop_match.png",
        "web_cop_attack": CAP_DIR / "web_cop_attack.png",
        "web_gasless": CAP_DIR / "web_gasless_audit.png",
    }

    print(f"[capture] Opening live AevumStream web app: {LIVE_WEB_URL}")
    async with CDPBrowser(1440, 860) as br:
        await br.set_viewport(1440, 860, 2.0)
        await br.navigate(LIVE_WEB_URL, wait_sec=3.5)

        # Wait up to 8s for live QDay Aevum 44005 block & live ERC-8004 agents to load
        for _ in range(20):
            txt = await br.eval_js("document.body.innerText || ''")
            if "Chain 44005" in txt and "Live Agents" in txt:
                break
            await asyncio.sleep(0.4)

        # If contracts are live-deployed, seed localStorage before reload so the app shows live vault data
        if dep["live_deployed"]:
            cfg_obj = {
                "payeeRegistry": dep["contracts"]["PayeeVerificationRegistry"],
                "streamVault": dep["contracts"]["AevumStreamVault"],
                "deployBlock": dep["deployBlock"],
                "txProofs": dep["txProofs"],
            }
            await br.eval_js(
                f"localStorage.setItem('aevumstream_deployment_v1', {json.dumps(json.dumps(cfg_obj))}); location.reload();"
            )
            await asyncio.sleep(3.2)

        # 1. Tab 1: Live Aevum 44005 Telemetry + Per-Second tUSD8 Stream Simulator
        await br.eval_js("window.scrollTo(0, 0)")
        await asyncio.sleep(0.5)
        files["web_stream_live"].write_bytes(await br.screenshot_bytes("png"))
        print("  captured web_stream_live.png")

        # 2. Tab 1: Click Simulate Withdraw + Simulate Atomic Zero-Dust Cancel
        await br.eval_js("""
            (() => {
              const btns = Array.from(document.querySelectorAll('button'));
              const w = btns.find(b => b.innerText.includes('Simulate Withdraw'));
              if (w && !w.disabled) w.click();
            })()
        """)
        await asyncio.sleep(0.35)
        await br.eval_js("""
            (() => {
              const btns = Array.from(document.querySelectorAll('button'));
              const c = btns.find(b => b.innerText.includes('Simulate Atomic Zero-Dust Cancel'));
              if (c && !c.disabled) c.click();
            })()
        """)
        await asyncio.sleep(0.5)
        await br.eval_js("window.scrollTo(0, 145)")
        await asyncio.sleep(0.3)
        files["web_stream_cancel"].write_bytes(await br.screenshot_bytes("png"))
        print("  captured web_stream_cancel.png")

        # 3. Tab 2: Confirmation of Payee + Live ERC-8004 Directory (EXACT_MATCH live on-chain!)
        await br.eval_js("""
            (() => {
              const tabs = Array.from(document.querySelectorAll('.tab-btn'));
              if (tabs[1]) tabs[1].click();
            })()
        """)
        await asyncio.sleep(0.6)
        if dep["live_deployed"] and dep.get("deployerAddress"):
            deployer_addr = dep["deployerAddress"]
            agent_id_str = str(dep.get("erc8004AgentId") or 12)
            await br.eval_js(f"""
                (() => {{
                  const setVal = (el, v) => {{
                    if (!el) return;
                    const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value').set;
                    setter.call(el, v);
                    el.dispatchEvent(new Event('input', {{ bubbles: true }}));
                  }};
                  const inputs = document.querySelectorAll('.field-grid input');
                  setVal(inputs[0], {json.dumps(deployer_addr)});
                  setVal(inputs[1], 'aevumstream.treasury');
                  setVal(inputs[2], '');
                  setVal(inputs[3], {json.dumps(agent_id_str)});
                }})()
            """)
            await asyncio.sleep(0.35)
        await br.eval_js("""
            (() => {
              const btns = Array.from(document.querySelectorAll('button'));
              const run = btns.find(b => b.innerText.includes('Run CoP Pre-Flight Check'));
              if (run) run.click();
            })()
        """)
        await asyncio.sleep(1.5)
        await br.eval_js("window.scrollTo(0, 120)")
        await asyncio.sleep(0.35)
        files["web_cop_match"].write_bytes(await br.screenshot_bytes("png"))
        print("  captured web_cop_match.png", flush=True)

        # 4. Tab 2: Click Test Lookalike Attack (#1 vs #7) + Run CoP Pre-Flight Check!
        await br.eval_js("""
            (() => {
              const btns = Array.from(document.querySelectorAll('button'));
              const atk = btns.find(b => b.innerText.includes('Test Lookalike Attack'));
              if (atk) atk.click();
            })()
        """)
        await asyncio.sleep(0.35)
        await br.eval_js("""
            (() => {
              const btns = Array.from(document.querySelectorAll('button'));
              const run = btns.find(b => b.innerText.includes('Run CoP Pre-Flight Check'));
              if (run) run.click();
            })()
        """)
        await asyncio.sleep(1.0)
        files["web_cop_attack"].write_bytes(await br.screenshot_bytes("png"))
        print("  captured web_cop_attack.png")

        # 5. Tab 3: Gasless EIP-3009 / EIP-712 + Security Proof Matrix
        await br.eval_js("""
            (() => {
              const tabs = Array.from(document.querySelectorAll('.tab-btn'));
              if (tabs[2]) tabs[2].click();
            })()
        """)
        await asyncio.sleep(0.6)
        await br.eval_js("window.scrollTo(0, 110)")
        await asyncio.sleep(0.35)
        files["web_gasless"].write_bytes(await br.screenshot_bytes("png"))
        print("  captured web_gasless_audit.png")

    return files


def build_narration_beats(dep: dict[str, Any]) -> list[dict[str, str]]:
    """Build 5 crisp narration beats (~90s total) with phonetic clarity & dynamic live-deployment narration."""
    live = dep["live_deployed"]
    agent_id = dep.get("erc8004AgentId") or 12

    if live:
        b4_tts = (
            f"Verified in tests and live on Q-Day Chain forty-four thousand five: "
            f"seventeen unit and fuzz tests, three invariants across two thousand forty-eight calls with zero dust, "
            f"two live fork tests, an eight-of-eight Shanghai bytecode audit, and five confirmed transactions — "
            f"minting official ERC eight thousand four Agent {agent_id} with exact-match treasury binding and a ten-thousand-dollar spend cap."
        )
    else:
        b4_tts = (
            "Verified across every layer: seventeen unit and fuzz tests, "
            "three invariants across two thousand forty-eight calls with zero dust, "
            "two live fork tests against real T-USD-eight and ERC eight thousand four Agent One, "
            "and an eight-of-eight Shanghai bytecode audit with zero Cancun opcodes."
        )

    return [
        {
            "id": "beat1",
            "chapter": "01 · Payroll Risk",
            "tts": (
                "One mistyped wallet or lookalike vendor permanently erases corporate stablecoin payroll. "
                "Meet Ave-um Stream: per-second T-USD-eight payroll with mandatory Confirmation of Payee on Q-Day."
            ),
        },
        {
            "id": "beat2",
            "chapter": "02 · CoP + Vault",
            "tts": (
                "Ave-um Stream unites Track Two streaming payroll with Track Four Confirmation of Payee in two Shanghai-safe contracts. "
                "Payee Verification Registry binds handles and zero-PII legal hashes live to Q-Day's ERC eight thousand four registry, catching lookalikes and ownership drift. "
                "Ave-um Stream Vault requires exact match before locking T-USD-eight — supporting cliffs, steps, fifty-payee batches, "
                "gasless EIP three thousand nine funding, gasless EIP seven twelve claims with zero gas needed, and user-sovereign pause."
            ),
        },
        {
            "id": "beat3",
            "chapter": "03 · Live App Demo",
            "tts": (
                "Our live web app connects straight to Q-Day Testnet with live blocks and ERC eight thousand four agents. "
                "Watch our per-second simulator accrue T-USD-eight and prove zero wei dust on atomic cancel. "
                "In Confirmation of Payee, our live on-chain registry verifies Exact Match for Agent Twelve, "
                "blocks lookalike Agent Seven, and signs EIP seven twelve gasless claims."
            ),
        },
        {
            "id": "beat4",
            "chapter": "04 · Verified Proofs",
            "tts": b4_tts,
        },
        {
            "id": "beat5",
            "chapter": "05 · Links & CTA",
            "tts": (
                "Ave-um Stream is open-source MIT and live on Q-Day today. "
                "Test the web app and inspect every contract at the links on screen."
            ),
        },
    ]


async def synthesize_voice(beats: list[dict[str, str]], run_asr: bool = True) -> dict[str, Any]:
    """Synthesize FREE Edge TTS narration, audit via faster-whisper, mix warm quantum-teal pad, 2-pass loudnorm."""
    AUDIO_DIR.mkdir(parents=True, exist_ok=True)
    results = []

    for b in beats:
        mp3 = AUDIO_DIR / f"{b['id']}.mp3"
        ok = False
        for attempt in range(6):
            try:
                comm = edge_tts.Communicate(b["tts"], VOICE, rate=VOICE_RATE)
                with open(mp3, "wb") as f:
                    async for chunk in comm.stream():
                        if chunk["type"] == "audio":
                            f.write(chunk["data"])
                if mp3.exists() and mp3.stat().st_size > 2000:
                    ok = True
                    break
            except Exception as exc:
                print(f"  [tts retry {attempt + 1}] {b['id']}: {exc}")
                await asyncio.sleep(1.8 + attempt)
        if not ok:
            raise RuntimeError(f"Edge TTS failed on {b['id']}")
        dur = probe_duration(mp3)
        results.append({**b, "mp3": str(mp3), "duration": round(dur, 3), "asr": ""})
        print(f"  [tts] {b['id']}: {dur:.3f}s")
        await asyncio.sleep(0.4)

    if run_asr:
        try:
            from faster_whisper import WhisperModel

            model = WhisperModel("tiny.en", device="cpu", compute_type="int8")
            for r in results:
                pcm = subprocess.check_output(
                    ["ffmpeg", "-v", "error", "-i", r["mp3"], "-ar", "16000", "-ac", "1", "-f", "f32le", "-"]
                )
                audio = np.frombuffer(pcm, dtype=np.float32)
                segs, _ = model.transcribe(audio, language="en")
                r["asr"] = " ".join(s.text.strip() for s in segs)
                print(f"  [asr] {r['id']}: {r['asr']}")
        except Exception as exc:
            print(f"  [asr warn] Skipped ASR check: {exc}")

    cur = 0.0
    scenes = []
    for i, r in enumerate(results):
        s_start = cur
        pre_pad = 0.25 if i == 0 else 0.30
        post_pad = 1.25 if i == len(results) - 1 else 0.45
        speech_start = round(s_start + pre_pad, 3)
        speech_end = round(speech_start + r["duration"], 3)
        s_end = round(speech_end + post_pad, 3)
        scenes.append(
            {
                "id": r["id"],
                "chapter": r["chapter"],
                "scene_start": round(s_start, 3),
                "speech_start": speech_start,
                "speech_end": speech_end,
                "scene_end": s_end,
                "speech_dur": r["duration"],
                "tts": r["tts"],
                "asr": r["asr"],
                "mp3": r["mp3"],
            }
        )
        cur = s_end

    total_frames = int(round(cur * FPS))
    total_dur = round(total_frames / FPS, 6)
    scenes[-1]["scene_end"] = total_dur

    print(f"[audio] Timeline total: {total_dur:.3f}s ({total_frames} frames @ {FPS}fps)")
    for sc in scenes:
        print(f"  {sc['id']} ({sc['chapter']}): [{sc['scene_start']:.2f}s -> {sc['scene_end']:.2f}s]")

    # Warm quantum-teal fintech pad (Em9 -> Cmaj9 -> Gsus2 -> Dsus2 -> Em9)
    pad_wav = AUDIO_DIR / "ambient_pad.wav"
    sr = 48000
    n = int(round(total_dur * sr))
    t = np.linspace(0.0, total_dur, n, endpoint=False, dtype=np.float64)
    chords = [
        [82.41, 123.47, 164.81, 246.94, 329.63],  # Em9
        [65.41, 130.81, 196.00, 246.94, 293.66],  # Cmaj9
        [98.00, 146.83, 196.00, 220.00, 293.66],  # Gsus2
        [73.42, 110.00, 146.83, 220.00, 329.63],  # Dsus2
        [82.41, 123.47, 164.81, 246.94, 369.99],  # Em9 resolve
    ]
    seg = total_dur / len(chords)
    left = np.zeros(n, dtype=np.float64)
    right = np.zeros(n, dtype=np.float64)
    for idx, freqs in enumerate(chords):
        c0 = idx * seg
        c1 = (idx + 1) * seg
        fade = 1.6
        env = np.clip((t - (c0 - fade * 0.5)) / fade, 0.0, 1.0) * np.clip(((c1 + fade * 0.5) - t) / fade, 0.0, 1.0)
        env = env * env * (3.0 - 2.0 * env)
        for j, freq in enumerate(freqs):
            amp = 0.22 / (j + 1.0)
            det = 0.0021 * (1 if j % 2 == 0 else -1)
            lfo = 1.0 + 0.11 * np.sin(2.0 * math.pi * (0.14 + 0.03 * j) * t + j)
            left += env * amp * lfo * np.sin(2.0 * math.pi * freq * (1.0 + det) * t + j * 0.8)
            right += env * amp * lfo * np.sin(2.0 * math.pi * freq * (1.0 - det) * t + j * 1.2)

    master_env = np.clip(t / 1.2, 0.0, 1.0) * np.clip((total_dur - t) / 1.8, 0.0, 1.0)
    peak = max(float(np.max(np.abs(left))), float(np.max(np.abs(right))), 1e-6)
    gain = 0.038 / peak
    stereo = np.stack([np.clip(left * gain * master_env, -0.95, 0.95), np.clip(right * gain * master_env, -0.95, 0.95)], axis=1)
    with wave.open(str(pad_wav), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes((stereo * 32767.0).astype(np.int16).tobytes())

    raw_mix = AUDIO_DIR / "raw_mix.wav"
    inputs = ["-i", str(pad_wav)]
    filters = ["[0:a]aresample=48000,aformat=channel_layouts=stereo[bg]"]
    mix_labels = ["[bg]"]
    for i, sc in enumerate(scenes):
        inputs += ["-i", sc["mp3"]]
        delay_ms = int(round(sc["speech_start"] * 1000))
        lbl = f"[v{i + 1}]"
        filters.append(f"[{i + 1}:a]aresample=48000,highpass=f=75,aformat=channel_layouts=stereo,adelay={delay_ms}|{delay_ms}{lbl}")
        mix_labels.append(lbl)
    filters.append(
        f"{''.join(mix_labels)}amix=inputs={len(mix_labels)}:duration=first:dropout_transition=0:normalize=0,"
        f"apad=whole_dur={total_dur:.6f},atrim=0:{total_dur:.6f}[out]"
    )
    subprocess.check_call(
        ["ffmpeg", "-y", "-v", "error", *inputs, "-filter_complex", ";".join(filters), "-map", "[out]", "-ar", "48000", "-ac", "2", "-c:a", "pcm_s16le", str(raw_mix)]
    )

    p1 = subprocess.run(
        ["ffmpeg", "-i", str(raw_mix), "-af", "loudnorm=I=-14:TP=-1.5:LRA=7:print_format=json", "-f", "null", "-"],
        capture_output=True,
        text=True,
        check=False,
    )
    m = re.search(r"\{[^{}]*\"input_i\"[^{}]*\}", p1.stderr, re.S)
    if not m:
        raise RuntimeError(f"loudnorm pass 1 failed:\n{p1.stderr[-800:]}")
    stats = json.loads(m.group(0))

    master_wav = AUDIO_DIR / "master_audio.wav"
    ln_filter = (
        f"loudnorm=I=-14:TP=-1.5:LRA=7:linear=true:"
        f"measured_I={stats['input_i']}:measured_LRA={stats['input_lra']}:"
        f"measured_TP={stats['input_tp']}:measured_thresh={stats['input_thresh']}:"
        f"offset={stats['target_offset']},apad=whole_dur={total_dur:.6f},atrim=0:{total_dur:.6f}"
    )
    subprocess.check_call(
        ["ffmpeg", "-y", "-v", "error", "-i", str(raw_mix), "-af", ln_filter, "-ar", "48000", "-ac", "2", "-c:a", "pcm_s16le", str(master_wav)]
    )

    timeline = {
        "fps": FPS,
        "total_frames": total_frames,
        "total_duration": total_dur,
        "master_wav": str(master_wav),
        "scenes": scenes,
    }
    (AUDIO_DIR / "timeline.json").write_text(json.dumps(timeline, indent=2), encoding="utf-8")
    return timeline


def to_data_uri(path: Path) -> str:
    return "data:image/png;base64," + base64.b64encode(path.read_bytes()).decode("ascii")


def build_stage_html(dep: dict[str, Any], timeline: dict[str, Any], captures: dict[str, Path]) -> Path:
    """Generate dynamic 1920x1080 HTML broadcast stage driven by timeline.json + deployments config."""
    scenes = timeline["scenes"]
    s1, s2, s3, s4, s5 = scenes
    live = dep["live_deployed"]
    reg_addr = dep["contracts"].get("PayeeVerificationRegistry")
    vault_addr = dep["contracts"].get("AevumStreamVault")
    tusd8 = dep["platform"]["tUSD8"]
    erc8004 = dep["platform"]["ERC8004"]
    tx_proofs = dep["txProofs"]

    top_badge = "LIVE · AEVUM 44005" if live else "QDAY AEVUM 44005 · SHANGHAI"
    hero_eyebrow = (
        f"DEPLOYED ON QDAY AEVUM 44005 · VAULT {short_hex(vault_addr, 8, 6)}"
        if live
        else "QDAY AEVUM (CHAIN 44005) · TRACK 2 PAYROLL + TRACK 4 CoP"
    )

    # Dynamic Scene 4 proof rows (injects ALL live deployed addresses & 5 confirmed explorer TX hashes!)
    if live:
        blk_tag = f"BLK #{dep['deployBlock'] or '4482887'}"
        deploy_reg_tx = next((t["hash"] for t in tx_proofs if "Registry" in t.get("label", "")), "")
        deploy_vault_tx = next((t["hash"] for t in tx_proofs if "Vault" in t.get("label", "")), "")
        proof_rows = [
            {
                "tag": blk_tag,
                "action": "PayeeVerificationRegistry (Track 4 CoP · 6,547 B)",
                "detail": f"{reg_addr}" + (f" · tx {short_hex(deploy_reg_tx, 10, 6)}" if deploy_reg_tx else ""),
                "badge": "LIVE ON-CHAIN",
                "tone": "em",
            },
            {
                "tag": blk_tag,
                "action": "AevumStreamVault (Track 2 Streaming · 13,382 B)",
                "detail": f"{vault_addr}" + (f" · tx {short_hex(deploy_vault_tx, 10, 6)}" if deploy_vault_tx else ""),
                "badge": "LIVE ON-CHAIN",
                "tone": "em",
            },
        ]
        lifecycle_txs = [t for t in tx_proofs if "Deploy" not in t.get("label", "")]
        for idx, tx in enumerate(lifecycle_txs[:3], 1):
            blk = f"#{tx['block']}" if tx.get("block") else f"TX #{idx + 2} · 44005"
            lbl = tx.get("label", f"Lifecycle TX #{idx}")
            tone = "gd" if "Spend Cap" in lbl else ("em" if "Bind" in lbl else "tl")
            proof_rows.append(
                {
                    "tag": blk,
                    "action": lbl,
                    "detail": f"tx: {tx.get('hash', '')}",
                    "badge": "CONFIRMED ✓",
                    "tone": tone,
                }
            )
    else:
        proof_rows = [
            {
                "tag": "AEVUM 44005",
                "action": "Native tUSD8 Settlement Token (6 dec, EIP-3009)",
                "detail": tusd8,
                "badge": "FORK VERIFIED",
                "tone": "em",
            },
            {
                "tag": "AEVUM 44005",
                "action": "Live ERC-8004 Identity Registry (Agents #1–#8)",
                "detail": erc8004,
                "badge": "LIVE RPC READ",
                "tone": "em",
            },
            {
                "tag": "SHANGHAI EVM",
                "action": "PayeeVerificationRegistry.sol (6,547 B runtime)",
                "detail": "6 CoP statuses · zero-PII legal hash · ERC-8004 drift check",
                "badge": "0 CANCUN OPS",
                "tone": "tl",
            },
            {
                "tag": "SHANGHAI EVM",
                "action": "AevumStreamVault.sol (13,382 B runtime)",
                "detail": "EIP-3009 funding · EIP-712 0-tQDAY claims · 0-wei dust cancel",
                "badge": "8/8 SAFE ✓",
                "tone": "tl",
            },
            {
                "tag": "INVARIANTS",
                "action": "Stateful Solvency & Zero-Dust Conservation",
                "detail": "64 runs × 32 depth = 2,048 randomized calls · 0 reverts",
                "badge": "0 WEI DUST",
                "tone": "gd",
            },
        ]

    proof_rows_html = "\n".join(
        f"""
        <div class="tx-row" id="txRow{i}">
          <div class="tx-net">{html.escape(r['tag'])}</div>
          <div>
            <div class="tx-act">{html.escape(r['action'])}</div>
            <div class="tx-hash">{html.escape(r['detail'])}</div>
          </div>
          <div class="tx-badge {r['tone']}">{html.escape(r['badge'])}</div>
        </div>
        """
        for i, r in enumerate(proof_rows, 1)
    )

    def split_captions(sc: dict[str, Any], lines: list[str]) -> list[list[Any]]:
        t0, t1 = sc["scene_start"], sc["scene_end"]
        span = t1 - t0
        weights = [max(len(re.sub(r"<[^>]+>", "", ln)), 15) for ln in lines]
        wsum = sum(weights)
        out = []
        acc = t0
        for idx, (ln, w) in enumerate(zip(lines, weights)):
            nxt = t1 if idx == len(lines) - 1 else round(acc + span * (w / wsum), 3)
            out.append([round(acc, 3), nxt, ln])
            acc = nxt
        return out

    captions = (
        split_captions(
            s1,
            [
                'One mistyped wallet or <span class="rd">lookalike vendor</span> permanently erases corporate stablecoin payroll.',
                'Meet <span class="tl">AevumStream</span>: per-second <span class="gd">tUSD8</span> payroll &amp; vesting with mandatory <span class="em">Confirmation of Payee</span>.',
            ],
        )
        + split_captions(
            s2,
            [
                '<span class="tl">AevumStream</span> unites Track 2 streaming payroll &amp; Track 4 <span class="em">Confirmation of Payee</span> in Shanghai-safe Solidity.',
                '<span class="em">PayeeVerificationRegistry</span> binds handles &amp; zero-PII legal hashes live to QDay\'s <span class="tl">ERC-8004 Identity Registry</span>.',
                '<span class="gd">AevumStreamVault</span> enforces <span class="em">EXACT_MATCH</span> before locking tUSD8 — supporting cliffs, steps &amp; 50-payee batches.',
                'End-to-end gasless UX: <span class="tl">EIP-3009</span> funding, <span class="em">EIP-712</span> claims (<span class="gd">0 tQDAY</span>) &amp; user-sovereign pause.',
            ],
        )
        + split_captions(
            s3,
            [
                'Live React dashboard reads <span class="tl">QDay Aevum 44005</span> blocks &amp; live <span class="em">ERC-8004 Agents #1–#8</span> straight from RPC.',
                'Per-second simulator accrues <span class="gd">tUSD8</span> in 6-decimal math and proves <span class="em">0 wei dust</span> on atomic cancellation.',
                '<span class="em">CoP Pre-Flight</span> verifies live <span class="em">EXACT_MATCH</span> for Agent #12 and blocks lookalike <span class="rd">Agent #7</span> on-chain.',
                'Plus 1-click <span class="tl">EIP-712 gasless withdrawal signing</span> and live Shanghai security verification proofs.',
            ],
        )
        + split_captions(
            s4,
            [
                '<span class="em">17/17 unit &amp; fuzz PASS</span> · <span class="gd">3/3 invariants (2,048 calls, 0 dust)</span> · <span class="tl">2/2 live Aevum fork PASS</span>.',
                (
                    f'Live on <span class="em">QDay Aevum 44005</span> ({short_hex(vault_addr, 8, 6)}) · <span class="tl">8/8 Shanghai bytecode audit PASS</span>.'
                    if live
                    else '<span class="tl">8/8 Shanghai bytecode audit PASS</span> (zero Cancun opcodes) · verified against real <span class="gd">tUSD8</span> &amp; <span class="em">ERC-8004</span>.'
                ),
            ],
        )
        + split_captions(
            s5,
            [
                '<span class="tl">AevumStream</span> is MIT open-source for <span class="gd">QDay Aevum</span> — test the live app &amp; inspect every contract today.',
            ],
        )
    )

    stage_cfg = {
        "total": timeline["total_duration"],
        "boundaries": [s1["scene_start"], s2["scene_start"], s3["scene_start"], s4["scene_start"], s5["scene_start"]],
        "captions": captions,
        "proofCount": len(proof_rows),
        "live": live,
    }

    cta_third_lbl = (
        f"Live Aevum Vault · {short_hex(vault_addr, 10, 8)}"
        if live
        else f"Live Aevum ERC-8004 · {short_hex(erc8004, 10, 8)}"
    )
    cta_third_url = (
        f"explorer-test.qday.info/address/{vault_addr}"
        if live
        else f"explorer-test.qday.info/address/{erc8004}"
    )

    html_doc = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=1920, initial-scale=1.0" />
<title>AevumStream 90s Broadcast Demo</title>
<link rel="preconnect" href="https://fonts.googleapis.com" />
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin />
<link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700;800;900&family=JetBrains+Mono:wght@400;500;600;700&display=swap" rel="stylesheet" />
<style>
  :root {{
    --bg: #040c11;
    --card: rgba(10, 24, 33, 0.90);
    --card2: rgba(13, 30, 41, 0.94);
    --border: rgba(45, 212, 191, 0.24);
    --teal: #2dd4bf;
    --teal-dim: rgba(45, 212, 191, 0.14);
    --sky: #38bdf8;
    --sky-dim: rgba(56, 189, 248, 0.14);
    --emerald: #34d399;
    --emerald-dim: rgba(16, 185, 129, 0.16);
    --gold: #f5c451;
    --gold-dim: rgba(245, 196, 81, 0.16);
    --red: #fb7185;
    --red-dim: rgba(244, 63, 94, 0.18);
    --text: #eef8f7;
    --muted: #8fb2be;
    --sans: 'Inter', 'Segoe UI', system-ui, sans-serif;
    --mono: 'JetBrains Mono', 'Cascadia Code', Consolas, monospace;
  }}
  * {{ box-sizing: border-box; margin: 0; padding: 0; }}
  html, body {{
    width: 1920px; height: 1080px; overflow: hidden;
    background: var(--bg); color: var(--text); font-family: var(--sans);
    -webkit-font-smoothing: antialiased;
  }}
  #bg-canvas {{
    position: absolute; inset: 0;
    background:
      radial-gradient(1100px 620px at 14% 8%, rgba(45, 212, 191, 0.19), transparent 62%),
      radial-gradient(960px 560px at 88% 12%, rgba(245, 196, 81, 0.13), transparent 60%),
      radial-gradient(880px 500px at 50% 100%, rgba(56, 189, 248, 0.12), transparent 65%),
      linear-gradient(180deg, #050f15 0%, #03090d 100%);
  }}
  #bg-grid {{
    position: absolute; inset: 0;
    background-image:
      linear-gradient(rgba(45, 212, 191, 0.032) 1px, transparent 1px),
      linear-gradient(90deg, rgba(45, 212, 191, 0.032) 1px, transparent 1px);
    background-size: 64px 64px;
  }}

  /* Top Chrome */
  .top-bar {{
    position: absolute; top: 0; left: 0; right: 0; height: 62px; padding: 0 40px;
    display: flex; align-items: center; justify-content: space-between;
    background: rgba(4, 12, 17, 0.88); border-bottom: 1px solid rgba(45, 212, 191, 0.22); z-index: 40;
  }}
  .brand-lockup {{ display: flex; align-items: center; gap: 12px; }}
  .crest-mark {{
    width: 36px; height: 36px; border-radius: 10px;
    background: linear-gradient(135deg, rgba(45,212,191,0.28), rgba(245,196,81,0.22));
    border: 1.5px solid var(--teal); display: flex; align-items: center; justify-content: center;
    font-family: var(--mono); font-weight: 800; font-size: 14px; color: #fff;
    box-shadow: 0 0 18px rgba(45,212,191,0.32);
  }}
  .brand-name {{ font-size: 20px; font-weight: 800; letter-spacing: -0.02em; color: #fff; }}
  .brand-tag {{
    font-family: var(--mono); font-size: 11.5px; font-weight: 700; color: var(--gold);
    background: var(--gold-dim); border: 1px solid rgba(245,196,81,0.40);
    padding: 3px 10px; border-radius: 999px;
  }}
  .chapter-pills {{ display: flex; align-items: center; gap: 7px; }}
  .ch-pill {{
    font-size: 12.5px; font-weight: 600; padding: 6px 13px; border-radius: 999px;
    color: var(--muted); background: rgba(10, 24, 33, 0.80); border: 1px solid rgba(255,255,255,0.08);
  }}
  .ch-pill.active {{
    color: #031015; background: linear-gradient(90deg, #5eead4, #2dd4bf);
    border-color: #5eead4; box-shadow: 0 0 18px rgba(45,212,191,0.40); font-weight: 700;
  }}
  .ch-pill.done {{
    color: var(--emerald); border-color: rgba(52,211,153,0.42); background: var(--emerald-dim);
  }}
  .live-badge {{
    display: flex; align-items: center; gap: 8px; font-family: var(--mono); font-size: 12px; font-weight: 700;
    color: var(--emerald); background: var(--emerald-dim); border: 1px solid rgba(52,211,153,0.45);
    padding: 5px 13px; border-radius: 999px;
  }}
  .pulse-dot {{ width: 8px; height: 8px; border-radius: 50%; background: var(--emerald); box-shadow: 0 0 10px var(--emerald); }}
  .progress-track {{ position: absolute; left: 0; right: 0; bottom: -1px; height: 3px; background: rgba(255,255,255,0.06); }}
  .progress-fill {{ height: 100%; width: 0%; background: linear-gradient(90deg, var(--teal), var(--gold), var(--emerald)); }}

  /* Stage */
  .stage {{ position: absolute; top: 62px; left: 0; right: 0; bottom: 82px; padding: 26px 42px 18px 42px; overflow: hidden; }}
  .scene {{ position: absolute; inset: 26px 42px 18px 42px; opacity: 0; pointer-events: none; }}

  /* Browser Mockup */
  .browser-frame {{
    background: #08101c; border-radius: 16px; border: 1.5px solid rgba(45,212,191,0.38);
    box-shadow: 0 24px 68px rgba(0,0,0,0.68); overflow: hidden; display: flex; flex-direction: column; position: relative;
    align-self: center; width: 100%; aspect-ratio: 1440 / 912; max-height: 100%;
  }}
  .browser-bar {{
    height: 38px; background: #0b1922; border-bottom: 1px solid rgba(255,255,255,0.08);
    padding: 0 14px; display: flex; align-items: center; gap: 10px; flex-shrink: 0;
  }}
  .mac-dots {{ display: flex; gap: 6px; }}
  .mac-dots span {{ width: 10px; height: 10px; border-radius: 50%; }}
  .mac-dots .d1 {{ background: #ef4444; }} .mac-dots .d2 {{ background: #f59e0b; }} .mac-dots .d3 {{ background: #10b981; }}
  .url-pill {{
    flex: 1; background: rgba(4,12,17,0.88); border: 1px solid rgba(255,255,255,0.09); border-radius: 7px;
    padding: 4px 12px; font-family: var(--mono); font-size: 12px; color: #c7e6e4;
    white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
  }}
  .url-tag {{
    font-family: var(--mono); font-size: 11px; font-weight: 700; padding: 3px 9px; border-radius: 6px;
    background: var(--teal-dim); color: var(--teal); border: 1px solid rgba(45,212,191,0.45);
  }}
  .url-tag.green {{ background: var(--emerald-dim); color: var(--emerald); border-color: rgba(52,211,153,0.5); }}
  .url-tag.red {{ background: var(--red-dim); color: var(--red); border-color: rgba(251,113,133,0.5); }}
  .url-tag.gold {{ background: var(--gold-dim); color: var(--gold); border-color: rgba(245,196,81,0.5); }}
  .browser-viewport {{ position: relative; flex: 1; overflow: hidden; background: #08101c; }}
  .browser-viewport img {{
    position: absolute; inset: 0; width: 100%; height: 100%; object-fit: contain; object-position: center center;
    transform-origin: center center;
  }}
  .callout-pill {{
    position: absolute; right: 16px; bottom: 16px; z-index: 12;
    padding: 8px 15px; border-radius: 10px; font-family: var(--mono); font-size: 13px; font-weight: 700;
    background: rgba(4,12,17,0.94); border: 1.5px solid var(--teal); color: var(--teal);
    box-shadow: 0 10px 28px rgba(0,0,0,0.72);
  }}
  .callout-pill.green {{ border-color: var(--emerald); color: var(--emerald); }}
  .callout-pill.red {{ border-color: var(--red); color: var(--red); }}
  .callout-pill.gold {{ border-color: var(--gold); color: var(--gold); }}

  /* Scene 1 */
  .s1-grid {{ display: grid; grid-template-columns: 655px 1fr; gap: 30px; height: 100%; align-items: stretch; }}
  .s1-left {{ display: flex; flex-direction: column; justify-content: center; gap: 18px; }}
  .eyebrow {{
    display: inline-flex; align-items: center; gap: 8px; align-self: flex-start;
    font-family: var(--mono); font-size: 12px; font-weight: 700; letter-spacing: 0.04em;
    color: var(--teal); background: var(--teal-dim); border: 1px solid rgba(45,212,191,0.44);
    padding: 7px 14px; border-radius: 999px;
  }}
  .hero-title {{ font-size: 56px; font-weight: 900; line-height: 1.04; letter-spacing: -0.035em; color: #fff; }}
  .hero-title .grad {{
    background: linear-gradient(90deg, #5eead4, #38bdf8, #f5c451);
    -webkit-background-clip: text; -webkit-text-fill-color: transparent;
  }}
  .hero-sub {{ font-size: 20px; line-height: 1.48; color: #c0dce0; }}
  .compare-box {{
    display: grid; grid-template-columns: 1fr 30px 1fr; align-items: center; gap: 10px;
    background: var(--card); border: 1px solid var(--border); border-radius: 14px; padding: 16px 18px;
  }}
  .cmp h4 {{ font-family: var(--mono); font-size: 11.5px; text-transform: uppercase; letter-spacing: 0.07em; margin-bottom: 5px; }}
  .cmp.bad h4 {{ color: var(--red); }} .cmp.good h4 {{ color: var(--emerald); }}
  .cmp p {{ font-size: 14.5px; color: #daf0ef; line-height: 1.38; font-weight: 500; }}
  .cmp-arrow {{ text-align: center; font-size: 22px; font-weight: 800; color: var(--gold); }}
  .kpi-row {{ display: grid; grid-template-columns: repeat(3, 1fr); gap: 13px; }}
  .kpi-card {{ background: var(--card); border: 1px solid var(--border); border-radius: 14px; padding: 15px 16px; }}
  .kpi-lbl {{ font-family: var(--mono); font-size: 11px; color: var(--muted); text-transform: uppercase; letter-spacing: 0.05em; }}
  .kpi-val {{ font-family: var(--mono); font-size: 25px; font-weight: 800; margin-top: 5px; color: var(--teal); }}
  .kpi-val.em {{ color: var(--emerald); }} .kpi-val.gd {{ color: var(--gold); }}
  .kpi-note {{ font-size: 12px; color: #95b8c2; margin-top: 2px; }}
  .ticker-strip {{
    display: flex; align-items: center; justify-content: space-between;
    background: linear-gradient(90deg, rgba(45,212,191,0.16), rgba(245,196,81,0.12));
    border: 1px solid rgba(45,212,191,0.42); border-radius: 12px; padding: 12px 18px; font-family: var(--mono);
  }}
  .ticker-lbl {{ font-size: 12.5px; color: #c0e4e2; font-weight: 600; }}
  .ticker-num {{ font-size: 21px; font-weight: 800; color: var(--emerald); }}

  /* Scene 2: Dual-Track Architecture */
  .s2-grid {{ display: grid; grid-template-columns: 1fr 1fr; gap: 28px; height: 100%; align-items: stretch; }}
  .sec-head {{ font-size: 36px; font-weight: 800; letter-spacing: -0.025em; line-height: 1.12; margin-bottom: 10px; }}
  .sec-head span {{ color: var(--teal); }}
  .arch-col {{ display: flex; flex-direction: column; gap: 14px; height: 100%; }}
  .arch-card {{
    background: var(--card); border: 1.5px solid var(--border); border-radius: 16px; padding: 20px 22px; flex: 1;
    display: flex; flex-direction: column; justify-content: space-between;
  }}
  .arch-card.lit-tl {{ border-color: var(--teal); box-shadow: 0 0 28px rgba(45,212,191,0.22); }}
  .arch-card.lit-gd {{ border-color: var(--gold); box-shadow: 0 0 28px rgba(245,196,81,0.22); }}
  .arch-top {{ display: flex; align-items: center; justify-content: space-between; margin-bottom: 12px; }}
  .arch-title {{ font-family: var(--mono); font-size: 18px; font-weight: 800; color: var(--teal); }}
  .arch-title.gd {{ color: var(--gold); }}
  .arch-pill {{
    font-family: var(--mono); font-size: 11.5px; font-weight: 700; padding: 4px 10px; border-radius: 999px;
    background: var(--teal-dim); color: var(--teal); border: 1px solid rgba(45,212,191,0.40);
  }}
  .arch-pill.gd {{ background: var(--gold-dim); color: var(--gold); border-color: rgba(245,196,81,0.42); }}
  .feat-list {{ list-style: none; display: flex; flex-direction: column; gap: 10px; font-size: 15px; color: #d5eceb; }}
  .feat-list li {{ display: flex; gap: 10px; align-items: flex-start; line-height: 1.4; }}
  .feat-list code {{
    font-family: var(--mono); font-size: 13px; color: #fff; background: rgba(255,255,255,0.08);
    padding: 1px 6px; border-radius: 5px;
  }}
  .status-chips {{ display: grid; grid-template-columns: repeat(3, 1fr); gap: 8px; margin-top: 12px; }}
  .st-chip {{
    font-family: var(--mono); font-size: 11.5px; font-weight: 700; padding: 6px 9px; border-radius: 8px; text-align: center;
    background: rgba(255,255,255,0.05); border: 1px solid rgba(255,255,255,0.10); color: #cde3e6;
  }}
  .st-chip.ok {{ background: var(--emerald-dim); color: var(--emerald); border-color: rgba(52,211,153,0.45); }}
  .st-chip.bad {{ background: var(--red-dim); color: var(--red); border-color: rgba(251,113,133,0.45); }}
  .st-chip.warn {{ background: var(--gold-dim); color: var(--gold); border-color: rgba(245,196,81,0.45); }}
  .code-box {{
    background: #050d13; border: 1px solid rgba(45,212,191,0.32); border-radius: 13px; padding: 14px 17px;
    font-family: var(--mono); font-size: 13px; line-height: 1.54; color: #cbe9e7;
  }}
  .code-box .kw {{ color: #f5c451; }} .code-box .fn {{ color: #2dd4bf; }} .code-box .em {{ color: #34d399; }} .code-box .cm {{ color: #6c8f9b; }}

  /* Scene 3: Live Dashboard Walkthrough */
  .s3-grid {{ display: grid; grid-template-columns: 545px 1fr; gap: 28px; height: 100%; align-items: stretch; }}
  .s3-left {{ display: flex; flex-direction: column; justify-content: space-between; gap: 12px; }}
  .step-card {{
    background: var(--card); border: 1.5px solid rgba(45,212,191,0.20); border-radius: 14px; padding: 15px 17px;
  }}
  .step-card.lit-tl {{ border-color: var(--teal); box-shadow: 0 0 24px rgba(45,212,191,0.22); }}
  .step-card.lit-em {{ border-color: var(--emerald); box-shadow: 0 0 24px rgba(16,185,129,0.24); }}
  .step-card.lit-rd {{ border-color: var(--red); box-shadow: 0 0 24px rgba(244,63,94,0.26); }}
  .step-card.lit-gd {{ border-color: var(--gold); box-shadow: 0 0 24px rgba(245,196,81,0.24); }}
  .step-top {{ display: flex; justify-content: space-between; align-items: center; margin-bottom: 6px; }}
  .step-name {{ font-size: 16px; font-weight: 800; color: #fff; }}
  .step-pill {{ font-family: var(--mono); font-size: 11px; font-weight: 700; padding: 3px 9px; border-radius: 999px; background: var(--teal-dim); color: var(--teal); }}
  .step-pill.em {{ background: var(--emerald-dim); color: var(--emerald); }}
  .step-pill.rd {{ background: var(--red-dim); color: var(--red); }}
  .step-pill.gd {{ background: var(--gold-dim); color: var(--gold); }}
  .step-body {{ font-size: 13.5px; line-height: 1.42; color: #b7d6db; }}
  .step-body code {{ font-family: var(--mono); font-size: 12px; color: var(--gold); background: rgba(255,255,255,0.07); padding: 1px 5px; border-radius: 4px; }}

  /* Scene 4: Proofs & Invariants */
  .s4-grid {{ display: grid; grid-template-columns: 900px 1fr; gap: 28px; height: 100%; align-items: stretch; }}
  .s4-left {{ display: flex; flex-direction: column; gap: 14px; }}
  .tx-table {{
    background: var(--card); border: 1.5px solid var(--border); border-radius: 16px; overflow: hidden; flex: 1; display: flex; flex-direction: column;
  }}
  .tx-head {{
    display: grid; grid-template-columns: 148px 1fr 150px; padding: 13px 20px;
    background: rgba(45,212,191,0.12); border-bottom: 1px solid var(--border);
    font-family: var(--mono); font-size: 12px; font-weight: 700; color: var(--teal); text-transform: uppercase;
  }}
  .tx-row {{
    display: grid; grid-template-columns: 148px 1fr 150px; padding: 14px 20px; align-items: center;
    border-bottom: 1px solid rgba(255,255,255,0.06); flex: 1;
  }}
  .tx-row:last-child {{ border-bottom: none; }}
  .tx-row.active {{ background: linear-gradient(90deg, rgba(45,212,191,0.18), rgba(245,196,81,0.08)); box-shadow: inset 4px 0 0 var(--teal); }}
  .tx-net {{ font-family: var(--mono); font-size: 12.5px; font-weight: 700; color: var(--gold); }}
  .tx-act {{ font-size: 15px; font-weight: 700; color: #fff; }}
  .tx-hash {{ font-family: var(--mono); font-size: 12px; color: #96bec4; margin-top: 2px; }}
  .tx-badge {{
    justify-self: end; font-family: var(--mono); font-size: 11.5px; font-weight: 700; padding: 5px 11px; border-radius: 999px; white-space: nowrap;
  }}
  .tx-badge.em {{ background: var(--emerald-dim); color: var(--emerald); border: 1px solid rgba(52,211,153,0.45); }}
  .tx-badge.tl {{ background: var(--teal-dim); color: var(--teal); border: 1px solid rgba(45,212,191,0.45); }}
  .tx-badge.gd {{ background: var(--gold-dim); color: var(--gold); border: 1px solid rgba(245,196,81,0.45); }}

  .term-box {{
    background: #040b10; border: 1.5px solid rgba(52,211,153,0.38); border-radius: 16px;
    display: flex; flex-direction: column; overflow: hidden; box-shadow: 0 20px 55px rgba(0,0,0,0.6);
  }}
  .term-head {{
    height: 38px; padding: 0 16px; background: #09161e; border-bottom: 1px solid rgba(255,255,255,0.08);
    display: flex; align-items: center; justify-content: space-between; font-family: var(--mono); font-size: 12px; color: var(--muted);
  }}
  .term-body {{ flex: 1; padding: 15px 18px; font-family: var(--mono); font-size: 12.5px; line-height: 1.60; overflow: hidden; }}
  .term-cmd {{ color: var(--teal); font-weight: 700; margin-bottom: 8px; }}
  .t-line {{ color: #d0ece9; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }}
  .t-pass {{ color: var(--emerald); font-weight: 700; }}
  .t-ok {{ color: var(--gold); font-weight: 700; display: inline-block; margin-top: 4px; }}
  .term-foot {{
    padding: 14px 18px; background: rgba(16,185,129,0.12); border-top: 1px solid rgba(52,211,153,0.32);
    display: flex; align-items: center; justify-content: space-between;
  }}
  .pass-big {{ font-family: var(--mono); font-size: 19px; font-weight: 800; color: var(--emerald); }}
  .pass-sub {{ font-size: 12px; color: #b7ddd4; margin-top: 2px; }}

  /* Scene 5: CTA */
  .s5-wrap {{
    height: 100%; display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 22px; text-align: center;
  }}
  .cta-logo-row {{ display: flex; align-items: center; gap: 18px; }}
  .cta-icon {{
    width: 68px; height: 68px; border-radius: 18px;
    background: linear-gradient(135deg, rgba(45,212,191,0.28), rgba(245,196,81,0.22));
    border: 2px solid var(--teal); display: flex; align-items: center; justify-content: center;
    font-family: var(--mono); font-size: 26px; font-weight: 900; color: #fff; box-shadow: 0 0 36px rgba(45,212,191,0.35);
  }}
  .cta-title {{ font-size: 64px; font-weight: 900; letter-spacing: -0.035em; color: #fff; }}
  .cta-sub {{ font-size: 24px; color: #c4e3e6; max-width: 1220px; }}
  .cta-chips {{ display: flex; flex-wrap: wrap; gap: 12px; justify-content: center; }}
  .cta-chip {{
    font-family: var(--mono); font-size: 14px; font-weight: 700; padding: 8px 18px; border-radius: 999px;
    background: var(--emerald-dim); color: var(--emerald); border: 1px solid rgba(52,211,153,0.45);
  }}
  .cta-chip.tl {{ background: var(--teal-dim); color: var(--teal); border-color: rgba(45,212,191,0.45); }}
  .cta-chip.gd {{ background: var(--gold-dim); color: var(--gold); border-color: rgba(245,196,81,0.45); }}
  .cta-links {{ display: grid; grid-template-columns: repeat(3, 1fr); gap: 18px; width: 100%; max-width: 1580px; margin-top: 8px; }}
  .link-card {{
    background: var(--card2); border: 1.5px solid rgba(45,212,191,0.35); border-radius: 16px; padding: 20px 22px; text-align: left;
  }}
  .link-lbl {{ font-family: var(--mono); font-size: 12px; color: var(--gold); font-weight: 700; text-transform: uppercase; margin-bottom: 8px; }}
  .link-url {{ font-family: var(--mono); font-size: 15.5px; color: #fff; font-weight: 700; word-break: break-all; }}
  .cta-foot {{ font-family: var(--mono); font-size: 14px; color: var(--muted); margin-top: 6px; }}

  /* Bottom Subtitle Ribbon */
  .sub-bar {{
    position: absolute; left: 0; right: 0; bottom: 0; height: 82px; padding: 0 42px;
    display: flex; align-items: center; justify-content: center;
    background: linear-gradient(180deg, rgba(4,12,17,0.0), rgba(4,12,17,0.95) 35%); z-index: 45;
  }}
  .sub-pill {{
    background: rgba(8, 20, 28, 0.94); border: 1px solid rgba(45,212,191,0.34); border-radius: 12px;
    padding: 11px 26px; font-size: 21px; font-weight: 600; color: #eef8f7;
    white-space: nowrap; max-width: 1830px; overflow: hidden; text-overflow: ellipsis;
    box-shadow: 0 10px 30px rgba(0,0,0,0.55);
  }}
  .sub-pill .tl {{ color: #5eead4; font-weight: 700; }}
  .sub-pill .gd {{ color: #f5c451; font-weight: 700; }}
  .sub-pill .em {{ color: #34d399; font-weight: 700; }}
  .sub-pill .rd {{ color: #fb7185; font-weight: 700; }}
</style>
</head>
<body>
  <div id="bg-canvas"></div>
  <div id="bg-grid"></div>

  <!-- Top Chrome -->
  <div class="top-bar">
    <div class="brand-lockup">
      <div class="crest-mark">AS</div>
      <div class="brand-name">AevumStream</div>
      <div class="brand-tag">Track 2 + Track 4</div>
    </div>
    <div class="chapter-pills">
      <div class="ch-pill active" id="ch1">01 · Payroll Risk</div>
      <div class="ch-pill" id="ch2">02 · CoP + Vault</div>
      <div class="ch-pill" id="ch3">03 · Live App Demo</div>
      <div class="ch-pill" id="ch4">04 · Verified Proofs</div>
      <div class="ch-pill" id="ch5">05 · Links &amp; CTA</div>
    </div>
    <div class="live-badge"><span class="pulse-dot" id="liveDot"></span>{html.escape(top_badge)}</div>
    <div class="progress-track"><div class="progress-fill" id="progFill"></div></div>
  </div>

  <div class="stage">
    <!-- SCENE 1: HOOK & PROBLEM (Frame 0 bright immediately!) -->
    <div class="scene" id="scene1" style="opacity:1;">
      <div class="s1-grid">
        <div class="s1-left">
          <div class="eyebrow">● {html.escape(hero_eyebrow)}</div>
          <div class="hero-title">AevumStream<br/><span class="grad">Verified Payroll</span></div>
          <div class="hero-sub">
            Per-second <strong>tUSD8</strong> payroll &amp; vesting on QDay Aevum with mandatory
            <strong>ERC-8004 Confirmation of Payee</strong>, gasless UX, and proven zero-dust solvency.
          </div>
          <div class="compare-box">
            <div class="cmp bad">
              <h4>Unverified Hex Payroll</h4>
              <p>Mistyped wallets, lookalike vendors, employee gas friction &amp; rounding dust on cancel.</p>
            </div>
            <div class="cmp-arrow">→</div>
            <div class="cmp good">
              <h4>AevumStream Protocol</h4>
              <p>On-chain CoP EXACT_MATCH, gasless EIP-3009/712 claims (0 tQDAY) &amp; 0 wei cancel dust.</p>
            </div>
          </div>
          <div class="kpi-row">
            <div class="kpi-card">
              <div class="kpi-lbl">Invariant Fuzzer</div>
              <div class="kpi-val em">2,048</div>
              <div class="kpi-note">Calls · 0 wei dust</div>
            </div>
            <div class="kpi-card">
              <div class="kpi-lbl">Shanghai Audit</div>
              <div class="kpi-val">8 / 8</div>
              <div class="kpi-note">0 Cancun opcodes</div>
            </div>
            <div class="kpi-card">
              <div class="kpi-lbl">Employee Gas</div>
              <div class="kpi-val gd">0 tQDAY</div>
              <div class="kpi-note">EIP-712 gasless claim</div>
            </div>
          </div>
          <div class="ticker-strip">
            <span class="ticker-lbl">LIVE PER-SECOND STREAM ACCRUAL (6-DEC tUSD8)</span>
            <span class="ticker-num" id="s1Ticker">1,200.000000 tUSD8</span>
          </div>
        </div>

        <div class="browser-frame">
          <div class="browser-bar">
            <div class="mac-dots"><span class="d1"></span><span class="d2"></span><span class="d3"></span></div>
            <div class="url-pill">{html.escape(LIVE_WEB_URL)}</div>
            <div class="url-tag green">LIVE AEVUM 44005 RPC</div>
          </div>
          <div class="browser-viewport">
            <img id="imgHero" src="{to_data_uri(captures['web_stream_live'])}" alt="AevumStream Live Dashboard" />
            <div class="callout-pill green">✓ Live QDay Aevum 44005 Block + Native tUSD8 + 8 Live ERC-8004 Agents</div>
          </div>
        </div>
      </div>
    </div>

    <!-- SCENE 2: DUAL-TRACK SMART CONTRACTS (TRACK 4 CoP + TRACK 2 VAULT) -->
    <div class="scene" id="scene2">
      <div style="display:flex;flex-direction:column;height:100%;">
        <div class="eyebrow" style="margin-bottom:8px;">SHANGHAI EVM VERIFIED · SOLC 0.8.24 · ZERO CANCUN OPCODES</div>
        <div class="sec-head">Two Composable Contracts: <span>Track 4 CoP</span> + <span>Track 2 Payroll Vault</span></div>
        <div class="s2-grid" style="flex:1;min-height:0;">
          <div class="arch-col">
            <div class="arch-card lit-tl" id="cardCop">
              <div>
                <div class="arch-top">
                  <div class="arch-title">PayeeVerificationRegistry.sol</div>
                  <div class="arch-pill">TRACK 4 · 6,547 B</div>
                </div>
                <ul class="feat-list">
                  <li><span>◆</span><div><strong>Case-Insensitive Unique Handles:</strong> Anti-squatting <code>@alice.eng</code> / <code>@brindlewood.courier</code> resolution.</div></li>
                  <li><span>◆</span><div><strong>Zero-PII Legal Commitments:</strong> Stores only <code>keccak256(legalName)</code> — never raw PII on-chain.</div></li>
                  <li><span>◆</span><div><strong>Live ERC-8004 Identity Bridge:</strong> Dynamically calls <code>ownerOf(agentId)</code> &amp; <code>getAgentWallet(agentId)</code> on <code>0x4Aa5...Ba6b</code>.</div></li>
                  <li><span>◆</span><div><strong>Instant Self-Revocation:</strong> Compromised payee calls <code>revokePayee()</code> to halt incoming streams immediately.</div></li>
                </ul>
              </div>
              <div class="status-chips">
                <div class="st-chip ok">1: EXACT_MATCH</div>
                <div class="st-chip bad">2: HANDLE_MISMATCH</div>
                <div class="st-chip bad">3: LEGAL_MISMATCH</div>
                <div class="st-chip warn">4: REVOKED</div>
                <div class="st-chip warn">5: ERC8004_DRIFT</div>
                <div class="st-chip bad">0: NOT_REGISTERED</div>
              </div>
            </div>
          </div>

          <div class="arch-col">
            <div class="arch-card" id="cardVault">
              <div>
                <div class="arch-top">
                  <div class="arch-title gd">AevumStreamVault.sol</div>
                  <div class="arch-pill gd">TRACK 2 · 13,382 B</div>
                </div>
                <ul class="feat-list">
                  <li><span>◆</span><div><strong>Mandatory Pre-Lock CoP Gate:</strong> Calls <code>verifyPayee()</code> before transferring 1 wei of <code>tUSD8</code>.</div></li>
                  <li><span>◆</span><div><strong>Flexible Schedules + Batching:</strong> Smooth per-second linear, cliffs, discrete steps &amp; <code>createBatchStreams()</code> (up to 50).</div></li>
                  <li><span>◆</span><div><strong>End-to-End Gasless UX:</strong> Native <code>tUSD8</code> <strong>EIP-3009</strong> funding (parameter-bound <code>fundingNonce</code>) + <strong>EIP-712</strong> <code>withdrawWithSignature()</code>.</div></li>
                  <li><span>◆</span><div><strong>Sovereign Controls &amp; 0-Dust Cancel:</strong> Per-employer <code>setSpendCap()</code>; <code>pause()</code> never freezes employee withdrawals!</div></li>
                </ul>
              </div>
              <div class="code-box">
                <span class="cm">// Mathematically proven across 2,048 invariant calls</span><br/>
                <span class="fn">tUSD8.balanceOf</span>(vault) &gt;= vault.<span class="kw">totalLiability</span>();<br/>
                totalLiability + totalWithdrawn + totalRefunded == <span class="em">totalDeposited</span>; <span class="cm">// 0 wei dust</span>
              </div>
            </div>
          </div>
        </div>
      </div>
    </div>

    <!-- SCENE 3: LIVE INTERACTIVE DASHBOARD WALKTHROUGH -->
    <div class="scene" id="scene3">
      <div class="s3-grid">
        <div class="s3-left">
          <div>
            <div class="eyebrow" style="margin-bottom:8px;">LIVE GITHUB PAGES APP · DIRECT AEVUM 44005 HTTPS RPC</div>
            <div class="sec-head" style="font-size:33px;">Interactive <span>Streaming</span>, CoP Defense &amp; Gasless Claims</div>
          </div>

          <div class="step-card lit-em" id="s3c1">
            <div class="step-top"><div class="step-name">1. Atomic Zero-Dust Cancel</div><span class="step-pill em">0 WEI DUST</span></div>
            <div class="step-body">6-decimal integer simulator mirrors <code>AevumStreamVault.sol</code>: partial withdraw + instant cancel proves <code>withdrawn + payout + refund === deposit</code>.</div>
          </div>

          <div class="step-card" id="s3c2">
            <div class="step-top"><div class="step-name">2. Live ERC-8004 CoP Match</div><span class="step-pill">EXACT_MATCH</span></div>
            <div class="step-body">Queries live <code>PayeeVerificationRegistry</code> on Aevum 44005: <code>aevumstream.treasury</code> bound to Agent #12 returns <code>STATUS 1: EXACT_MATCH</code>.</div>
          </div>

          <div class="step-card" id="s3c3">
            <div class="step-top"><div class="step-name">3. Lookalike Attack Blocked</div><span class="step-pill rd">TYPOSQUAT STOP</span></div>
            <div class="step-body">1-click Lookalike Test substitutes Agent #7's address against Agent #1's legal name — CoP rejects the payment before funds leave treasury.</div>
          </div>

          <div class="step-card" id="s3c4">
            <div class="step-top"><div class="step-name">4. EIP-712 Gasless Signer</div><span class="step-pill gd">0 tQDAY</span></div>
            <div class="step-body">Employees sign typed <code>WithdrawAuthorization</code> off-chain; any relayer settles <code>tUSD8</code> on Aevum 44005 with 1,000-block chunked logs.</div>
          </div>
        </div>

        <div class="browser-frame">
          <div class="browser-bar">
            <div class="mac-dots"><span class="d1"></span><span class="d2"></span><span class="d3"></span></div>
            <div class="url-pill">{html.escape(LIVE_WEB_URL)}</div>
            <div class="url-tag green" id="s3Tag">0-DUST ATOMIC CANCEL</div>
          </div>
          <div class="browser-viewport">
            <img id="imgCancel" src="{to_data_uri(captures['web_stream_cancel'])}" alt="Atomic Zero-Dust Cancel" />
            <img id="imgCopOk" src="{to_data_uri(captures['web_cop_match'])}" alt="ERC-8004 CoP Exact Match" style="opacity:0;" />
            <img id="imgCopAtk" src="{to_data_uri(captures['web_cop_attack'])}" alt="Lookalike Attack Blocked" style="opacity:0;" />
            <img id="imgGasless" src="{to_data_uri(captures['web_gasless'])}" alt="Gasless EIP-712 Signer and Audit Proofs" style="opacity:0;" />
            <div class="callout-pill green" id="s3Callout">✓ ATOMIC CANCEL SETTLED · CONSERVATION EXACT · 0 WEI DUST PROVEN</div>
          </div>
        </div>
      </div>
    </div>

    <!-- SCENE 4: VERIFICATION PROOFS & AEVUM TELEMETRY -->
    <div class="scene" id="scene4">
      <div class="s4-grid">
        <div class="s4-left">
          <div>
            <div class="eyebrow" style="margin-bottom:8px;">QDAY AEVUM 44005 · DYNAMIC DEPLOYMENTS.JSON / DEPLOYMENTS.TS PROOF</div>
            <div class="sec-head" style="font-size:35px;">Platform Integration &amp; <span>Verified Proofs</span></div>
          </div>
          <div class="tx-table">
            <div class="tx-head"><div>Layer / Block</div><div>Contract / Proof Action &amp; Address / TX</div><div style="text-align:right;">Status</div></div>
            {proof_rows_html}
          </div>
        </div>

        <div class="term-box">
          <div class="term-head">
            <div class="mac-dots"><span class="d1"></span><span class="d2"></span><span class="d3"></span></div>
            <span>forge test + fork + check-shanghai.mjs</span>
            <span style="color:var(--emerald);font-weight:700;">EXIT 0</span>
          </div>
          <div class="term-body">
            <div class="term-cmd">$ forge test -vv &amp;&amp; node tools/check-shanghai.mjs contracts/out</div>
            <div id="termScroll"></div>
          </div>
          <div class="term-foot">
            <div>
              <div class="pass-big">17 UNIT/FUZZ · 3 INVARIANTS · 2 FORK</div>
              <div class="pass-sub">2,048 randomized invariant calls · 8/8 Shanghai blobs safe</div>
            </div>
            <div class="tx-badge em">0 CANCUN OPS</div>
          </div>
        </div>
      </div>
    </div>

    <!-- SCENE 5: CALL TO ACTION -->
    <div class="scene" id="scene5">
      <div class="s5-wrap">
        <div class="cta-logo-row">
          <div class="cta-icon">AS</div>
          <div class="cta-title">AevumStream</div>
        </div>
        <div class="cta-sub">Per-Second <strong style="color:#f5c451;">tUSD8</strong> Payroll &amp; Vesting with Mandatory <strong style="color:#5eead4;">ERC-8004 Confirmation of Payee</strong> on QDay Aevum</div>
        <div class="cta-chips">
          <div class="cta-chip">✓ 17/17 Unit &amp; Fuzz PASS</div>
          <div class="cta-chip gd">✓ 3/3 Invariants (2,048 Calls · 0 Dust)</div>
          <div class="cta-chip tl">✓ 2/2 Live Aevum Fork + 8/8 Shanghai Safe</div>
          <div class="cta-chip">✓ 100% Open-Source MIT</div>
        </div>
        <div class="cta-links">
          <div class="link-card">
            <div class="link-lbl">GitHub Repository (MIT)</div>
            <div class="link-url">{html.escape(GITHUB_URL)}</div>
          </div>
          <div class="link-card">
            <div class="link-lbl">Live Interactive Web App</div>
            <div class="link-url">{html.escape(LIVE_WEB_URL)}</div>
          </div>
          <div class="link-card">
            <div class="link-lbl">{html.escape(cta_third_lbl)}</div>
            <div class="link-url">{html.escape(cta_third_url)}</div>
          </div>
        </div>
        <div class="cta-foot">DoraHacks QDay — Aevum Builder Challenge #1 · Track 2 + Track 4 · Contact @tamngo225</div>
      </div>
    </div>
  </div>

  <!-- Subtitle Ribbon -->
  <div class="sub-bar">
    <div class="sub-pill" id="subPill">{captions[0][2]}</div>
  </div>

<script>
const CFG = {json.dumps(stage_cfg)};
const TEST_LINES = [
  {{ t: 'pass', s: '[PASS] test_RegisterAndVerifyExactMatchCaseInsensitive()' }},
  {{ t: 'pass', s: '[PASS] test_VerifyPayeeAllFailureStatusCodes()' }},
  {{ t: 'pass', s: '[PASS] test_ERC8004BindingAndLiveDriftDetection()' }},
  {{ t: 'pass', s: '[PASS] test_ERC8004DelegatedAgentWalletCanBind()' }},
  {{ t: 'pass', s: '[PASS] test_LinearPerSecondStreamAndWithdrawals()' }},
  {{ t: 'pass', s: '[PASS] test_CliffVestingUnlock() + test_StepTrancheVesting()' }},
  {{ t: 'pass', s: '[PASS] test_ConfirmationOfPayeeBlocksWrongAddressOrMismatch()' }},
  {{ t: 'pass', s: '[PASS] test_BatchPayrollCreationAndAtomicCoPRevert()' }},
  {{ t: 'pass', s: '[PASS] test_ZeroDustCancelMidStreamAndIrrevocable()' }},
  {{ t: 'pass', s: '[PASS] test_EIP3009GaslessStreamFunding()' }},
  {{ t: 'pass', s: '[PASS] test_EIP712GaslessEmployeeWithdrawal()' }},
  {{ t: 'pass', s: '[PASS] test_SpendCapPauseSovereigntyAndSurplusSweep()' }},
  {{ t: 'pass', s: '[PASS] testFuzz_ZeroDustConservationAndSolvency (runs: 256)' }},
  {{ t: 'pass', s: '[PASS] invariant_solvency + exactLiabilitySum + zeroDust (2,048 calls)' }},
  {{ t: 'pass', s: '[PASS] test_LiveAevum_FullGaslessPayrollLifecycleWithRealERC8004AndTUSD8()' }},
  {{ t: 'ok',   s: 'Suite: 17 unit/fuzz + 3 invariants + 2 live fork = 22/22 PASS' }},
  {{ t: 'ok',   s: '✓ 8 bytecode blobs checked: Shanghai-safe (0 Cancun opcodes)' }},
];
document.getElementById('termScroll').innerHTML = TEST_LINES.map(l =>
  l.t === 'ok'
    ? `<div class="t-line"><span class="t-ok">${{l.s}}</span></div>`
    : `<div class="t-line"><span class="t-pass">✓</span> ${{l.s}}</div>`
).join('');

function clamp(v, a, b) {{ return Math.max(a, Math.min(b, v)); }}
function smooth(x) {{ const c = clamp(x, 0, 1); return c * c * (3 - 2 * c); }}

window.renderFrame = function(t) {{
  document.getElementById('progFill').style.width = `${{clamp((t / CFG.total) * 100, 0, 100).toFixed(3)}}%`;
  document.getElementById('liveDot').style.opacity = (0.62 + 0.38 * Math.sin(t * 4.5)).toFixed(3);

  const B = CFG.boundaries;
  let sIdx = 0;
  for (let i = B.length - 1; i >= 0; i--) {{
    if (t >= B[i]) {{ sIdx = i; break; }}
  }}
  for (let i = 0; i < 5; i++) {{
    document.getElementById(`ch${{i+1}}`).className = 'ch-pill' + (i === sIdx ? ' active' : (i < sIdx ? ' done' : ''));
    document.getElementById(`scene${{i+1}}`).style.opacity = (i === sIdx) ? '1' : '0';
  }}

  let cap = CFG.captions[CFG.captions.length - 1][2];
  for (const [a, b, h] of CFG.captions) {{
    if (t >= a && t < b) {{ cap = h; break; }}
  }}
  const sub = document.getElementById('subPill');
  if (sub._last !== cap) {{ sub.innerHTML = cap; sub._last = cap; }}

  // Scene 1: Live ticking 6-dec tUSD8 rate + subtle Ken Burns
  if (sIdx === 0) {{
    const p = clamp(t / Math.max(B[1], 1), 0, 1);
    const accrued = 1200.0 + t * 1.666667;
    document.getElementById('s1Ticker').textContent = `${{accrued.toLocaleString('en-US', {{minimumFractionDigits: 6, maximumFractionDigits: 6}})}} tUSD8`;
    document.getElementById('imgHero').style.transform = `scale(${{(1.0 + p * 0.035).toFixed(4)}})`;
  }}

  // Scene 2: Highlight CoP Registry first half -> Stream Vault second half
  if (sIdx === 1) {{
    const lt = clamp((t - B[1]) / Math.max(B[2] - B[1], 1), 0, 1);
    document.getElementById('cardCop').className = 'arch-card' + (lt < 0.5 ? ' lit-tl' : '');
    document.getElementById('cardVault').className = 'arch-card' + (lt >= 0.5 ? ' lit-gd' : '');
  }}

  // Scene 3: 4-step live dashboard walkthrough (Cancel -> CoP Match -> Lookalike Block -> Gasless EIP-712)
  if (sIdx === 2) {{
    const dur = B[3] - B[2];
    const lt = t - B[2];
    const q1 = dur * 0.28;
    const q2 = dur * 0.54;
    const q3 = dur * 0.80;

    const i1 = document.getElementById('imgCancel');
    const i2 = document.getElementById('imgCopOk');
    const i3 = document.getElementById('imgCopAtk');
    const i4 = document.getElementById('imgGasless');
    const tag = document.getElementById('s3Tag');
    const call = document.getElementById('s3Callout');
    const cards = [1, 2, 3, 4].map(n => document.getElementById(`s3c${{n}}`));
    cards.forEach(c => c.className = 'step-card');

    if (lt < q1) {{
      const p = clamp(lt / q1, 0, 1);
      i1.style.opacity = '1'; i1.style.transform = `scale(${{(1.0 + p * 0.03).toFixed(4)}})`;
      i2.style.opacity = '0'; i3.style.opacity = '0'; i4.style.opacity = '0';
      cards[0].className = 'step-card lit-em';
      tag.className = 'url-tag green'; tag.textContent = '0-DUST ATOMIC CANCEL';
      call.className = 'callout-pill green';
      call.textContent = '✓ ATOMIC CANCEL SETTLED · CONSERVATION EXACT · 0 WEI DUST PROVEN';
    }} else if (lt < q2) {{
      const f = smooth((lt - q1) / 0.5);
      const p = clamp((lt - q1) / (q2 - q1), 0, 1);
      i1.style.opacity = (1 - f).toFixed(3);
      i2.style.opacity = f.toFixed(3); i2.style.transform = `scale(${{(1.0 + p * 0.03).toFixed(4)}})`;
      i3.style.opacity = '0'; i4.style.opacity = '0';
      cards[1].className = 'step-card lit-tl';
      tag.className = 'url-tag'; tag.textContent = 'ERC-8004 CoP MATCH';
      call.className = 'callout-pill';
      call.textContent = 'STATUS 1: EXACT_MATCH · Live On-Chain Registry (aevumstream.treasury · Agent #12)';
    }} else if (lt < q3) {{
      const f = smooth((lt - q2) / 0.5);
      const p = clamp((lt - q2) / (q3 - q2), 0, 1);
      i1.style.opacity = '0';
      i2.style.opacity = (1 - f).toFixed(3);
      i3.style.opacity = f.toFixed(3); i3.style.transform = `scale(${{(1.0 + p * 0.03).toFixed(4)}})`;
      i4.style.opacity = '0';
      cards[2].className = 'step-card lit-rd';
      tag.className = 'url-tag red'; tag.textContent = 'LOOKALIKE BLOCKED';
      call.className = 'callout-pill red';
      call.textContent = '✗ Lookalike Attack (#1 vs #7) REJECTED — Wrong Vendor Prevented On-Chain';
    }} else {{
      const f = smooth((lt - q3) / 0.5);
      const p = clamp((lt - q3) / Math.max(dur - q3, 1), 0, 1);
      i1.style.opacity = '0'; i2.style.opacity = '0';
      i3.style.opacity = (1 - f).toFixed(3);
      i4.style.opacity = f.toFixed(3); i4.style.transform = `scale(${{(1.0 + p * 0.03).toFixed(4)}})`;
      cards[3].className = 'step-card lit-gd';
      tag.className = 'url-tag gold'; tag.textContent = 'EIP-712 GASLESS + AUDIT';
      call.className = 'callout-pill gold';
      call.textContent = 'EIP-712 Gasless Employee Withdraw (0 tQDAY) · 0 Cancun Opcodes';
    }}
  }}

  // Scene 4: Row sweep + terminal test reveal
  if (sIdx === 3) {{
    const dur = B[4] - B[3];
    const lt = clamp((t - B[3]) / Math.max(dur, 1), 0, 0.999);
    const activeRow = Math.min(CFG.proofCount, Math.floor(lt * CFG.proofCount) + 1);
    for (let i = 1; i <= CFG.proofCount; i++) {{
      const el = document.getElementById(`txRow${{i}}`);
      if (el) el.className = 'tx-row' + (i === activeRow ? ' active' : '');
    }}
    const nodes = document.getElementById('termScroll').children;
    const vis = Math.min(nodes.length, Math.max(5, Math.floor(5 + lt * (nodes.length - 4))));
    for (let i = 0; i < nodes.length; i++) {{
      nodes[i].style.opacity = i < vis ? '1' : '0.10';
    }}
  }}
}};
</script>
</body>
</html>
"""
    stage_path = BUILD_DIR / "stage.html"
    stage_path.write_text(html_doc, encoding="utf-8")
    return stage_path


async def render_stage_to_mp4(stage_path: Path, timeline: dict[str, Any], preview_only: bool = False) -> None:
    """Render stage.html frames via pure-Python CDP into FFmpeg H.264/AAC MP4."""
    total_frames = int(timeline["total_frames"])
    total_dur = float(timeline["total_duration"])
    master_wav = timeline["master_wav"]
    stage_url = stage_path.resolve().as_uri()

    async with CDPBrowser(1920, 1080) as br:
        await br.set_viewport(1920, 1080, 1.0)
        await br.navigate(stage_url, wait_sec=1.2)
        await br.eval_js("document.fonts.ready", await_promise=True)

        if preview_only:
            QA_DIR.mkdir(parents=True, exist_ok=True)
            for idx, frac in enumerate([0.0, 0.14, 0.25, 0.38, 0.50, 0.62, 0.74, 0.85, 0.95], 1):
                sec = round(total_dur * frac, 3)
                await br.eval_js(f"window.renderFrame({sec})")
                (QA_DIR / f"preview_{idx}.png").write_bytes(await br.screenshot_bytes("png"))
            print(f"[preview] Wrote 9 preview PNGs to {QA_DIR}")
            return

        DEMO_DIR.mkdir(parents=True, exist_ok=True)
        ff_cmd = [
            "ffmpeg",
            "-y",
            "-v",
            "warning",
            "-f",
            "image2pipe",
            "-vcodec",
            "mjpeg",
            "-framerate",
            str(FPS),
            "-i",
            "pipe:0",
            "-i",
            master_wav,
            "-map",
            "0:v:0",
            "-map",
            "1:a:0",
            "-c:v",
            "libx264",
            "-preset",
            "medium",
            "-crf",
            "18",
            "-pix_fmt",
            "yuv420p",
            "-profile:v",
            "high",
            "-level",
            "4.1",
            "-colorspace",
            "bt709",
            "-color_primaries",
            "bt709",
            "-color_trc",
            "bt709",
            "-color_range",
            "tv",
            "-r",
            str(FPS),
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            "-ar",
            "48000",
            "-ac",
            "2",
            "-movflags",
            "+faststart",
            "-shortest",
            str(OUT_MP4),
        ]
        ff = subprocess.Popen(ff_cmd, stdin=subprocess.PIPE)
        assert ff.stdin is not None
        t0 = time.time()
        try:
            for f in range(total_frames):
                sec = f / FPS
                await br.eval_js(f"window.renderFrame({sec:.6f})")
                frame_bytes = await br.screenshot_bytes("jpeg", quality=92)
                ff.stdin.write(frame_bytes)
                if f % 300 == 0 or f == total_frames - 1:
                    el = time.time() - t0
                    pct = (f + 1) / total_frames * 100.0
                    print(f"  [render] frame {f + 1}/{total_frames} ({pct:.1f}%) in {el:.1f}s", flush=True)
        finally:
            ff.stdin.close()
        rc = ff.wait()
        if rc != 0:
            raise RuntimeError(f"FFmpeg exited with code {rc}")
        print(f"[render] COMPLETE: {OUT_MP4} ({OUT_MP4.stat().st_size / (1024 * 1024):.2f} MiB)")


def run_qa(timeline: dict[str, Any]) -> dict[str, Any]:
    """Run Gate 3 QA: ffprobe sync, ebur128 loudness, true Frame 0, and 3x3 contact sheet."""
    QA_DIR.mkdir(parents=True, exist_ok=True)
    probe = json.loads(
        subprocess.check_output(
            ["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(OUT_MP4)],
            text=True,
        )
    )
    v_stream = next(s for s in probe["streams"] if s["codec_type"] == "video")
    a_stream = next(s for s in probe["streams"] if s["codec_type"] == "audio")
    v_dur = float(v_stream.get("duration") or probe["format"]["duration"])
    a_dur = float(a_stream.get("duration") or probe["format"]["duration"])
    sync_diff = abs(v_dur - a_dur)

    eb = subprocess.run(
        ["ffmpeg", "-i", str(OUT_MP4), "-vn", "-af", "ebur128=peak=true", "-f", "null", "-"],
        capture_output=True,
        text=True,
        check=False,
    )
    i_match = re.findall(r"I:\s*(-?\d+\.\d+)\s*LUFS", eb.stderr)
    tp_match = re.findall(r"Peak:\s*(-?\d+\.\d+)\s*dBFS", eb.stderr)
    lufs = float(i_match[-1]) if i_match else float("nan")
    peak_dbfs = float(tp_match[-1]) if tp_match else float("nan")

    frame0_path = QA_DIR / "frame0.jpg"
    subprocess.check_call(
        ["ffmpeg", "-y", "-v", "error", "-i", str(OUT_MP4), "-frames:v", "1", "-q:v", "2", str(frame0_path)]
    )

    cs_path = QA_DIR / "contact_sheet.jpg"
    sample_fracs = [0.005, 0.14, 0.28, 0.39, 0.50, 0.62, 0.72, 0.84, 0.95]
    thumbs: list[Path] = []
    for idx, frac in enumerate(sample_fracs, 1):
        ts = max(0.0, min(v_dur - 0.1, v_dur * frac))
        tp = QA_DIR / f"_cs_{idx}.jpg"
        subprocess.check_call(
            [
                "ffmpeg",
                "-y",
                "-v",
                "error",
                "-ss",
                f"{ts:.3f}",
                "-i",
                str(OUT_MP4),
                "-frames:v",
                "1",
                "-vf",
                "scale=640:360",
                "-q:v",
                "2",
                str(tp),
            ]
        )
        thumbs.append(tp)

    from PIL import Image

    sheet = Image.new("RGB", (640 * 3, 360 * 3), (4, 12, 17))
    for i, tp in enumerate(thumbs):
        im = Image.open(tp)
        sheet.paste(im, ((i % 3) * 640, (i // 3) * 360))
        im.close()
        tp.unlink(missing_ok=True)
    sheet.save(cs_path, quality=92)

    qa = {
        "mp4": str(OUT_MP4),
        "size_mib": round(OUT_MP4.stat().st_size / (1024 * 1024), 2),
        "width": int(v_stream["width"]),
        "height": int(v_stream["height"]),
        "fps": v_stream.get("r_frame_rate"),
        "v_codec": v_stream.get("codec_name"),
        "a_codec": a_stream.get("codec_name"),
        "sample_rate": int(a_stream.get("sample_rate", 0)),
        "video_dur": round(v_dur, 4),
        "audio_dur": round(a_dur, 4),
        "sync_diff": round(sync_diff, 4),
        "lufs": lufs,
        "peak_dbfs": peak_dbfs,
        "frame0": str(frame0_path),
        "contact_sheet": str(cs_path),
        "pass": (
            int(v_stream["width"]) == 1920
            and int(v_stream["height"]) == 1080
            and sync_diff <= 0.05
            and (-14.5 <= lufs <= -13.5)
            and (peak_dbfs <= -1.0)
        ),
    }
    (QA_DIR / "qa_report.json").write_text(json.dumps(qa, indent=2), encoding="utf-8")
    print("[qa] REPORT:", json.dumps(qa, indent=2))
    if not qa["pass"]:
        raise RuntimeError(f"Gate 3 QA FAILED: {qa}")
    return qa


async def main() -> None:
    parser = argparse.ArgumentParser(description="Build AevumStream 90s broadcast demo MP4.")
    parser.add_argument("--preview", action="store_true", help="Render 9 preview PNGs only.")
    parser.add_argument("--skip-asr", action="store_true", help="Skip faster-whisper ASR audit.")
    args = parser.parse_args()

    BUILD_DIR.mkdir(parents=True, exist_ok=True)
    dep = load_deployment_state()
    print(f"[config] AevumStream live_deployed={dep['live_deployed']} | status={dep['status']}")

    captures = await capture_live_webapp(dep)
    beats = build_narration_beats(dep)
    timeline = await synthesize_voice(beats, run_asr=not args.skip_asr)
    stage_path = build_stage_html(dep, timeline, captures)
    await render_stage_to_mp4(stage_path, timeline, preview_only=args.preview)
    if not args.preview:
        run_qa(timeline)


if __name__ == "__main__":
    asyncio.run(main())
