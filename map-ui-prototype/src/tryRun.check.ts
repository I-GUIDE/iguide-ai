// Where a page that tries a change sends its requests (architecture stage 345), and what a changed page
// may do in its frame (stage 349). Run: npm run check:try
//
// Which page this is is read from the address when the module loads, so the address is set first and
// the modules are imported after it.
const RUN = 'a1b2c3d4e5f6';
(globalThis as any).location = { origin: 'http://page.test', search: `?ui-without=map&try=${RUN}` };
const { absoluteUrl, cancelTurn, fetchUiConfig } = await import('./agentClient');
const { TRY_RUN, tryPath, tryRunIn } = await import('./tryRun');
const { getRefreshUrl } = await import('./auth');

let failed = 0;
const check = (what: string, got: unknown, want: unknown) => {
  if (JSON.stringify(got) === JSON.stringify(want)) return;
  failed += 1;
  console.error(`FAIL ${what}\n  got  ${JSON.stringify(got)}\n  want ${JSON.stringify(want)}`);
};

check('a run id in the address', TRY_RUN, RUN);
check('nothing else is one', ['', '?try=', '?try=../../x', '?try=A1B2C3D4E5F6', `?try=${RUN}0`].map(tryRunIn),
  [null, null, null, null, null]);
check('admin mode\'s own paths stay with the deployed agent',
  tryPath(`/agent/admin/changes/${RUN}/try`), `/agent/admin/changes/${RUN}/try`);
check('a path that is not the agent\'s is left alone', tryPath('/examples/index.json'), '/examples/index.json');
check('an ordinary page changes no path', tryPath('/agent/chat/stream', null), '/agent/chat/stream');

const cfg = { endpoint: '/agent/chat/stream', uploadEndpoint: '/agent/files/upload', apiKey: 'k' };
const there = `http://page.test/agent/admin/changes/${RUN}/try/agent`;
check('the agent\'s paths go to the changed agent', absoluteUrl('/agent/files/file_1/download?x=1', cfg),
  `${there}/files/file_1/download?x=1`);
check('a sandbox: link too', absoluteUrl('sandbox:/agent/files/file_1/download', cfg), `${there}/files/file_1/download`);
check('an address that is already whole stays', absoluteUrl(`${there}/models`, cfg), `${there}/models`);

const asked: string[] = [];
(globalThis as any).fetch = async (u: unknown) => {
  asked.push(String(u));
  return { ok: true, json: async () => ({ mode: 'token', demo_mode: false, api_key_required: true, refresh_url: 'https://sign.in/refresh' }) };
};
await cancelTurn({ ...cfg, endpoint: absoluteUrl('/agent/chat/stream', cfg) }, 't1');
check('Stop reaches the changed agent', asked.splice(0), [`${there}/chat/cancel`]);

// Signing in is the deployed agent's business: the changed code must not say where the browser
// takes its credentials.
const ui = await fetchUiConfig(cfg);
check('the page asks the deployed agent how to sign in', asked, ['http://page.test/agent/ui-config']);
check('and refreshes where that one says', getRefreshUrl(), 'https://sign.in/refresh');
check('the changed agent identifies nobody', [ui?.mode, ui?.persistent_memory], ['local', false]);

// A changed page, in its frame.
const { asks, frameDocument, host, policy, serve } = await import('./tryFrame');
const HERE = 'https://agent.example.org', its = `/agent/admin/changes/${RUN}/try/`;
const goes = (path: string, method = 'GET') => asks(method, path.includes(':') ? path : HERE + path, RUN, HERE);
check('its agent\'s paths go to the changed agent, whatever the request',
  [goes(`${its}agent/files/f?x=1`), goes(`${its}agent/chat/stream`, 'POST')], [`${its}agent/files/f?x=1`, `${its}agent/chat/stream`]);
check('a file beside the page is the changed page\'s', goes('/examples/index.json'), `${its}page/examples/index.json`);
check('it learns where to sign in, and that is all the deployed agent tells it', goes('/agent/ui-config'), '/agent/ui-config');
check('its Admin section reads the run being tried', [goes('/agent/admin/changes'), goes(`/agent/admin/changes/${RUN}/events?after=0`)],
  [`${its}agent/admin/changes`, `${its}agent/admin/changes/${RUN}/events?after=0`]);
check('nothing it asks acts on the deployed agent as the admin', [
  goes('/agent/models'), goes('/agent/chat/stream', 'POST'), goes('/agent/admin/changes', 'POST'), goes(`/agent/admin/changes/${RUN}/open`, 'POST'),
  goes(`/agent/admin/changes/${RUN}/try`, 'DELETE'), goes('/examples/index.json', 'POST'), goes('https://elsewhere.example.org/agent/ui-config'),
  goes(`${its}agent/..%2F..%2Fopen`, 'POST'), goes(`${its}agent/%zz`, 'POST'), goes('not:an:address')], Array(10).fill(null));

const rule = policy(['tiles.example.net', '*.maps.example.net', 'api.example.org', 'platform.i-guide.io'], 'agent.example.org');
const part = (name: string) => rule.split('; ').find((p) => p.startsWith(`${name} `))?.slice(name.length + 1);
check('its code asks the hosts it names, but not the ones an admin is signed in to', part('connect-src'),
  'data: blob: https://tiles.example.net https://*.maps.example.net');
check('a worker comes from the page itself, and is held to the same rule', part('worker-src'), 'blob: data:');
check('it frames nothing and posts no form', [part('default-src'), part('frame-src'), part('form-action')], ["'none'", "'none'", "'none'"]);
const doc = frameDocument({ html: '<!doctype html><title>"A&amp;B"</title><div id="root"></div>', hosts: [] }, 'agent.example.org');
check('both frames have the rule, and the page is whole in the inner one', [doc.split('http-equiv').length - 1,
  /srcdoc="([^"]*)"/.exec(doc)?.[1].replace(/&quot;/g, '"').replace(/&amp;/g, '&').endsWith('<title>"A&amp;B"</title><div id="root"></div>')], [2, true]);
check('neither frame has an origin', doc.includes('allow-same-origin'), false);

// Its first script is sent as text, so it is run from its text here too, with a browser's few things.
type Hear = (e: any) => void;
const heard: Record<string, Hear[]> = {};
const outer: any[] = [], outside: string[] = [], turned: unknown[] = [];
const win: any = { fetch: async (r: Request) => { outside.push(r.url); return new Response('out'); }, Image: class {},
  history: { pushState: () => turned.push('push'), replaceState: () => turned.push('replace') },
  parent: { postMessage: (m: any) => outer.push(m) }, addEventListener: (kind: string, f: Hear) => (heard[kind] ||= []).push(f) };
const put: any[] = [];
const dom = { createElement: () => ({}), head: { append: (...all: any[]) => put.push(...all) } };
new Function('window', 'document', 'HTMLImageElement', 'Element', `(${String(host)})()`)(win, dom, class {}, class {});
const fire = (kind: string, e: any) => heard[kind].forEach((f) => f(e));
check('it says it is there', outer, [{ iguide: 'try' }]);
fire('error', { message: 'x is not a function', error: Object.assign(new TypeError('x is not a function'),
  { stack: 'TypeError: x\n    at drawAll (blob:null/1:2:3)\n    at Object.Nb$1 (blob:null/1:2:3)\n    at onClick (blob:null/1:2:3)' }) });

const { port1, port2 } = new MessageChannel();
const done: any[] = [], asked2: string[] = [];
let over: AbortSignal | undefined;
const answers = async (path: string, init: any): Promise<Response> => {
  asked2.push(`${init.method} ${path} ${init.headers['Content-Type'] || ''} ${init.body ? new TextDecoder().decode(init.body) : ''}`.trim());
  if (path.endsWith('/gone')) return new Response(null, { status: 204 });
  if (path.endsWith('/lost')) throw new Error('the network is down');
  if (!path.endsWith('/slow')) return new Response('four words of text', { status: 201, headers: { 'X-Its': 'own' } });
  over = init.signal;
  return new Response(new ReadableStream({ start(c) { c.enqueue(new TextEncoder().encode('first'));
    init.signal.addEventListener('abort', () => c.error(new Error('stopped'))); } }));
};
const end = serve(port1, RUN, HERE, answers, { again: () => done.push('again'), said: (...a) => done.push(a), blocked: (h) => done.push(h) });
fire('message', { source: win.parent, ports: [port2], data: { iguide: 'try', address: `${HERE}/?try=${RUN}`, saved: { kept: 'yes' }, script: 'run()', style: 'p{}' } });
const T = `${its}agent`;
const first = await win.fetch(`${T}/one`, { method: 'POST', body: '{"a":1}', headers: { 'Content-Type': 'application/json' } });
check('a request is asked for by the page around it, and answered as one', [asked2.pop(), first.status, first.url, first.headers.get('x-its'), await first.text()],
  [`POST ${T}/one application/json {"a":1}`, 201, `${HERE}${T}/one`, 'own', 'four words of text']);
check('an answer without a body', [(await win.fetch(`${T}/gone`)).status, asked2.pop()], [204, `GET ${T}/gone`]);
const why = (p: Promise<unknown>) => p.then(() => 'answered', (e) => `${e.name}: ${e.message}`);
check('one that fails, and one it may not make', [await why(win.fetch(`${T}/lost`)), await why(win.fetch('/agent/chat/stream', { method: 'POST', body: 'x' }))],
  ['TypeError: the network is down', 'TypeError: A page that is being tried may not do this.']);
const stop = new AbortController();
const slow = await win.fetch(`${T}/slow`, { signal: stop.signal });
const reader = slow.body.getReader();
check('an answer comes as it is written', new TextDecoder().decode((await reader.read()).value), 'first');
stop.abort();
check('Stop ends it on both sides', [(await why(reader.read())).split(':')[0], await new Promise((r) => setTimeout(() => r(over?.aborted), 50))], ['AbortError', true]);
await win.fetch('https://tiles.example.net/1.png');
check('another host is asked by the frame itself', outside, ['https://tiles.example.net/1.png']);
check('it starts with this page\'s settings and keeps nothing', [win.localStorage.getItem('kept'), win.localStorage.getItem('other'), win.sessionStorage.length], ['yes', null, 0]);
win.history.replaceState({}, '', '/?q=1');
win.__page_location.reload();
fire('securitypolicyviolation', { blockedURI: 'https://not.named.example/x' });
await new Promise((r) => setTimeout(r, 50));
check('it goes nowhere by itself', [win.__page_location.href, turned], [`${HERE}/?q=1`, ['replace']]);
check('its errors, a reload and a host it may not ask are told', done, [['x is not a function', 'drawAll, onClick'], 'again', 'not.named.example']);
check('the page is put in with its styles', put.map((e) => e.type || e.textContent), ['p{}', 'module']);
end();
port2.close();

if (failed) process.exit(1);
console.log('try: ok');
export {};
