// Admin mode's routes (architecture stage 168): start a run, list the caller's runs, read one.
import { type AgentConfig, CREDENTIALS, absoluteUrl, authHeaders } from '../../agentClient';
import { withTokenRetry } from '../../auth';

export interface AdminJob {
  id: string; task: string; state: string; verdict?: string; pr_url?: string; error?: string;
  branch?: string; base?: string; head?: string; created?: number; updated?: number;
  report?: { reasons?: string[]; protected?: Record<string, string[]>; scope?: string; package?: string | null };
  transcript?: string;
}

/** A run's states that will not change any more. */
export const FINAL = new Set(['opened', 'rejected', 'failed']);

async function call(cfg: AgentConfig, path: string, init: RequestInit = {}): Promise<any> {
  return withTokenRetry(async () => {
    const r = await fetch(absoluteUrl(path, cfg), {
      ...init, credentials: CREDENTIALS, headers: authHeaders(cfg, !!init.body),
    });
    const body = await r.json().catch(() => null);
    if (!r.ok) throw Object.assign(new Error(body?.error || `HTTP ${r.status}`), { status: r.status });
    return body;
  });
}

/** Whether the agent lets this caller start runs: true, false, or null when it did not answer. */
export async function adminAllowed(cfg: AgentConfig): Promise<boolean | null> {
  try {
    const r = await fetch(absoluteUrl('/agent/admin/changes', cfg), {
      credentials: CREDENTIALS, headers: authHeaders(cfg, false),
    });
    if (r.ok) return true;
    return r.status === 401 || r.status === 403 || r.status === 404 ? false : null;
  } catch { return null; }
}

export const listJobs = (cfg: AgentConfig): Promise<{ jobs: AdminJob[] }> => call(cfg, '/agent/admin/changes');
export const getJob = (cfg: AgentConfig, id: string): Promise<AdminJob> =>
  call(cfg, `/agent/admin/changes/${encodeURIComponent(id)}`);
export const startJob = (cfg: AgentConfig, task: string, base: string): Promise<AdminJob> =>
  call(cfg, '/agent/admin/changes', { method: 'POST', body: JSON.stringify({ task, ...(base ? { base } : {}) }) });
