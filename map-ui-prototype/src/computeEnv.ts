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
  /** Saved keys (stage 294): where each one goes, never the key. */
  keys?: SavedKey[];
  /** Whether the user's runs may only send GET, HEAD and OPTIONS. */
  getOnly?: boolean;
  /** Whether a key can be saved here (the agent holds the proxy's public key). */
  keysOffered?: boolean;
  /** Whether saved keys and GET only reach the user's runs. */
  keysEnforced?: boolean;
  keyHeaders?: string[];
  keyPrefixes?: string[];
}

export type SavedKey = { host: string; header: string; prefix: string } | { host: string; param: string };

/** Where a saved key goes, as the panel says it: never the key itself. */
export function keyTarget(k: SavedKey): string {
  if ('param' in k) return `query parameter ?${k.param}=…`;
  return `${k.header}: ${k.prefix ? `${k.prefix} ` : ''}…`;
}

async function call(cfg: AgentConfig, init: RequestInit = {}, json = false, path = '/agent/compute-env'): Promise<any> {
  return withTokenRetry(async () => {
    const r = await fetch(absoluteUrl(path, cfg), { ...init, credentials: CREDENTIALS, headers: authHeaders(cfg, json) });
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

export async function saveComputeEnv(cfg: AgentConfig, change: { level?: Level | null; hosts?: string[]; getOnly?: boolean }): Promise<ComputeEnv> {
  return (await call(cfg, { method: 'PUT', body: JSON.stringify(change) }, true)) as ComputeEnv;
}

export interface NewKey { host: string; value: string; header?: string; prefix?: string; param?: string }

/** Save a key: the agent seals it for the network proxy before storing anything, and the answer
 * is the panel's view, which never carries it. */
export async function addKey(cfg: AgentConfig, key: NewKey): Promise<ComputeEnv> {
  const body = key.param ? { host: key.host, value: key.value, param: key.param }
    : { host: key.host, value: key.value, header: key.header || 'Authorization', prefix: key.prefix || '' };
  return (await call(cfg, { method: 'POST', body: JSON.stringify(body) }, true, '/agent/compute-env/keys')) as ComputeEnv;
}

export async function removeKey(cfg: AgentConfig, host: string): Promise<ComputeEnv> {
  return (await call(cfg, { method: 'DELETE' }, false, `/agent/compute-env/keys/${encodeURIComponent(host)}`)) as ComputeEnv;
}
