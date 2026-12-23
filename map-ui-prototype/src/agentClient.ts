// Real client for the I-GUIDE agent SSE API (see api/server.py :: /agent/chat/stream
// and examples/iguide_chat_prototype.html). Event-driven: per-event hooks fire live
// so the map/chat update AS the agent works; onFinal reconciles against the
// authoritative terminal `result`. This module IS the swap point that replaces the
// local deterministic agentBrain.
import type { AuthReason } from './auth';
import { parseQuestion, type AgentQuestion } from './question';
import { AuthError, authErrorFrom, isAuthStatus, refreshAccessToken, setRefreshUrl, setSigninUrl,
  withTokenRetry } from './auth';
import { TRY_RUN, tryPath } from './tryRun';
import { NoSuchTurn, readTurn, Unavailable, type TurnSource } from './turnStream';
export interface AgentConfig {
  endpoint: string;        // .../agent/chat/stream
  uploadEndpoint: string;  // .../agent/files/upload
  apiKey: string;
  /** Selected model, e.g. 'gpt-4o-2024-11-20' or 'qwen3.8:27b'. Empty = the agent's default. */
  model?: string;
  /** 'openai' | 'anvilgpt'. Empty lets the server infer it from the model id. */
  provider?: string;
  /** Reasoning models only (gpt-5.x, o-series): 'none'|'low'|'medium'|'high'|'xhigh'. */
  reasoningEffort?: string;
  /** Orchestration shape: '' = deployment default, 'peers' = supervisor routes between a
   *  search peer and an analyze peer, 'unified' = one agent does both in one context,
   *  'single' = one loop with no supervisor routing at all, its last message the answer.
   *  Per-request so both shapes can be compared side by side in separate tabs. */
  orchestration?: string;
  /** Answer validation: '' = the server's AGENT_VALIDATION default, 'on' | 'off' per request.
   *  Off skips the grounding audit, number scan and re-grounding pass after the answer is
   *  written (Stage 66), so it comes sooner. The rule-based checks run either way (Stage 344). */
  validation?: string;
}

export interface ModelCatalogue {
  default: { provider: string; model: string };
  /** Accepted reasoning_effort values, per the API's own error message. */
  reasoning_efforts?: string[];
  providers: { provider: string; label: string; configured: boolean;
               models: string[]; stale?: boolean;
               /** Env var this provider is waiting on, when not configured. */
               needs?: string;
               /** Configured, but with strings attached — shown beside the group label. */
               caveat?: string;
               /** Shown with the group, e.g. to separate answering models from peer models. */
               note?: string;
               /** Subset of `models` that accept reasoning_effort. */
               reasoning_models?: string[];
               /** Legal reasoning_effort values PER model, with function tools attached.
                *  A global list offered 'high' on models that refuse any real level. */
               effort_options?: Record<string, string[]>;
               /** Models that REFUSE tools unless this exact value is sent (gpt-5.6-*). */
               effort_required?: Record<string, string>;
               /** Models the provider serves but this agent cannot use, with why: each one
                *  answered a tool-call probe with a refusal or with no structured call, and
                *  the agent binds tools on every step. Not in `models`. */
               hidden?: Record<string, string> }[];
}

export interface UiConfig {
  /** What this deployment is for. Absent on a server built before modes existed. `local` is a
   *  developer's own machine: dev access, and nothing written to a shared store. Not to be
   *  confused with this app's own MOCK mode, which App.tsx also calls "local" (`runLocal`, the map plugin's offline demo). */
  mode?: 'dev' | 'demo' | 'token' | 'local';
  demo_mode: boolean;
  api_key_required: boolean;
  /** False when the server keeps no conversations (local mode). Absent on older servers. */
  persistent_memory?: boolean;
  /** Token mode only: where the BROWSER refreshes an aged-out access cookie, and where it
   *  sends someone who is not signed in. Reported by the server rather than compiled in, so
   *  one bundle runs against either tier — dev and production are different backends. */
  refresh_url?: string;
  signin_url?: string;
  /** How much one upload may bring; 0 or absent: no limit. */
  max_upload_mb?: number;
}

let maxUploadMb = 0;

/** Ask the deployment whether it is open, BEFORE trying to authenticate against it.
 *
 * Unauthenticated on purpose at both ends: a client that does not have a key is exactly the
 * client that needs to know whether it needs one. Failure degrades to "not a demo", which keeps
 * the settings reachable — the safe direction to be wrong in, since the alternative is a page
 * with no way to enter a credential it turns out to need.
 *
 * A page that tries a change asks the deployed agent too, never the changed one: signing in, and
 * where the browser refreshes, stay the deployment's to say (stage 345). */
export async function fetchUiConfig(cfg: AgentConfig): Promise<UiConfig | null> {
  try {
    const r = await fetch(new URL('/agent/ui-config', apiBase(cfg)));
    if (!r.ok) return null;
    const parsed = (await r.json()) as UiConfig;
    // Learned here and nowhere else: every later 401 depends on knowing where to refresh, and
    // this is the one call that happens before the page can authenticate at all.
    setRefreshUrl(parsed.refresh_url);
    setSigninUrl(parsed.signin_url);
    maxUploadMb = parsed.max_upload_mb || 0;
    return TRY_RUN ? { mode: 'local', demo_mode: false, api_key_required: false, persistent_memory: false } : parsed;
  } catch {
    return null;
  }
}

export interface WhoAmI {
  mode: string;
  signedIn: boolean;
  user: { id: string; role: number; roleName?: string } | null;
  permitted: boolean;
  /** Prose, for a human reading a log. Never match on it — use `reasonCode`. */
  reason: string | null;
  /** Machine-readable twin of `reason`, same vocabulary as a refusal's. `token_expired` is the
   *  one to act on rather than display: refresh once and ask again. */
  reasonCode: AuthReason | 'no_identity_in_this_mode' | null;
  requiredRole?: number | null;
  requiredRoleName?: string | null;
  /** Where to send someone who is not signed in. Carried HERE as well as on /agent/ui-config
   *  because the profile renders from this response alone, and the signed-out state is the
   *  one that needs the link. */
  signinUrl?: string | null;
  platformTier?: string | null;
  /** Whether they asked an administrator for access already (stage 365). Only for an account without it, and
   *  absent from an older agent, which has nobody to ask. */
  askedForAccess?: boolean;
}

/**
 * Who the SERVER thinks we are. The cookie is httpOnly, so the browser cannot answer this
 * itself — it has to ask. Scopes stored conversations to their owner and renders the account
 * badge. Degrades to "nobody", which lists nothing rather than everything.
 *
 * **Refreshes here, and this is the case withTokenRetry cannot cover.** That wrapper reacts to
 * a 401, and whoami answers 200 by design — it exists to explain a refusal, so it never makes
 * one. The result was that an access cookie aging out (one hour) turned a signed-in page into
 * a signed-out one: the badge read "Sign in", the history emptied, and the refresh cookie sat
 * there unused, because nothing had a 401 to react to. Observed live, an hour into a session.
 *
 * Bounded at one attempt, the same rule as every other retry here, and only for
 * `token_expired` — a token that is invalid, or an account that lacks the role, will not be
 * fixed by a new one.
 */
export async function fetchWhoAmI(cfg: AgentConfig,
                                  opts: { allowRefresh?: boolean } = {}): Promise<WhoAmI | null> {
  try {
    const r = await fetch(absoluteUrl('/agent/whoami', cfg), { credentials: CREDENTIALS });
    if (!r.ok) return null;
    const me = (await r.json()) as WhoAmI;
    if (me.reasonCode === 'token_expired' && (opts.allowRefresh ?? true)
        && await refreshAccessToken()) {
      return fetchWhoAmI(cfg, { allowRefresh: false });
    }
    return me;
  } catch {
    return null;
  }
}

/** Ask an administrator for what this account may not do here (stage 365): to use the agent, unless `right` says
 *  another. Throws the server's own words when it cannot be asked. */
export async function askForAccess(cfg: AgentConfig, note: string, right = 'use'): Promise<void> {
  await withTokenRetry(async () => {
    const r = await fetch(absoluteUrl('/agent/access/requests', cfg), {
      method: 'POST', credentials: CREDENTIALS, headers: authHeaders(cfg, true), body: JSON.stringify({ right, note }),
    });
    if (isAuthStatus(r.status)) throw await authErrorFrom(r);
    if (!r.ok) throw new Error((await r.json().catch(() => null))?.error || `HTTP ${r.status}`);
  });
}

export interface ConversationSummary {
  memoryId: string;
  conversationName?: string;
  createdAt?: string;
  updatedAt?: string;
  threadId?: string;
  messageCount?: number;
  layerCount?: number;
  fileCount?: number;
  /** The turn it was saved waiting for (`turnStates`). */
  turnKey?: string | null;
}

/** THIS USER's conversations, from the server. Summaries only — never transcripts. */
export async function listConversations(cfg: AgentConfig): Promise<ConversationSummary[] | null> {
  try {
    return await withTokenRetry(async () => {
      const r = await fetch(absoluteUrl('/agent/conversations', cfg), { credentials: CREDENTIALS });
      if (isAuthStatus(r.status)) throw await authErrorFrom(r);
      if (!r.ok) return null;
      const body = await r.json();
      return (body?.conversations || []) as ConversationSummary[];
    });
  } catch {
    // null, NOT []: "could not ask" and "you have none" look identical to a caller otherwise,
    // and the first must not silently present as an empty history.
    return null;
  }
}

/** Store this conversation server-side, so it follows the user rather than the browser. */
export async function putConversation(cfg: AgentConfig, memoryId: string,
                                      record: unknown): Promise<boolean> {
  try {
    return await withTokenRetry(async () => {
      const r = await fetch(absoluteUrl(`/agent/conversations/${encodeURIComponent(memoryId)}`, cfg), {
        method: 'PUT', headers: authHeaders(cfg, true), credentials: CREDENTIALS,
        body: JSON.stringify(record),
      });
      if (isAuthStatus(r.status)) throw await authErrorFrom(r);
      return r.ok;
    });
  } catch {
    return false;
  }
}

/** Read one conversation back. */
export async function getConversation(cfg: AgentConfig, memoryId: string): Promise<any | null> {
  try {
    return await withTokenRetry(async () => {
      const r = await fetch(absoluteUrl(`/agent/conversations/${encodeURIComponent(memoryId)}`, cfg),
                            { credentials: CREDENTIALS });
      if (isAuthStatus(r.status)) throw await authErrorFrom(r);
      if (!r.ok) return null;
      return await r.json();
    });
  } catch {
    return null;
  }
}

export type DeleteOutcome = { ok: true } | { ok: false; message: string };

/** Delete one of THIS USER's conversations on the server, permanently: the conversation and
 *  every recorded turn of it. Its files are kept unless `withFiles`, since other conversations may use them.
 *
 *  A 404 counts as done. The row came from this user's own list, so "no such conversation" means
 *  it is already gone, deleted from another tab or device, and the right thing is to drop it.
 *  Anything else is a failure the caller must SHOW, leaving the row in place: the old × removed
 *  only the browser's copy, said nothing, and the conversation came back on the next refresh. */
export async function deleteConversation(cfg: AgentConfig, memoryId: string, withFiles = false): Promise<DeleteOutcome> {
  try {
    return await withTokenRetry(async () => {
      const r = await fetch(absoluteUrl(`/agent/conversations/${encodeURIComponent(memoryId)}${withFiles ? '?files=1' : ''}`, cfg), {
        method: 'DELETE', headers: authHeaders(cfg, false), credentials: CREDENTIALS,
      });
      if (isAuthStatus(r.status)) throw await authErrorFrom(r);
      if (r.ok || r.status === 404) return { ok: true } as DeleteOutcome;
      return { ok: false, message: `The server could not delete this conversation (HTTP ${r.status}). `
                                   + 'Nothing was removed; try again.' } as DeleteOutcome;
    });
  } catch (err) {
    if (err instanceof AuthError) {
      return { ok: false, message: `${err.message} Nothing was deleted.` };
    }
    return { ok: false, message: 'Could not reach the server, so nothing was deleted. Try again.' };
  }
}

/** Ask the agent which models a request may select. */
export async function fetchModels(cfg: AgentConfig): Promise<ModelCatalogue | null> {
  try {
    // apiBase is only the ORIGIN, so name the path explicitly — the same way download
    // URLs are resolved. new URL('models', origin) would hit /models.
    const url = absoluteUrl('/agent/models', cfg);
    const r = await fetch(url, { headers: authHeaders(cfg, false), credentials: CREDENTIALS });
    if (!r.ok) return null;
    return (await r.json()) as ModelCatalogue;
  } catch {
    return null;   // the picker degrades to "agent default" rather than blocking the page
  }
}

/** One row of `GET /agent/plugins` (agent_runtime/plugins/catalog.py). */
export interface PluginRow {
  id: string;
  /** `tools`: binds tools. `check`: reads the finished answer. `guard`: decides whether a call may
   *  run. `delivery`: acts on a result (the map). `recovery`: answers a failed model request.
   *  `narrowing`: leaves tools out of a turn. `guidance`: notes on a result (catalog._kind). */
  kind: 'tools' | 'check' | 'guard' | 'delivery' | 'recovery' | 'narrowing' | 'guidance';
  about: string;
  /** on | off (loaded, but a setting it needs is missing here) | disabled (left out by the server). */
  state: 'on' | 'off' | 'disabled' | 'loaded';   // loaded: the brief list's word for not disabled
  /** On which turns an `on` plugin binds: "every turn", "when a file is attached", ... */
  when: string;
  /** Why it is off, or a remark about an `on` plugin. */
  note: string;
  tools: string[];
  loops: string[];
  /** A panel the plugin declares for the map UI (panels.ts, stage 118). */
  panel?: import('./panels').PanelDecl;
  /** What opens its gate, in words ("Lumen is offered (dev and local mode)"). */
  enabled_by?: string;
  /** `install`: an admin-made built-in offered in the Market, off until the user installs it
   *  (stage 182). `always`, or absent from an older agent: on wherever its gate is open. */
  offer?: 'always' | 'install';
  /** The attach points it uses in a turn, the stream events it sends and the request fields it
   *  reads (stage 193.12), for its settings page. Absent from an older agent. */
  hooks?: string[];
  events?: string[];
  request_fields?: string[];
}

export interface PluginList {
  plugins: PluginRow[];
  /** Whether anything can be in the Market here (stage 365). Absent from an older agent: it can. */
  market?: boolean;
  counts: { on?: number; off?: number; disabled?: number };
  note?: string;
  error?: string;
}

/** Ask the agent which plugins it has loaded. Read-only: the server's settings decide. */
export async function fetchPlugins(cfg: AgentConfig, brief = false): Promise<PluginList | null> {
  try {
    // brief: ids and loaded/disabled only, with nothing resolved on the server (stage 158).
    const r = await fetch(absoluteUrl(brief ? '/agent/plugins?brief=1' : '/agent/plugins', cfg),
                          { headers: authHeaders(cfg, false), credentials: CREDENTIALS });
    if (!r.ok) return null;
    const body = (await r.json()) as PluginList;
    return Array.isArray(body?.plugins) ? body : null;
  } catch {
    return null;   // the settings panel simply does not show the list
  }
}

export interface FileRecord {
  file_id: string;
  filename: string;
  download_url: string;
  kind: string;
  /** The id the agent's layer of this file carries (one layer per source file). The upload
   *  preview takes it, so an agent layer of the same file replaces the preview. */
  layer_id?: string;
}

/** One transcript row. `text` is what a reader sees; `raw`, when set, is the same step as the
 *  machine recorded it (a tool call with its arguments), shown instead in debug mode. */
export interface TraceLine { text: string; kind?: string; raw?: string }

export interface StreamHandlers {
  onTrace?: (line: TraceLine) => void;                 // status / routing / reasoning
  // e.g. spatial_search({bbox}). `phrase` is the server's words for the call, from the plugin that
  // binds the tool (stage 322); absent from a server older than that.
  onToolCall?: (name: string, args: any, phrase?: string) => void;
  onToolResult?: (name: string, parsed: any, raw: any) => void;
  onFile?: (files: FileRecord[]) => void;              // artifacts as they appear (deduped)
  onAnswerChunk?: (text: string) => void;              // answer text when it arrives
  /** The turn ends on a question for the user: its text and options (question.ts). */
  onQuestion?: (q: AgentQuestion) => void;
  /** Every event, by name, before the client's own handling. Returning true claims it: a
   *  plugin that handles an event (the map's `map_layer`) owns it, and nothing else is done. */
  onEvent?: (name: string, payload: any) => boolean | void;
  onIds?: (ids: { threadId?: string; memoryId?: string }) => void;
  /** The id Stop cancels on the server (cancelTurn). First event of every stream. */
  onTurn?: (turnId: string) => void;
  /** A running sandbox's heartbeat: elapsed seconds, its limit, the review's state. */
  onCodeProgress?: (p: CodeProgress) => void;
}

/** One `code_progress` event (agent_runtime/code_watch.py). */
export interface CodeProgress {
  stage: 'started' | 'running' | 'finished';
  label?: string;
  /** Completes "Executing code to …" (execute_code's `purpose`). */
  purpose?: string;
  elapsed_s?: number;
  timeout_s?: number;
  /** waiting | reviewing | ok | critical | stopped | failed | dropped | off */
  review?: string;
  outcome?: string;
}

/** A route of the agent beside the one that streams a turn. */
const chatUrl = (path: string, cfg: AgentConfig): string => (/\/chat\/stream\/?$/.test(cfg.endpoint)
  ? cfg.endpoint.replace(/\/stream\/?$/, path)
  : absoluteUrl(`/agent/chat${path}`, cfg));

/** Stop a running turn on the server: the sandbox container is killed and the agent stops at
 *  its next step. Aborting the fetch alone left both running for minutes. Never throws: Stop
 *  must always also abort locally, whatever this answers. */
export async function cancelTurn(cfg: AgentConfig, turnId: string): Promise<boolean> {
  if (!turnId) return false;
  try {
    const r = await fetch(chatUrl('/cancel', cfg), {
      method: 'POST', headers: authHeaders(cfg, true), credentials: CREDENTIALS,
      body: JSON.stringify({ turnId }),
    });
    return r.ok;
  } catch {
    return false;
  }
}

/** How turns stand at the server, by their keys: running, ended, or cut by a restart. One the server does not know
 *  is not in the answer. Null when it cannot be asked. */
export async function turnStates(cfg: AgentConfig, keys: string[]): Promise<Record<string, string> | null> {
  try {
    return await withTokenRetry(async () => {
      const r = await fetch(chatUrl(`/turns?keys=${keys.slice(0, 50).join(',')}`, cfg),
                            { headers: authHeaders(cfg, false), credentials: CREDENTIALS });
      if (isAuthStatus(r.status)) throw await authErrorFrom(r);
      return r.ok ? (await r.json()).turns ?? {} : null;
    });
  } catch {
    return null;
  }
}

export interface StreamResult {
  answer: string;
  /** Set when the turn ended on a question, not an answer. */
  question?: AgentQuestion;
  response: any;            // terminal result payload (source of truth)
  downloads: FileRecord[];
  threadId?: string;
  memoryId?: string;
  error?: string;
  /** The error's `reason`, when the server gave one (`rewind_refused`: the edit was not made,
   *  and nothing of the conversation changed). */
  errorReason?: string;
}

export function apiBase(cfg: AgentConfig): string {
  for (const v of [cfg.endpoint, cfg.uploadEndpoint]) {
    if (/^https?:\/\//i.test(v)) { try { return new URL(v).origin; } catch { /* */ } }
  }
  return location.origin;
}

export function absoluteUrl(path: string, cfg: AgentConfig): string {
  if (!path) return '#';
  const p = tryPath(String(path).trim().replace(/^sandbox:/i, ''));
  if (/^https?:\/\//i.test(p)) return p;
  try { return new URL(p, apiBase(cfg)).toString(); } catch { return '#'; }
}

/** Send cookies on every agent call.
 *
 *  Same-origin would send them anyway — the UI and the API share agent.i-guide.io — but a
 *  developer running `npm run dev` against the deployed API is cross-origin, and there the
 *  default omits the cookie and every request looks unauthenticated for no visible reason. */
export const CREDENTIALS: RequestCredentials = 'include';

export function authHeaders(cfg: AgentConfig, json: boolean): Record<string, string> {
  const h: Record<string, string> = {};
  if (json) h['Content-Type'] = 'application/json';
  if (cfg.apiKey.trim()) h['X-API-KEY'] = cfg.apiKey.trim();
  return h;
}

/** Fetch a file the agent serves (a layer's GeoJSON, a download) with the credentials the chat
 *  call itself carried, and only from the agent's own origin.
 *
 *  These fetches went out bare. In token mode `/agent/files/<id>/download` refuses a request
 *  that has neither a sign-in cookie nor the service key (403, `not_signed_in`), so a browser
 *  chatting on the key alone, which chat and upload both send, drew none of the layers its own
 *  turn produced while the answer said they were on the map. Measured on agent.i-guide.io: four
 *  layer downloads in one turn, all 403. Cross-origin (`npm run dev` against the deployed API)
 *  the bare fetch also left the cookie behind, so a signed-in developer lost them the same way.
 *
 *  A layer's url can point anywhere, and the key must not travel with it: a credential sent to
 *  someone else's host is a leaked credential. */
export function fetchAgentFile(url: string, cfg: AgentConfig, init: RequestInit = {}): Promise<Response> {
  let own = false;
  try { own = new URL(url).origin === new URL(apiBase(cfg)).origin; } catch { /* not a url */ }
  if (!own) return fetch(url, init);
  return fetch(url, { ...init, headers: authHeaders(cfg, false), credentials: CREDENTIALS });
}

function newId(kind: string): string {
  try { if (crypto?.randomUUID) return `${kind}-${crypto.randomUUID()}`; } catch { /* */ }
  return `${kind}-${Date.now().toString(36)}${Math.random().toString(36).slice(2, 10)}`;
}
export const newThreadId = (): string => newId('sess');
/** Names one turn, so that it can be left and come back to (`StreamOpts.turnKey`). */
export const newTurnKey = (): string => newId('turn');

// Recursively harvest {file_id, filename, download_url} records from any payload shape.
function collectDownloads(value: any, into: Map<string, FileRecord>): void {
  if (!value) return;
  if (Array.isArray(value)) { value.forEach((v) => collectDownloads(v, into)); return; }
  if (typeof value === 'string') { try { collectDownloads(JSON.parse(value), into); } catch { /* */ } return; }
  if (typeof value !== 'object') return;
  if (value.download_url && (value.file_id || value.filename)) {
    into.set(String(value.file_id || value.download_url), {
      file_id: value.file_id || '', filename: value.filename || 'download',
      download_url: value.download_url, kind: value.kind || '',
    });
  }
  Object.values(value).forEach((v) => collectDownloads(v, into));
}

function parseMaybeJson(raw: any): any {
  if (raw == null) return null;
  if (typeof raw !== 'string') return raw;
  // Tool content is often a LangChain ToolMessage repr: content='{...}' name=... ; extract the JSON.
  const m = raw.match(/content='([\s\S]*?)'\s+name=/) || raw.match(/^\s*(\{[\s\S]*\})\s*$/);
  const candidate = m ? m[1] : raw;
  try { return JSON.parse(candidate); } catch { return null; }
}

/** `threadId` is the conversation the files belong to: pass the one its turns send. Without it
 *  the server stores them with no conversation, which keeps them out of the agent's listing of
 *  this conversation's files and, outside token mode, lets every conversation find them by name. */
export async function uploadFiles(files: File[], cfg: AgentConfig, threadId?: string): Promise<FileRecord[]> {
  // Said here, because a server that refuses while the browser still sends is seen as a lost connection.
  if (maxUploadMb && files.reduce((sum, f) => sum + f.size, 0) > maxUploadMb * 1024 * 1024) {
    throw new Error(`These files are larger than the ${maxUploadMb} MB that can be sent at once. `
                    + 'Send fewer at a time, or a smaller part of the data.');
  }
  const fd = new FormData();
  if (threadId) fd.append('thread_id', threadId);
  files.forEach((f) => fd.append('files', f, f.name));
  const res = await withTokenRetry(async () => {
    const r = await fetch(cfg.uploadEndpoint, {
      method: 'POST', headers: authHeaders(cfg, false), credentials: CREDENTIALS, body: fd });
    if (isAuthStatus(r.status)) throw await authErrorFrom(r);
    if (!r.ok) throw new Error(await describeError(r));
    return r;
  });
  const json = await res.json();
  return (json.files || []) as FileRecord[];
}

async function describeError(res: Response): Promise<string> {
  const raw = await res.text().catch(() => '');
  try { const j = JSON.parse(raw); return `HTTP ${res.status}: ${j.error || j.message || raw}`; }
  catch { return `HTTP ${res.status}: ${(/^\s*</.test(raw) ? '' : raw) || res.statusText || 'no answer from the agent'}`; }
}

/** What reading a turn needs, whether it is sent or taken up again. */
export interface TurnOpts {
  threadId: string;
  memoryId?: string | null;
  signal?: AbortSignal;
}

export interface StreamOpts extends TurnOpts {
  /** The turn's name. With one, the turn runs to its end at the server whether or not the page still reads it, and
   *  `resumeTurn` reads it again (gateway/turn_jobs.py). Without one it ends with its connection. */
  turnKey?: string;
  fileIds?: string[];
  agentDev?: boolean;
  conversationName?: string;
  includeMcpTools?: boolean;              // spatial toggle -> MCP geo tools on/off
  enabledSearchMethods?: string[] | null; // spatial toggle -> restrict retrieval tools
  /** More fields of the request body, from the page's plugins (the map's `mapState`). */
  extra?: Record<string, unknown>;
}

export async function streamChat(
  text: string,
  opts: StreamOpts,
  cfg: AgentConfig,
  h: StreamHandlers,
): Promise<StreamResult> {
  const payload = {
    user_input: text,
    memory_id: opts.memoryId ?? null,
    thread_id: opts.threadId,
    conversation_name: opts.conversationName || 'I-GUIDE map UI',
    tool_strategy: 'granular',
    use_persistent_memory: true,
    smart_tool_routing: true,
    include_mcp_tools: opts.includeMcpTools ?? true,
    code_exec: true,
    agent_dev: opts.agentDev ?? true, // detailed trace so the map can react to tool events
    file_ids: (opts.fileIds || []).filter((id) => id && !id.startsWith('tmp:')),
    enabled_search_methods: opts.enabledSearchMethods ?? null,
    verbose: false,
    ...(opts.turnKey ? { turnKey: opts.turnKey } : {}),
    ...(opts.extra || {}),
    // Only sent when chosen: absent model AND provider means the agent uses its configured
    // default (OpenAI gpt-4o here), which is what every older client does.
    ...(cfg.model ? { model: cfg.model } : {}),
    ...(cfg.provider ? { provider: cfg.provider } : {}),
    ...(cfg.reasoningEffort ? { reasoning_effort: cfg.reasoningEffort } : {}),
    // Absent = the deployment's AGENT_UNIFIED_PEER default. Sent as a boolean because the
    // server reads it as one; the two named options exist so the UI can say what they mean.
    ...(cfg.orchestration ? { unifiedPeer: cfg.orchestration === 'unified' } : {}),
    // 'single' runs the turn as one loop with no supervisor routing (agent_runtime/single_loop.py);
    // the other two named shapes ask for the peers explicitly, so a deployment whose default
    // is the single loop can still be compared against them from this menu.
    ...(cfg.orchestration ? { agentLoop: cfg.orchestration === 'single' ? 'single' : 'peers' } : {}),
    // Absent = the deployment's AGENT_VALIDATION default; a boolean when chosen.
    ...(cfg.validation ? { validation: cfg.validation === 'on' } : {}),
  };

  // A thunk, not a Promise: a retry has to ISSUE a new POST, and a started request cannot be
  // re-issued. An expired token retries (withTokenRetry), and so does a request that reached nobody,
  // when the turn has a key (turnStream.ts).
  const ask = (signal: AbortSignal) => withTokenRetry(async () => streamOf(await fetch(cfg.endpoint, {
    method: 'POST', headers: authHeaders(cfg, true), credentials: CREDENTIALS,
    body: JSON.stringify(payload), signal,
  })));
  return receive({ ask, read: opts.turnKey ? eventsOf(opts.turnKey, cfg) : undefined }, opts, h);
}

/** Read a turn that was sent before, from its first event, and on to its end if it is still running. */
export function resumeTurn(key: string, opts: TurnOpts, cfg: AgentConfig, h: StreamHandlers): Promise<StreamResult> {
  return receive({ read: eventsOf(key, cfg) }, opts, h);
}

/** A turn's numbered events after one of them, from the server's log of it. */
const eventsOf = (key: string, cfg: AgentConfig) => (after: number, signal: AbortSignal) => withTokenRetry(async () => {
  const r = await fetch(chatUrl(`/turns/${key}/events?after=${after}`, cfg),
                        { headers: authHeaders(cfg, false), credentials: CREDENTIALS, signal });
  if (r.status === 404) throw new NoSuchTurn();
  return streamOf(r);
});

/** A response's stream, or the reason why there is none. */
async function streamOf(r: Response): Promise<ReadableStream<Uint8Array>> {
  if (isAuthStatus(r.status)) throw await authErrorFrom(r);
  if (r.status >= 500) {
    const said = await r.clone().json().catch(() => null);
    throw new Unavailable(await describeError(r), said?.code === 'being_updated');
  }
  if (!r.ok || !r.body) throw new Error(await describeError(r));
  return r.body;      // narrowed here; a Response would lose it crossing the await
}

/** Read a turn to its end and hand each event to `h`. */
async function receive(from: TurnSource, opts: TurnOpts, h: StreamHandlers): Promise<StreamResult> {
  const downloads = new Map<string, FileRecord>();
  // Tool calls whose result has not arrived. Only used to decide whether a result row has to
  // name its tool: with one call outstanding the indent under the call above is unambiguous,
  // with four it is a guess. A name is deleted on its result, so a tool called twice in one
  // batch collapses to one entry — which under-reports rather than mislabels.
  const pending = new Set<string>();
  // How many calls the widest point of the current batch held. Naming only while calls are
  // still outstanding left the LAST result of a batch bare — three rows named and one not,
  // which reads as an oversight and makes the reader infer the odd one out. A batch is named
  // in full or not at all, and the counter resets when the batch drains.
  let batchWidth = 0;
  const ended = (name: string) => {
    pending.delete(name);
    if (pending.size === 0) batchWidth = 0;
  };
  const state: StreamResult = { answer: '', response: null, downloads: [], threadId: opts.threadId, memoryId: opts.memoryId ?? undefined };
  let begun = false;

  const handleBlock = (block: string) => {
    let eventName = 'message';
    const dataLines: string[] = [];
    for (const line of block.split('\n')) {
      if (line.startsWith('event:')) eventName = line.slice(6).trim();
      else if (line.startsWith('data:')) dataLines.push(line.slice(5).trim());
    }
    let p: any = {};
    const raw = dataLines.join('\n');
    if (raw) { try { p = JSON.parse(raw); } catch { p = { raw }; } }

    // agent_trace wraps the real event: type in p.type, payload in p.detail.
    if (eventName === 'agent_trace' && p && p.type) {
      const det = (p.detail && typeof p.detail === 'object') ? p.detail : {};
      eventName = p.type;
      p = { ...det, agent: p.agent, node: p.node };
    }

    // Harvest artifacts from ANY event, fire onFile with the deduped set.
    const before = downloads.size;
    collectDownloads(p, downloads);
    if (downloads.size !== before) h.onFile?.([...downloads.values()]);

    // Capture continuity ids from anywhere.
    const det = p.detail || p;
    const threadId = det?.thread_id || p.threadId;
    const memoryId = det?.memory_id || p.memoryId;
    if (threadId) state.threadId = threadId;
    if (memoryId) state.memoryId = memoryId;
    if (threadId || memoryId) h.onIds?.({ threadId: state.threadId, memoryId: state.memoryId });

    if (h.onEvent?.(eventName, p) === true) return;

    switch (eventName) {
      case 'tool_call': {
        const name = p.name || p.tool_calls?.[0]?.name || 'tool';
        const args = p.args !== undefined ? p.args : p.tool_calls?.[0]?.args;
        pending.add(name);
        batchWidth = Math.max(batchWidth, pending.size);
        const phrase = typeof p.phrase === 'string' && p.phrase.trim() ? p.phrase.trim() : undefined;
        h.onToolCall?.(name, parseMaybeJson(args) ?? args ?? {}, phrase);
        break;
      }
      case 'tool_result': {
        const name = p.tool_name || p.name || 'tool';
        const rawContent = p.content !== undefined ? p.content : p.message;
        // The trace used to show that a tool was CALLED and never what came back, so a search
        // finding eight documents, one finding none, and one that failed all rendered
        // identically. The server now sends a headline and a duration; this is the line.
        //
        // The result row is indented under the call above it, which silently assumes the two
        // are adjacent. They are not when the model batches: one measured turn fired
        // keyword/semantic/spatial/opengeodata search and THEN printed four result rows, so
        // "2 results" could have belonged to any of them — and measured live, the results
        // come back OUT of call order, so the indent was not merely unproven but wrong. Name
        // the tool for every result in a batch; stay quiet when there was only one call and
        // the row above it is unambiguous.
        const batched = batchWidth > 1;
        ended(name);
        const bits = [batched ? `${name}: ${p.outcome ?? 'done'}` : p.outcome,
                      typeof p.duration_s === 'number' ? `${p.duration_s}s` : null]
          .filter(Boolean);
        if (bits.length) h.onTrace?.({ text: bits.join(' · '), kind: 'result' });
        h.onToolResult?.(name, parseMaybeJson(rawContent), rawContent);
        break;
      }
      // Tagged so the transcript can fold the ladder of these away at render while keeping
      // every one of them in the stored array. Untagged they arrived via the default branch
      // and were indistinguishable from any other status line.
      case 'llm_start': {
        // The server's line is "<model> started with 12 message(s)" — a count of the CONTEXT
        // window's history, sitting in a column where every other number is a result count,
        // and carrying the "(s)" hedge. The model name is the part worth stating once, and it
        // arrives on its own field, so the line is rebuilt here rather than reworded there.
        const msg = p.model ? `Asking ${p.model}` : (p.message || p.detail?.message);
        if (msg) h.onTrace?.({ text: String(msg), kind: 'llm' });
        break;
      }
      case 'tool_error': {
        const name = p.tool_name || p.name || 'tool';
        ended(name);
        h.onTrace?.({ text: `${name} failed: ${p.message || 'error'}`, kind: 'warn' });
        break;
      }
      // The repair story. Without these the transcript shows a tool called twice and never says
      // the first attempt failed — the reader cannot tell a retry from a duplicate.
      case 'tool_retry':
      case 'tool_dead_end':
        if (p.message) h.onTrace?.({ text: String(p.message), kind: 'warn' });
        break;
      case 'tool_recovered':
        if (p.message) h.onTrace?.({ text: String(p.message), kind: 'recovered' });
        break;
      case 'llm_error':
        if (p.message) h.onTrace?.({ text: String(p.message), kind: 'warn' });
        break;
      // The peer's report to the supervisor, up to 4000 chars of raw markdown with URLs in
      // it — and the synthesised answer directly below the trace says the same thing. It was
      // the single largest row in every turn and the only one that duplicated the answer.
      // Dropped from the RENDER, not from the wire: it is still the only place to see what a
      // peer concluded before synthesis rewrote it, so other clients and anyone debugging
      // the stream keep it.
      case 'llm_message':
        break;
      case 'answer': {
        const t = p.final_answer || p.answer || p.detail?.final_answer || p.detail?.answer;
        if (t) { state.answer = t; h.onAnswerChunk?.(t); }
        break;
      }
      case 'question': {
        const q = parseQuestion(p);
        if (q) { state.question = q; h.onQuestion?.(q); }
        break;
      }
      case 'response':
      case 'result':
        state.response = p;
        if (!state.answer && (p.answer || p.final_answer)) state.answer = p.answer || p.final_answer;
        break;
      case 'error':
        state.error = p.error || p.message || 'Request failed';
        if (p.reason) state.errorReason = String(p.reason);
        break;
      // The graph's own progress: "Routing the request", "Running analysis workflow",
      // "supervisor -> analyze (decision)", "Composing answer". There was no case for it, so
      // every one of these fell through to `default:` and was pushed with NO kind — which is
      // also where the peer's raw prose lands. Indistinguishable rows cannot be folded, which
      // is why nine of the fifteen rows in a one-tool turn were the framework announcing
      // itself. Tagging them is what lets the transcript collapse the ladder.
      // Why the loop did something a reader would otherwise call a bug — stopped early,
      // stopped without searching, ran analysis on a request that named none. Its own kind
      // so the routing fold cannot swallow it.
      case 'decision': {
        if (p.message) h.onTrace?.({ text: String(p.message), kind: 'decision' });
        break;
      }
      case 'turn':
        begun = true;
        if (p.turn_id) h.onTurn?.(String(p.turn_id));
        break;
      // The model's own sentence beside its tool calls: what it is about to do and why. It
      // heads the action lines of the calls that follow it.
      case 'tool_plan':
        if (p.message) h.onTrace?.({ text: String(p.message).trim(), kind: 'plan' });
        break;
      case 'code_progress':
        h.onCodeProgress?.(p as CodeProgress);
        break;
      // The rule check, the review starting, and its verdict. A stop is a warning: the run the
      // reader was waiting on ended early, and this says why.
      case 'code_review': {
        if (p.message && p.stage !== 'started') {
          h.onTrace?.({ text: String(p.message),
                        kind: p.stopped || p.verdict === 'critical' ? 'warn'
                          : p.verdict === 'hints' ? 'decision' : 'result' });
        }
        break;
      }
      case 'cancelled':
        h.onTrace?.({ text: `Stopped on the server: ${p.reason || 'stopped by the user'}`, kind: 'warn' });
        break;
      case 'node': {
        const msg = p.message || p.detail?.message;
        if (msg) h.onTrace?.({ text: String(msg), kind: 'node' });
        break;
      }
      case 'status':
      case 'routing':
      // Emitted (via _category_for_agent_role) but carrying tool payloads whose message sits
      // under .detail, so these render nothing today. Kept as explicit no-ops rather than
      // deleted: they ARE on the wire, and a future payload with a top-level message belongs
      // here rather than in `default:`.
      case 'search':
      case 'analysis': {
        const msg = p.message || p.label || p.stage || p.route;
        if (msg) h.onTrace?.({ text: String(msg), kind: eventName });
        break;
      }
      default: {
        const msg = p.message || p.content;
        if (msg && typeof msg === 'string') h.onTrace?.({ text: msg });
      }
    }
  };

  await readTurn(from, {
    onBlock: handleBlock, signal: opts.signal, begun: () => begun,
    onLost: (updating) => h.onTrace?.({ kind: 'warn', text: updating
      ? 'The agent is being updated. Stay in this conversation, and your question is sent when it is back.' : 'The connection was lost. Trying again…' }),
  });
  state.downloads = [...downloads.values()];
  return state;
}
