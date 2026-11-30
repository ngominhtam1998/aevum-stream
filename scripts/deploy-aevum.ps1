<#
.SYNOPSIS
  One-command deployment & live lifecycle proof script for QDay Aevum Testnet (Chain 44005).
.DESCRIPTION
  Reads the throwaway testnet deployer private key from an external key file (outside git),
  checks live tQDAY & tUSD8 balances, deploys PayeeVerificationRegistry + AevumStreamVault
  with `--legacy` (Aevum-safe type 0 transactions), and optionally runs DemoLifecycle.s.sol
  to produce live explorer transaction proofs.
#>
param(
  [string]$KeyFile = "C:\Users\DELL\.gemini\antigravity\scratch\survival-30d\.private\aevum_testnet_key.txt",
  [string]$RpcUrl = "https://rpc-test.qday.info",
  [switch]$SkipDemo
)

$ErrorActionPreference = "Stop"
$forge = "$env:USERPROFILE\.foundry\bin\forge.exe"
$cast  = "$env:USERPROFILE\.foundry\bin\cast.exe"
$tusd8 = "0x456569838f1d43009A91ebA4263147Afd7233483"

if (-not (Test-Path $KeyFile)) {
  throw "Key file not found: $KeyFile"
}

$lines = Get-Content $KeyFile
$pk = ($lines | Where-Object { $_ -match "^PRIVATE_KEY=" } | Select-Object -First 1) -replace "^PRIVATE_KEY=", ""
$addr = ($lines | Where-Object { $_ -match "^ADDRESS=" } | Select-Object -First 1) -replace "^ADDRESS=", ""
if (-not $pk -or -not $addr) { throw "Key file must contain ADDRESS= and PRIVATE_KEY=" }

Write-Host "=== AevumStream Testnet Deploy (Chain 44005) ===" -ForegroundColor Cyan
Write-Host "Deployer : $addr"

$tqday = [bigint]::Parse((& $cast balance $addr --rpc-url $RpcUrl).Trim())
$tusd8Raw = [bigint]::Parse((& $cast call $tusd8 "balanceOf(address)(uint256)" $addr --rpc-url $RpcUrl).Trim().Split(" ")[0])

Write-Host "tQDAY    : $tqday wei"
Write-Host "tUSD8    : $tusd8Raw base units ($([math]::Round([double]$tusd8Raw / 1e6, 6)) tUSD8)"

if ($tqday -lt [bigint]10000000000000000) {
  Write-Host "`nDeployer needs tQDAY gas first! Fund $addr via:" -ForegroundColor Yellow
  Write-Host "  1. Web Faucet     : https://faucet.qday.info/en"
  Write-Host "  2. Discord Faucet : /faucet $addr  (https://discord.gg/bYPhjmrSfK)"
  exit 1
}

$repoRoot = Split-Path -Parent $PSScriptRoot
Push-Location "$repoRoot\contracts"

Write-Host "`n[1/3] Compiling & auditing Shanghai EVM opcodes..." -ForegroundColor Cyan
& $forge build
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
node "$repoRoot\tools\check-shanghai.mjs" "$repoRoot\contracts\out"
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "`n[2/3] Deploying PayeeVerificationRegistry + AevumStreamVault to Aevum 44005 (--legacy)..." -ForegroundColor Cyan
$deployOut = & $forge script script/Deploy.s.sol --rpc-url $RpcUrl --broadcast --legacy --private-key $pk 2>&1
$deployOut | Write-Host
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

$regMatch = ($deployOut | Out-String) -match "PayeeVerificationRegistry:\s*(0x[0-9a-fA-F]{40})"
$regAddr = if ($regMatch) { $Matches[1] } else { "" }
$vaultMatch = ($deployOut | Out-String) -match "AevumStreamVault\s*:\s*(0x[0-9a-fA-F]{40})"
$vaultAddr = if ($vaultMatch) { $Matches[1] } else { "" }

Write-Host "`nDeployed Addresses:" -ForegroundColor Green
Write-Host "  PayeeVerificationRegistry: https://explorer-test.qday.info/address/$regAddr"
Write-Host "  AevumStreamVault         : https://explorer-test.qday.info/address/$vaultAddr"

if (-not $SkipDemo -and $tusd8Raw -ge [bigint]2000000 -and $regAddr -and $vaultAddr) {
  Write-Host "`n[3/3] Executing live payroll lifecycle demo (2 tUSD8)..." -ForegroundColor Cyan
  $env:PAYEE_REGISTRY = $regAddr
  $env:STREAM_VAULT = $vaultAddr
  $env:TUSD8_ADDRESS = $tusd8
  & $forge script script/DemoLifecycle.s.sol --rpc-url $RpcUrl --broadcast --legacy --private-key $pk
} elseif (-not $SkipDemo) {
  Write-Host "`nSkipping DemoLifecycle (needs >= 2 tUSD8; current: $([math]::Round([double]$tusd8Raw / 1e6, 6)) tUSD8)." -ForegroundColor Yellow
}

Pop-Location
