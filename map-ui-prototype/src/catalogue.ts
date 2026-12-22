// What people share with everyone, and what moderators answer (architecture stage 367): one client for
// skills, tools, subagents and workflows.
//
// The rule is the server's (agent_runtime/catalogue.py): everyone sees the version a moderator approved.
// This asks for it, and says in words what an owner and a moderator are told. Both stores' own clients
// (skills.ts, userExamples.ts) use `storeCall` too.
import { type AgentConfig, CREDENTIALS, absoluteUrl, authHeaders } from './agentClient';
import { authErrorFrom, isAuthStatus, withTokenRetry } from './auth';
import type { DiffLine } from './components/DiffLines';
import type { SkillView } from './skills';
import type { UserExample } from './userExamples';

export type Kind = 'skill' | 'plugin' | 'agent' | 'workflow';
/** What people call each kind: "plugin" is the word of the code and the API only. */
export const KIND_WORD: Record<Kind, string> = { skill: 'skill', plugin: 'tool', agent: 'subagent', workflow: 'workflow' };

export interface Issue { level: 'error' | 'warning'; message: string }

/** A refusal that carries the checks' reasons, so the page can list them. */
export class StoreRefused extends Error {
  constructor(message: string, readonly issues: Issue[] = [], readonly status = 0) { super(message); }
}

/** A request to a store. "Nobody to own this with" (a mode that identifies nobody) is an answer, not an
 *  expired session; only the session's refusals go to the sign-in flow. */
export async function storeCall(cfg: AgentConfig, path: string, init: RequestInit = {}, json = false): Promise<any> {
  return withTokenRetry(async () => {
    const r = await fetch(absoluteUrl(path, cfg), {
      ...init, credentials: CREDENTIALS, headers: authHeaders(cfg, json),
    });
    if (isAuthStatus(r.status)) {
      const body = await r.clone().json().catch(() => null);
      if (!['skills_need_sign_in', 'examples_need_sign_in'].includes(body?.reason)) throw await authErrorFrom(r);
    }
    const body = await r.json().catch(() => null);
    if (!r.ok) throw new StoreRefused(body?.error || `HTTP ${r.status}`, body?.issues || [], r.status);
    return body;
  });
}

const send = (body: unknown): RequestInit => ({ method: 'POST', body: JSON.stringify(body) });
const at = (id: string, what: string) => `/agent/catalogue/${encodeURIComponent(id)}/${what}`;

// --- the owner's side ----------------------------------------------------------------------------

/** What an owner is told about their item's listing. `current` is whether that is about the version they
 *  have now, or an earlier one. */
export interface Standing {
  listed: boolean;
  current: boolean;
  asked?: { at?: string; current: boolean };
  sentBack?: { at?: string; current: boolean; reason: string };
}

/** The owner asks to have the item listed, as it is now. Answers with the item. */
export function askToList(cfg: AgentConfig, id: string): Promise<any> {
  return storeCall(cfg, at(id, 'listing'), { method: 'POST' });
}

/** The owner takes back what they asked for, or takes the item off the list when nothing waits. */
export function withdraw(cfg: AgentConfig, id: string): Promise<any> {
  return storeCall(cfg, at(id, 'listing'), { method: 'DELETE' });
}

export interface OwnedItem {
  kind: Kind;
  visibility: 'private' | 'link' | 'public' | 'published';
  takenDown?: boolean;
  listing?: Standing;
}

export interface OwnersLine {
  /** One or two words, for the row's head. */
  chip: string;
  /** What to know about it, or nothing when the chip says it all. */
  says: string;
  /** The button that asks for the version they have now, with what pressing it does. */
  ask?: { label: string; title: string };
  /** The button that takes a request back, or the item off the list, and what to say once it did. */
  back?: { label: string; title: string; done: string };
}

const wrote = (reason?: string) => (reason ? ` They wrote: “${reason}”` : '');

/** What an owner reads about their item, and what they may press. `may`: what they may do here. */
export function ownersLine(item: OwnedItem, may: { share: boolean; moderate: boolean }): OwnersLine {
  const { listed = false, current = false, asked, sentBack } = item.listing ?? {};
  if (item.takenDown) {
    return { chip: 'taken down', says: `A moderator took this down, and only you see it.${wrote(sentBack?.reason)}` };
  }
  const settled = listed && current && !asked;
  const chip = settled ? 'listed' : sentBack ? 'sent back' : asked ? 'waiting' : listed ? 'listed'
    : item.visibility === 'link' ? 'shared by link' : 'private';
  // With sharing off, what a moderator lists as a workflow is there for everyone all the same.
  const asks = (may.share || (may.moderate && item.kind === 'workflow')) && !(listed && current) && !asked?.current;
  const where = item.kind === 'workflow' ? 'beside the built-in examples' : 'in the Market';
  const before = listed && !current ? ' Everyone sees the version before it.' : '';
  const says = settled ? '' : sentBack ? `A moderator sent ${sentBack.current ? 'this' : 'an earlier version'} back.${before}${wrote(sentBack.reason)}`
    : asked ? (asked.current ? `This waits for a moderator.${before}`
      : `An earlier version waits for a moderator.${asks ? ' Ask again to have this one read instead.' : ''}`)
      : listed ? 'Everyone sees an earlier version, which a moderator approved.' : '';
  return {
    chip, says,
    ...(asks && { ask: {
      label: `${may.moderate ? 'List' : 'Ask to list'}${listed || asked ? ' this version' : ''}`,
      title: may.moderate ? `Everyone finds it ${where} at once: you are a moderator`
        : `A moderator reads it first. Then everyone finds it ${where}`,
    } }),
    ...(asked ? { back: { label: 'Take back', title: 'No moderator reads it then. Nothing else changes', done: 'Took back your request for' } }
      : listed && { back: { label: 'Unlist', title: 'Everyone else loses it, whoever installed it too', done: 'Took off the list' } }),
  };
}

/** What asking came to, from the item as the server answered. */
export function askedNote(name: string, item: OwnedItem): string {
  return item.listing?.listed && item.listing.current ? `Listed. Everyone sees ${name} now.`
    : `Sent ${name} to the moderators. Everyone sees it once one of them approves it.`;
}

// --- reports and notices ---------------------------------------------------------------------------

export const REASON_MAX_CHARS = 500;

export function report(cfg: AgentConfig, id: string, reason: string): Promise<any> {
  return storeCall(cfg, at(id, 'report'), send({ reason }), true);
}

/** What a moderator decided about one of the caller's items. Never who reported it, or why. */
export interface Notice {
  id: string;
  at: string;
  /** Before stage 367 also `verified` and `badge_removed`. */
  kind: string;
  text: string;
  reason?: string;
  item?: { id: string; name: string; kind?: Kind };
}

// --- the moderators' side ----------------------------------------------------------------------------

export interface ReviewRow {
  id: string;
  kind: Kind;
  name: string;
  description: string;
  author: string;
  /** The version to decide about. */
  version: string;
  /** What approving it would do: list it, replace the version that is listed, or confirm one that was
   *  listed before approval was the rule. Empty for one that was only reported. */
  wants: '' | 'listing' | 'update' | 'review';
  since: string;
  /** Why it was sent back or taken down, the last time. */
  sentBack: string;
  /** The server never says who sent one. */
  reports: { reason: string; at: string }[];
  takenDown: boolean;
}

/** A file that differs from the listed version. No `diff`: data, or too long to show. */
export interface FileChange { path: string; change: 'added' | 'removed' | 'changed'; diff: string | null }

/** One item of the queue in full: as its store shows it, at the version to decide about. */
export interface ReviewItem extends ReviewRow { item: SkillView | UserExample; changes?: FileChange[] }

export interface ReviewQueue { items: ReviewRow[]; takenDown: ReviewRow[] }

export type Decision = 'approve' | 'send_back' | 'dismiss' | 'take_down' | 'restore';

export function reviewQueue(cfg: AgentConfig): Promise<ReviewQueue> {
  return storeCall(cfg, '/agent/catalogue/review');
}

export function reviewItem(cfg: AgentConfig, id: string): Promise<ReviewItem> {
  return storeCall(cfg, at(id, 'review'));
}

/** A moderator's answer, about the version they read. Answers with the queue as it is then. */
export function decide(cfg: AgentConfig, id: string, action: Decision, about: { version?: string; reason?: string } = {}): Promise<ReviewQueue> {
  return storeCall(cfg, at(id, 'review'), send({ action, ...about }), true);
}

/** What a moderator reads about an item of the queue, and the label of approving it. */
export function reviewLine(row: Pick<ReviewRow, 'wants' | 'takenDown' | 'kind'>): { says: string; approve?: string } {
  const what = KIND_WORD[row.kind];
  if (row.takenDown) return { says: 'Only its owner sees it.' };
  switch (row.wants) {
    case 'listing': return { says: `Its owner asks to list this ${what} for everyone.`, approve: 'Approve and list' };
    case 'update': return { says: 'Its owner asks to replace the version everyone sees.', approve: 'Approve this version' };
    case 'review': return { says: 'Everyone sees it already. It was listed before moderators read every version, and nobody has read this one.', approve: 'Approve' };
    default: return { says: `People reported this ${what}.` };
  }
}

/** The lines of a file's change, for the page to draw. */
export function changeLines(change: FileChange): DiffLine[] {
  if (change.diff === null) return [{ kind: 'meta', text: 'Not shown here: it is data, or too long.' }];
  return change.diff.split('\n').map((line) => (
    line.startsWith('@@') ? { kind: 'hunk', text: line }
      : line.startsWith('+') ? { kind: 'add', text: line.slice(1) }
        : line.startsWith('-') ? { kind: 'del', text: line.slice(1) }
          : { kind: 'ctx', text: line.slice(1) }));
}
