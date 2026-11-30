import type { Address } from "viem";

export interface DeploymentConfig {
  payeeRegistry: Address | "";
  streamVault: Address | "";
  deployBlock: string;
  txProofs: { label: string; hash: string }[];
}

/**
 * Default Aevum Testnet (Chain 44005) deployment configuration.
 * Populated automatically once deployed on Aevum Testnet; users/judges can also override
 * with their own testnet or local-fork addresses directly in the UI.
 */
export const DEFAULT_DEPLOYMENT: DeploymentConfig = {
  payeeRegistry: "0xCa01Cd1D56C5157Bd1158531514aEC3170C87dAF",
  streamVault: "0x7426399bF8D085164488bb25982845D3d6B48b8F",
  deployBlock: "4482887",
  txProofs: [
    {
      label: "Deploy PayeeVerificationRegistry (Track 4 CoP)",
      hash: "0x6649e190a7e8eb757ca3b8315c814da190c8f461107ffa0c6c875bc76e2edb83",
    },
    {
      label: "Deploy AevumStreamVault (Track 2 tUSD8 Vault)",
      hash: "0x6d2ec9b7513422cef00e2dfd1c9a3e6701037816cd39ab196d57229b65799223",
    },
    {
      label: "Mint Live ERC-8004 Identity Agent #12",
      hash: "0x8e17b10c7d515258d706ed13d4e59495eede07252032b8acb283951b3ad3ee33",
    },
    {
      label: "Bind @aevumstream.treasury -> ERC-8004 Agent #12 (EXACT_MATCH)",
      hash: "0xa51b07accf7b0578c01c672d1f2ffb1141f4965dbaa7e64679a50d8f88393fef",
    },
    {
      label: "Set Employer Spend Cap (10,000 tUSD8)",
      hash: "0x6ef180209d159a8a5d5b478957bebc0820df17eeafdf176a70981d83cb39926c",
    },
  ],
};

const STORAGE_KEY = "aevumstream_deployment_v1";

export function loadDeployment(): DeploymentConfig {
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    if (!raw) return DEFAULT_DEPLOYMENT;
    const parsed = JSON.parse(raw) as Partial<DeploymentConfig>;
    return {
      payeeRegistry: (parsed.payeeRegistry ?? DEFAULT_DEPLOYMENT.payeeRegistry) as Address | "",
      streamVault: (parsed.streamVault ?? DEFAULT_DEPLOYMENT.streamVault) as Address | "",
      deployBlock: parsed.deployBlock ?? DEFAULT_DEPLOYMENT.deployBlock,
      txProofs: parsed.txProofs ?? DEFAULT_DEPLOYMENT.txProofs,
    };
  } catch {
    return DEFAULT_DEPLOYMENT;
  }
}

export function saveDeployment(cfg: DeploymentConfig): void {
  localStorage.setItem(STORAGE_KEY, JSON.stringify(cfg));
}
