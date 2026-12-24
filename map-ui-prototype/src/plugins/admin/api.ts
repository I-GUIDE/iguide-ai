// Admin mode's routes (architecture stage 168): start a run, list the caller's runs, read one.
import { type AgentConfig, CREDENTIALS, absoluteUrl, authHeaders } from '../../agentClient';
import { withTokenRetry } from '../../auth';
import type { AdminEvent } from './timeline';

/** One run of tests in the gate's report. `failures` has the end of what the first few printed. */
export interface TestRun {
  ok?: boolean; passed?: number; failed?: number; errors?: number; summary?: string;
  failing?: string[]; failures?: { test: string; output: string }[]; fail_on_base_too?: string[];
}
interface PageCheck { name: string; ok: boolean; tail?: string }
/** What the gate found of a change (`admin_gate.gate`), as far as the page reads it. */
export interface GateReport {
  verdict?: string; reasons?: string[]; package?: string | null; changed?: { status: string; path: string }[];
  /** What a person has to judge before it is merged. */
  review?: string[];
  doc?: { ok: boolean; reason?: string };
  tests?: {
    skipped?: string; base_suite?: TestRun & { ok: boolean }; own_tests?: TestRun & { ok: boolean };
    rewritten_tests?: TestRun & { ok: boolean }; own_tests_on_base?: { ran?: boolean; fails_without_the_change?: boolean };
    harness?: { name: string; ok: boolean; summary: string; tail?: string }[];
  };
  frontend?: { ok: boolean; reason?: string; tsc?: { ok: boolean; tail?: string }; base_checks?: PageCheck[]; own_checks?: PageCheck[];
    /** The page itself, built, and `opened` where the server has a browser. `wrong`: each fault, with what was
     *  said of it (stage 350). */
    page?: { ok: boolean; opened: boolean; wrong: Record<string, string> } | null };
}

export interface AdminJob {
  id: string; task: string; state: string; verdict?: string; pr_url?: string; error?: string;
  branch?: string; base?: string; head?: string; created?: number; updated?: number;
  report?: GateReport; dry_run?: boolean; pr_preview?: string; diff?: string;
  messages?: string[]; rounds?: number; tree?: string; promoted?: boolean;
  /** The branch it goes into, and the commit its pull request has (stage 357). */
  into?: string; pull?: { head?: string };
  /** What the engine asked the changed agent, as the change now stands, and what it answered (stage 348). */
  tried?: { message: string; answer: string; tools: string[]; seconds: number }[];
}

/** The states a run ends in. What the admin says next continues it (stages 175 and 357). */
export const FINAL = new Set(['opened', 'graded', 'rejected', 'failed', 'stopped', 'needs_input']);
/** The states in which a run can be stopped. */
export const STOPPABLE = new Set(['queued', 'cloning', 'working', 'grading']);

async function call(cfg: AgentConfig, path: string, init: RequestInit = {}, as: 'json' | 'blob' = 'json'): Promise<any> {
  return withTokenRetry(async () => {
    const r = await fetch(absoluteUrl(path, cfg), {
      ...init, credentials: CREDENTIALS, headers: authHeaders(cfg, typeof init.body === 'string'),
    });
    if (r.ok && as === 'blob') return r.blob();
    const body = await r.json().catch(() => null);
    if (!r.ok) throw Object.assign(new Error(body?.error || `HTTP ${r.status}`), { status: r.status });
    return body;
  });
}

/** What an admin says, as the server takes it: a form when files go along (stage 358). */
export function told(said: Record<string, string>, files: File[] = []): RequestInit {
  if (!files.length) return { method: 'POST', body: JSON.stringify(said) };
  const form = new FormData();
  Object.entries(said).forEach(([name, value]) => form.append(name, value));
  files.forEach((file) => form.append('files', file, file.name));
  return { method: 'POST', body: form };
}

/** Where a change is proposed to here, what it may touch at most (stage 355: one plugin, or the agent's own
 *  code too, and this page where `page`), whether a model `sees` pictures, and why none can be made (empty when one can). */
export interface About { repo: string; base: string; scope: 'plugin' | 'core'; page: boolean; sees?: boolean; checks_s?: number | null; why_not: string; shared_token?: boolean }
export const listJobs = (cfg: AgentConfig): Promise<{ jobs: AdminJob[]; about?: About }> => call(cfg, '/agent/admin/changes');
export const getJob = (cfg: AgentConfig, id: string): Promise<AdminJob> =>
  call(cfg, `/agent/admin/changes/${encodeURIComponent(id)}`);
/** Nothing is proposed until the admin says so on the run's page: the server calls that a dry run. */
export const startJob = (cfg: AgentConfig, task: string, base: string, files: File[]): Promise<AdminJob> =>
  call(cfg, '/agent/admin/changes', told({ task, dryRun: 'true', ...(base ? { base } : {}) }, files));
/** Forget an ended run that proposed nothing, with the change it kept. */
export const deleteJob = (cfg: AgentConfig, id: string): Promise<unknown> =>
  call(cfg, `/agent/admin/changes/${encodeURIComponent(id)}`, { method: 'DELETE' });

/** The run's timeline after event `after` (stage 174), with its state; `done` once it will not move. */
export const getEvents = (cfg: AgentConfig, id: string, after: number): Promise<{ events: AdminEvent[]; state: string; done: boolean }> =>
  call(cfg, `/agent/admin/changes/${encodeURIComponent(id)}/events?after=${after}`);

/** What the page looked like when the engine opened it (stage 350). */
export const getPicture = (cfg: AgentConfig, id: string, name: string): Promise<Blob> =>
  call(cfg, `/agent/admin/changes/${encodeURIComponent(id)}/pictures/${encodeURIComponent(name)}`, {}, 'blob');

/** The admin's next message: a run under way hears it as it works (stage 348), and an ended one goes on
 *  with the same change (stage 175). */
export const sendMessage = (cfg: AgentConfig, id: string, text: string, files?: File[]): Promise<AdminJob> =>
  call(cfg, `/agent/admin/changes/${encodeURIComponent(id)}/messages`, told({ text }, files));
/** End a run that is under way; what it wrote is kept. */
export const stopRun = (cfg: AgentConfig, id: string): Promise<{ state: string }> =>
  call(cfg, `/agent/admin/changes/${encodeURIComponent(id)}/stop`, { method: 'POST', body: '{}' });
/** Open a graded dry run as a draft pull request, exactly as graded (stage 176), or put it on the one the
 *  change has (stage 357). */
export const openGraded = (cfg: AgentConfig, id: string): Promise<AdminJob> =>
  call(cfg, `/agent/admin/changes/${encodeURIComponent(id)}/open`, { method: 'POST', body: '{}' });

/** What somebody said of the pull request. `new`: of the version that is there now, and not by its author. */
export interface Said { url: string; who: string; at: number; text: string; verdict: string; where: string; new: boolean }
/** A change's pull request as GitHub has it (stage 357). */
export interface Pull {
  number: number; url: string; state: 'draft' | 'open' | 'merged' | 'closed'; into: string;
  /** It cannot be merged as it is, and somebody else pushed to its branch. */
  conflicts: boolean; pushed: boolean;
  /** null where the account may not read them. */
  checks: { id: number; name: string; url: string; state: 'passed' | 'failed' | 'running' | 'skipped' }[] | null;
  said: Said[] | null;
}
export const getPull = (cfg: AgentConfig, id: string): Promise<Pull> =>
  call(cfg, `/agent/admin/changes/${encodeURIComponent(id)}/pull`);
/** What a check on GitHub printed of its failure. */
export const getPrinted = (cfg: AgentConfig, id: string, check: number): Promise<{ text: string }> =>
  call(cfg, `/agent/admin/changes/${encodeURIComponent(id)}/pull/checks/${check}`);

/** A second agent made from a run's change, to use before anyone merges it (stage 345). */
export interface TryState {
  state: 'none' | 'preparing' | 'starting' | 'ready' | 'stopped' | 'failed';
  /** Why it cannot be tried now, in the server's words; empty when it can. */
  why_not: string;
  /** What the deployed agent has and a try does not. */
  missing: string[];
  error?: string; log?: string; started?: number; round?: number;
  /** False once the run has gone on past the change this one runs. */
  current?: boolean;
  /** The page as the change has it (stage 349): '' where the change leaves the page alone, and what
   *  the build said where it `failed`. */
  page?: '' | 'building' | 'built' | 'failed';
  page_log?: string;
}
const tryRoute = (id: string) => `/agent/admin/changes/${encodeURIComponent(id)}/try`;
export const getTry = (cfg: AgentConfig, id: string): Promise<TryState> => call(cfg, tryRoute(id));
export const startTry = (cfg: AgentConfig, id: string): Promise<TryState> => call(cfg, tryRoute(id), { method: 'POST' });
export const stopTry = (cfg: AgentConfig, id: string): Promise<TryState> => call(cfg, tryRoute(id), { method: 'DELETE' });

/** What a person may do here (stage 365): `use` the agent, `create` skills and tools of their own, `share` them,
 *  `moderate` what others share. */
export type Right = 'use' | 'create' | 'share' | 'moderate';
export interface Person {
  id: string;
  /** Who this is, in an admin's words. */
  note: string;
  /** What an admin named them for; nothing for someone who only asked. */
  rights: Right[];
  asked: { right: Right; note: string; at: number; role: number; roleName?: string | null } | null;
}
/** `roles`: the role that has each right without being named. */
export interface PeopleList { roles: Record<Right, string>; people: Person[] }
export const getPeople = (cfg: AgentConfig): Promise<PeopleList> => call(cfg, '/agent/admin/people');
/** Name a person for `rights`, which answers what they asked. No right takes them off the list. */
export const nameOne = (cfg: AgentConfig, one: Pick<Person, 'id' | 'rights' | 'note'>): Promise<PeopleList> =>
  call(cfg, '/agent/admin/people', { method: 'PUT', body: JSON.stringify(one) });

/** What a person spent today and may spend in a day; `null` is no limit. `override`: a limit of their own. */
export interface Spending {
  today: { credits: number }; defaultLimits: { credits: number | null }; override: { credits?: number | 'unlimited' };
}
const usageRoute = (id: string) => `/agent/admin/users/${encodeURIComponent(id)}/usage`;
export const getSpending = (cfg: AgentConfig, id: string): Promise<Spending> => call(cfg, usageRoute(id));
export const setLimit = (cfg: AgentConfig, id: string, creditLimit: number | string | null): Promise<Spending> =>
  call(cfg, usageRoute(id), { method: 'PUT', body: JSON.stringify({ creditLimit }) });

/** The caller's own GitHub account (stage 207): pull requests open as them once it is connected. */
export interface GitHubAccount {
  available: boolean; linked: boolean; reason?: string; login?: string; linkedAt?: number;
  refreshExpires?: number;
}
export const getGitHub = (cfg: AgentConfig): Promise<GitHubAccount> => call(cfg, '/agent/admin/github');
/** The GitHub address that connects the account and comes back to `redirect`. */
export const startGitHub = (cfg: AgentConfig, redirect: string): Promise<{ url: string }> =>
  call(cfg, '/agent/admin/github/start', { method: 'POST', body: JSON.stringify({ redirect }) });
/** Posted when GitHub sends the browser back, with the page's own sign-in. */
export const finishGitHub = (cfg: AgentConfig, code: string, state: string): Promise<GitHubAccount> =>
  call(cfg, '/agent/admin/github/finish', { method: 'POST', body: JSON.stringify({ code, state }) });
export const unlinkGitHub = (cfg: AgentConfig): Promise<GitHubAccount> =>
  call(cfg, '/agent/admin/github', { method: 'DELETE' });
