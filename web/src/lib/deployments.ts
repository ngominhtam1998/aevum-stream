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
  payeeRegistry: "",
  streamVault: "",
  deployBlock: "",
  txProofs: [],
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
