// One turn's events, over as many connections as it takes (architecture stage 361).
//
// A turn that was asked for with a key runs to its end at the server, whoever reads it, and its events are
// numbered (gateway/turn_jobs.py). So a connection that breaks, because the network changed, the laptop slept
// or a proxy gave up, loses nothing: the turn is read on after the last event that arrived. What an event means
// is agentClient.ts's business.

type Body = ReadableStream<Uint8Array>;

export interface TurnSource {
  /** The request that asks for the turn. Missing for a turn that was asked for before. */
  ask?: (signal: AbortSignal) => Promise<Body>;
  /** The turn's events after number `after`. Missing for a turn without a key, which ends with its connection. */
  read?: (after: number, signal: AbortSignal) => Promise<Body>;
}

export interface TurnReader {
  onBlock: (block: string) => void;
  /** A connection broke, and the turn is being taken up again. Or the server is being updated, and the request is sent
   *  again until it is back. Each is said once. */
  onLost?: (updating: boolean) => void;
  /** Aborted when the page stops listening. */
  signal?: AbortSignal;
  /** Whether the server has begun the turn, as far as its events tell. */
  begun?: () => boolean;
  times?: typeof TIMES;
}

/** The server cannot answer just now: it is starting, or a proxy finds nothing behind it. */
export class Unavailable extends Error {
  /** `updating`: the server itself says that it is being updated (gateway/pause.py). It began nothing. */
  constructor(message: string, readonly updating = false) { super(message); }
}

/** The server has no such turn, or no longer has it. */
export class NoSuchTurn extends Error {}

export const TIMES = {
  /** A connection that brings nothing for this long is broken. The server sends a comment every 15 s. */
  quietMs: 60_000,
  /** How often a request that reaches nobody is sent before its error is shown: for a minute and a half, which is
   *  longer than the server takes to start. */
  asks: 10,
  /** The waits between tries; the last one repeats. */
  waitMs: [1_000, 2_000, 4_000, 8_000, 15_000],
};

const END = ': end';

/** Read a turn to its end. Rejects as soon as `signal` is aborted, and with an error that trying again would not
 *  help (a refusal, or one from `onBlock`). A lost connection is not one of those, for as long as the page is open. */
export function readTurn(from: TurnSource, to: TurnReader): Promise<void> {
  const reading = follow(from, to);
  const { signal } = to;
  if (!signal) return reading;
  reading.catch(() => { /* after `signal`, nobody is left to tell */ });
  return Promise.race([reading, new Promise<never>((_, reject) => {
    const stop = () => reject(new DOMException('The page stopped listening', 'AbortError'));
    if (signal.aborted) stop(); else signal.addEventListener('abort', stop, { once: true });
  })]);
}

async function follow(from: TurnSource, to: TurnReader): Promise<void> {
  const times = to.times ?? TIMES;
  // A page that stops listening before the turn has begun cannot know what became of it. So the request is held
  // until it has: then Stop has an id to cancel, and a page that comes back finds the turn.
  let updating = false;     // the last request was refused for an update, so nothing became of it
  const held = () => !!from.read && !updating && !to.begun?.();
  const done = () => !!to.signal?.aborted && !held();
  let last = 0;             // the newest event's number
  let heard = false;        // whether any event came
  let tries = 0;            // since the last one that did
  let nobody = 0;           // how many of them, in a row, reached nobody
  let told: boolean | undefined;      // what `onLost` was told
  while (!done()) {
    updating = false;
    const conn = new AbortController();
    const leave = () => { if (done()) conn.abort(); };
    to.signal?.addEventListener('abort', leave);
    let quiet: ReturnType<typeof setTimeout> | undefined;
    let silent = false;
    const listen = () => {
      clearTimeout(quiet);
      if (from.read) quiet = setTimeout(() => { silent = true; conn.abort(); }, times.quietMs);
    };
    // Only what the network does is a lost connection. An error in handling an event is passed on.
    let lost: unknown;
    const network = async <T>(p: Promise<T>): Promise<T | undefined> => {
      try { return await p; } catch (e) {
        if (!(silent || done() || e instanceof TypeError || e instanceof Unavailable)) throw e;
        lost = e;
        return undefined;
      }
    };
    try {
      listen();
      // The same request again is the same turn, so until something came of it, it can simply be sent again.
      const body = await network(!heard && from.ask ? from.ask(conn.signal) : from.read!(last, conn.signal));
      const reader = body?.getReader();
      const text = new TextDecoder();
      let rest = '';
      while (reader) {
        const got = await network(reader.read());
        if (!got || got.done) break;
        listen();
        const blocks = (rest + text.decode(got.value, { stream: true })).split('\n\n');
        rest = blocks.pop()!;
        for (const block of blocks) {
          if (block === END) return;
          if (!block.trim() || block.startsWith(':')) continue;
          heard = true;
          tries = 0;
          told = undefined;
          last = Number(/^id: (\d+)$/m.exec(block)?.[1] ?? last);
          to.onBlock(block);
          if (done()) return;
        }
      }
      if (lost === undefined && !last && (heard || !from.read)) {
        // Nothing is numbered: no key, a server from before stage 361, or a refusal. The connection's end is the turn's.
        if (rest.trim()) to.onBlock(rest);
        return;
      }
    } catch (e) {
      if (e instanceof NoSuchTurn) return;
      throw e;
    } finally {
      clearTimeout(quiet);
      to.signal?.removeEventListener('abort', leave);
      conn.abort();
    }
    updating = lost instanceof Unavailable && lost.updating;
    if (done()) return;
    if (!from.read) throw lost;
    tries += 1;
    nobody = updating ? 0 : nobody + 1;
    if (!heard && from.ask && !silent && nobody >= times.asks) {
      throw lost ?? new Error('the connection closed before the reply began');
    }
    // That the server goes away is part of an update.
    if (lost !== undefined && !told && told !== updating) to.onLost?.(told = updating);
    await new Promise((r) => setTimeout(r, times.waitMs[Math.min(tries, times.waitMs.length) - 1]));
  }
}
