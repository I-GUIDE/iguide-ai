// A user's own rules (agent_runtime/rules.py, architecture stage 119): the client for /agent/rules.
// A rule only restricts: it asks before or refuses a tool call, or checks the answer.

import { type AgentConfig, CREDENTIALS, absoluteUrl, authHeaders } from './agentClient';
import { authErrorFrom, isAuthStatus, withTokenRetry } from './auth';

export type Condition = Record<string, unknown>;
export interface ToolRule { id: string; kind: 'tool'; tool: string[]; if?: Record<string, Condition>; then: 'ask' | 'deny'; reason: string }
export interface AnswerRule { id: string; kind: 'answer'; when_tool?: string[]; must_mention_any: string[]; message: string }
export type Rule = ToolRule | AnswerRule;
export interface RuleListing { deployment: Rule[]; mine: Rule[]; canEdit: boolean; limit?: number }

async function call(cfg: AgentConfig, init: RequestInit = {}, json = false): Promise<any> {
  return withTokenRetry(async () => {
    const r = await fetch(absoluteUrl('/agent/rules', cfg), { ...init, credentials: CREDENTIALS, headers: authHeaders(cfg, json) });
    if (isAuthStatus(r.status)) {
      const body = await r.clone().json().catch(() => null);
      if (body?.reason !== 'rules_need_sign_in') throw await authErrorFrom(r);
    }
    const body = await r.json().catch(() => null);
    if (!r.ok) throw new Error(body?.error || `HTTP ${r.status}`);
    return body;
  });
}

export async function fetchRules(cfg: AgentConfig): Promise<RuleListing | null> {
  try { return (await call(cfg)) as RuleListing; } catch { return null; }
}

/** Replace the user's rules; the server validates and answers with what it kept. */
export async function saveRules(cfg: AgentConfig, rules: Rule[]): Promise<Rule[]> {
  const body = await call(cfg, { method: 'PUT', body: JSON.stringify({ rules }) }, true);
  return body.mine as Rule[];
}

/** One rule, in words, for the list. */
export function describeRule(r: Rule): string {
  if (r.kind === 'answer') {
    const when = r.when_tool?.length ? `after ${r.when_tool.join(' or ')} ran, ` : '';
    return `${when}the answer must mention ${r.must_mention_any.map((p) => `"${p}"`).join(' or ')}`;
  }
  const conds = Object.entries(r.if || {}).map(([arg, c]) => {
    const [op, v] = Object.entries(c)[0] || ['', ''];
    const words: Record<string, string> = { eq: 'is', ne: 'is not', gt: '>', gte: '≥', lt: '<', lte: '≤', in: 'is one of',
      not_in: 'is not one of', contains: 'contains', missing: 'is not given', present: 'is given',
      host_in: 'is on', host_not_in: 'is not on', matches: 'matches' };
    return op === 'missing' || op === 'present' ? `${arg} ${words[op]}` : `${arg} ${words[op] || op} ${JSON.stringify(v)}`;
  });
  return `${r.then === 'ask' ? 'Ask before' : 'Refuse'} ${r.tool.join(' or ')}${conds.length ? ` when ${conds.join(' and ')}` : ''}`;
}

/** An id from the words of a rule, unique among `taken`. */
export function ruleId(seed: string, taken: string[]): string {
  const base = seed.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '').slice(0, 40) || 'rule';
  let id = base; let n = 2;
  while (taken.includes(id)) id = `${base}-${n++}`;
  return id;
}
