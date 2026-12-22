import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import type { CSSProperties } from 'react';
import { planEdit } from './rewind';
import { ChatPanel, isImageFile, type Attaching, type ChatMessage, type EditRequest, type Mode, type AgentCfg } from './components/ChatPanel';
import { TopNav } from './components/TopNav';
import { ChatsSection } from './components/ChatsSection';
import { SegmentedControl } from './components/SegmentedControl';
import { isPlatformVariant } from './uiVariant';
import { Splitter } from './components/Splitter';
import {
  streamChat, cancelTurn, uploadFiles, absoluteUrl, newThreadId, fetchModels, fetchUiConfig, fetchAgentFile,
  type AgentConfig, type FileRecord, type ModelCatalogue,
  type TraceLine } from './agentClient';
import { host } from './shell/host';
import { MainPanes } from './shell/MainPanes';
import { closeTab, openTab, showChat as chatBeside, type Tabs, baseKey } from './shell/tabs';
import { ShellProvider, SlotList } from './shell/ShellContext';
import type { Shell, ShellFile, TurnCtx, TurnHooks, TurnRequest, UploadHooks } from './shell/plugin';
import { AuthError, authMessage } from './auth';
import { fetchWhoAmI, listConversations, putConversation, getConversation, deleteConversation,
  type WhoAmI } from './agentClient';
import { renderMarkdown } from './markdown';
import { describeRun, runPanelTool } from './panelRun';
import { describeToolCall } from './toolPhrases';
import { unavailableChoice } from './modelChoice';
import { REPLAY_KEY, ReplayStrip, type ReplayVerdict } from './components/ReplayStrip';
import { layerVerdicts, type ReplayMeta } from './replay';
import { TryStrip } from './components/TryStrip';
import { TRY_RUN } from './tryRun';
import {
  deleteLocalCopies, deleteSession, listSessions, loadSession, newSessionId, rerenderMessages, saveSession, titleFor, withoutPageNotices,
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
// The left panel's width at 1,180 px and below (styles.css, .sidepanel), and the narrowest window
// in which it, the pane, the seam and the chat fit side by side: 270 + 360 + 8 + 380 = 1,018.
// Below that, with the pane open, the panel is a drawer (stage 147). With the pane closed the
// chat needs no floor beside it, and the panel is a drawer at 760 px and below, as before.
const PANEL_W_NARROW = 270;
const SPLIT_W = 8;
const THREE_COLUMNS = PANEL_W_NARROW + MAP_W_MIN + SPLIT_W + CHAT_W_MIN;
const DRAWER_ALWAYS = '(max-width: 760px)';
const DRAWER_WITH_PANE = `(max-width: ${THREE_COLUMNS - 1}px)`;
const matches = (q: string) => typeof window !== 'undefined' && !!window.matchMedia?.(q).matches;

// The first thing anyone reads, and it has to be actionable by the person reading it. It names
// nothing that DEMO_MODE hides (the settings gear), so the same text serves both modes.
// The page's first message. A plugin whose pane the page opens with has more to say (the map:
// how it opens, how to select an area), so that entry carries its own.
const GREETING_CHAT = "Explore spatial data and analysis with I-GUIDE AI by asking questions.";
const firstMain = () => host.slots.entries('main')[0];
const greeting = () => (firstMain()?.item as { greeting?: string } | undefined)?.greeting ?? GREETING_CHAT;

// The left panel's own section (stage 146): History, moved. The sections after it are the `tabs`
// slot's entries, a plugin's each.
const CHATS = 'chats';
// Named by its visible label: a control's accessible name must contain what it shows (WCAG 2.5.3),
// so "Conversations" is the tooltip only (maintainer, 2026-12-01).
const CHATS_SEGMENT = { id: CHATS, label: 'Chats', title: 'Conversations' };

// Whether the left panel is shown on a first visit: on a wide window, yes; on one where it would
// be a drawer over the chat, no. The platform build's header has no panel toggle (its History
// button opens the panel on Chats), so it starts as it always looked, with no column.
// A change being tried in its run's pane (stage 347) has a page's width less the conversation beside it.
const panelShownByDefault = () => !isPlatformVariant && !matches(DRAWER_ALWAYS) && !(TRY_RUN && window.parent !== window);

// Everything in the saved record that is not the shell's own is a plugin's setting (the map's
// `spatial`), kept under the key it always had so a returning visitor's choice still holds.
interface Saved { mode: Mode; cfg: AgentCfg; chatW: number; panelOpen: boolean | null; panelSection: string | null;
                  prefs: Record<string, unknown> }
function loadCfg(): Saved {
  try {
    const raw = localStorage.getItem('iguide-map-ui');
    if (raw) {
      const { mode, cfg, chatW, panelOpen, panelSection, ...prefs } = JSON.parse(raw);
      return { mode: TRY_RUN ? 'live' : mode || 'live', cfg: { ...DEFAULT_CFG, ...cfg }, chatW: readChatW(chatW),
               panelOpen: typeof panelOpen === 'boolean' ? panelOpen : null,
               panelSection: typeof panelSection === 'string' ? panelSection : null, prefs };
    }
  } catch { /* */ }
  return { mode: 'live', cfg: DEFAULT_CFG, chatW: CHAT_W_DEFAULT, panelOpen: null, panelSection: null, prefs: {} };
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
  const [mainShown, setMainShown] = useState(false);
  // Which entry of the `main` slot the pane shows: the first one (the map) until a plugin opens
  // another (a view).
  const [mainKey, setMainKey] = useState<string | null>(() => firstMain()?.key ?? null);
  // The panels open in the pane, as tabs, in the order they were opened (stage 209). Each stays
  // mounted while its tab is open, so switching tabs keeps a panel's state: the map's camera, a
  // notebook, a run being followed.
  const [openKeys, setOpenKeys] = useState<string[]>([]);
  const mainOpen = mainShown && openKeys.length > 0;
  const mainPane = host.keyed('main', mainKey && baseKey(mainKey));
  // The left panel (stage 146): Chats, then a section per entry of the `tabs` slot, switched by
  // one control, and hidden or shown from the top bar's toggle. Which section is open and whether
  // the panel is shown are kept with the page's settings, so a reload does not reopen what the
  // user closed. A section whose share link is in the page's address opens the panel on it.
  const [atLoad] = useState(() =>
    host.slots.entries('tabs').find((e) => (e.item as { opensAtLoad?(): boolean }).opensAtLoad?.())?.key ?? null);
  const [tab, setTabState] = useState<string>(() => atLoad
    ?? (init.panelSection && host.keyed('tabs', init.panelSection) ? init.panelSection : CHATS));
  // A replay shows the panel as a first visit would, whatever this browser saved.
  const [panelOpen, setPanelOpen] = useState<boolean>(() =>
    !!atLoad || (REPLAY_KEY || TRY_RUN ? panelShownByDefault() : init.panelOpen ?? panelShownByDefault()));
  // Where three columns do not fit, the panel is a drawer over the pane and the chat (stage 147),
  // with its own open state: closed until asked for, and never saved, so a drawer opened on a
  // phone does not come back docked over a desktop's map, and narrowing a window does not throw a
  // drawer over what was being read. Which of the two applies is decided below, from the window
  // and whether the pane is open.
  const [drawerOpen, setDrawerOpen] = useState<boolean>(() => !!atLoad && matches(DRAWER_ALWAYS));
  const [narrow, setNarrow] = useState(() => ({ always: matches(DRAWER_ALWAYS), withPane: matches(DRAWER_WITH_PANE) }));
  useEffect(() => {
    if (typeof window === 'undefined' || !window.matchMedia) return;
    const qs = [window.matchMedia(DRAWER_ALWAYS), window.matchMedia(DRAWER_WITH_PANE)];
    const on = () => setNarrow({ always: qs[0].matches, withPane: qs[1].matches });
    for (const q of qs) q.addEventListener?.('change', on);
    return () => { for (const q of qs) q.removeEventListener?.('change', on); };
  }, []);
  // Read by callbacks that outlive a render; set where the decision is made, below.
  const drawerRef = useRef(false);
  const showPanel = useCallback((on: boolean) => (drawerRef.current ? setDrawerOpen(on) : setPanelOpen(on)), []);
  const setTab = useCallback((id: string) => {
    setTabState(id === CHATS || host.keyed('tabs', id) ? id : CHATS);
    showPanel(true);
  }, [showPanel]);
  // A demo step on its way to the composer (see ChatPanel's `seed`).
  const [demoSeed, setDemoSeed] = useState<{ text: string; n: number; send: boolean } | null>(null);
  // As a drawer the panel covers the chat, so it closes once a conversation is opened, a case
  // starts or a step is asked: the answer is what you came to see. A docked panel stays.
  const foldIfNarrow = useCallback(() => setDrawerOpen(false), []);
  const [showSettings, setShowSettings] = useState(false);
  // Which models this agent will accept. Fetched once so the picker offers what is actually
  // served rather than a hardcoded list that drifts; null just means "agent default only".
  const [models, setModels] = useState<ModelCatalogue | null>(null);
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
  // The panel's state rides along the same way. A replay leaves what this browser saved as it was.
  const panelSaved = REPLAY_KEY ? { panelOpen: init.panelOpen, panelSection: init.panelSection }
    : { panelOpen, panelSection: tab };
  // A page that tries a change (stage 345) saves nothing: it shares this browser with the real one.
  useEffect(() => { try { if (!TRY_RUN) localStorage.setItem('iguide-map-ui', JSON.stringify({ ...prefs, mode, cfg, chatW, ...panelSaved })); } catch { /* */ } },
    [mode, cfg, prefs, chatW, panelSaved.panelOpen, panelSaved.panelSection]);

  // A replay sends its one turn to the replay server, whatever endpoint and key the settings
  // hold. Overridden here rather than set, so a developer's saved settings are never rewritten.
  const asAgentConfig = useCallback((): AgentConfig => (REPLAY_KEY
    ? { ...cfg, apiKey: '', uploadEndpoint: '/agent/files/upload',
        endpoint: `/agent/chat/stream?replay=${encodeURIComponent(REPLAY_KEY)}` }
    : TRY_RUN ? { ...cfg, endpoint: absoluteUrl('/agent/chat/stream', cfg),
                  uploadEndpoint: absoluteUrl('/agent/files/upload', cfg) }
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
  const [exampleIdentity, setExampleIdentity] = useState<Shell['signIn']>('unknown');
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
    if (TRY_RUN) return;              // the admin's own conversations are not the changed agent's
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
      // A notice is about the page, not the conversation: not saved, not counted.
      messages: msgs.filter((m) => !m.notice),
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
    if (REPLAY_KEY || TRY_RUN) return;   // a replayed recording is nobody's conversation, and a try is not kept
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
      foldIfNarrow();
      return;
    }
    foldIfNarrow();
    host.shell().showChat();
    // Identity first: the next turn must continue the SAME agent conversation, and must
    // re-attach the files or the analysis tools will not even load.
    sessionIdRef.current = rec.id;
    threadRef.current = rec.threadId;
    memoryRef.current = rec.memoryId ?? null;
    sessionFileIds.current = [...(rec.fileIds || [])];
    pendingFileIds.current = [...(rec.fileIds || [])];
    setMessages(rerenderMessages(withoutPageNotices(rec.messages || []), resolveUrl));
    // Each plugin brings back its part (the map re-fetches the layers). The transcript and the
    // map show what came back, so the page says nothing more unless a part could not come back
    // (stage 183.1). The "Continuing … — N messages, N layers restored" line it used to add was
    // saved with the conversation, one more on every reopen, and counted as a message.
    const missing: string[] = [];
    for (const part of host.list('session')) missing.push(...await part.restore(rec, host.shell()));
    if (missing.length) {
      pushMsg({ role: 'agent', notice: true, text: `Not everything in this conversation could be brought back: ${missing.join(', ')}.` });
    }
  }, [resolveUrl, pushMsg, tokenMode, asAgentConfig, foldIfNarrow]);

  const resetConversation = useCallback(() => {
    sessionIdRef.current = newSessionId();
    threadRef.current = newThreadId();
    memoryRef.current = null;
    sessionFileIds.current = [];
    pendingFileIds.current = [];
    for (const part of host.list('session')) part.reset(host.shell());
    setMainShown(false);
    setOpenKeys([]);
    setMessages([{ role: 'agent', text: "New conversation. Ask me anything." }]);
  }, []);

  const startNewSession = useCallback(() => {
    resetConversation();
    foldIfNarrow();
  }, [resetConversation, foldIfNarrow]);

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
  // Opening the Chats section asks again, as opening the History overlay did: another tab of the
  // page, or another browser in token mode, may have saved a conversation since.
  useEffect(() => { if ((panelOpen || drawerOpen) && tab === CHATS) void refreshSessions(); }, [panelOpen, drawerOpen, tab, refreshSessions]);

  // Files attached in the composer are uploaded when their message is sent, not when they are
  // picked, so one attached by mistake can be removed first (user, 2026-12-03). Same endpoint and
  // same `fileIds` on the turn as before; only the moment moved. Each plugin still sees the files
  // first (the map previews a GeoJSON), now at send.
  const uploadForTurn = useCallback(async (files: File[]): Promise<FileRecord[]> => {
    const parts: UploadHooks[] = [];
    for (const see of host.list('upload')) { const h = await see(files, host.shell()); if (h) parts.push(h); }
    const recs: FileRecord[] = await uploadFiles(files, asAgentConfig(), threadRef.current);
    for (const r of recs) if (r.file_id && r.filename) fileNames.current.set(r.file_id, r.filename);
    pendingFileIds.current.push(...recs.map((r) => r.file_id));
    sessionFileIds.current.push(...recs.map((r) => r.file_id));
    for (const h of parts) h.uploaded?.(recs);
    return recs;
  }, [asAgentConfig]);

  // A saved conversation's image thumbnail: the tab's blob URL is gone after a reload, so the
  // file is fetched from the agent with the page's credentials (an <img> cannot send the key).
  const loadFile = useCallback(async (url: string): Promise<string> => {
    const r = await fetchAgentFile(absoluteUrl(url, asAgentConfig()), asAgentConfig());
    if (!r.ok) throw new Error(`HTTP ${r.status}`);
    return URL.createObjectURL(await r.blob());
  }, [asAgentConfig]);

  // ---- LIVE: drive the real agent over SSE, updating the map from events ----
  const runLive = useCallback(async (text: string, att?: Attaching[], edit?: EditRequest): Promise<boolean | void> => {
    let agentIdx = -1;
    const fresh = (att || []).map((a) => ({ name: a.file.name, size: a.file.size,
                                            image: isImageFile(a.file), preview: a.preview }));
    // An edited message keeps the files of the original the user left in (stage 183).
    const attachments = [...(edit?.keep || []), ...fresh];
    const userMsg: ChatMessage = attachments.length ? { role: 'user', text, attachments } : { role: 'user', text };
    // Editing an earlier message: the turns from it on are dropped here and on the server
    // (`rewindTo`, the number of turns kept), and their files leave the conversation unless kept.
    const before = messagesRef.current;
    let rewindTo: number | undefined;
    if (edit) {
      const plan = planEdit(before, edit.index, edit.keep, sessionFileIds.current, pendingFileIds.current);
      rewindTo = plan.rewindTo;
      sessionFileIds.current = plan.sessionFileIds;
      pendingFileIds.current = plan.pendingFileIds;
      for (const part of host.list('session')) part.rewind?.(plan.dropped, plan.kept, edit.keep, host.shell());
    }
    setMessages((prev) => {
      const base = [...(edit ? prev.slice(0, edit.index) : prev), userMsg];
      agentIdx = base.length;
      return [...base, { role: 'agent', streaming: true, trace: [] }];
    });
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
      if (att && att.length) {
        addTrace({ text: `Uploading ${att.length} file${att.length === 1 ? '' : 's'}…`, kind: 'node' });
        let recs: FileRecord[];
        try {
          recs = await uploadForTurn(att.map((a) => a.file));
        } catch (e: any) {
          patch({ text: `⚠ The upload failed: ${e?.message || e}. Nothing was sent; your message and files are back in the box.`,
                  streaming: false, trace: [...trace] });
          return false;
        }
        // The user message learns its files' ids, so a reopened conversation can fetch the
        // thumbnails and the Files list can name them.
        const used = new Set<number>();
        const recFor = (name: string, k: number) => {
          let j = recs.findIndex((r, i) => !used.has(i) && r.filename === name);
          if (j < 0 && k < recs.length && !used.has(k)) j = k;
          if (j >= 0) used.add(j);
          return j >= 0 ? recs[j] : undefined;
        };
        const done = [...(edit?.keep || []), ...fresh.map((a, k) => {
          const r = recFor(a.name, k);
          return r ? { ...a, file_id: r.file_id, download_url: r.download_url } : a;
        })];
        setMessages((prev) => {
          const i = agentIdx - 1;
          if (i < 0 || !prev[i] || prev[i].role !== 'user') return prev;
          const n = prev.slice(); n[i] = { ...n[i], attachments: done }; return n;
        });
      }
      const res = await streamChat(text + regionHint, {
        signal: ctl.signal,
        threadId: threadRef.current, memoryId: memoryRef.current,
        fileIds: pendingFileIds.current, agentDev: true,
        ...req.opts,
        extra: rewindTo === undefined ? req.extra : { ...req.extra, rewindTo },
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
        onToolCall: (name, args, phrase) => {
          // What the call does, in words: the server's, from the plugin that binds the tool
          // (stage 322), else the page's own table (toolPhrases) for an older server. The raw
          // call stays on the row for debug mode.
          addTrace({ text: phrase || describeToolCall(name, args, (id) => fileNames.current.get(id)),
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
      if (edit && res.errorReason === 'rewind_refused') {
        // Refused before it ran (a rewind the server could not do): the conversation is as it
        // was, so the transcript goes back too, and the edit back into the composer.
        setMessages([...before, { role: 'agent', notice: true, text: `⚠ The message was not edited: ${res.error}` }]);
        return false;
      }
      // A question's answer text lists its options, for a client that draws no buttons. This one
      // draws them, so the card shows the question alone.
      const shown = res.question?.options.length ? res.question.question : res.answer;
      const html = res.error ? '' : renderMarkdown(shown || 'The reply ended before an answer arrived. Ask it again.', resolveUrl);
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
        ? `⏹ Stopped. ${(firstMain()?.item as { stoppedNote?: string } | undefined)?.stoppedNote ?? 'Ask me something else.'}`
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
  }, [asAgentConfig, resolveUrl, uploadForTurn]);

  // Offline mode is a plugin's (the map's deterministic mock). Without one, say so.
  const runLocal = useCallback(async (text: string) => {
    const offline = host.single('chat.offline');
    if (offline) return offline(text, host.shell());
    pushMsg({ role: 'user', text });
    pushMsg({ role: 'agent', text: 'The offline demo is not part of this page. Switch to the live agent (⚙ Connection).' });
  }, [pushMsg]);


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

  const onUpload = useCallback(async (files: File[]): Promise<FileRecord[]> => {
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
        return recs;
      } catch (e: any) { pushMsg({ role: 'agent', text: `Upload to agent failed: ${e.message}` }); }
    } else {
      pushMsg({ role: 'agent', text: parts.find((h) => h.offlineNote)?.offlineNote || `Loaded ${files.length} file(s).` });
    }
    return [];
  }, [mode, asAgentConfig, pushMsg]);

  // A message and the files waiting in the composer. Offline, the files go to the plugins the way
  // a picked file always did, then the message.
  const runAgent = useCallback(async (text: string, att?: Attaching[], edit?: EditRequest): Promise<boolean | void> => {
    if (mode === 'live') return runLive(text, att, edit);
    if (att && att.length) await onUpload(att.map((a) => a.file));
    return runLocal(text);
  }, [mode, runLive, runLocal, onUpload]);

  // The shell as plugins see it. The actions are stable; the object is rebuilt when something a
  // plugin can read changes, and handed to the host so a stream handler reads the same one.
  const mainRef = useRef({ open: mainOpen, key: mainKey, keys: openKeys, shown: mainShown });
  mainRef.current = { open: mainOpen, key: mainKey, keys: openKeys, shown: mainShown };
  // Read through the ref: the actions below are memoized once and must see the current tabs.
  const tabsNow = (): Tabs => ({ keys: mainRef.current.keys, front: mainRef.current.key, shown: mainRef.current.shown });
  // The ref is written here too, not only on the next render: two opens in one tick (a turn's
  // events arrive together: a notebook read, its edit, a map layer) must each see the one before,
  // or the last call wins and the others' tabs are lost (stage 212, found by the replayed turn).
  const apply = (t: Tabs) => {
    mainRef.current = { ...mainRef.current, keys: t.keys, key: t.front, shown: t.shown,
                        open: t.shown && t.keys.length > 0 };
    setOpenKeys(t.keys); setMainKey(t.front); setMainShown(t.shown);
  };
  const openMain = useCallback((key?: string, opts?: { background?: boolean }) => {
    const now = mainRef.current;
    // A key that names no entry opens nothing: "open the map" on a page without one is a no-op.
    const want = key ?? (now.keys.includes(now.key ?? '') ? now.key : now.keys[0] ?? now.key);
    if (!want || !host.keyed('main', baseKey(want))) return;
    apply(openTab(tabsNow(), want, opts?.background));
  }, []);
  // Close one tab (the one in front unless named); the pane closes with its last one.
  const closeMain = useCallback((key?: string) => {
    const gone = key ?? mainRef.current.key;
    if (gone) apply(closeTab(tabsNow(), gone));
  }, []);
  // Hide the pane, keeping its tabs, for the chat to take the width.
  const hideMain = useCallback(() => { mainRef.current = { ...mainRef.current, shown: false, open: false }; setMainShown(false); }, []);
  const showChat = useCallback(() => apply(chatBeside(tabsNow(), (k) => !!host.keyed('main', baseKey(k))?.alone)), []);
  const toggleMain = useCallback((key?: string) => {
    const now = mainRef.current;
    const want = key && host.keyed('main', baseKey(key)) ? key : now.key;
    if (now.open && now.key === want) { closeMain(want ?? undefined); return; }
    openMain(want ?? undefined);
  }, [closeMain, openMain]);
  // A panel brought to the front is told, so one that was laid out while hidden (the map, when the
  // seam moved behind another tab) can measure itself again.
  const shownPane = mainOpen ? mainKey : null;
  useEffect(() => {
    if (shownPane) requestAnimationFrame(() => host.keyed('main', baseKey(shownPane))?.onShown?.());
  }, [shownPane]);
  // This conversation's files: what was attached, and what its turns produced. Not every file
  // this browser has seen: a plugin's view is told about the conversation it is opened in.
  const files = useCallback((): ShellFile[] => {
    const seen = new Map<string, ShellFile>();
    for (const id of sessionFileIds.current) {
      const name = fileNames.current.get(id) || id;
      seen.set(id, { id, name, kind: 'upload' });
    }
    for (const m of messagesRef.current) {
      for (const f of m.artifacts || []) {
        if (f.file_id && !seen.has(f.file_id)) seen.set(f.file_id, { id: f.file_id, name: f.filename || f.file_id, kind: f.kind || 'output' });
      }
    }
    return [...seen.values()];
  }, []);
  const readFile = useCallback(async (id: string, maxBytes: number) => {
    const known = files().find((f) => f.id === id);
    if (!known) throw new Error('that file is not one of this conversation\'s');
    const res = await fetchAgentFile(resolveUrl(`/agent/files/${encodeURIComponent(id)}/download`), asAgentConfig());
    if (!res.ok) throw new Error(`the file could not be read (HTTP ${res.status})`);
    const blob = await res.blob();
    if (blob.size > maxBytes) throw new Error(`the file is ${(blob.size / 1024 / 1024).toFixed(1)} MB; at most ${maxBytes / 1024 / 1024} MB can be opened`);
    const text = await blob.text();
    if (text.includes('\u0000')) throw new Error('that file is not text');
    return { name: known.name, text };
  }, [files, resolveUrl, asAgentConfig]);
  // A panel button that runs a tool (stage 187). Not a turn: no user message (an edit counts user
  // messages to line up with the server's turns), no model. Its stream events go to the plugins'
  // turn handlers, as a turn's would, so the map draws the layer it delivers and the line that
  // reports it carries the map's own record of what was added.
  const runTool = useCallback(async (pluginId: string, tool: string, args: Record<string, unknown>, label: string) => {
    let idx = -1;
    setMessages((prev) => { idx = prev.length; return [...prev, { role: 'agent', streaming: true, trace: [] }]; });
    const patch = (up: Partial<ChatMessage>) => setMessages((prev) => {
      if (idx < 0 || idx >= prev.length) return prev;
      const n = prev.slice(); n[idx] = { ...n[idx], ...up }; return n;
    });
    const trace: TraceLine[] = [];
    const ctl = new AbortController();
    showChat();
    const turn: TurnCtx = { text: label, signal: ctl.signal, patch, shell: host.shell(),
                            addTrace: (t) => { trace.push(t); patch({ trace: [...trace] }); } };
    const parts: TurnHooks[] = [];
    for (const make of host.list('turn')) { const h = make(turn); if (h) parts.push(h); }
    setBusy(true);
    try {
      let res = await runPanelTool(asAgentConfig(), pluginId, { tool, args, threadId: threadRef.current });
      if (res.status === 'ask' && window.confirm(res.question)) {
        res = await runPanelTool(asAgentConfig(), pluginId, { tool, args, threadId: threadRef.current, approve: true });
      }
      let drawn = 0;
      if (res.status === 'ran') {
        for (const ev of res.events) {
          const h = parts.find((p) => p.events?.[ev.event]);
          if (h) { h.events![ev.event](ev.data); if (ev.event === 'map_layer') drawn += 1; }
        }
        for (const h of parts) await h.settle?.();
      }
      patch({ text: describeRun(label, res, drawn), streaming: false });
      return res;
    } catch (e: any) {
      patch({ text: `⚠ ${label}: ${e?.message || e}`, streaming: false });
      return null;
    } finally {
      setBusy(false); setTurnsEnded((n) => n + 1);
    }
  }, [asAgentConfig, showChat]);
  const isResizing = useCallback(() => resizingRef.current, []);
  const setPref = useCallback((key: string, value: unknown) => setPrefs((p) => ({ ...p, [key]: value })), []);
  const reportDrawn = useCallback((ids: string[]) => setDrawnIds(ids), []);
  const hideSidebar = useCallback(() => showPanel(false), [showPanel]);
  const ask = useCallback((text: string, send: boolean) => {
    showChat();
    setDemoSeed((s) => ({ text, n: (s?.n ?? 0) + 1, send }));
  }, [showChat]);
  const shell: Shell = useMemo(() => ({
    busy, mode, live: mode === 'live', demoMode, tokenMode, tab, mainOpen, mainKey, openMains: openKeys,
    signIn: exampleIdentity, cfg, files, readFile,
    setTab, hideSidebar, foldSidebarIfNarrow: foldIfNarrow, ask,
    newConversation: resetConversation, upload: onUpload,
    replay: REPLAY_KEY ? { meta: replayMeta, turnsEnded } : null,
    openMain, closeMain, hideMain, showChat, toggleMain, isResizing,
    push: pushMsg, setBusy, runTool, threadId: () => threadRef.current,
    agentConfig: asAgentConfig, resolveUrl,
    pref: <T,>(key: string, fallback: T): T => (key in prefs ? (prefs[key] as T) : fallback),
    setPref, reportDrawn,
  }), [busy, mode, demoMode, tokenMode, tab, mainOpen, mainKey, openKeys, files, readFile, replayMeta, turnsEnded, prefs,
       exampleIdentity, cfg, setTab, hideSidebar, foldIfNarrow, ask, resetConversation, onUpload,
       openMain, closeMain, hideMain, showChat, toggleMain, isResizing, pushMsg, runTool, asAgentConfig, resolveUrl, setPref, reportDrawn]);
  host.publish(shell);
  const sidebar = host.keyed('tabs', tab);
  // Only a pane that exists can be open: without a plugin in `main` the page stays a chat page.
  const mapVisible = mainOpen && !!mainPane;
  // A pane with a conversation of its own is in the chat's place, so there is no seam to drag.
  const alone = mapVisible && !!mainPane?.alone;
  // The panel is a drawer where three columns do not fit: always at 760 px and below, and below
  // 1,018 px while the pane is open. Opening the map on a mid-width window therefore turns a
  // docked panel into a closed drawer, and closing it docks the panel again as it was.
  const drawer = narrow.always || (mapVisible && !alone && narrow.withPane);
  drawerRef.current = drawer;
  const shown = drawer ? drawerOpen : panelOpen;
  // A drawer that opens takes the focus, on its chosen section, so the keyboard is where the eye
  // is; Escape inside it closes it and gives the focus back to the toggle.
  const drawerShown = drawer && shown;
  useEffect(() => {
    if (drawerShown) document.querySelector<HTMLElement>('.sidepanel-head [role=tab][aria-selected=true]')?.focus();
  }, [drawerShown]);
  // The toggle is in the bar in both states (stage 150), so showing a docked panel moves no
  // focus: it is still on the toggle that was pressed. When the panel hides, focus that was in it
  // (Escape in a drawer, a row that closed it), or on nothing, goes back to that toggle.
  const wasShown = useRef(shown);
  useEffect(() => {
    if (wasShown.current === shown) return;
    wasShown.current = shown;
    if (shown) return;
    requestAnimationFrame(() => {
      const active = document.activeElement;
      const lost = !active || active === document.body;
      if (lost || document.getElementById('sidepanel')?.contains(active)) {
        document.querySelector<HTMLElement>('.bar .paneltoggle')?.focus();
      }
    });
  }, [shown]);

  return (
    <ShellProvider shell={shell}>
    <SlotList name="app.effects" />
    <div className={`app ${mapVisible ? 'map-on' : 'chat-only'}${alone ? ' pane-alone' : ''}${resizing ? ' resizing' : ''}${REPLAY_KEY ? ' replay-capture' : ''}`}>
      {REPLAY_KEY && <ReplayStrip meta={replayMeta} verdict={replayVerdict} error={replayError} />}
      {TRY_RUN && <TryStrip run={TRY_RUN} cfg={cfg} />}
      <TopNav demoMode={demoMode || tokenMode || !!TRY_RUN} me={tokenMode ? me : null}
        onToggleSettings={() => setShowSettings((s) => !s)}
        panelOpen={shown} onTogglePanel={() => showPanel(!shown)}
        // The platform build's header keeps its History button: it opens the panel on Chats, or
        // hides it when that is what it shows.
        onToggleHistory={() => (shown && tab === CHATS ? showPanel(false) : setTab(CHATS))}
        sessionCount={sessions.length} />
      {/* The panel sits OUTSIDE .workspace, beside it: the seam, the chat's clamp() and the map's
          floor all measure .workspace, and with the panel inside it they counted the panel's
          width as theirs, so between about 760 and 1,020 px three columns overflowed and the
          chat was clipped on its right (stage 147). */}
      <div className={`shellbody${drawer ? ' has-drawer' : ''}`}>
        {/* The left panel, on the LEFT and not above the composer: there a column took half the
            chat and crowded the answers it produces. Hidden, it takes no width; hidden, not
            unmounted, because what is open in a section is its own state and hiding the panel
            must not throw it away. */}
        {drawer && shown && (
          // Pressing beside the drawer closes it. A pointer target, not a control: the toggle and
          // Escape are the keyboard's way.
          <div className="sidepanel-scrim" aria-hidden="true" onClick={() => setDrawerOpen(false)} />
        )}
        <aside id="sidepanel" className={`sidepanel${drawer ? ' drawer' : ''}`} hidden={!shown} aria-label="Side panel"
               onKeyDown={(e) => { if (drawer && e.key === 'Escape') setDrawerOpen(false); }}>
          <div className="sidepanel-head">
            <SegmentedControl label="Sections" value={tab} onChange={setTab}
              items={[CHATS_SEGMENT, ...host.slots.entries('tabs').map((e) => {
                const it = e.item as { label: string; title: string };
                return { id: e.key!, label: it.label, title: it.title };
              })]} />
          </div>
          <div key={tab} className="sidepanel-body" role="tabpanel"
               aria-label={tab === CHATS ? 'Conversations' : sidebar?.label}>
            {tab === CHATS ? (
              <ChatsSection sessions={sessions} busy={busy} tokenMode={tokenMode}
                isOpen={isOpenConversation} onOpen={(id) => void restoreSession(id)} onNew={startNewSession}
                confirmDelete={confirmDelete} deletingId={deletingId} deleteError={deleteError}
                onAskDelete={(id) => { setDeleteError(null); setConfirmDelete(id); }}
                onCancelDelete={() => setConfirmDelete(null)}
                onDelete={(id) => void removeConversation(id)} />
            ) : sidebar && <sidebar.Sidebar />}
          </div>
        </aside>
      <div className="workspace" style={{ '--chat-w': `${chatW}px` } as CSSProperties}>
        {/* MOUNT the main pane only while it is shown. Hiding a map with display:none left it
            mounted at ~40x30 and MapLibre never fired `load`. A tab behind another is hidden by
            visibility, at full size, never by display:none (stage 209). */}
        {mapVisible && mainPane && (
          <MainPanes keys={openKeys} active={mainKey} onPick={(k) => openMain(k)}
                     onClose={(k) => closeMain(k)} onHide={hideMain} />
        )}
        {/* Only while there are two panes to divide. In chat-only the chat is a centred reading
            column, and a handle beside it is dead chrome that would also shift the `margin:0 auto`
            centring by half its width. */}
        {mapVisible && !alone && (
          <Splitter
            chatMin={CHAT_W_MIN} mapMin={MAP_W_MIN} defaultWidth={CHAT_W_DEFAULT}
            onResizeStart={() => { resizingRef.current = true; setResizing(true); }}
            onResizeEnd={(px) => {
              resizingRef.current = false;
              setResizing(false);
              setChatW(px);
              // Once the browser has laid the new width out, the pane settles (the map resizes
              // and re-frames once; the per-frame refit was suppressed during the drag).
              requestAnimationFrame(() => {
                for (const k of new Set(openKeys.map(baseKey))) host.keyed('main', k)?.onResizeEnd?.();
              });
            }}
          />
        )}
        <ChatPanel
          messages={messages} busy={busy}
          models={models}
          mode={mode} cfg={cfg} showSettings={showSettings && !demoMode && !tokenMode && !TRY_RUN} resolveUrl={resolveUrl}
          onSend={runAgent}
          canEdit={mode === 'live'}
        onStop={stopTurn}
          onUpload={onUpload}
          loadFile={loadFile}
          onSetMode={setMode} onSetCfg={setCfg}
          seed={demoSeed}
        />
      </div>
      </div>
    </div>
    </ShellProvider>
  );
}

function short(v: any): string { try { const s = typeof v === 'string' ? v : JSON.stringify(v); return s.length > 80 ? s.slice(0, 80) + '…' : s; } catch { return ''; } }
