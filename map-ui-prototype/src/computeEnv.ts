// A user's compute environment (agent_runtime/compute_env.py, architecture stage 124): the client
// for /agent/compute-env. The network the user's code runs get, within the deployment's ceiling.

import { type AgentConfig, CREDENTIALS, absoluteUrl, authHeaders } from './agentClient';
import { authErrorFrom, isAuthStatus, withTokenRetry } from './auth';

export type Level = 'off' | 'packages' | 'geodata' | 'all';
export interface ComputeEnv {
  /** The user's choice; null means "the deployment's". */
  level: Level | null;
  hosts: string[];
  effective: { level: Level; hosts: string[] };
  ceiling: Level;
  levels: { id: Level; label: string }[];
  /** Whether the egress proxy applies this record to the user's runs yet. */
  enforced: boolean;
  canEdit: boolean;
  maxHosts: number;
}

async function call(cfg: AgentConfig, init: RequestInit = {}, json = false): Promise<any> {
  return withTokenRetry(async () => {
    const r = await fetch(absoluteUrl('/agent/compute-env', cfg), { ...init, credentials: CREDENTIALS, headers: authHeaders(cfg, json) });
    if (isAuthStatus(r.status)) {
      const body = await r.clone().json().catch(() => null);
      if (body?.reason !== 'compute_env_needs_sign_in') throw await authErrorFrom(r);
    }
    const body = await r.json().catch(() => null);
    if (!r.ok) throw new Error(body?.error || `HTTP ${r.status}`);
    return body;
  });
}

export async function fetchComputeEnv(cfg: AgentConfig): Promise<ComputeEnv | null> {
  try { return (await call(cfg)) as ComputeEnv; } catch { return null; }
}

export async function saveComputeEnv(cfg: AgentConfig, change: { level?: Level | null; hosts?: string[] }): Promise<ComputeEnv> {
  return (await call(cfg, { method: 'PUT', body: JSON.stringify(change) }, true)) as ComputeEnv;
}
