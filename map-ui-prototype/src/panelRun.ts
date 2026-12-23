// The client for a panel button that runs a tool (architecture stage 187,
// agent_runtime/panel_run.py): POST /agent/plugins/<id>/run. The call goes through the agent's
// own path (guards, the turn log, the ledger), so the agent's next turn knows what it did.

import { type AgentConfig, CREDENTIALS, absoluteUrl, authHeaders } from './agentClient';
import { authErrorFrom, isAuthStatus, withTokenRetry } from './auth';
import { plainText } from './question';

export type PanelRunResult =
  | { status: 'ran'; tool: string; ok: boolean; content: string; callId: string;
      events: { event: string; data: any }[] }
  | { status: 'refused'; tool: string; reason: string }
  | { status: 'ask'; tool: string; question: string };

export async function runPanelTool(cfg: AgentConfig, pluginId: string,
                                   body: { tool: string; args: Record<string, unknown>; threadId: string; approve?: boolean },
): Promise<PanelRunResult> {
  return withTokenRetry(async () => {
    const r = await fetch(absoluteUrl(`/agent/plugins/${encodeURIComponent(pluginId)}/run`, cfg), {
      method: 'POST', credentials: CREDENTIALS, headers: authHeaders(cfg, true), body: JSON.stringify(body),
    });
    if (isAuthStatus(r.status) && r.status === 401) throw await authErrorFrom(r);
    const out = await r.json().catch(() => null);
    // `reason` is the server's word for why (`gate_closed`: the tool is not there for this caller).
    if (!r.ok) throw Object.assign(new Error(out?.error || `HTTP ${r.status}`), { reason: out?.reason });
    // A button's question is shown in the browser's own dialog and in status lines, as text.
    if (out?.status === 'ask') out.question = plainText(String(out.question || ''));
    return out as PanelRunResult;
  });
}

/** A tool's `error` in words. Most tools give a string; a notebook run gives the failing cell
 *  as an object, which printed as "[object Object]" (stage NB1). Its `cell` is an index from 0,
 *  as the tools count; a reader counts from 1, as the notebook pane does (stage 210.3). */
export function errorText(err: unknown): string {
  if (!err) return 'see the trace';
  if (typeof err !== 'object') return String(err);
  const e = err as { ename?: string; evalue?: string; cell?: number; message?: string };
  if (e.ename) return `${typeof e.cell === 'number' ? `cell ${e.cell + 1}: ` : ''}${e.ename}${e.evalue ? `: ${e.evalue}` : ''}`;
  if (e.message) return String(e.message);
  return JSON.stringify(err).slice(0, 300);
}

/** One line for the transcript about what a run did. The tool's own text is long JSON, so only
 *  its error, or the fact that it ran, is shown; the agent reads the whole result from the
 *  ledger on its next turn. */
export function describeRun(label: string, res: PanelRunResult, drawn: number): string {
  if (res.status === 'refused') return `⚠ ${label}: not run. ${res.reason.replace(/^NOT RUN:\s*/, '')}`;
  if (res.status === 'ask') return `${label}: not run. ${res.question}`;
  let detail = '';
  try {
    const parsed = JSON.parse(res.content);
    if (parsed && typeof parsed === 'object' && (parsed.error || parsed.ok === false)) {
      detail = ` It failed: ${errorText(parsed.error ?? parsed.message)}`;
    }
  } catch { /* plain text */ }
  if (!res.ok && !detail) detail = ` It failed: ${res.content.slice(0, 300)}`;
  // The error is the tool's own words; end it as a sentence before the next one.
  if (detail && !/[.!?]$/.test(detail.trim())) detail = `${detail.trimEnd()}.`;
  const layers = drawn ? ` ${drawn} layer${drawn === 1 ? '' : 's'} on the map.` : '';
  return `Ran \`${res.tool}\` from the panel button "${label}".${detail || layers} The agent will see the result in your next message.`;
}
