/**
 * Local chat-session history: past conversations, their map layers, and enough identity to
 * carry one on.
 *
 * IndexedDB rather than localStorage. A transcript holds rendered answer HTML and a trace per
 * turn, so a handful of sessions passes localStorage's ~5 MB ceiling, and localStorage writes
 * synchronously on the main thread — which would stutter the map mid-stream.
 *
 * Layers are stored as DESCRIPTORS with their source url, never as geometry. A 15 MB heatmap
 * would otherwise be duplicated into the browser's storage on every turn; instead the file
 * store keeps it (retention is disabled server-side, so the url stays good) and restore
 * re-fetches through the same path the live `map_layer` event uses.
 *
 * Nothing here is authoritative. The server already owns conversational memory keyed by
 * `memoryId`; this is the client remembering which conversations exist, which it currently
 * forgets on reload. That is also why the shape is deliberately server-shaped: moving it behind
 * a per-user endpoint later means swapping the transport, not the record.
 */

import type { FeatureCollection } from 'geojson';
import type { LayerArtifact } from './contracts';
import type { ChatMessage } from './components/ChatPanel';
import { renderMarkdown } from './markdown';
import { TRY_RUN } from './tryRun';

const DB_NAME = 'iguide-map-ui';
const DB_VERSION = 1;
const STORE = 'sessions';

/** A stored layer is restorable one of two ways: a `sourceUrl` to re-fetch (the usual case,
 *  and the only sane one for a 15 MB heatmap), or — for a layer delivered inline with no url
 *  behind it — its own small geometry. One of the two must be present or the layer is lost. */
export type StoredLayer = Omit<Extract<LayerArtifact, { kind: 'geojson' }>, 'data'> & {
  data?: FeatureCollection;
  sourceUrl?: string;
} | Extract<LayerArtifact, { kind: 'raster' }>;

export interface StoredSession {
  id: string;
  title: string;
  createdAt: number;
  updatedAt: number;
  /** Whose conversation this is, when the deployment identifies anyone.
   *
   *  IndexedDB is per-ORIGIN, not per-user: signing out of the platform does not touch it, so
   *  without this the next person to use the browser opens the previous person's conversations.
   *  Observed live — logged out, history still there. Undefined on a record written by a
   *  deployment with no identity (dev, demo), which stays visible exactly as before. */
  ownerId?: string | null;
  /** Agent-side identity: replaying these continues the conversation rather than starting one. */
  threadId: string;
  memoryId?: string | null;
  messages: ChatMessage[];
  layers: StoredLayer[];
  /** EVERY file uploaded in this session, not just the last turn's. The analysis tools only
   *  load when files are attached, so a session restored without these silently loses them. */
  fileIds: string[];
  region?: unknown;
  model?: string;
  provider?: string;
}

export type SessionSummary = Pick<StoredSession,
  'id' | 'title' | 'createdAt' | 'updatedAt' | 'threadId'> & {
  messageCount: number;
  layerCount: number;
  fileCount: number;
  /** The turn it waits for, if it was saved before the reply had come (`waitingFor`). */
  turnKey?: string;
};

function open(): Promise<IDBDatabase> {
  return new Promise((resolve, reject) => {
    const req = indexedDB.open(DB_NAME, DB_VERSION);
    req.onupgradeneeded = () => {
      const db = req.result;
      if (!db.objectStoreNames.contains(STORE)) {
        const os = db.createObjectStore(STORE, { keyPath: 'id' });
        os.createIndex('updatedAt', 'updatedAt');
      }
    };
    req.onsuccess = () => resolve(req.result);
    req.onerror = () => reject(req.error);
  });
}

function tx<T>(mode: IDBTransactionMode, run: (store: IDBObjectStore) => IDBRequest<T>): Promise<T> {
  return open().then((db) => new Promise<T>((resolve, reject) => {
    const t = db.transaction(STORE, mode);
    const req = run(t.objectStore(STORE));
    req.onsuccess = () => resolve(req.result as T);
    req.onerror = () => reject(req.error);
    t.oncomplete = () => db.close();
  }));
}

/** Drop geometry and any transient fields; keep what restore needs. */
/** Above this, inline geometry is dropped rather than stored: a layer this big came from a
 *  file and has a `sourceUrl` to re-fetch, and IndexedDB is not the place for 15 MB of
 *  coordinates. Inline-DELIVERED layers (overpass_search, spatial_search) arrive in the SSE
 *  event itself, so they are small by construction and have no url at all — dropping their
 *  geometry made them silently unrestorable, which read as "history lost my layers". */
const INLINE_KEEP_BYTES = 2_000_000;

export function toStoredLayer(a: LayerArtifact): StoredLayer {
  if (a.kind === 'raster') return { ...a };
  const { data, ...rest } = a as Extract<LayerArtifact, { kind: 'geojson' }> & {
    sourceUrl?: string;
  };
  if (rest.sourceUrl) return { ...rest, data: undefined };   // re-fetchable: store the pointer
  // No url: geometry is the only copy. Keep it if it is small enough to be worth keeping.
  let keep: typeof data | undefined;
  try {
    if (data && JSON.stringify(data).length <= INLINE_KEEP_BYTES) keep = data;
  } catch { /* unserialisable — treat as too big */ }
  return { ...rest, data: keep };
}

/** The markdown an answer was rendered from, or undefined when the message does not carry it.
 *  `markdown` is stored from S9.12.1 on. Before that the only copy is the terminal result the
 *  message kept as `response`, whose `answer` is the text the live turn rendered. */
export function answerMarkdown(m: ChatMessage): string | undefined {
  if (typeof m.markdown === 'string' && m.markdown) return m.markdown;
  const r = m.response;
  const a = r && typeof r === 'object' ? (r.answer || r.final_answer) : undefined;
  return typeof a === 'string' && a ? a : undefined;
}

/**
 * Re-render each saved answer from its markdown, so a renderer fix reaches conversations saved
 * before it. The saved `html` is what the renderer of the day produced: S9.12 fixed numbered
 * lists that came out as one-item lists, and a conversation saved before it still read "1." on
 * every item when reopened from History, beside a new answer numbered 1 to 8.
 *
 * Only a finished answer that was rendered (`html` set). A streaming message, an error (no
 * html, a `⚠` text) and an answer with no stored markdown keep exactly what was saved.
 */
/** A saved transcript without the lines the page wrote about it (stage 183.1): ``notice``
 *  messages, and the "Continuing "…" — N messages, …" line every reopen used to append, which
 *  conversations saved before then still carry, one per reopen. */
// Lines older pages saved as if they were messages: the reopen line (before stage 183.1), and the
// refused-edit line stage 183 saved without the notice flag (found on the prototype server: a
// conversation of 2 turns counted 6 messages).
const LEGACY_NOTICE = /^(Continuing ".*" — \d+ messages|⚠ The message was not edited: )/;

export function withoutPageNotices(messages: ChatMessage[]): ChatMessage[] {
  return messages.filter((m) => !m.notice
    && !(m.role === 'agent' && !m.markdown && !m.html && LEGACY_NOTICE.test(m.text || '')));
}

export function rerenderMessages(messages: ChatMessage[],
                                 resolveUrl: (u: string) => string): ChatMessage[] {
  return messages.map((m) => {
    if (m.role !== 'agent' || m.streaming || !m.html) return m;
    const md = answerMarkdown(m);
    if (!md) return m;
    try {
      return { ...m, html: renderMarkdown(md, resolveUrl) };
    } catch {
      return m;                 // a renderer failure must not lose the saved answer
    }
  });
}

/** What a reply says that never came. */
export const NO_ANSWER = 'The reply ended before an answer arrived. Ask it again.';

/** The turn whose reply a saved conversation still waits for, and the place of that reply: the last one that was saved
 *  while it streamed. What a panel button ran meanwhile stands after it. */
export function waitingFor(messages: ChatMessage[]): { key: string; at: number } | undefined {
  for (let at = messages.length - 1; at >= 0; at--) {
    const { streaming, turnKey } = messages[at];
    if (streaming && turnKey) return { key: turnKey, at };
  }
  return undefined;
}

/** A saved transcript whose unfinished replies say so, except the one that can still be read. Pages before stage 361
 *  saved some without a turn's name (S9.8), and they reopened as "thinking…" for ever. */
export function closeUnread(messages: ChatMessage[]): ChatMessage[] {
  const open = waitingFor(messages)?.at;
  return messages.map((m, i) => (m.streaming && i !== open
    ? { ...m, streaming: false, turnKey: undefined, progress: undefined, text: m.text || NO_ANSWER } : m));
}

/** The conversation this tab shows, which a reload comes back to. A tab's own: a new one starts anew. The page that
 *  tries a change is a frame of this tab, and leaves it alone. */
const OPEN_HERE = 'iguide-open-conversation';
export function openHere(): string | null {
  try { return sessionStorage.getItem(OPEN_HERE); } catch { return null; }
}
export function rememberOpen(id: string | null): void {
  if (TRY_RUN) return;
  try { if (id) sessionStorage.setItem(OPEN_HERE, id); else sessionStorage.removeItem(OPEN_HERE); } catch { /* a reload starts anew */ }
}

/** First user message, trimmed — the same thing a person would call the conversation. */
export function titleFor(messages: ChatMessage[]): string {
  const first = messages.find((m) => m.role === 'user' && (m.text || '').trim());
  const raw = (first?.text || '').trim().replace(/\s+/g, ' ');
  if (!raw) return 'New conversation';
  return raw.length > 72 ? `${raw.slice(0, 71)}…` : raw;
}

export async function saveSession(s: StoredSession): Promise<void> {
  try {
    await tx('readwrite', (store) => store.put(s) as unknown as IDBRequest<void>);
  } catch (err) {
    // History is a convenience: never let a storage failure break the conversation itself.
    console.warn('[sessions] save failed', err);
  }
}

/**
 * Whether one stored conversation belongs to this viewer.
 *
 * Two rules, and they are the whole of it:
 *
 *   an OWNED record   -> only its owner, and nobody when nobody is signed in
 *   an UNOWNED record -> anyone, so a conversation started before sign-in is not orphaned
 *                        by signing in, and dev/demo (which stamp no owner) are unchanged
 *
 * The second half of the first rule is the correction. This used to read
 * `!viewer || !record.ownerId || record.ownerId === viewer`, which let a null viewer through
 * unconditionally — and `null` means two different things: "this deployment identifies nobody"
 * in dev and demo, but "nobody is signed in *yet*" in token mode. On a browser where someone
 * had been signed in, opening the page signed out listed their conversation titles back. Found
 * live, on the deployment's first minutes in token mode: `History (27)` beside a `Sign in`
 * button.
 *
 * Another person's records are hidden, never deleted. They are that person's data, this is
 * their browser too, and quietly destroying it would be worse than hiding it.
 */
export function visibleTo(record: { ownerId?: string | null }, viewer?: string | null): boolean {
  return !record.ownerId || record.ownerId === viewer;
}

/** Conversations this viewer may see, newest first. */
export async function listSessions(viewer?: string | null): Promise<SessionSummary[]> {
  try {
    const all = await tx<StoredSession[]>('readonly', (store) => store.getAll() as IDBRequest<StoredSession[]>);
    return (all || [])
      .filter((s) => visibleTo(s, viewer))
      .map((s) => ({
        id: s.id, title: s.title, createdAt: s.createdAt, updatedAt: s.updatedAt,
        threadId: s.threadId,
        messageCount: (s.messages || []).length,
        layerCount: (s.layers || []).length,
        fileCount: (s.fileIds || []).length,
        turnKey: waitingFor(s.messages || [])?.key,
      }))
      .sort((a, b) => b.updatedAt - a.updatedAt);
  } catch (err) {
    console.warn('[sessions] list failed', err);
    return [];
  }
}

/** Read one conversation. `viewer` is checked for the same reason the list filters: a stale id
 *  in a URL or in React state must not open someone else's transcript after a user switch. */
export async function loadSession(id: string, viewer?: string | null): Promise<StoredSession | null> {
  try {
    const found = (await tx<StoredSession>('readonly',
      (store) => store.get(id) as IDBRequest<StoredSession>)) || null;
    if (!found) return null;
    // Same rule as the list, and the same correction: a signed-out viewer must not open an
    // owned transcript either, or a stale id in React state reopens the last user's session.
    if (!visibleTo(found, viewer)) return null;
    return found;
  } catch (err) {
    console.warn('[sessions] load failed', err);
    return null;
  }
}

export async function deleteSession(id: string): Promise<void> {
  try {
    await tx('readwrite', (store) => store.delete(id) as unknown as IDBRequest<void>);
  } catch (err) {
    console.warn('[sessions] delete failed', err);
  }
}

/** Which local records are copies of one server conversation. In token mode a History row's id
 *  is the server's `memoryId`, but this store is keyed by the client's own session id and keeps
 *  the memoryId as a field, so deleting by the row's id alone removed nothing at all. One whose
 *  first reply never came back has no memoryId yet: the server knows it by its thread. */
export function localCopiesOf(records: Pick<StoredSession, 'id' | 'memoryId' | 'threadId'>[],
                              memoryId: string): string[] {
  if (!memoryId) return [];
  return records.filter((r) => [r.id, r.memoryId, r.threadId].includes(memoryId)).map((r) => r.id);
}

/** Remove this browser's copies of a server conversation, after the server has deleted it. */
export async function deleteLocalCopies(memoryId: string): Promise<void> {
  try {
    const all = await tx<StoredSession[]>('readonly', (store) => store.getAll() as IDBRequest<StoredSession[]>);
    for (const id of localCopiesOf(all || [], memoryId)) await deleteSession(id);
  } catch (err) {
    console.warn('[sessions] delete failed', err);
  }
}

export function newSessionId(): string {
  const rand = Math.random().toString(36).slice(2, 10);
  return `sess-${Date.now().toString(36)}-${rand}`;
}
