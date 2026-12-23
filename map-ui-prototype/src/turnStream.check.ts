/** A runnable check of how a turn is read over connections that break. `npm run check:turnstream`.
 *
 * A connection breaks where no developer sees it: a laptop sleeps, a proxy gives up, the server is replaced. Read
 * wrongly, the page repeats events, loses the answer, asks the question twice, or waits for ever.
 */
import { streamChat, type AgentConfig } from './agentClient';
import { NoSuchTurn, readTurn, TIMES, Unavailable, type TurnReader } from './turnStream';

let bad = 0;
const eq = (label: string, got: unknown, want: unknown) => {
  const ok = JSON.stringify(got) === JSON.stringify(want);
  if (!ok) bad++;
  console.log(`${ok ? 'ok  ' : 'FAIL'} ${label}: got ${JSON.stringify(got)}`);
};

const FAST: typeof TIMES = { quietMs: 60, asks: 3, waitMs: [1, 1, 2] };
const bytes = new TextEncoder();
const ev = (n: number | null, name: string) => `${n ? `id: ${n}\n` : ''}event: ${name}\ndata: {}\n\n`;
const END = ': end\n\n';

/** What a connection does after what it sent: it closes, breaks, or stays open and silent. */
type Then = 'close' | 'break' | 'silence';
type Conn = { sends: (string | Uint8Array)[]; then: Then };
const conn = (then: Then, ...sends: (string | Uint8Array)[]): Conn => ({ sends, then });

function body({ sends, then }: Conn, signal: AbortSignal): ReadableStream<Uint8Array> {
  const left = sends.map((s) => (typeof s === 'string' ? bytes.encode(s) : s));
  return new ReadableStream({
    start: (c) => signal.addEventListener('abort', () => { try { c.error(new DOMException('aborted', 'AbortError')); } catch { /* closed */ } }),
    pull: (c) => {
      const next = left.shift();
      if (next) { c.enqueue(next); return undefined; }
      if (then === 'close') { c.close(); return undefined; }
      if (then === 'break') { c.error(new TypeError('network error')); return undefined; }
      return new Promise(() => { /* nothing comes */ });
    },
  });
}

/** A server that answers with one step after another, and what the page made of it. */
function turn(steps: (Conn | Error)[], opts: { keyed?: boolean; resumed?: boolean; signal?: AbortSignal; onBlock?: (b: string) => void } = {}) {
  const calls: string[] = [];
  const heard: string[] = [];
  const told: string[] = [];
  let open = 0;
  let begun = false;
  const answer = (call: string) => async (signal: AbortSignal) => {
    calls.push(call);
    const step = steps.shift();
    if (!step) throw new Error(`nothing is left to answer "${call}"`);
    if (step instanceof Error) throw step;
    open += 1;
    signal.addEventListener('abort', () => { open -= 1; });
    return body(step, signal);
  };
  const to: TurnReader = {
    onBlock: (b) => { const name = /event: (\w+)/.exec(b)![1]; heard.push(name); begun ||= name === 'turn'; opts.onBlock?.(b); },
    onLost: (updating) => { told.push(updating ? 'updating' : 'lost'); },
    begun: () => begun, signal: opts.signal, times: FAST,
  };
  const done = readTurn({
    ask: opts.resumed ? undefined : answer('ask'),
    read: opts.keyed === false ? undefined : (after, signal) => answer(`after ${after}`)(signal),
  }, to).then(() => 'read', (e: Error) => `${e.name}: ${e.message}`);
  return { calls, heard, done, told, lost: () => told.length, open: () => open };
}
const pause = (ms: number) => new Promise((r) => setTimeout(r, ms));

// --- a turn that is not disturbed ---------------------------------------------------------------
let t = turn([conn('silence', ev(1, 'turn'), ': keepalive\n\n', ev(2, 'answer'), ev(3, 'result'), END)]);
eq('a turn is read to its end mark', [await t.done, t.heard], ['read', ['turn', 'answer', 'result']]);
eq('  ...over one connection, which is then closed', [t.calls, t.open(), t.lost()], [['ask'], 0, 0]);

const euro = bytes.encode('event: note\ndata: {"t":"€"}\n\n');
let text = '';
t = turn([conn('close', euro.slice(0, 26), euro.slice(26), END)], { onBlock: (b) => { text = b; } });
eq('a character cut in two by the network is whole', [await t.done, text.includes('€')], ['read', true]);

// --- a connection that breaks -------------------------------------------------------------------
t = turn([conn('break', ev(1, 'turn'), ev(2, 'tool_call')), conn('close', ev(3, 'answer'), END)]);
eq('a broken connection is taken up after the last event', [await t.done, t.calls], ['read', ['ask', 'after 2']]);
eq('  ...no event comes twice, and the page is told once', [t.heard, t.lost()], [['turn', 'tool_call', 'answer'], 1]);
t = turn([conn('break', ev(1, 'turn')), conn('break', ev(2, 'tool_call')), conn('close', ev(3, 'answer'), END)]);
eq('  ...and told again when it breaks again', [await t.done, t.lost()], ['read', 2]);

t = turn([conn('break', ev(1, 'turn')), new TypeError('Failed to fetch'), new Unavailable('HTTP 502'), new TypeError('Failed to fetch'),
          new TypeError('Failed to fetch'), conn('close', ev(2, 'answer'), END)]);
eq('a server that is away for long is waited for', [await t.done, t.heard, t.lost()], ['read', ['turn', 'answer'], 1]);

t = turn([conn('close', ev(1, 'turn')), conn('close', ev(2, 'answer'), END)]);
eq('a connection that closes without the end mark is taken up, and that is no loss to tell of',
   [await t.done, t.calls, t.heard, t.lost()], ['read', ['ask', 'after 1'], ['turn', 'answer'], 0]);

t = turn([conn('silence', ev(1, 'turn')), conn('close', ev(2, 'answer'), END)]);
eq('a silent connection is given up and taken up again', [await t.done, t.calls, t.open()], ['read', ['ask', 'after 1'], 0]);

t = turn([conn('close', ev(1, 'turn'), ev(null, 'error'), END)]);
eq('an event without a number is an event like the others', [await t.done, t.heard], ['read', ['turn', 'error']]);

// --- the request itself -------------------------------------------------------------------------
t = turn([new TypeError('Failed to fetch'), conn('close'), conn('close', ev(1, 'turn'), ev(2, 'answer'), END)]);
eq('a request that reached nobody is sent again', [await t.done, t.calls, t.heard], ['read', ['ask', 'ask', 'ask'], ['turn', 'answer']]);
t = turn([new TypeError('Failed to fetch'), new TypeError('Failed to fetch'), new TypeError('Failed to fetch')]);
eq('  ...and not for ever', [await t.done, t.calls.length], ['TypeError: Failed to fetch', 3]);
const waits = Array.from({ length: TIMES.asks - 1 }, (_, i) => TIMES.waitMs[Math.min(i, TIMES.waitMs.length - 1)]);
eq('  ...but for longer than a server takes to start', waits.reduce((all, ms) => all + ms) >= 60_000, true);
t = turn([new Error('HTTP 429: the daily limit is used up')]);
eq('a refusal is not asked again', [await t.done, t.calls.length], ['Error: HTTP 429: the daily limit is used up', 1]);

// --- a server that is being updated -------------------------------------------------------------
const updating = () => new Unavailable('HTTP 503: The agent is being updated.', true);
t = turn([updating(), updating(), updating(), updating(), new Unavailable('HTTP 502'), new TypeError('Failed to fetch'),
          conn('close', ev(1, 'turn'), ev(2, 'answer'), END)]);
eq('a question that comes during an update is sent until it is answered', [await t.done, t.calls.length, t.heard], ['read', 7, ['turn', 'answer']]);
eq('  ...and the page is told once, and not of a lost connection too', t.told, ['updating']);
t = turn([updating(), new Unavailable('HTTP 502'), new Unavailable('HTTP 502'), new Unavailable('HTTP 502')]);
eq('  ...but not for ever by a server that does not come back', [await t.done, t.calls.length], ['Error: HTTP 502', 4]);
t = turn([new TypeError('Failed to fetch'), updating(), conn('close', ev(1, 'turn'), END)]);
eq('a page that lost the connection first is told both', [await t.done, t.told], ['read', ['lost', 'updating']]);
t = turn([updating()], { keyed: false });
eq('a turn without a key is not sent again', [await t.done, t.calls.length], ['Error: HTTP 503: The agent is being updated.', 1]);

// --- a turn taken up from a record --------------------------------------------------------------
t = turn([conn('close', ev(1, 'turn'), ev(2, 'answer'), END)], { resumed: true });
eq('a turn asked for before is read from its start', [await t.done, t.calls, t.heard], ['read', ['after 0'], ['turn', 'answer']]);
t = turn([new TypeError('x'), new TypeError('x'), new TypeError('x'), new TypeError('x'), conn('close', ev(1, 'turn'), END)], { resumed: true });
eq('  ...however long the server is away', [await t.done, t.calls.length], ['read', 5]);
t = turn([new NoSuchTurn()], { resumed: true });
eq('  ...and one the server no longer has ends without an answer', [await t.done, t.heard], ['read', []]);

// --- servers and turns without numbers ----------------------------------------------------------
t = turn([conn('close', ev(null, 'turn'), 'event: answer\ndata: {}')]);
eq('nothing is numbered: the connection\'s end is the turn\'s, its last event included', [await t.done, t.calls, t.heard],
   ['read', ['ask'], ['turn', 'answer']]);
t = turn([conn('break', ev(null, 'turn'))], { keyed: false });
eq('a turn without a key ends with its connection', [await t.done, t.calls], ['TypeError: network error', ['ask']]);

// --- a page that stops listening ----------------------------------------------------------------
let stop = new AbortController();
t = turn([conn('silence', ev(1, 'turn'))], { signal: stop.signal });
await pause(10);
stop.abort();
eq('a page that stops listening is free at once', await t.done, 'AbortError: The page stopped listening');
await pause(5);
eq('  ...and its connection is closed', [t.open(), t.calls], [0, ['ask']]);

stop = new AbortController();
t = turn([conn('silence', ev(1, 'status')), conn('silence', ev(2, 'turn'))], { signal: stop.signal });
await pause(10);
stop.abort();
eq('one that stops before the turn began is free at once too', await t.done, 'AbortError: The page stopped listening');
eq('  ...while the request is held', t.open(), 1);
await pause(90);
eq('  ...until the turn has begun, so that it can be stopped, or found again', [t.heard, t.open(), t.calls],
   [['status', 'turn'], 0, ['ask', 'after 1']]);

stop = new AbortController();
t = turn([new Unavailable('HTTP 502'), conn('silence', ev(1, 'turn'))], { resumed: true, signal: stop.signal });
stop.abort();
await t.done;
await pause(20);
eq('  ...and so it is with a turn that was asked for before', [t.heard, t.open()], [['turn'], 0]);

stop = new AbortController();
t = turn([updating(), updating(), updating(), updating(), updating(), updating(), updating()], { signal: stop.signal });
await pause(3);
stop.abort();
await t.done;
const sent = t.calls.length;
await pause(20);
eq('a question that waits for an update is not sent once its page stops listening', [t.calls.length - sent, sent < 7], [0, true]);

stop = new AbortController();
t = turn([updating(), conn('silence', ev(1, 'status')), conn('silence', ev(2, 'turn'))], { signal: stop.signal });
await pause(10);
stop.abort();
await t.done;
eq('  ...and a try that was on its way is held like any other', t.open(), 1);
await pause(90);
eq('  ...until the turn has begun', [t.heard, t.open()], [['status', 'turn'], 0]);

t = turn([conn('silence', ev(1, 'turn'))], { onBlock: () => { throw new TypeError('a mistake in the page'); } });
eq('a mistake in handling an event is not a lost connection', [await t.done, t.calls], ['TypeError: a mistake in the page', ['ask']]);

// --- the answers themselves, read by the page's client -------------------------------------------
async function asks(turnKey: string | undefined, ...answers: Response[]) {
  const told: string[] = [];
  (globalThis as unknown as { fetch: unknown }).fetch = async () => answers.shift()!;
  const done = await streamChat('q', { threadId: 't', turnKey }, { endpoint: '/agent/chat/stream', apiKey: '' } as AgentConfig,
                                { onTrace: (l) => told.push(l.text) }).then((r) => r.answer, (e: Error) => e.message);
  return [done, told];
}
const updated = () => new Response(JSON.stringify({ error: 'The agent is being updated.', code: 'being_updated' }), { status: 503 });
eq('the page knows by its code that the server is being updated, and says so',
   await asks('turn-0123456789abcdef', updated(), new Response(`${ev(1, 'turn')}event: result\ndata: {"answer":"two dams"}\n\n${END}`)),
   ['two dams', ['The agent is being updated. Stay in this conversation, and your question is sent when it is back.']]);
eq("a proxy's page about an error is not shown as one",
   [await asks(undefined, new Response('<html>nginx</html>', { status: 502, statusText: 'Bad Gateway' })),
    await asks(undefined, new Response('\n<!doctype html>', { status: 504 }))],
   [['HTTP 502: Bad Gateway', []], ['HTTP 504: no answer from the agent', []]]);

const trace = (type: string, name: string, more = {}) =>
  `event: agent_trace\ndata: ${JSON.stringify({ type, detail: { name, ...more } })}\n\n`;
eq('a call that failed is over: the results after its batch need no name', (await asks(undefined, new Response(
  trace('tool_call', 'geocode') + trace('tool_call', 'buffer') + trace('tool_error', 'geocode', { message: 'did not finish' })
  + trace('tool_result', 'buffer', { outcome: '3 zones' }) + trace('tool_call', 'buffer')
  + trace('tool_result', 'buffer', { outcome: '4 zones' }) + 'event: result\ndata: {"answer":"done"}\n\n')))[1],
   ['geocode failed: did not finish', 'buffer: 3 zones', '4 zones']);

if (bad) { console.log(`${bad} check(s) FAILED`); process.exit(1); }
console.log('all turn stream checks passed');
process.exit(0);
