// Admin mode's routes (architecture stage 168): start a run, list the caller's runs, read one.
import { type AgentConfig, CREDENTIALS, absoluteUrl, authHeaders } from '../../agentClient';
import { withTokenRetry } from '../../auth';

export interface AdminJob {
  id: string; task: string; state: string; verdict?: string; pr_url?: string; error?: string;
  branch?: string; base?: string; head?: string; created?: number; updated?: number;
  report?: { reasons?: string[]; protected?: Record<string, string[]>; scope?: string; package?: string | null };
  transcript?: string; dry_run?: boolean; pr_preview?: string; diff?: string;
  messages?: string[]; rounds?: number; tree?: string; promoted?: boolean; scope?: AdminScope;
}

/** What a run may change (stage 189): one plugin package, or the agent's own code. */
export type AdminScope = 'plugin' | 'core';

/** A run's states that will not change any more. */
export const FINAL = new Set(['opened', 'graded', 'rejected', 'failed', 'stopped']);
/** The ended states a follow-up may continue (stage 175); an opened change is under review. */
export const CONTINUABLE = new Set(['graded', 'rejected', 'failed', 'stopped']);
/** The states in which the engine can be stopped. */
export const STOPPABLE = new Set(['queued', 'cloning', 'working']);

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

export const listJobs = (cfg: AgentConfig): Promise<{ jobs: AdminJob[] }> => call(cfg, '/agent/admin/changes');
export const getJob = (cfg: AgentConfig, id: string): Promise<AdminJob> =>
  call(cfg, `/agent/admin/changes/${encodeURIComponent(id)}`);
export const startJob = (cfg: AgentConfig, task: string, base: string, dryRun = false,
  scope: AdminScope = 'plugin'): Promise<AdminJob> =>
  call(cfg, '/agent/admin/changes', { method: 'POST',
    body: JSON.stringify({ task, ...(base ? { base } : {}), ...(dryRun ? { dryRun: true } : {}),
      ...(scope !== 'plugin' ? { scope } : {}) }) });
import type { AdminEvent } from './timeline';

/** The run's timeline after event `after` (stage 174), with its state; `done` once it will not move. */
export const getEvents = (cfg: AgentConfig, id: string, after: number): Promise<{ events: AdminEvent[]; state: string; done: boolean }> =>
  call(cfg, `/agent/admin/changes/${encodeURIComponent(id)}/events?after=${after}`);

/** The admin's next message on an ended run: the engine continues the same change (stage 175). */
export const sendMessage = (cfg: AgentConfig, id: string, text: string): Promise<AdminJob> =>
  call(cfg, `/agent/admin/changes/${encodeURIComponent(id)}/messages`, { method: 'POST', body: JSON.stringify({ text }) });
/** Stop the run's engine at its next step; what it wrote is kept. */
export const stopRun = (cfg: AgentConfig, id: string): Promise<{ state: string }> =>
  call(cfg, `/agent/admin/changes/${encodeURIComponent(id)}/stop`, { method: 'POST', body: '{}' });
/** Open a graded dry run as a draft pull request, exactly as graded (stage 176). */
export const openGraded = (cfg: AgentConfig, id: string): Promise<AdminJob> =>
  call(cfg, `/agent/admin/changes/${encodeURIComponent(id)}/open`, { method: 'POST', body: '{}' });
