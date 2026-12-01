import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { loadDemoFiles, type DemoCase } from './demos';
import { DemoPanel, type ExampleIdentity } from './components/DemoPanel';
import { PluginPanel } from './components/PluginPanel';
import { type UserExample, isUserExample, loadUserExampleFiles, shareTokenFrom,
  withoutShareToken } from './userExamples';
import { skillTokenFrom, withoutSkillToken } from './skills';
import type { CSSProperties } from 'react';
import { ChatPanel, type ChatMessage, type Mode, type AgentCfg } from './components/ChatPanel';
import { TopNav } from './components/TopNav';
import { Splitter } from './components/Splitter';
import type { PanelDecl } from './panels';
import {
  streamChat, cancelTurn, uploadFiles, absoluteUrl, newThreadId, fetchModels, fetchPlugins, fetchUiConfig,
  type AgentConfig, type FileRecord, type ModelCatalogue, type PluginList,
  type TraceLine } from './agentClient';
import { host } from './shell/host';
import { ShellProvider, SlotList } from './shell/ShellContext';
import type { Shell, TurnCtx, TurnHooks, TurnRequest, UploadHooks } from './shell/plugin';
import { AuthError, authMessage } from './auth';
import { fetchWhoAmI, listConversations, putConversation, getConversation, deleteConversation,
  type WhoAmI } from './agentClient';
import { renderMarkdown } from './markdown';
import { describeToolCall } from './toolPhrases';
import { unavailableChoice } from './modelChoice';
import type { AppTab } from './uiVariant';
import { REPLAY_KEY, ReplayStrip, type ReplayVerdict } from './components/ReplayStrip';
import { layerVerdicts, type ReplayMeta } from './replay';
import {
  deleteLocalCopies, deleteSession, listSessions, loadSession, newSessionId, rerenderMessages, saveSession, titleFor,
  type SessionSummary, type StoredSession,
} from './sessionStore';

const DEFAULT_CFG: AgentCfg = {
  endpoint: '/agent/chat/stream',       // proxied to the deployed agent by vite (see vite.config)
  uploadEndpoint: '/agent/files/upload',
  apiKey: '',
};

// The chat pane's width belongs to the user now. These are mirrored in styles.css as
// --chat-min / --map-min so the stylesheet can re-clamp a restored width on its own, live, as
// the window changes — change them in BOTH places.
const CHAT_W_DEFAULT = 460;   // the width the remote-sensing row was tuned against
const CHAT_W_MIN = 380;       // below this the composer's three 42px circles crowd the textarea out
const MAP_W_MIN = 360;        // the main pane's floor: the map's layer panel floats over it and needs 312 (288 + gutters)

// The first thing anyone reads, and it has to be actionable by the person reading it. It names
// nothing that DEMO_MODE hides (the settings gear), so the same text serves both modes.
// The second half is about the pane beside the chat, so it is said only when a plugin fills it.
const GREETING_CHAT = "Explore spatial data and analysis with I-GUIDE AI by asking questions.";
const GREETING = "Explore spatial data and analysis with I-GUIDE AI by asking questions and interacting directly with maps. The map opens automatically when you share location-related information, or select Map to open it yourself. Then, right-click or right-drag to select an area.";
const greeting = () => (host.single('main') ? GREETING : GREETING_CHAT);

// Everything in the saved record that is not the shell's own is a plugin's setting (the map's
// `spatial`), kept under the key it always had so a returning visitor's choice still holds.
function loadCfg(): { mode: Mode; cfg: AgentCfg; chatW: number; prefs: Record<string, unknown> } {
  try {
    const raw = localStorage.getItem('iguide-map-ui');
    if (raw) {
      const { mode, cfg, chatW, ...prefs } = JSON.parse(raw);
      return { mode: mode || 'live', cfg: { ...DEFAULT_CFG, ...cfg }, chatW: readChatW(chatW), prefs };
    }
  } catch { /* */ }
  return { mode: 'live', cfg: DEFAULT_CFG, chatW: CHAT_W_DEFAULT, prefs: {} };
}
// A stored width is not to be trusted: an older blob has no field at all, and JSON round-trips
// NaN and Infinity to null. Only the FLOOR is enforced here — the ceiling depends on the window,
// and styles.css applies that live in clamp(), so a width saved on a wide monitor cannot starve
// the map on a laptop and the user's choice comes back when the room returns.
function readChatW(v: unknown): number {
  const n = Math.round(Number(v));
  return Number.isFinite(n) ? Math.max(n, CHAT_W_MIN) : CHAT_W_DEFAULT;
}

export default function App() {
  // loadCfg reads localStorage and parses JSON. As a bare call in the body it did that on EVERY
  // render, for values only the initial useState arguments ever read; lazily, it runs once.
  const [init] = useState(loadCfg);
  const [busy, setBusy] = useState(false);
  const [mode, setMode] = useState<Mode>(init.mode);
  const [cfg, setCfg] = useState<AgentCfg>(init.cfg);
  const [chatW, setChatW] = useState<number>(init.chatW);
  // The drag class on .app — two renders per gesture, not one per frame.
  const [resizing, setResizing] = useState(false);
  // refitAfterResize is memoized with [] and reads its inputs from refs, so the drag flag is one too.
  const resizingRef = useRef(false);
  // Plugins' settings, saved with the page's own.
  const [prefs, setPrefs] = useState<Record<string, unknown>>(init.prefs);
  // Whether the pane beside the chat is open. What is in it is a plugin's (the map); that it is
  // open, how wide it is and the seam between the two are the shell's.
  const [mainOpen, setMainOpen] = useState(false);
  const mainPane = host.single('main');
  // A share link (`?example=<token>`) opens the Workflows tab on the example it names.
  // The token stays in state until the panel has opened it, then leaves the address bar too.
  const [shareToken, setShareToken] = useState<string | null>(() => shareTokenFrom());
  // A skill's share link opens the Tools tab, where the skill is shown to read and install.
  const [skillToken, setSkillToken] = useState<string | null>(() => skillTokenFrom());
  const [tab, setTab] = useState<AppTab>(() => (shareTokenFrom() ? 'demos' : skillTokenFrom() ? 'plugins' : 'chat'));
  // A demo step on its way to the composer (see ChatPanel's `seed`).
  const [demoSeed, setDemoSeed] = useState<{ text: string; n: number; send: boolean } | null>(null);
  // The Demos sidebar can fold to a rail. On a narrow window it is a drawer over the chat, so it
  // folds itself once a case starts or a step is asked: the answer is what you came to see.
  const [demoOpen, setDemoOpen] = useState(true);
  const foldIfNarrow = useCallback(() => {
    if (typeof window !== 'undefined' && window.matchMedia?.('(max-width: 760px)').matches) setDemoOpen(false);
  }, []);
  const [showSettings, setShowSettings] = useState(false);
  // Which models this agent will accept. Fetched once so the picker offers what is actually
  // served rather than a hardcoded list that drifts; null just means "agent default only".
  const [models, setModels] = useState<ModelCatalogue | null>(null);
  // The agent's plugins, for the Tools tab. `undefined` until the first answer; null when the
  // agent could not be asked.
  const [plugins, setPlugins] = useState<PluginList | null | undefined>(undefined);
  // The rs-embed plugin's operations panel (it was a tab of its own; see uiVariant.AppTab).
  // The plugin whose panel is open (Plugins tab), with the panel its manifest declares (stage 118).
  // The rs-embed operations are one such panel, a widget this page ships.
  const [openPanel, setOpenPanel] = useState<{ id: string; panel: PanelDecl } | null>(null);
  // Create mode (stage 122): only this control turns it on; the agent cannot.
  const [createMode, setCreateMode] = useState(false);
  const [messages, setMessages] = useState<ChatMessage[]>(() => [
    { role: 'agent', text: greeting() },
  ]);

  const threadRef = useRef<string>(newThreadId());
  // One local history record per conversation. The server already owns the conversational
  // memory (keyed by memoryId); this is the client remembering which conversations exist.
  const sessionIdRef = useRef<string>(newSessionId());
  // EVERY file uploaded in this session. pendingFileIds is cleared once a turn attaches them
  // server-side, but a RESTORED session has to re-attach them all: the analysis tools only
  // load when files are attached, so without this a restored session loses the whole toolkit.
  const sessionFileIds = useRef<string[]>([]);
  const [sessions, setSessions] = useState<SessionSummary[]>([]);
  const [showHistory, setShowHistory] = useState(false);
  const memoryRef = useRef<string | null>(null);
  const pendingFileIds = useRef<string[]>([]);
  const abortRef = useRef<AbortController | null>(null);
  // The running turn's server id (the stream's first event), so Stop can end it there too.
  const turnIdRef = useRef<string | null>(null);
  // file_id → filename, so a trace row says "Inspecting buildings.geojson", not the id.
  const fileNames = useRef(new Map<string, string>());

  // chatW changes once per gesture (release, key step, reset), never per frame, so it can ride
  // the same single record as everything else. It has to be in BOTH the payload and the deps: in
  // the payload alone it would only ever be flushed by an unrelated settings change, and a
  // SEPARATE effect writing this key would clobber cfg — setItem replaces the whole object.
  useEffect(() => { try { localStorage.setItem('iguide-map-ui', JSON.stringify({ ...prefs, mode, cfg, chatW })); } catch { /* */ } }, [mode, cfg, prefs, chatW]);

  // A replay sends its one turn to the replay server, whatever endpoint and key the settings
  // hold. Overridden here rather than set, so a developer's saved settings are never rewritten.
  const asAgentConfig = useCallback((): AgentConfig => (REPLAY_KEY
    ? { ...cfg, apiKey: '', uploadEndpoint: '/agent/files/upload',
        endpoint: `/agent/chat/stream?replay=${encodeURIComponent(REPLAY_KEY)}` }
    : { ...cfg }), [cfg]);
  // Stop ends the turn on the server as well as here: the sandbox run is killed and the agent
  // stops at its next step. Aborting the fetch alone left both running for minutes. The abort
  // does not wait for the cancel call, so Stop is instant whatever the server answers.
  const stopTurn = useCallback(() => {
    const id = turnIdRef.current;
    if (id) void cancelTurn(asAgentConfig(), id);
    abortRef.current?.abort();
  }, [asAgentConfig]);
  // DEMO_MODE on the server: the API key is not enforced and the connection settings are hidden,
  // so a link can be handed to an audience without also handing them a credential to paste.
  // Asked once per endpoint, and only in live mode — the offline demo has no server to ask.
  // Unreachable or unknown means NOT a demo, which keeps the settings available: a page that
  // hides the key field on a deployment that turns out to need one cannot be recovered from.
  const [demoMode, setDemoMode] = useState(false);
  // Token mode hides the connection settings for a different reason than demo does: there is a
  // credential, it is just not one you paste — the browser holds it as a cookie.
  const [tokenMode, setTokenMode] = useState(false);
  // Who the SERVER says we are. The access cookie is httpOnly, so the page cannot answer this
  // itself. Null means "nobody", which lists nothing rather than everything.
  //
  // The whole answer is kept, not just the id: the id is what scopes stored conversations, but
  // the role, the permitted flag and the reason are what the account badge needs to say where
  // someone stands BEFORE they spend a question finding out.
  const [me, setMe] = useState<WhoAmI | null>(null);
  // What the examples panel needs to know about identity: whether it may offer to write and
  // share examples. 'unknown' until /agent/ui-config (and in token mode /agent/whoami) answers.
  const [exampleIdentity, setExampleIdentity] = useState<ExampleIdentity>('unknown');
  const [viewer, setViewer] = useState<string | null>(null);
  const viewerRef = useRef<string | null>(null);
  useEffect(() => { viewerRef.current = viewer; }, [viewer]);
  useEffect(() => {
    if (mode !== 'live') { setDemoMode(false); setTokenMode(false); setExampleIdentity('unknown'); return; }
    let live = true;
    void fetchUiConfig(asAgentConfig()).then((c) => {
      if (!live) return;
      setExampleIdentity(c?.mode === 'token' ? 'unknown' : 'none');
      const demo = !!c?.demo_mode;
      setDemoMode(demo);
      setTokenMode(c?.mode === 'token');
      if (c?.mode === 'token') {
        void fetchWhoAmI(asAgentConfig()).then((who) => {
          if (!live) return;
          setMe(who);
          setViewer(who?.user?.id ?? null);
          setExampleIdentity(who?.signedIn && who.permitted ? 'signed-in' : 'signed-out');
        });
      } else {
        // Dev and demo identify nobody, so there is no badge and no owner to scope by.
        setMe(null);
        setViewer(null);
      }
    });
    return () => { live = false; };
  }, [mode, cfg.endpoint]);
  useEffect(() => {
    if (mode !== 'live') return;
    let live = true;
    void fetchModels(asAgentConfig()).then((m) => { if (live) setModels(m); });
    return () => { live = false; };
  }, [mode, cfg.endpoint, cfg.apiKey]);   // re-ask when the target or credential changes
  // The plugin list is asked for when the Tools tab opens, and again each time it does: the
  // server caches it, and a list read at page load would go stale across a redeploy.
  const refreshPlugins = useCallback(() => {
    setPlugins((prev) => (prev === null ? undefined : prev));
    void fetchPlugins(asAgentConfig()).then(setPlugins);
  }, [asAgentConfig]);
  useEffect(() => { if (tab === 'plugins' && mode === 'live') refreshPlugins(); },
            [tab, mode, cfg.endpoint, cfg.apiKey, refreshPlugins]);
  const resolveUrl = useCallback((u: string) => absoluteUrl(u, asAgentConfig()), [asAgentConfig]);

  const pushMsg = useCallback((m: ChatMessage) => setMessages((prev) => [...prev, m]), []);
  // A saved model the catalogue no longer offers goes back to the agent default, and says so.
  // Left alone, the picker would SHOW "Agent default" (a <select> whose value matches no option
  // shows its first one) while every turn still sent the saved id: qwen3:4b, now hidden because
  // AnvilGPT refuses it tool calls, would fail every turn behind a picker that looks fine.
  useEffect(() => {
    const why = unavailableChoice(cfg.model, cfg.provider, models);
    if (!why || !models) return;
    setCfg((c) => ({ ...c, model: '', provider: '', reasoningEffort: '' }));
    // A demo pins its model server-side and hides the picker, so there is nothing to explain.
    if (!demoMode) {
      pushMsg({ role: 'agent', text: `${why} Turns now use the agent default (${models.default.model}).` });
    }
  }, [models, cfg.model, cfg.provider, demoMode, pushMsg]);
  // --- local chat history: snapshot, restore, continue ------------------------------
  // Saved after each turn rather than on every keystroke: a turn is the unit a user would
  // expect to come back to, and it keeps writes off the streaming path.
  //
  // This ref is assigned DURING RENDER, so it holds what React last rendered, not what was last
  // set. snapshotSession reads it, which is why it runs from an effect after the commit (below),
  // never straight from runLive. A plugin's part of the record (the map's layers) comes from its
  // own store, which is current the moment it is set.
  const messagesRef = useRef(messages); messagesRef.current = messages;
  /** Where the history list comes from.
   *
   *  In token mode the SERVER owns it: conversations belong to the user, follow them to another
   *  browser, and — the reason this changed — do not sit in IndexedDB waiting for the next
   *  person to open the page. IndexedDB stays the source for dev and demo, which identify
   *  nobody, and stays a local cache in token mode so a restore does not wait on a round trip.
   *
   *  A failed fetch returns null and is NOT treated as "no conversations": showing an empty
   *  history because the server was briefly unreachable reads as data loss. */
  //  Every write is GENERATION-GUARDED, because the calls race and the slow one was winning.
  //  On load this runs once before /agent/ui-config has answered (tokenMode still false, so it
  //  reads the local store) and again the moment it does. The second call takes a synchronous
  //  path and finishes first; the first one then resolves its IndexedDB read and overwrites the
  //  correct answer with the stale one. That is why a signed-in page settled on 27 local rows,
  //  and why signing out left them there: not a wrong branch, a lost race.
  const sessionsGen = useRef(0);
  const refreshSessions = useCallback(async () => {
    const gen = ++sessionsGen.current;
    const apply = (next: SessionSummary[]) => { if (gen === sessionsGen.current) setSessions(next); };
    if (tokenMode && viewerRef.current) {
      const remote = await listConversations(asAgentConfig());
      if (remote) {
        apply(remote.map((c) => ({
          id: c.memoryId,
          title: c.conversationName || 'Untitled conversation',
          createdAt: Date.parse(c.createdAt || '') || 0,
          updatedAt: Date.parse(c.updatedAt || '') || 0,
          threadId: c.threadId || '',
          messageCount: c.messageCount ?? 0,
          layerCount: c.layerCount ?? 0,
          fileCount: c.fileCount ?? 0,
        })));
        return;
      }
      return;                       // could not ask; keep whatever is on screen
    }
    if (tokenMode) {
      // Token mode, no viewer: identity has not landed (or has aged out). The local store is a
      // CACHE of somebody's conversations, and until we know whose, showing it is the same
      // mistake the owner filter closes — just reached by a different route. Empty is honest.
      apply([]);
      return;
    }
    apply(await listSessions(viewerRef.current));
  }, [tokenMode, asAgentConfig]);

  const snapshotSession = useCallback(() => {
    const msgs = messagesRef.current;
    if (!msgs.some((m) => m.role === 'user')) return;   // nothing worth listing yet
    const now = Date.now();
    const rec: StoredSession = {
      id: sessionIdRef.current,
      title: titleFor(msgs),
      createdAt: now, updatedAt: now,
      threadId: threadRef.current,
      memoryId: memoryRef.current,
      messages: msgs,
      layers: [],
      fileIds: [...new Set(sessionFileIds.current)],
      model: cfg.model, provider: cfg.provider,
    };
    for (const part of host.list('session')) Object.assign(rec, part.snapshot());
    rec.ownerId = viewerRef.current;
    void loadSession(rec.id, viewerRef.current).then((prev) => {
      if (prev) rec.createdAt = prev.createdAt;          // keep the original start time
      return saveSession(rec);
    }).then(() => {
      // Server-side too, keyed by the agent's own memoryId so the record and the conversation
      // it continues are the same thing. Local stays a cache; this is the copy that survives a
      // new browser, and the one another device will read.
      if (tokenMode && viewerRef.current && memoryRef.current) {
        return putConversation(asAgentConfig(), memoryRef.current, rec).then(() => undefined);
      }
      return undefined;
    }).then(() => refreshSessions());
  }, [cfg.model, cfg.provider, tokenMode, asAgentConfig, refreshSessions]);

  // One snapshot per finished turn, taken after React commits the turn's last update.
  //
  // runLive's `finally` used to call snapshotSession itself. The turn's final patch (the
  // answer's html, `streaming: false`) and any layer the artifact fallback adds are state
  // updates, and with createRoot React renders them on a later task, so the snapshot read the
  // refs above as they were BEFORE that render. S9.8 measured 5 of 6 turns storing their answer
  // as `streaming: true` with no html, which reopened as an open "thinking…" trace with no
  // answer. The sixth kept its answer only because the fallback awaited a fetch, and lost the
  // layer the fallback drew. `finally` now bumps this counter instead. Every update queued
  // before the bump is rendered no later than the bump, and this effect runs after that commit.
  const [turnsEnded, setTurnsEnded] = useState(0);
  // Through a ref, not as a dependency: as a dependency, every change to snapshotSession's own
  // inputs (a drawn region, a model switch, tokenMode once ui-config answers) would save again
  // with no turn behind it. The ref still hands over the callback from the latest render, so
  // the save sees this commit's tokenMode, not the one the turn started with.
  const snapshotRef = useRef(snapshotSession); snapshotRef.current = snapshotSession;
  // Once per value of the counter, not once per run of the effect. The counter is 0 on mount,
  // so StrictMode's double mount saves nothing. Fast Refresh re-runs every effect on an edit,
  // whatever its deps, and a plain `if (turnsEnded)` saved again each time: one comment edit
  // re-saved all four conversations open in dev tabs, one of them held by three tabs at
  // different turns, where the last tab to save wins.
  const savedTurns = useRef(0);
  useEffect(() => {
    if (turnsEnded === savedTurns.current) return;
    savedTurns.current = turnsEnded;
    if (REPLAY_KEY) return;           // a replayed recording is nobody's conversation
    snapshotRef.current();
  }, [turnsEnded]);

  const restoreSession = useCallback(async (id: string) => {
    // Local first — it is a cache, and a hit avoids a round trip. In token mode fall back to
    // the server, which is where a conversation opened on another browser actually lives.
    //
    // `tokenMode` MUST stay in the deps below. It starts false and flips when /agent/ui-config
    // lands, so a callback memoised without it keeps the initial false forever — and then this
    // line never runs, every server-listed conversation fails to open, and the click is a
    // silent no-op. That is exactly what shipped: rows that rendered, reported "3 messages ·
    // 2 layers", and did nothing at all, with not even a network request to show for it. The
    // neighbouring reads use `viewerRef` precisely to dodge this; `tokenMode` was plain state
    // and went stale.
    let rec = await loadSession(id, viewerRef.current);
    if (!rec && tokenMode && viewerRef.current) rec = await getConversation(asAgentConfig(), id);
    if (!rec) {
      // Never silent. A row the server listed but cannot produce is a real state — an agent
      // memory that predates client snapshots has no transcript to restore — and "nothing
      // happens on click" is the least debuggable way to express it.
      pushMsg({ role: 'agent', text:
        'That conversation could not be opened — the server has no saved transcript for it. '
        + 'It may have been started before conversations were saved to your account.' });
      setShowHistory(false);
      return;
    }
    setShowHistory(false);
    // Identity first: the next turn must continue the SAME agent conversation, and must
    // re-attach the files or the analysis tools will not even load.
    sessionIdRef.current = rec.id;
    threadRef.current = rec.threadId;
    memoryRef.current = rec.memoryId ?? null;
    sessionFileIds.current = [...(rec.fileIds || [])];
    pendingFileIds.current = [...(rec.fileIds || [])];
    setMessages(rerenderMessages(rec.messages || [], resolveUrl));
    // Each plugin brings back its part (the map re-fetches the layers) and says what it did.
    const parts: string[] = [`${(rec.messages || []).length} messages`];
    for (const part of host.list('session')) parts.push(...await part.restore(rec, host.shell()));
    if ((rec.fileIds || []).length) parts.push(`${(rec.fileIds || []).length} file(s) re-attached`);
    pushMsg({ role: 'agent', text: `Continuing "${rec.title}" — ${parts.join(', ')}.` });
  }, [resolveUrl, pushMsg, tokenMode, asAgentConfig]);

  const resetConversation = useCallback(() => {
    sessionIdRef.current = newSessionId();
    threadRef.current = newThreadId();
    memoryRef.current = null;
    sessionFileIds.current = [];
    pendingFileIds.current = [];
    for (const part of host.list('session')) part.reset(host.shell());
    setMainOpen(false);
    setMessages([{ role: 'agent', text: "New conversation. Ask me anything." }]);
  }, []);

  const startNewSession = useCallback(() => {
    resetConversation();
    setShowHistory(false);
  }, [resetConversation]);

  /** Whether a History row is the conversation on screen. A row's id is the client's session id
   *  in dev and demo but the server's memoryId in token mode, so either may match. */
  const isOpenConversation = useCallback((id: string) =>
    id === sessionIdRef.current || (!!memoryRef.current && id === memoryRef.current), []);

  // Deleting from History. In token mode History is the SERVER's list, so the × used to remove
  // only this browser's copy (and by the wrong key: the row id is a memoryId, the local store is
  // keyed by session id) and the next refresh listed the conversation again. Now the server
  // deletes it first, and only then does the local copy go, so a failure leaves the row and says
  // why. Dev and demo identify nobody and keep their local-only delete.
  const [confirmDelete, setConfirmDelete] = useState<string | null>(null);
  const [deletingId, setDeletingId] = useState<string | null>(null);
  const [deleteError, setDeleteError] = useState<{ id: string; text: string } | null>(null);
  const removeConversation = useCallback(async (id: string) => {
    setConfirmDelete(null);
    setDeleteError(null);
    setDeletingId(id);
    try {
      if (tokenMode) {
        const out = await deleteConversation(asAgentConfig(), id);
        if (!out.ok) { setDeleteError({ id, text: out.message }); return; }
        await deleteLocalCopies(id);
      } else {
        await deleteSession(id);
      }
      // The open conversation is gone, so do not keep typing into it: its next turn would
      // continue a memoryId that no longer exists, and the end-of-turn save would recreate it.
      if (isOpenConversation(id)) resetConversation();
      await refreshSessions();
    } finally {
      setDeletingId(null);
    }
  }, [tokenMode, asAgentConfig, isOpenConversation, resetConversation, refreshSessions]);

  // `viewer` is in the deps even though refreshSessions reads it from a REF. The ref exists so
  // the callback is not rebuilt on every identity change, but that also meant nothing re-ran
  // the list when identity finally arrived: whoami lands after ui-config, so token mode listed
  // the local cache once and kept showing that count until someone clicked History. Live, that
  // read as "History (27)" for an account with no conversations at all.
  useEffect(() => { void refreshSessions(); }, [refreshSessions, viewer]);

  // ---- LIVE: drive the real agent over SSE, updating the map from events ----
  const runLive = useCallback(async (text: string) => {
    let agentIdx = -1;
    setMessages((prev) => { const base = [...prev, { role: 'user', text } as ChatMessage]; agentIdx = base.length; return [...base, { role: 'agent', streaming: true, trace: [] }]; });
    const patch = (up: Partial<ChatMessage>) => setMessages((prev) => { if (agentIdx < 0 || agentIdx >= prev.length) return prev; const n = prev.slice(); n[agentIdx] = { ...n[agentIdx], ...up }; return n; });
    const trace: TraceLine[] = [];
    const addTrace = (t: TraceLine) => { trace.push(t); patch({ trace: [...trace] }); };
    // Stop aborts the stream AND whatever a plugin started for the turn (the map's layer
    // downloads). Only the stream was tied to it, so a stalled download could not be abandoned.
    const ctl = new AbortController();
    // Each plugin's part of this turn: what it adds to the request, the stream events it
    // handles, and what the turn waits for before it ends.
    const turn: TurnCtx = { text, signal: ctl.signal, addTrace, patch, shell: host.shell() };
    const parts: TurnHooks[] = [];
    for (const make of host.list('turn')) { const h = make(turn); if (h) parts.push(h); }
    setBusy(true);
    // The shell alone draws no layer, so a turn is chat-only unless a plugin says otherwise
    // (the map removes the flag and sends what is on it).
    const req: TurnRequest = { hints: [], opts: {}, extra: { chatOnly: true } };
    for (const h of parts) h.request?.(req);
    // Context from the plugins rides along in the prompt (the API has no field for a drawn
    // region's geometry). The user bubble keeps the original text.
    const regionHint = req.hints.length ? `\n\n(${req.hints.join(' ')})` : '';
    try {
      abortRef.current = ctl;
      const res = await streamChat(text + regionHint, {
        signal: ctl.signal,
        threadId: threadRef.current, memoryId: memoryRef.current,
        fileIds: pendingFileIds.current, agentDev: true,
        ...req.opts,
        extra: req.extra,
        createMode,
      }, asAgentConfig(), {
        // A plugin that handles an event owns it (the map's map_layer and map_action).
        onEvent: (name, payload) => {
          let claimed = false;
          for (const h of parts) {
            const handle = h.events?.[name];
            if (handle) { handle(payload); claimed = true; }
          }
          return claimed;
        },
        onTrace: (l) => addTrace(l),
        onToolCall: (name, args) => {
          // What the call does, in words (toolPhrases); the raw call stays on the row for
          // debug mode.
          addTrace({ text: describeToolCall(name, args, (id) => fileNames.current.get(id)),
                     raw: `${name}(${short(args)})`, kind: 'tool' });
          for (const h of parts) h.toolCall?.(name, args);
        },
        onToolResult: (name, parsed) => { for (const h of parts) h.toolResult?.(name, parsed); },
        onFile: (files) => {
          for (const r of files) if (r.file_id && r.filename) fileNames.current.set(r.file_id, r.filename);
          patch({ artifacts: files });
        },
        onIds: ({ threadId, memoryId }) => { if (threadId) threadRef.current = threadId; if (memoryId) memoryRef.current = memoryId; },
        onTurn: (id) => { turnIdRef.current = id; },
        // The turn ended on a question: its options become buttons on the card (ChatPanel).
        onQuestion: (q) => patch({ question: q }),
        onCodeProgress: (cp) => patch({ progress: cp.stage === 'finished' ? undefined : { ...cp, at: Date.now() } }),
      });
      pendingFileIds.current = []; // attached to the thread server-side now
      // A question's answer text lists its options, for a client that draws no buttons. This one
      // draws them, so the card shows the question alone.
      const shown = res.question?.options.length ? res.question.question : res.answer;
      const html = res.error ? '' : renderMarkdown(shown || '_(no answer text)_', resolveUrl);
      patch({ html, markdown: res.error ? undefined : shown || undefined,
              text: res.error ? `⚠ ${res.error}` : undefined, artifacts: res.downloads, response: res.response, trace: [...trace], streaming: false, progress: undefined });
      // The stream ended with a result: each plugin does what it does with one (the map draws
      // the geometry in it, and the turn's .geojson files when the agent placed no layer).
      for (const h of parts) h.result?.(res);
    } catch (e: any) {
      const stopped = e?.name === 'AbortError';
      // An auth refusal is not a failed request and must not read like one: "Request failed:
      // Forbidden" tells someone nothing about what to do, and with the role gate starting at
      // contributor this is the message most accounts will actually see.
      const isAuth = !stopped && e instanceof AuthError;
      const text = stopped
        ? (mainPane ? '⏹ Stopped. Anything already on the map stays; ask me something else.'
                    : '⏹ Stopped. Ask me something else.')
        : isAuth ? authMessage(e) : `Request failed: ${e.message}`;
      // The auth refusal is the ONE message here that carries a link — "[Sign in](…)" — so it
      // goes through the markdown renderer. `patch({ text })` renders verbatim (ChatPanel puts
      // it in a bare <p>), which showed people the literal "[Sign in](https://…)" and left
      // nothing to click on the single message whose entire job is to be clicked.
      //
      // Only this branch. The others interpolate `e.message`, which is somebody else's string,
      // and that must not reach dangerouslySetInnerHTML — whereas the refusal text is ours,
      // from authMessage(), with the URL coming from the deployment's own /agent/ui-config.
      patch(isAuth
        ? { html: renderMarkdown(text, resolveUrl), streaming: false, progress: undefined }
        : { text, streaming: false, progress: undefined });
    } finally {
      // The turn ends when every plugin's part of it has (the map waits, with a bound, for its
      // layers to draw), so the snapshot this counter triggers includes them, and `busy` keeps
      // the composer from starting the next turn until then. Stop still works while this waits,
      // because abortRef is cleared only after it. History does too, and a conversation opened
      // during the wait is the one this snapshot saves (S9.10, not fixed).
      await Promise.all(parts.map((h) => Promise.resolve(h.settle?.()).catch(() => undefined)));
      setBusy(false); abortRef.current = null; turnIdRef.current = null; setTurnsEnded((n) => n + 1);
    }
    // runLive no longer calls snapshotSession, so it cannot hold a stale one. When it did,
    // `snapshotSession` was first missing from these deps, and that single omission was the
    // whole of "after I ask a question the wrong history shows up" — plus two things that
    // looked unrelated.
    //
    // This callback was memoised on the first render, when `tokenMode` was still false
    // (/agent/ui-config had not answered yet), so the `snapshotSession` it captured was the
    // one built in that render — and IT captured `tokenMode: false` and the matching
    // `refreshSessions`. Every turn therefore ended by: saving locally (fine), SKIPPING the
    // server PUT because its `tokenMode` said this deployment has no users, and then
    // refreshing the list through the local branch — which is why the history flipped to 30
    // browser-local rows the moment a question finished.
    //
    // The two consequences that did not look like this bug: conversations never reached the
    // server on their own, and the agent's own mid-turn memory was left snapshot-less, which
    // is where the orphan `conversation-sess-...` documents came from.
    //
    // Third instance of this exact class in this file (`refreshSessions`/`viewer`,
    // `restoreSession`/`tokenMode`, then this). The neighbouring long-lived reads use refs for
    // the same reason; anything read inside a callback that outlives a render either goes in
    // the deps or goes in a ref. Declaring it fixed every turn that STARTED after ui-config
    // answered; the effect that now takes the snapshot reads the callback of the render that
    // ends the turn, which also covers a turn already running when it answered.
  }, [asAgentConfig, resolveUrl, createMode]);

  // Offline mode is a plugin's (the map's deterministic mock). Without one, say so.
  const runLocal = useCallback(async (text: string) => {
    const offline = host.single('chat.offline');
    if (offline) return offline(text, host.shell());
    pushMsg({ role: 'user', text });
    pushMsg({ role: 'agent', text: 'The offline demo is not part of this page. Switch to the live agent (⚙ Connection).' });
  }, [pushMsg]);

  const runAgent = useCallback((text: string) => (mode === 'live' ? runLive(text) : runLocal(text)), [mode, runLive, runLocal]);

  // ---- REPLAY (dev and replay builds only): one recorded turn, through runLive unchanged ----
  // The recorded query is sent as if typed; the replay server answers with the recorded stream
  // and the captured layer files. When the turn has ended, the layers the page actually holds
  // are compared with the stream's map_layer events, and the strip says which did not draw.
  // `data-replay` on <html> is what the screenshot driver waits for.
  const [replayMeta, setReplayMeta] = useState<ReplayMeta | null>(null);
  const [replayError, setReplayError] = useState<string | null>(null);
  const [replayVerdict, setReplayVerdict] = useState<ReplayVerdict | null>(null);
  const replayStarted = useRef(false);
  // The ids of the stream's layers a plugin has drawn (Shell.reportDrawn).
  const [drawnIds, setDrawnIds] = useState<string[]>([]);
  useEffect(() => {
    if (!REPLAY_KEY) return;
    void fetch(`/agent/replay/meta?key=${encodeURIComponent(REPLAY_KEY)}`)
      .then(async (r) => {
        if (!r.ok) throw new Error(`no recording for "${REPLAY_KEY}" (HTTP ${r.status})`);
        setReplayMeta(await r.json());
      })
      .catch((e) => { setReplayError(String(e.message || e)); document.documentElement.dataset.replay = 'error'; });
  }, []);
  useEffect(() => {
    if (!replayMeta || replayStarted.current) return;
    replayStarted.current = true;
    void runLive(replayMeta.query || '(the query was not recorded)');
  }, [replayMeta, runLive]);
  useEffect(() => {
    if (!replayMeta || turnsEnded === 0) return;
    setReplayVerdict(layerVerdicts(replayMeta, new Set(drawnIds)));
    document.documentElement.dataset.replay = 'done';
  }, [replayMeta, turnsEnded, drawnIds]);

  const onUpload = useCallback(async (files: File[]) => {
    // Each plugin sees the files first (the map previews a GeoJSON at once, before the upload).
    const parts: UploadHooks[] = [];
    for (const see of host.list('upload')) { const h = await see(files, host.shell()); if (h) parts.push(h); }
    if (mode === 'live') {
      try {
        const recs: FileRecord[] = await uploadFiles(files, asAgentConfig(), threadRef.current);
        for (const r of recs) if (r.file_id && r.filename) fileNames.current.set(r.file_id, r.filename);
        pendingFileIds.current.push(...recs.map((r) => r.file_id));
        sessionFileIds.current.push(...recs.map((r) => r.file_id));
        for (const h of parts) h.uploaded?.(recs);
        pushMsg({ role: 'agent', text: `Uploaded ${recs.length} file(s) to the agent: ${recs.map((r) => r.filename).join(', ')}. They're attached to this conversation — ask me about them.` });
      } catch (e: any) { pushMsg({ role: 'agent', text: `Upload to agent failed: ${e.message}` }); }
    } else {
      pushMsg({ role: 'agent', text: parts.find((h) => h.offlineNote)?.offlineNote || `Loaded ${files.length} file(s).` });
    }
  }, [mode, asAgentConfig, pushMsg]);

  // The Demos tab: a case runs in a NEW conversation, so an earlier question's files and layers
  // cannot leak into it, with its data attached through the same upload path as a file the
  // visitor picked by hand. The map opens because every case ends on it.
  //
  // A user's example runs the same way: its files come from the agent (with this page's
  // credentials) instead of the static catalogue, and are uploaded into the new conversation
  // like any other file, so they land in the runner's own file store.
  const startDemo = useCallback(async (c: DemoCase | UserExample) => {
    // Fetched BEFORE the reset, so a file that cannot be read leaves the current conversation
    // as it was instead of an empty one that says the example started.
    const files = !c.files.length ? []
      : isUserExample(c) ? await loadUserExampleFiles(c, asAgentConfig()) : await loadDemoFiles(c);
    resetConversation();
    setMainOpen(true);
    pushMsg({ role: 'agent', text: c.blurb ? `${c.title}. ${c.blurb}` : `${c.title}.` });
    if (files.length) await onUpload(files);
  }, [resetConversation, pushMsg, onUpload, asAgentConfig]);

  // The shell as plugins see it. The actions are stable; the object is rebuilt when something a
  // plugin can read changes, and handed to the host so a stream handler reads the same one.
  const openMain = useCallback(() => setMainOpen(true), []);
  const closeMain = useCallback(() => setMainOpen(false), []);
  const toggleMain = useCallback(() => setMainOpen((v) => !v), []);
  const isResizing = useCallback(() => resizingRef.current, []);
  const setPref = useCallback((key: string, value: unknown) => setPrefs((p) => ({ ...p, [key]: value })), []);
  const reportDrawn = useCallback((ids: string[]) => setDrawnIds(ids), []);
  const shell: Shell = useMemo(() => ({
    busy, mode, live: mode === 'live', demoMode, tokenMode, tab, mainOpen,
    replay: REPLAY_KEY ? { meta: replayMeta, turnsEnded } : null,
    openMain, closeMain, toggleMain, isResizing,
    push: pushMsg, setBusy,
    agentConfig: asAgentConfig, resolveUrl,
    pref: <T,>(key: string, fallback: T): T => (key in prefs ? (prefs[key] as T) : fallback),
    setPref, reportDrawn,
  }), [busy, mode, demoMode, tokenMode, tab, mainOpen, replayMeta, turnsEnded, prefs,
       openMain, closeMain, toggleMain, isResizing, pushMsg, asAgentConfig, resolveUrl, setPref, reportDrawn]);
  host.publish(shell);
  // Only a pane that exists can be open: without a plugin in `main` the page stays a chat page.
  const mapVisible = mainOpen && !!mainPane;

  return (
    <ShellProvider shell={shell}>
    <SlotList name="app.effects" />
    <div className={`app ${mapVisible ? 'map-on' : 'chat-only'}${resizing ? ' resizing' : ''}${REPLAY_KEY ? ' replay-capture' : ''}`}>
      {REPLAY_KEY && <ReplayStrip meta={replayMeta} verdict={replayVerdict} error={replayError} />}
      <TopNav demoMode={demoMode || tokenMode} me={tokenMode ? me : null}
        onToggleSettings={() => setShowSettings((s) => !s)}
        onToggleHistory={() => { setShowHistory((v) => !v); void refreshSessions(); }}
        sessionCount={sessions.length}
        tab={tab}
        onSetTab={(t) => { setTab(t); if (t !== 'chat') setDemoOpen(true); }} />
      {showHistory && (
        <div className="history" role="dialog" aria-label="Past conversations">
          <div className="history-head">
            <strong>Past conversations</strong>
            <button className="hbtn" onClick={startNewSession}>New conversation</button>
            <button className="hbtn" onClick={() => setShowHistory(false)}>Close</button>
          </div>
          {/* Where they are kept is DIFFERENT in token mode, and the account badge two inches
              away already promises that conversations follow the account to another browser.
              The old line said the opposite of that, to the same person, on the same screen. */}
          {!sessions.length && (
            <p className="hempty">
              No saved conversations yet.{' '}
              {tokenMode
                ? 'They will be saved to your I-GUIDE account and follow you to another browser.'
                : 'They are kept in this browser only.'}
            </p>
          )}
          <ul className="hlist">
            {sessions.map((s2) => (
              <li key={s2.id} className={isOpenConversation(s2.id) ? 'hrow current' : 'hrow'}>
                <button className="hopen" onClick={() => void restoreSession(s2.id)} title="Open and continue">
                  <span className="htitle">{s2.title}</span>
                  <span className="hmeta">
                    {new Date(s2.updatedAt).toLocaleString()} · {s2.messageCount} messages
                    {s2.layerCount ? ` · ${s2.layerCount} layers` : ''}
                    {s2.fileCount ? ` · ${s2.fileCount} files` : ''}
                  </span>
                </button>
                {confirmDelete === s2.id ? (
                  <span className="hconfirm" role="group" aria-label="Confirm delete">
                    <span>{tokenMode ? 'Delete from your account?' : 'Delete from this browser?'}</span>
                    <button className="hbtn hdanger" onClick={() => void removeConversation(s2.id)}>Delete</button>
                    <button className="hbtn" onClick={() => setConfirmDelete(null)}>Cancel</button>
                  </span>
                ) : deletingId === s2.id ? (
                  <span className="hmeta">Deleting…</span>
                ) : (
                  // A turn still running here ends with a save that would recreate it.
                  <button className="hdel" aria-label={`Delete "${s2.title}"`}
                    disabled={busy && isOpenConversation(s2.id)}
                    title={busy && isOpenConversation(s2.id)
                      ? 'Wait for the answer to finish before deleting this conversation'
                      : 'Delete this conversation'}
                    onClick={() => { setDeleteError(null); setConfirmDelete(s2.id); }}>×</button>
                )}
                {deleteError?.id === s2.id && (
                  <p className="herr" role="alert">{deleteError.text}</p>
                )}
              </li>
            ))}
          </ul>
        </div>
      )}
      <div className="workspace" style={{ '--chat-w': `${chatW}px` } as CSSProperties}>
        {/* The Demos tab's steps live in their own column on the LEFT, not above the composer:
            there they took half the chat column and crowded the answers they produce. */}
        {tab === 'demos' && (
          <aside className={`demoside${demoOpen ? '' : ' closed'}`} aria-label="Workflows">
            {/* Hidden, not unmounted, when folded: the open case and the steps already asked
                are the panel's own state, and folding must not throw them away. */}
            <div hidden={!demoOpen}>
              <DemoPanel busy={busy} live={mode === 'live'} cfg={asAgentConfig()} identity={exampleIdentity}
                shareToken={shareToken}
                onShareHandled={() => {
                  setShareToken(null);
                  try { history.replaceState(history.state, '', withoutShareToken()); } catch { /* */ }
                }}
                onStart={async (c) => { await startDemo(c); foldIfNarrow(); }}
                onRun={(t) => { setDemoSeed((s) => ({ text: t, n: (s?.n ?? 0) + 1, send: true })); foldIfNarrow(); }}
                onStage={(t) => { setDemoSeed((s) => ({ text: t, n: (s?.n ?? 0) + 1, send: false })); foldIfNarrow(); }}
                onHide={() => setDemoOpen(false)} />
            </div>
            {!demoOpen && (
              <button type="button" className="demorail" onClick={() => setDemoOpen(true)}
                      title="Show the workflows" aria-label="Show the workflows">
                <span>Workflows</span>
              </button>
            )}
          </aside>
        )}
        {/* The Tools tab's list sits in the same left column the Workflows tab uses, for the
            same reason: the conversation keeps its room, and carries across the tabs. */}
        {tab === 'plugins' && (
          <aside className={`demoside${demoOpen ? '' : ' closed'}`} aria-label="Tools">
            <div hidden={!demoOpen}>
              <PluginPanel list={plugins ?? null} loading={plugins === undefined && mode === 'live'}
                openPanelId={openPanel?.id ?? null}
                onTogglePanel={(row) => {
                  const opening = openPanel?.id !== row.id && !!row.panel;
                  setOpenPanel(opening ? { id: row.id, panel: row.panel! } : null);
                  if (!opening || !row.panel?.widget) return;
                  // A widget says what opening it needs (rs-embed's operations open the map).
                  host.keyed('panel.widgets', row.panel.widget)?.onOpen?.(shell);
                  foldIfNarrow();
                }}
                onPrompt={(t) => setDemoSeed((s) => ({ text: t, n: (s?.n ?? 0) + 1, send: false }))}
                onRefresh={refreshPlugins}
                onHide={() => setDemoOpen(false)}
                cfg={cfg} live={mode === 'live'} skillToken={skillToken}
                onSkillTokenUsed={() => {
                  setSkillToken(null);
                  try { history.replaceState(history.state, '', withoutSkillToken()); } catch { /* */ }
                }} />
            </div>
            {!demoOpen && (
              <button type="button" className="demorail" onClick={() => setDemoOpen(true)}
                      title="Show the tools" aria-label="Show the tools">
                <span>Tools</span>
              </button>
            )}
          </aside>
        )}
        {/* MOUNT the main pane only while it is shown. Hiding a map with display:none left it
            mounted at ~40x30 and MapLibre never fired `load`. */}
        {mapVisible && mainPane && <mainPane.Component />}
        {/* Only while there are two panes to divide. In chat-only the chat is a centred reading
            column, and a handle beside it is dead chrome that would also shift the `margin:0 auto`
            centring by half its width. */}
        {mapVisible && (
          <Splitter
            chatMin={CHAT_W_MIN} mapMin={MAP_W_MIN} defaultWidth={CHAT_W_DEFAULT}
            onResizeStart={() => { resizingRef.current = true; setResizing(true); }}
            onResizeEnd={(px) => {
              resizingRef.current = false;
              setResizing(false);
              setChatW(px);
              // Once the browser has laid the new width out, the pane settles (the map resizes
              // and re-frames once; the per-frame refit was suppressed during the drag).
              requestAnimationFrame(() => mainPane?.onResizeEnd?.());
            }}
          />
        )}
        <ChatPanel
          messages={messages} busy={busy} tab={tab}
          createMode={createMode} onToggleCreate={() => setCreateMode((v) => !v)}
          models={models}
          widget={tab === 'plugins' ? openPanel?.panel.widget ?? null : null}
          declaredPanel={tab === 'plugins' && openPanel?.panel.slot === 'composer' && openPanel.panel.elements
            ? openPanel.panel : null}
          mode={mode} cfg={cfg} showSettings={showSettings && !demoMode && !tokenMode} resolveUrl={resolveUrl}
          onSend={runAgent}
        onStop={stopTurn}
          onUpload={onUpload}
          onSetMode={setMode} onSetCfg={setCfg}
          seed={demoSeed}
        />
      </div>
    </div>
    </ShellProvider>
  );
}

function short(v: any): string { try { const s = typeof v === 'string' ? v : JSON.stringify(v); return s.length > 80 ? s.slice(0, 80) + '…' : s; } catch { return ''; } }
