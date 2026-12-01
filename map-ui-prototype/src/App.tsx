import { useCallback, useEffect, useRef, useState } from 'react';
import { loadDemoFiles, type DemoCase } from './demos';
import { DemoPanel, type ExampleIdentity } from './components/DemoPanel';
import { PluginPanel } from './components/PluginPanel';
import { type UserExample, isUserExample, loadUserExampleFiles, shareTokenFrom,
  withoutShareToken } from './userExamples';
import { skillTokenFrom, withoutSkillToken } from './skills';
import type { CSSProperties } from 'react';
import type { Feature, FeatureCollection, Polygon, Geometry } from 'geojson';
import { AgentMap } from './components/AgentMap';
import { ChatPanel, type ChatMessage, type Mode, type AgentCfg } from './components/ChatPanel';
import { TopNav } from './components/TopNav';
import { LeftPanel, type SelectedFeature } from './components/LeftPanel';
import { Splitter } from './components/Splitter';
import type { LayerArtifact } from './contracts';
import { type LayerAction, applyLayerAction, describeMapAction, mapStateOf } from './layerHost';
import type { PanelDecl } from './panels';
import { parseIntent } from './agentBrain';
import { searchKb, kbHitsToFeatureCollections, type KbHit } from './mockKb';
import { queryOverpass } from './overpass';
import { bufferFC, clipToRegion, convexHull, areaKm2, stats, selectRelated, layerBBox } from './analysis';
import { bboxToFC } from './mapFit';
import {
  streamChat, cancelTurn, uploadFiles, absoluteUrl, extractFeatures, newThreadId, fetchModels, fetchPlugins, fetchUiConfig,
  fetchAgentFile,
  type AgentConfig, type FileRecord, type MapLayerEvent, type ModelCatalogue, type PluginList,
  type TraceLine } from './agentClient';
import { AuthError, authMessage } from './auth';
import { fetchWhoAmI, listConversations, putConversation, getConversation, deleteConversation,
  type WhoAmI } from './agentClient';
import { renderMarkdown } from './markdown';
import { describeToolCall } from './toolPhrases';
import { unavailableChoice } from './modelChoice';
import type { AppTab } from './uiVariant';
import { REPLAY_KEY, ReplayStrip, type ReplayVerdict } from './components/ReplayStrip';
import { layerVerdicts, type ReplayMeta } from './replay';
import { loadLayerData, undrawnLine } from './layerLoad';
import {
  deleteLocalCopies, deleteSession, listSessions, loadSession, newSessionId, rerenderMessages, saveSession, titleFor,
  toStoredLayer, type SessionSummary, type StoredSession,
} from './sessionStore';

const DEFAULT_CFG: AgentCfg = {
  endpoint: '/agent/chat/stream',       // proxied to the deployed agent by vite (see vite.config)
  uploadEndpoint: '/agent/files/upload',
  apiKey: '',
};

// Retrieval tools that do NOT touch geography — used when the "Spatial tools" toggle
// is off so a pure-chat turn stays fast and never opens the map.
const CHAT_ONLY_METHODS = ['keyword_search', 'semantic_search', 'neo4j_search', 'web_search', 'agent_kb_search', 'get_kb_block'];

// How long a turn whose answer has arrived waits for its layers to finish downloading before it
// ends and gives the composer back. Usually it waits for nothing: a map_layer download starts
// when the event arrives, and the rest of the turn ran another 45.6 s in the measured case. It
// waits when the download starts late. The artifact fallback starts at the end of the stream, and
// a server whose threads are all holding streams serves the download only when one of them ends.
// 20 s covers the largest point layer add_map_layer serves (150,000 points, about 18 MB without
// attributes) at 7.5 Mbps with no head start. Past it the turn ends without the layer, which is
// still drawn when it arrives. Unbounded, the fallback's wait held the composer through 60.8 s of
// a stalled download, and Stop could not end it.
const LAYER_WAIT_MS = 20_000;

// The chat pane's width belongs to the user now. These are mirrored in styles.css as
// --chat-min / --map-min so the stylesheet can re-clamp a restored width on its own, live, as
// the window changes — change them in BOTH places.
const CHAT_W_DEFAULT = 460;   // the width the remote-sensing row was tuned against
const CHAT_W_MIN = 380;       // below this the composer's three 42px circles crowd the textarea out
const MAP_W_MIN = 360;        // .leftpanel floats over the map and needs 312 (288 + gutters)

// The first thing anyone reads, and it has to be actionable by the person reading it. It names
// nothing that DEMO_MODE hides (the settings gear), so the same text serves both modes.
const GREETING = "Explore spatial data and analysis with I-GUIDE AI by asking questions and interacting directly with maps. The map opens automatically when you share location-related information, or select Map to open it yourself. Then, right-click or right-drag to select an area.";

function loadCfg(): { mode: Mode; cfg: AgentCfg; spatial: boolean; chatW: number } {
  try {
    const raw = localStorage.getItem('iguide-map-ui');
    if (raw) { const j = JSON.parse(raw); return { mode: j.mode || 'live', cfg: { ...DEFAULT_CFG, ...j.cfg }, spatial: j.spatial !== false, chatW: readChatW(j.chatW) }; }
  } catch { /* */ }
  return { mode: 'live', cfg: DEFAULT_CFG, spatial: true, chatW: CHAT_W_DEFAULT };
}
// A stored width is not to be trusted: an older blob has no field at all, and JSON round-trips
// NaN and Infinity to null. Only the FLOOR is enforced here — the ceiling depends on the window,
// and styles.css applies that live in clamp(), so a width saved on a wide monitor cannot starve
// the map on a laptop and the user's choice comes back when the room returns.
function readChatW(v: unknown): number {
  const n = Math.round(Number(v));
  return Number.isFinite(n) ? Math.max(n, CHAT_W_MIN) : CHAT_W_DEFAULT;
}

function bboxPolygon(a: [number, number], b: [number, number]): Polygon {
  const minLon = Math.min(a[0], b[0]), maxLon = Math.max(a[0], b[0]);
  const minLat = Math.min(a[1], b[1]), maxLat = Math.max(a[1], b[1]);
  return { type: 'Polygon', coordinates: [[[minLon, minLat], [maxLon, minLat], [maxLon, maxLat], [minLon, maxLat], [minLon, minLat]]] };
}
function viewportPolygon(): Polygon | null {
  const m = (window as any).__map; if (!m) return null;
  // A handle can outlive its map — the pane is taken away by more than the Hide button now —
  // and unlike applyFit this result is spliced straight into the prompt we send.
  try {
    const b = m.getBounds();
    return bboxPolygon([b.getWest(), b.getSouth()], [b.getEast(), b.getNorth()]);
  } catch { return null; }
}
function polygonBBox(poly: Polygon): [number, number, number, number] {
  const ring = poly.coordinates[0]; const lons = ring.map((c) => c[0]); const lats = ring.map((c) => c[1]);
  return [Math.min(...lons), Math.min(...lats), Math.max(...lons), Math.max(...lats)];
}

export default function App() {
  // loadCfg reads localStorage and parses JSON. As a bare call in the body it did that on EVERY
  // render, for values only the initial useState arguments ever read; lazily, it runs once.
  const [init] = useState(loadCfg);
  const [layers, setLayers] = useState<LayerArtifact[]>([]);
  const [drawnRegion, setDrawnRegion] = useState<Polygon | null>(null);
  const [drawPreview, setDrawPreview] = useState<Feature | null>(null);
  const [busy, setBusy] = useState(false);
  const [mode, setMode] = useState<Mode>(init.mode);
  const [cfg, setCfg] = useState<AgentCfg>(init.cfg);
  const [chatW, setChatW] = useState<number>(init.chatW);
  // The drag class on .app — two renders per gesture, not one per frame.
  const [resizing, setResizing] = useState(false);
  // refitAfterResize is memoized with [] and reads its inputs from refs, so the drag flag is one too.
  const resizingRef = useRef(false);
  const [spatial, setSpatial] = useState<boolean>(init.spatial);
  const [mapVisible, setMapVisible] = useState(false);
  // A share link (`?example=<token>`) opens the Workflows tab on the example it names.
  // The token stays in state until the panel has opened it, then leaves the address bar too.
  const [shareToken, setShareToken] = useState<string | null>(() => shareTokenFrom());
  // A skill's share link opens the Plugins tab, where the skill is shown to read and install.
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
  // Where the RS-Embed Demo tab lands you. The demo is about this pair of cities, and a map
  // opened over the whole country asks the visitor to go and find the subject first.
  const CHAMPAIGN_URBANA: [number, number, number, number] = [-88.32, 40.05, -88.14, 40.16];
  const [showSettings, setShowSettings] = useState(false);
  // Which models this agent will accept. Fetched once so the picker offers what is actually
  // served rather than a hardcoded list that drifts; null just means "agent default only".
  const [models, setModels] = useState<ModelCatalogue | null>(null);
  // The agent's plugins, for the Plugins tab. `undefined` until the first answer; null when the
  // agent could not be asked.
  const [plugins, setPlugins] = useState<PluginList | null | undefined>(undefined);
  // The rs-embed plugin's operations panel (it was a tab of its own; see uiVariant.AppTab).
  // The plugin whose panel is open (Plugins tab), with the panel its manifest declares (stage 118).
  // The rs-embed operations are one such panel, a widget this page ships.
  const [openPanel, setOpenPanel] = useState<{ id: string; panel: PanelDecl } | null>(null);
  // Create mode (stage 122): only this control turns it on; the agent cannot.
  const [createMode, setCreateMode] = useState(false);
  const rsTools = openPanel?.panel.widget === 'rs-embed-operations';
  const [selected, setSelected] = useState<SelectedFeature | null>(null);
  const [messages, setMessages] = useState<ChatMessage[]>([
    { role: 'agent', text: GREETING },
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
  const uploadContext = useRef<string>(''); // e.g. 'Uploaded "chicago" covers bbox [...]' — spatial context for the agent
  const layersRef = useRef(layers); layersRef.current = layers;
  const abortRef = useRef<AbortController | null>(null);
  // The running turn's server id (the stream's first event), so Stop can end it there too.
  const turnIdRef = useRef<string | null>(null);
  // file_id → filename, so a trace row says "Inspecting buildings.geojson", not the id.
  const fileNames = useRef(new Map<string, string>());

  // chatW changes once per gesture (release, key step, reset), never per frame, so it can ride
  // the same single record as everything else. It has to be in BOTH the payload and the deps: in
  // the payload alone it would only ever be flushed by an unrelated settings change, and a
  // SEPARATE effect writing this key would clobber cfg — setItem replaces the whole object.
  useEffect(() => { try { localStorage.setItem('iguide-map-ui', JSON.stringify({ mode, cfg, spatial, chatW })); } catch { /* */ } }, [mode, cfg, spatial, chatW]);

  // Progressive map: auto-reveal ONCE the first time a layer appears, then respect the
  // manual show/hide toggle (don't fight the user). Re-arm after layers are cleared.
  const autoRevealed = useRef(false);
  useEffect(() => {
    if (layers.length && !autoRevealed.current) { autoRevealed.current = true; setMapVisible(true); }
    if (!layers.length) autoRevealed.current = false;
  }, [layers.length]);
  // The instance is destroyed when hidden, so drop the stale handle.
  useEffect(() => { if (!mapVisible) (window as any).__map = undefined; }, [mapVisible]);
  useEffect(() => {
    const el = mapBoxRef.current;
    if (!mapVisible || !el) { setMapBoxReady(false); return; }
    const measure = () => setMapBoxReady(el.clientWidth > 0 && el.clientHeight > 0);
    measure();
    if (typeof ResizeObserver === 'undefined') return;
    const ro = new ResizeObserver(measure);
    ro.observe(el);
    return () => ro.disconnect();
  }, [mapVisible]);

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
      if (!demo) return;
      // Nothing can turn these back on with the gear hidden, and a returning visitor who once
      // switched them off would otherwise be stuck with a crippled demo and no way out of it.
      setSpatial(true);
    });
    return () => { live = false; };
  }, [mode, cfg.endpoint]);
  useEffect(() => {
    if (mode !== 'live') return;
    let live = true;
    void fetchModels(asAgentConfig()).then((m) => { if (live) setModels(m); });
    return () => { live = false; };
  }, [mode, cfg.endpoint, cfg.apiKey]);   // re-ask when the target or credential changes
  // The plugin list is asked for when the Plugins tab opens, and again each time it does: the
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
  // Every change to the layer list goes through layerHost.applyLayerAction (stage 117), so the
  // layer panel and the agent's map_action change the map the same way.
  const changeLayers = useCallback((a: LayerAction) => setLayers((prev) => applyLayerAction(prev, a)), []);
  const putLayer = useCallback((a: LayerArtifact) => {
    changeLayers({ action: 'put', layer: a });
  }, []);
  // A layer often arrives before MapLibre has finished loading (a heatmap can be delivered
  // within a second of the map mounting). fitBounds on a not-yet-loaded map is silently
  // dropped, which left the user looking at the whole US with their city as a single dot —
  // so remember the request and apply it the moment the map is ready.
  const pendingFit = useRef<FeatureCollection | null>(null);
  // The last fit we asked for, so it can be re-applied once the container settles (below).
  const lastFit = useRef<{ fc: FeatureCollection; at: number } | null>(null);
  const applyFit = (m: any, fc: FeatureCollection, duration: number) => {
    try {
      const [w, s, e, n] = layerBBox(fc);
      m.fitBounds([[w, s], [e, n]], { padding: 80, duration, maxZoom: 14 });
    } catch { /* degenerate bbox — leave the view alone */ }
  };
  const fitView = useCallback((fc: FeatureCollection) => {
    const m = (window as any).__map;
    if (!fc.features.length) return;
    lastFit.current = { fc, at: Date.now() };
    if (!m) { pendingFit.current = fc; return; }
    applyFit(m, fc, 800);
  }, []);
  // The map instance is published as soon as it EXISTS (deliberately: waiting for `load`
  // strands everything when a basemap tile source fails). So on a first-turn reveal fitBounds
  // can run while the pane is still expanding — it then sizes the view for a container a
  // fraction of the final width and lands ~3 zoom levels too deep, which turned a 31,977-point
  // density surface into one pane-filling blob with the basemap scrolled out of frame.
  // Re-apply the fit when the container resizes, but only right after we asked for it, so a
  // view the user has since panned or zoomed is never yanked back.
  const refitAfterResize = useCallback(() => {
    // A splitter drag resizes the map on every frame. Re-framing per frame makes the map fight
    // the pointer for the 2.5s after any fit — which is exactly when a user reaches for the
    // seam, a layer having just landed. Hold off, and refit once on release instead.
    if (resizingRef.current) return;
    const m = (window as any).__map;
    const last = lastFit.current;
    if (!m || !last || Date.now() - last.at > 2500) return;
    applyFit(m, last.fc, 0);
  }, []);

  // --- local chat history: snapshot, restore, continue ------------------------------
  // Saved after each turn rather than on every keystroke: a turn is the unit a user would
  // expect to come back to, and it keeps writes off the streaming path.
  //
  // These two refs are assigned DURING RENDER, so they hold what React last rendered, not what
  // was last set. snapshotSession reads them, which is why it runs from an effect after the
  // commit (below), never straight from runLive.
  const layersRef2 = useRef(layers); layersRef2.current = layers;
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
      layers: layersRef2.current.map(toStoredLayer),
      fileIds: [...new Set(sessionFileIds.current)],
      region: drawnRegion ?? undefined,
      model: cfg.model, provider: cfg.provider,
    };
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
  }, [drawnRegion, cfg.model, cfg.provider, tokenMode, asAgentConfig, refreshSessions]);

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
    // As at upload time: each upload counts as drawn, so a later turn that lists it does not
    // bring back a second copy of it through the artifact fallback.
    for (const id of rec.fileIds || []) layerSourceFiles.current.add(id);
    setMessages(rerenderMessages(rec.messages || [], resolveUrl));
    setLayers([]);
    autoRevealed.current = false;
    // Geometry was never stored — re-fetch each layer from the file store, which keeps its
    // files indefinitely. A layer with no sourceUrl (a local upload preview, a mock preview)
    // cannot come back; it is skipped rather than restored empty.
    const restored: LayerArtifact[] = [];
    for (const l of rec.layers || []) {
      if (l.kind === 'raster') { restored.push(l); continue; }
      const url = (l as any).sourceUrl;
      // A layer delivered inline (overpass_search, spatial_search) has no url behind it, so its
      // stored geometry IS the copy — use it directly instead of dropping the layer.
      const inline = (l as any).data;
      if (!url) {
        if (inline?.features?.length) restored.push(l as LayerArtifact);
        continue;
      }
      try {
        const res = await fetchAgentFile(resolveUrl(url), asAgentConfig());
        if (!res.ok) continue;
        const fc = await res.json();
        if (!fc || !Array.isArray(fc.features) || !fc.features.length) continue;
        restored.push({ ...(l as any), data: fc } as LayerArtifact);
        // Back on the map, so it counts as drawn, as onMapLayer counts a live layer. The set
        // starts empty in a new tab, and the first turn whose results carried this file's
        // download record (list_conversation_files does) drew it again through the artifact
        // fallback: a second copy, filled, over the restored one.
        layerSourceFiles.current.add(fileKey(url));
      } catch { /* the file is gone — leave the layer out rather than showing an empty one */ }
    }
    setLayers(restored);
    if (restored.length) {
      setMapVisible(true);
      const first = restored.find((l) => l.kind === 'geojson') as any;
      if (first?.data) fitView(first.data);
    }
    const missing = (rec.layers || []).length - restored.length;
    pushMsg({ role: 'agent', text:
      `Continuing "${rec.title}" — ${(rec.messages || []).length} messages, ` +
      `${restored.length} layer(s) restored${missing > 0 ? `, ${missing} no longer available` : ''}` +
      `${(rec.fileIds || []).length ? `, ${(rec.fileIds || []).length} file(s) re-attached` : ''}.` });
  }, [resolveUrl, fitView, pushMsg, tokenMode, asAgentConfig]);

  const resetConversation = useCallback(() => {
    sessionIdRef.current = newSessionId();
    threadRef.current = newThreadId();
    memoryRef.current = null;
    sessionFileIds.current = [];
    pendingFileIds.current = [];
    uploadContext.current = '';
    setLayers([]);
    setDrawnRegion(null);
    autoRevealed.current = false;
    setMapVisible(false);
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

  // --- layer management + feature inspection (left panel) ---
  const toggleLayer = useCallback((id: string) => changeLayers({ action: 'toggle', ids: [id] }), [changeLayers]);
  const removeLayerById = useCallback((id: string) => changeLayers({ action: 'remove', ids: [id] }), [changeLayers]);
  const setLayerOpacity = useCallback((id: string, opacity: number) =>
    changeLayers({ action: 'opacity', ids: [id], value: opacity }), [changeLayers]);
  const fitLayer = useCallback((id: string) => {
    const l = layersRef.current.find((x) => x.id === id);
    if (!l) return;
    fitView(l.kind === 'raster' ? bboxToFC(l.bounds) : l.data);
  }, [fitView]);
  // Vector artifacts (a .geojson the agent WROTE, e.g. from execute_code) belong on the
  // interactive map, not just in a download list. Fetch and add each one once. Static
  // images (PNG plots) stay as attachments — that is the other visualization route.
  const loadedArtifacts = useRef<Set<string>>(new Set());
  // Set when a turn delivers a layer through the map_layer event. The agent has then
  // said exactly what belongs on the map, so its other .geojson artifacts — the raw
  // conversion it made on the way, or the same file a second time — must NOT be
  // auto-loaded too: three stacked layers of 128,855 points buried the heatmap under
  // a solid mass of circles.
  const mapLayerDelivered = useRef(false);
  // …and the files those layers were drawn FROM, for the whole conversation rather than one
  // turn. mapLayerDelivered resets each turn, so a later turn that places no layer of its own
  // (e.g. "what parameters were used?", answered from memory) ran the artifact fallback over a
  // downloads list that still carried EARLIER turns' files — re-adding the boundary the
  // map_layer event had already drawn, as a second filled layer over the top of it.
  const layerSourceFiles = useRef<Set<string>>(new Set());
  // A map mounted into a zero-sized container (collapsed pane, hidden tab) never finishes
  // initialising — MapLibre does not fire `load`, so there is no instance to resize later and
  // the canvas stays blank. Mount only once the container actually has room.
  const mapBoxRef = useRef<HTMLDivElement | null>(null);
  const [mapBoxReady, setMapBoxReady] = useState(false);
  // Compare files by their file_id, not the URL string: the map_layer descriptor and the
  // download record for the same file differ in absolute-vs-relative form.
  const fileKey = (u?: string | null) => {
    if (!u) return '';
    const m = /\/agent\/files\/([^/]+)\/download/.exec(u);
    return m ? m[1] : u;
  };
  const loadVectorArtifacts = useCallback(async (files: FileRecord[], signal?: AbortSignal) => {
    if (!spatial) return;
    for (const f of files) {
      const name = f.filename || f.download_url || '';
      if (!/\.(geo)?json$/i.test(name)) continue;
      const key = f.file_id || f.download_url;
      if (!key || loadedArtifacts.current.has(key)) continue;
      // Already on the map because a map_layer event drew it — possibly several turns ago.
      if (layerSourceFiles.current.has(f.file_id || '') ||
          layerSourceFiles.current.has(fileKey(f.download_url))) continue;
      loadedArtifacts.current.add(key);
      try {
        const res = await fetchAgentFile(resolveUrl(f.download_url), asAgentConfig(), { signal });
        if (!res.ok) continue;
        const j = await res.json();
        const fc: FeatureCollection =
          j?.type === 'FeatureCollection' ? j
          : j?.type === 'Feature' ? { type: 'FeatureCollection', features: [j] }
          : j?.type && j?.coordinates ? { type: 'FeatureCollection', features: [{ type: 'Feature', geometry: j, properties: {} }] }
          : { type: 'FeatureCollection', features: [] };
        if (!fc.features.length) continue;
        const label = (f.filename || 'result').replace(/\.(geo)?json$/i, '');
        // Key the LAYER by filename, not file_id: when the agent regenerates the same
        // output (a retry, or a second pass over the same step) it gets a new file_id but
        // the same name, and the user should see one updated layer rather than two
        // identical ones stacked on the map.
        const layerId = `artifact-${label.toLowerCase().replace(/[^a-z0-9]+/g, '_')}`;
        // Same rule add_map_layer applies for render:"auto" — a big pile of points is a
        // density surface, not 32,000 overlapping circles. Without this, a turn that wrote
        // its GeoJSON with execute_code (no map_layer event, so we land here) drew a solid
        // orange blob over Chicago and called it a heat map.
        const heat =
          fc.features.length > 2000 &&
          fc.features.every((ft) => /^(Multi)?Point$/.test(ft.geometry?.type || ''));
        putLayer({
          kind: 'geojson', id: layerId, source: 'analysis', label: `${label}`,
          data: fc, fitBounds: true, sourceUrl: f.download_url,
          render: heat ? 'heatmap' : 'geojson',
          style: heat
            ? { opacity: 0.85 }
            : { fill: [201, 138, 26, 110], line: [201, 138, 26, 255], lineWidth: 2, pointRadius: 5 },
        });
        fitView(fc);
      } catch { /* not loadable as GeoJSON — leave it as a download */ }
    }
  }, [spatial, resolveUrl, putLayer, fitView, asAgentConfig]);

  const onFeatureClick = useCallback((feature: any, layerId: string) => {
    const props = (feature && feature.properties) || {};
    const layer = layersRef.current.find((l) => l.id === layerId);
    const name = props.name || props.title || props.id || props.doc_id || '(feature)';
    setSelected({ name: String(name), layerLabel: layer?.label || layerId, properties: props });
  }, []);

  // Region selection is RIGHT-DRAG on the map (matching the rs-embed demo): press the right
  // button, sweep a box, release. A right-click that barely moves becomes a small box, so a
  // single click still selects somewhere. Left-click stays free for inspecting features.
  const onRegionPreview = useCallback((poly: Polygon | null) => {
    setDrawPreview(poly ? { type: 'Feature', geometry: poly, properties: {} } : null);
  }, []);
  const onRegionDrawn = useCallback((poly: Polygon, viaClick: boolean) => {
    setDrawnRegion(poly);
    const km2 = areaKm2(poly).toLocaleString(undefined, { maximumFractionDigits: 0 });
    pushMsg({ role: 'agent', text: viaClick
      ? `Region set around that point (≈ ${km2} km²) — right-drag to sweep a bigger box.`
      : `Region set (≈ ${km2} km²).` });
  }, [pushMsg]);
  const onMapClick = useCallback((_lng: number, _lat: number) => { /* left-click inspects features */ }, []);

  // ---- LIVE: drive the real agent over SSE, updating the map from events ----
  const runLive = useCallback(async (text: string) => {
    let agentIdx = -1;
    setMessages((prev) => { const base = [...prev, { role: 'user', text } as ChatMessage]; agentIdx = base.length; return [...base, { role: 'agent', streaming: true, trace: [] }]; });
    const patch = (up: Partial<ChatMessage>) => setMessages((prev) => { if (agentIdx < 0 || agentIdx >= prev.length) return prev; const n = prev.slice(); n[agentIdx] = { ...n[agentIdx], ...up }; return n; });
    mapLayerDelivered.current = false;
    const trace: TraceLine[] = [];
    const addTrace = (t: TraceLine) => { trace.push(t); patch({ trace: [...trace] }); };
    // Stop aborts the stream AND every layer download the turn started. Only the stream was tied
    // to it, so a stalled download could not be abandoned.
    const ctl = new AbortController();
    // streamChat does not wait for onMapLayer, so a layer fetched from its url could still be
    // downloading when the stream ended, and the end-of-turn snapshot was taken without it.
    // Each download is kept here, and `finally` waits for them before it ends the turn.
    const layerLoads: Promise<unknown>[] = [];
    const tracked = (draw: (layer: MapLayerEvent) => Promise<void>) =>
      (layer: MapLayerEvent) => { layerLoads.push(draw(layer)); };
    // Layers the agent sent that did not draw, one sentence each. Shown on the answer card, not
    // only in the trace: the trace is folded once the turn ends, and the answer above it may say
    // the layer is on the map.
    const undrawn: string[] = [];
    setBusy(true);
    // A drawn region becomes spatial context for the agent (the API has no geometry
    // field, so it rides along in the prompt). The user bubble keeps the original text.
    const hints: string[] = [];
    if (spatial && drawnRegion) hints.push(`Focus on this drawn area — bbox [${polygonBBox(drawnRegion).map((n) => n.toFixed(4)).join(', ')}] (minLon,minLat,maxLon,maxLat, EPSG:4326).`);
    if (spatial && uploadContext.current) hints.push(uploadContext.current);
    const regionHint = hints.length ? `\n\n(${hints.join(' ')})` : '';
    try {
      abortRef.current = ctl;
      const res = await streamChat(text + regionHint, {
        signal: ctl.signal,
        threadId: threadRef.current, memoryId: memoryRef.current,
        fileIds: pendingFileIds.current, agentDev: true,
        includeMcpTools: spatial,
        enabledSearchMethods: spatial ? null : CHAT_ONLY_METHODS,
        // What is on the map now, so the agent can show, hide or reorder it (stage 117).
        mapState: mapStateOf(layersRef.current),
        createMode,
      }, asAgentConfig(), {
        onTrace: (l) => addTrace(l),
        onToolCall: (name, args) => {
          // What the call does, in words (toolPhrases); the raw call stays on the row for
          // debug mode.
          addTrace({ text: describeToolCall(name, args, (id) => fileNames.current.get(id)),
                     raw: `${name}(${short(args)})`, kind: 'tool' });
          drawFromToolArgs(name, args);
        },
        onToolResult: (name, parsed) => {
          const fc = extractFeatures(parsed);
          if (fc.features.length) putLayer({ kind: 'geojson', id: `live-${name}`, source: 'kb', label: `${name} (preview)`, data: fc, style: { fill: [124, 58, 237, 180], line: [255, 255, 255, 255], pointRadius: 6, lineWidth: 2 } });
        },
        onFile: (files) => {
          for (const r of files) if (r.file_id && r.filename) fileNames.current.set(r.file_id, r.filename);
          patch({ artifacts: files });
        },
        onMapLayer: tracked(async (layer) => {
          mapLayerDelivered.current = true;
          if (layer.url) layerSourceFiles.current.add(fileKey(layer.url));
          // A raster (embedding PCA image, segmentation mask) is an IMAGE draped over its
          // footprint. It must be handled before the GeoJSON path below, which would try to
          // parse the PNG as JSON, fail, and silently deliver nothing.
          if (layer.render === 'raster' && layer.url && layer.bounds) {
            const bounds = layer.bounds;
            putLayer({
              kind: 'raster', id: layer.id, source: (layer.source as any) || 'analysis',
              label: layer.label, url: resolveUrl(layer.url), bounds,
              opacity: layer.opacity ?? 0.85, fitBounds: true,
              // Kept, not dropped: this branch names every field it copies, so a descriptor
              // field left out here never reaches the layer list or the session store.
              ...(layer.embedding ? { embedding: layer.embedding } : {}),
            });
            fitView(bboxToFC(bounds));
            addTrace({ text: `map: raster — ${layer.label}`, kind: 'tool' });
            return;
          }
          // A layer may arrive inline or as a URL to fetch (large heatmaps/choropleths). Every
          // way it can fail to draw is SAID, in the trace and on the answer card: an empty
          // `catch {}` here once swallowed a JSON.parse error on a file holding NaN, and the
          // answer beside the empty map said the route was on it (r59, 2026-10-17).
          const loaded = await loadLayerData(layer.geojson, layer.url,
            (u) => fetchAgentFile(resolveUrl(u), asAgentConfig(), { signal: ctl.signal }));
          if ('aborted' in loaded) return;
          if ('problem' in loaded) {
            const line = undrawnLine(layer.label || 'a layer', loaded.problem);
            undrawn.push(line);
            addTrace({ text: line, kind: 'warn' });
            return;
          }
          const fc = loaded.fc;
          const heat = layer.render === 'heatmap';
          const green = layer.source === 'overpass';
          // A categorical layer (LISA classes, Gi* bands, region ids) must keep that render:
          // collapsing it to 'geojson' sends a class-NAME style column down the numeric
          // choropleth ramp, which yields NaN for every feature and one flat fill.
          const categorical = layer.render === 'categories' && !!layer.legend?.length;
          // A road network and a route on it keep their render: toDeckLayer draws them the way a
          // navigation app does, and AgentMap stacks the network under everything, the route on top.
          const lineRole = layer.render === 'network' || layer.render === 'route' ? layer.render : null;
          putLayer({
            kind: 'geojson', id: layer.id, source: (layer.source as any) || 'analysis', label: layer.label,
            data: fc, fitBounds: true, sourceUrl: layer.url,
            render: heat ? 'heatmap' : categorical ? 'categories' : lineRole ?? 'geojson',
            styleBy: layer.styleBy,
            legend: categorical ? layer.legend : undefined,
            // The colour the user asked for, set by the agent; it wins over every default.
            color: layer.color,
            // Boundary-only, for a layer whose job is to frame what is drawn beneath it.
            // Dropped here once already: the flag reached the client and died in this call,
            // so the zone came back as a violet slab over its own pixel image.
            outline: layer.outline === true ? true : undefined,
            fillOpacity: layer.fillOpacity,
            beneath: layer.beneath === true ? true : undefined,
            partial: layer.sampled && layer.total
              ? { shown: layer.count ?? fc.features.length, total: layer.total }
              : undefined,
            style: heat
              ? { opacity: 0.85 }
              : green
                ? { fill: [16, 185, 129, 120], line: [16, 185, 129, 255], lineWidth: 3, pointRadius: 5 }
                : { fill: [124, 58, 237, 120], line: [124, 58, 237, 255], lineWidth: 2, pointRadius: 6 },
          });
          fitView(fc);
          addTrace({ text: `map: ${layer.render || 'layer'} — ${layer.label} `
            + (layer.sampled && layer.total
                ? `(SAMPLE: ${layer.count ?? fc.features.length} of ${layer.total})`
                : (() => { const n = layer.count ?? fc.features.length;
                            return `(${n} feature${n === 1 ? '' : 's'})`; })()), kind: 'tool' });
        }),
        onIds: ({ threadId, memoryId }) => { if (threadId) threadRef.current = threadId; if (memoryId) memoryRef.current = memoryId; },
        onTurn: (id) => { turnIdRef.current = id; },
        // The turn ended on a question: its options become buttons on the card (ChatPanel).
        onQuestion: (q) => patch({ question: q }),
        // The agent changed layers already on the map (agent_runtime/map_control.py).
        onMapAction: (a) => {
          addTrace({ text: describeMapAction(a, layersRef.current), kind: 'tool' });
          if (a.action === 'zoom_to') { if ('ids' in a && a.ids[0]) fitLayer(a.ids[0]); return; }
          changeLayers(a);
        },
        onCodeProgress: (cp) => patch({ progress: cp.stage === 'finished' ? undefined : { ...cp, at: Date.now() } }),
      });
      pendingFileIds.current = []; // attached to the thread server-side now
      // Reconcile with authoritative terminal result.
      const authoritative = extractFeatures(res.response);
      if (authoritative.features.length) {
        putLayer({ kind: 'geojson', id: 'agent-results', source: 'kb', label: 'Agent results', data: authoritative, style: { fill: [124, 58, 237, 220], line: [255, 255, 255, 255], pointRadius: 7, lineWidth: 2 }, fitBounds: true });
        fitView(authoritative);
      }
      // A question's answer text lists its options, for a client that draws no buttons. This one
      // draws them, so the card shows the question alone.
      const shown = res.question?.options.length ? res.question.question : res.answer;
      const html = res.error ? '' : renderMarkdown(shown || '_(no answer text)_', resolveUrl);
      patch({ html, markdown: res.error ? undefined : shown || undefined,
              text: res.error ? `⚠ ${res.error}` : undefined, artifacts: res.downloads, response: res.response, trace: [...trace], streaming: false, progress: undefined });
      // Only when the agent did NOT place a layer itself. Its downloads join the map_layer ones
      // rather than being awaited here. The await put the fallback's layers before `finally` ended
      // the turn, which `finally` now does for both, but it waited with no bound, and Stop could
      // not end it.
      if (!mapLayerDelivered.current) layerLoads.push(loadVectorArtifacts(res.downloads, ctl.signal));
    } catch (e: any) {
      const stopped = e?.name === 'AbortError';
      // An auth refusal is not a failed request and must not read like one: "Request failed:
      // Forbidden" tells someone nothing about what to do, and with the role gate starting at
      // contributor this is the message most accounts will actually see.
      const isAuth = !stopped && e instanceof AuthError;
      const text = stopped
        ? '⏹ Stopped. Anything already on the map stays; ask me something else.'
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
      // The turn ends when its layers are drawn, so the snapshot this counter triggers includes
      // them, and `busy` keeps the composer from starting the next turn until then. A second save
      // after the layers landed would free the composer sooner, but it could fall inside the next
      // turn and store that turn mid-stream, which is what S9.9 stopped. Stop still works while
      // this waits, because abortRef is cleared only after it. History does too, and a
      // conversation opened during the wait is the one this snapshot saves (S9.10, not fixed).
      if (!(await settledWithin(layerLoads, LAYER_WAIT_MS))) {
        addTrace({ text: `map: a layer was still downloading ${LAYER_WAIT_MS / 1000} s after the reply; `
          + 'the turn was saved without it', kind: 'warn' });
      }
      if (undrawn.length) patch({ mapWarnings: [...undrawn] });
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
  }, [asAgentConfig, putLayer, fitView, resolveUrl, spatial, drawnRegion, loadVectorArtifacts, createMode]);

  const drawFromToolArgs = useCallback((name: string, args: any) => {
    if (!args || typeof args !== 'object') return;
    const bbox = args.bbox || args.bounding_box || args.extent;
    if (Array.isArray(bbox) && bbox.length === 4 && bbox.every((n: any) => typeof n === 'number')) {
      const region = bboxPolygon([bbox[0], bbox[1]], [bbox[2], bbox[3]]);
      setDrawnRegion(region); fitView({ type: 'FeatureCollection', features: [{ type: 'Feature', geometry: region, properties: {} }] });
    } else if (args.geometry && args.geometry.type) {
      putLayer({ kind: 'geojson', id: `live-region-${name}`, source: 'analysis', label: `${name} region`, data: { type: 'FeatureCollection', features: [{ type: 'Feature', geometry: args.geometry, properties: {} }] }, style: { fill: [255, 127, 14, 40], line: [255, 127, 14, 255], lineWidth: 2 } });
    }
  }, [fitView, putLayer]);

  // ---- LOCAL: the deterministic mock (offline fallback) ----
  const runLocal = useCallback(async (text: string) => {
    pushMsg({ role: 'user', text });
    const intent = parseIntent(text);
    if (intent.kind === 'clear') { setLayers([]); pushMsg({ role: 'agent', text: 'Cleared all layers.' }); return; }
    if (intent.kind === 'help') { pushMsg({ role: 'agent', text: 'Offline demo. Try: “find flood datasets”, “show hospitals here”, “features that intersect the upload”, “buffer 2 km”, “heatmap”. Switch to the live agent (⚙ Connection) for the full toolkit.' }); return; }
    if (intent.kind === 'kb') {
      const region = intent.useRegion ? (drawnRegion ?? viewportPolygon()) : drawnRegion;
      const filter = region ? { geometry: region as Geometry, relation: 'intersects' as const } : null;
      const hits: KbHit[] = searchKb(intent.query, filter);
      const { centroids, boxes } = kbHitsToFeatureCollections(hits);
      putLayer({ kind: 'geojson', id: 'kb-boxes', source: 'kb', label: 'KB footprints', data: boxes, style: { fill: [124, 58, 237, 40], line: [124, 58, 237, 220], lineWidth: 1.5 } });
      putLayer({ kind: 'geojson', id: 'kb-centroids', source: 'kb', label: 'KB results', data: centroids, style: { fill: [124, 58, 237, 235], line: [255, 255, 255, 255], pointRadius: 7 }, fitBounds: true });
      if (hits.length) fitView(centroids);
      pushMsg({ role: 'agent', text: hits.length ? `Found ${hits.length}:\n${hits.slice(0, 5).map((h) => `• ${h.title}`).join('\n')}` : `No matches for “${intent.query}”.` });
      return;
    }
    if (intent.kind === 'overpass') {
      const region = drawnRegion ?? viewportPolygon();
      if (!region) { pushMsg({ role: 'agent', text: 'Draw a region or zoom in and say “here”.' }); return; }
      setBusy(true);
      try { const fc = await queryOverpass(intent.preset, polygonBBox(region));
        putLayer({ kind: 'geojson', id: `overpass-${intent.preset.key}`, source: 'overpass', label: `OSM: ${intent.preset.label}`, data: fc, style: { fill: [16, 185, 129, 230], line: [16, 185, 129, 255], lineWidth: 2, pointRadius: 5 } });
        pushMsg({ role: 'agent', text: `Pulled ${fc.features.length} ${intent.preset.label}. ${stats(fc, areaKm2(region))}` });
      } catch (e: any) { pushMsg({ role: 'agent', text: `Overpass failed: ${e.message}` }); } finally { setBusy(false); }
      return;
    }
    if (intent.kind === 'relate') {
      const target = pickTarget(layersRef.current, intent.targetHint);
      if (!target) { pushMsg({ role: 'agent', text: 'Upload a GeoJSON or pull a layer first.' }); return; }
      setBusy(true);
      try { const fc = await queryOverpass(intent.preset, layerBBox(target.data));
        const sel = selectRelated(fc, target.data, intent.relation); const id = `relate-${intent.preset.key}-${target.id}`;
        putLayer({ kind: 'geojson', id, source: 'analysis', label: `${intent.preset.label} ∩ ${target.label}`, data: sel.fc, style: { fill: [37, 99, 235, 90], line: [37, 99, 235, 255], lineWidth: 3, pointRadius: 5 }, fitBounds: true });
        fitView(sel.fc.features.length ? sel.fc : target.data);
        pushMsg({ role: 'agent', text: `${fc.features.length} ${intent.preset.label} found; ${sel.fc.features.length} intersect “${target.label}”.` });
      } catch (e: any) { pushMsg({ role: 'agent', text: `Failed: ${e.message}` }); } finally { setBusy(false); }
      return;
    }
    if (intent.kind === 'analysis') {
      const target = pickTarget(layersRef.current, intent.targetHint);
      if (!target) { pushMsg({ role: 'agent', text: 'No layer to analyze yet.' }); return; }
      if (intent.op === 'heatmap') { putLayer({ ...target, id: `${target.id}-heat`, label: `heatmap(${target.label})`, render: 'heatmap' }); pushMsg({ role: 'agent', text: `Heatmap of ${target.label}.` }); return; }
      let out; let id;
      if (intent.op === 'buffer') { out = bufferFC(target.data, intent.km); id = `analysis-buffer-${target.id}`; }
      else if (intent.op === 'hull') { out = convexHull(target.data); id = `analysis-hull-${target.id}`; }
      else { const region = drawnRegion ?? viewportPolygon(); if (!region) { pushMsg({ role: 'agent', text: 'Draw a region to clip to.' }); return; } out = clipToRegion(target.data, region as Geometry); id = `analysis-clip-${target.id}`; }
      putLayer({ kind: 'geojson', id, source: 'analysis', label: `${intent.op}(${target.label})`, data: out.fc, style: { fill: [245, 158, 11, 70], line: [245, 158, 11, 255], lineWidth: 2, pointRadius: 5 } });
      pushMsg({ role: 'agent', text: out.summary });
      return;
    }
    pushMsg({ role: 'agent', text: `Not sure what to map for “${text}”. Try KB search, an OSM entity, a relation, or an analysis.` });
  }, [drawnRegion, putLayer, pushMsg, fitView]);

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
  useEffect(() => {
    if (!REPLAY_KEY) return;
    setSpatial(true);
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
    setReplayVerdict(layerVerdicts(replayMeta, new Set(layers.map((l) => l.id))));
    document.documentElement.dataset.replay = 'done';
  }, [replayMeta, turnsEnded, layers]);

  const onUpload = useCallback(async (files: File[]) => {
    // Always try to show GeoJSON on the map locally for instant feedback.
    // previews[i] is the layer files[i] drew, if it drew one.
    const previews: (string | undefined)[] = [];
    for (const [i, f] of files.entries()) {
      if (/\.(geo)?json$/i.test(f.name)) {
        try { const j = JSON.parse(await f.text());
          const fc: FeatureCollection = j.type === 'FeatureCollection' ? j : j.type === 'Feature' ? { type: 'FeatureCollection', features: [j] } : { type: 'FeatureCollection', features: [{ type: 'Feature', geometry: j, properties: {} }] };
          const name = f.name.replace(/\.(geo)?json$/i, '');
          putLayer({ kind: 'geojson', id: `upload-${name}`, source: 'upload', label: `Upload: ${name}`, data: fc, style: { fill: [239, 68, 68, 90], line: [239, 68, 68, 255], pointRadius: 6 }, fitBounds: true });
          previews[i] = `upload-${name}`;
          fitView(fc);
          // Remember the upload's extent so the agent can bound Overpass by "the geojson I uploaded".
          try { const bb = layerBBox(fc); uploadContext.current = `The uploaded file "${name}" covers bbox [${bb.map((x) => x.toFixed(4)).join(', ')}] (minLon,minLat,maxLon,maxLat, EPSG:4326).`; } catch { /* */ }
        } catch { /* not parseable geojson */ }
      }
    }
    if (mode === 'live') {
      try {
        const recs: FileRecord[] = await uploadFiles(files, asAgentConfig(), threadRef.current);
        for (const r of recs) if (r.file_id && r.filename) fileNames.current.set(r.file_id, r.filename);
        pendingFileIds.current.push(...recs.map((r) => r.file_id));
        sessionFileIds.current.push(...recs.map((r) => r.file_id));
        // The preview layer above was built from the local File, so it has no url and could
        // not survive a reload. Now that the same bytes live in the file store, record where
        // to re-fetch them so a restored session shows the upload too.
        //
        // Every upload is on the map already, as the preview above, so the artifact fallback must
        // not draw it again. It did, after any turn whose results carried the upload's download
        // record, and the agent's file listing carries it now that the upload names this
        // conversation. Registered by id, because the server's secure_filename rewrites names.
        for (const r of recs) {
          if (r.file_id) layerSourceFiles.current.add(r.file_id);
        }
        // Paired by POSITION, not by name. The route answers one record per file, in the order
        // sent, but names it by werkzeug's secure_filename: "My Data.geojson" comes back as
        // "My_Data.geojson", "roads(1).geojson" as "roads1.geojson". Matched by name, such a
        // preview never got its url and was stored inline, which INLINE_KEEP_BYTES drops past
        // 2 MB: a 3.8 MB upload reopened as "0 layer(s) restored, 1 no longer available".
        // A count that disagrees pairs nothing: a wrong pairing would restore one file's
        // geometry under another's name.
        if (recs.length === files.length) {
          recs.forEach((r, i) => {
            const id = previews[i];
            if (!id || !r.download_url) return;
            // The preview also takes the id the agent's layer of this file will carry (one
            // layer per source file), so the agent drawing the same upload restyles the preview
            // instead of drawing the same polygons a second time.
            const nextId = r.layer_id || id;
            // A layer already holding that id (the same file uploaded again, or already drawn by
            // the agent) gives way, so ids stay unique.
            setLayers((prev) => prev
              .filter((l) => l.id === id || l.id !== nextId)
              .map((l) => (
                l.id === id && l.kind === 'geojson'
                  ? { ...l, id: nextId, sourceUrl: r.download_url } : l)));
          });
        }
        pushMsg({ role: 'agent', text: `Uploaded ${recs.length} file(s) to the agent: ${recs.map((r) => r.filename).join(', ')}. They're attached to this conversation — ask me about them.` });
      } catch (e: any) { pushMsg({ role: 'agent', text: `Upload to agent failed: ${e.message}` }); }
    } else {
      pushMsg({ role: 'agent', text: `Loaded ${files.length} file(s) onto the map.` });
    }
  }, [mode, asAgentConfig, putLayer, fitView, pushMsg]);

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
    setMapVisible(true);
    pushMsg({ role: 'agent', text: c.blurb ? `${c.title}. ${c.blurb}` : `${c.title}.` });
    if (files.length) await onUpload(files);
  }, [resetConversation, pushMsg, onUpload, asAgentConfig]);

  return (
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
        {/* The Plugins tab's list sits in the same left column the Workflows tab uses, for the
            same reason: the conversation keeps its room, and carries across the tabs. */}
        {tab === 'plugins' && (
          <aside className={`demoside${demoOpen ? '' : ' closed'}`} aria-label="Plugins">
            <div hidden={!demoOpen}>
              <PluginPanel list={plugins ?? null} loading={plugins === undefined && mode === 'live'}
                openPanelId={openPanel?.id ?? null}
                onTogglePanel={(row) => {
                  const opening = openPanel?.id !== row.id && !!row.panel;
                  setOpenPanel(opening ? { id: row.id, panel: row.panel! } : null);
                  if (!opening || row.panel?.widget !== 'rs-embed-operations') return;
                  // The operations are ABOUT the map: there is no drawing a region on a map
                  // that is not on screen, so opening the panel opens the map. Closing it does
                  // not close the map again; by then the user may have put something on it.
                  setMapVisible(true);
                  // Land on the subject, but only when there is nothing of the user's to
                  // displace. fitView carries the waiting: the map may not have loaded yet.
                  if (!layers.length && !drawnRegion) fitView(bboxToFC(CHAMPAIGN_URBANA));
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
                      title="Show the plugins" aria-label="Show the plugins">
                <span>Plugins</span>
              </button>
            )}
          </aside>
        )}
        {/* MOUNT the map only while it is shown. Hiding it with display:none left it mounted
            at ~40x30 and MapLibre never fired `load`: window.__map stayed unset and the
            canvas painted nothing (observed 400x300 inside an 820x646 container). */}
        {mapVisible && (
          <div className="mapwrap" id="mapwrap" ref={mapBoxRef}>
            {/* The layer manager floats over the MAP, so it has to be positioned against the map
                pane. As a sibling of .mapwrap its containing block was .workspace — the full
                width of BOTH panes — so a narrow map pushed it across the seam and over the
                transcript, where its z-index 5 beats a static .chat. .mapwrap is already
                position:relative, so this costs no CSS. */}
            <LeftPanel
              layers={layers} selected={selected}
              onToggleLayer={toggleLayer} onRemoveLayer={removeLayerById}
              onFitLayer={fitLayer} onSetOpacity={setLayerOpacity} onClearSelection={() => setSelected(null)}
            />
            {mapBoxReady && (
              <AgentMap
                layers={layers} drawnRegion={drawnRegion} drawPreview={drawPreview}
                onMapClick={onMapClick} onHover={() => {}} onFeatureClick={onFeatureClick}
                onReady={() => {
                  const fc = pendingFit.current;
                  pendingFit.current = null;
                  if (fc) fitView(fc);
                }}
                onResize={refitAfterResize}
                onRegionPreview={onRegionPreview}
                onRegionDrawn={onRegionDrawn}
              />
            )}
          </div>
        )}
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
              // One settle pass, once the browser has laid the new width out. The per-frame refit
              // was suppressed above; and a fitBounds still easing when the drag began was framed
              // for the pre-drag width — MapLibre skips its own stop() for the whole 800ms of an
              // ease, so nothing else would ever correct it.
              requestAnimationFrame(() => {
                const m = (window as any).__map;
                if (m) { try { m.resize(); } catch { /* */ } }
                refitAfterResize();
              });
            }}
          />
        )}
        <ChatPanel
          messages={messages} busy={busy} tab={tab} hasRegion={!!drawnRegion} layers={layers}
          mapVisible={mapVisible} onToggleMap={() => setMapVisible((v) => !v)}
          createMode={createMode} onToggleCreate={() => setCreateMode((v) => !v)}
          models={models}
          rsTools={tab === 'plugins' && rsTools}
          declaredPanel={tab === 'plugins' && openPanel?.panel.slot === 'composer' && openPanel.panel.elements
            ? openPanel.panel : null}
          mode={mode} cfg={cfg} spatial={spatial} showSettings={showSettings && !demoMode && !tokenMode} resolveUrl={resolveUrl}
          onSend={runAgent}
        onStop={stopTurn}
          onClearRegion={() => { setDrawnRegion(null); pushMsg({ role: 'agent', text: 'Region cleared.' }); }}
          onUpload={onUpload}
          onSetMode={setMode} onSetCfg={setCfg}
          onSetSpatial={setSpatial}
          seed={demoSeed}
        />
      </div>
    </div>
  );
}

function short(v: any): string { try { const s = typeof v === 'string' ? v : JSON.stringify(v); return s.length > 80 ? s.slice(0, 80) + '…' : s; } catch { return ''; } }

/** True once every promise has settled, false if `ms` passes first. */
async function settledWithin(ps: Promise<unknown>[], ms: number): Promise<boolean> {
  if (!ps.length) return true;
  let timer: ReturnType<typeof setTimeout> | undefined;
  try {
    return await Promise.race([
      Promise.allSettled(ps).then(() => true),
      new Promise<boolean>((resolve) => { timer = setTimeout(() => resolve(false), ms); }),
    ]);
  } finally {
    clearTimeout(timer);
  }
}

type VectorLayer = Extract<LayerArtifact, { kind: 'geojson' }>;
// Buffer / hull / clip / relate all read `.data`, so only a vector layer can be their
// target. Narrowing here keeps every caller honest instead of guarding at each use.
function pickTarget(all: LayerArtifact[], hint: string): VectorLayer | null {
  const layers = all.filter((l): l is VectorLayer => l.kind === 'geojson');
  if (!layers.length) return null;
  const h = hint.toLowerCase();
  const pool = layers.filter((l) => l.source !== 'analysis');
  const base = pool.length ? pool : layers;
  if (/\b(upload|uploaded|geojson|my data|my layer)\b/.test(h)) { const up = [...base].reverse().find((l) => l.source === 'upload'); if (up) return up; }
  const byWord = base.find((l) => h.includes(l.source) || h.split(/\s+/).some((w) => w.length > 3 && l.label.toLowerCase().includes(w)));
  return byWord ?? base[base.length - 1];
}
