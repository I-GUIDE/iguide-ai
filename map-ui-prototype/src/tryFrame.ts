// A page from a change nobody has reviewed, held in a frame (architecture stage 349).
//
// `tryPage.tsx` shows it in place of this page. It is this page's own code as the change leaves it,
// so it has to work as this one does, and it must not act as the admin who is signed in here. It
// gets no origin: the browser gives it no cookie, no storage and no reach into the page around it.
// What a page needs of its origin the frame's first script gives it instead (`host`): its requests
// to the agent are asked by the page around it, which decides by `asks`, and only the changed
// agent answers them. The rest of the browser is as it always is.
//
// The two frames, one in the other, are for the reason `plugins/views/bridge.ts` gives: a frame's
// own policy does not stop it from taking itself to another address, and its parent's does.

export interface ChangedPage {
  html: string; script: string; style: string;
  /** The outside hosts its own source names, as `a.example.org` or `*.example.org`. */
  hosts: string[];
}

const FLAGS = 'allow-scripts allow-forms allow-modals allow-downloads allow-popups allow-popups-to-escape-sandbox';
const MAY = 'clipboard-write *; fullscreen *';

const site = (host: string) => host.split('.').slice(-2).join('.');

/** What the frame may load. Pictures and styles from anywhere, as in this page. Its code asks only
 *  the hosts it names, and never this deployment's or the platform's: a browser may send the admin's
 *  sign-in along with a request to those, whoever made it. A worker is held to the same rule; without
 *  an origin, MapLibre starts its own from a `data:` address. */
export function policy(hosts: string[], here: string): string {
  const asked = hosts.filter((h) => ![site(here), 'i-guide.io'].includes(site(h))).map((h) => `https://${h}`);
  return ["default-src 'none'", "script-src 'unsafe-inline' 'unsafe-eval' blob:", 'worker-src blob: data:',
    "style-src 'unsafe-inline' https:", 'img-src https: data: blob:', 'font-src https: data:', 'media-src https: data: blob:',
    ['connect-src data: blob:', ...asked].join(' '), "frame-src 'none'", "form-action 'none'", "base-uri 'none'"].join('; ');
}

/** Where a request of the changed page goes, or null for one it may not make: the changed agent, the
 *  files built with the page, and what the deployed agent tells anyone about itself. Its Admin
 *  section reads the changed agent's, which has the run being tried and no other. */
export function asks(method: string, address: string, run: string, origin: string): string | null {
  let url: URL;
  let path = '';
  try { url = new URL(address); path = decodeURIComponent(url.pathname); } catch { return null; }
  if (url.origin !== origin || path.split(/[\\/]/).includes('..')) return null;
  const its = `/agent/admin/changes/${run}/try/`;
  if (url.pathname.startsWith(`${its}agent/`)) return url.pathname + url.search;
  if (method !== 'GET') return null;
  if (url.pathname === '/agent/ui-config') return url.pathname;
  if (url.pathname.startsWith('/agent/admin/')) return `${its}${url.pathname.slice(1)}${url.search}`;
  return url.pathname.startsWith('/agent/') ? null : `${its}page${url.pathname}`;
}

/** Answer what the changed page asks through `port`, until the returned function is called. `ask` makes
 *  a request as the admin who is signed in here. */
export function serve(port: MessagePort, run: string, origin: string,
                      ask: (path: string, init: RequestInit & { headers: Record<string, string> }) => Promise<Response>,
                      on: { again(): void; said(text: string, where: string): void; blocked(host: string): void }): () => void {
  const going = new Map<number, AbortController>();
  port.onmessage = async ({ data: m }) => {
    if (m.again) { on.again(); return; }
    if (m.said) { on.said(String(m.said), String(m.where || '')); return; }
    if (m.blocked) { on.blocked(String(m.blocked)); return; }
    if (m.stop) { going.get(m.id)?.abort(); return; }
    const { id, url } = m;
    const path = asks(m.method, url, run, origin);
    if (!path) { port.postMessage({ id, error: 'A page that is being tried may not do this.' }); return; }
    const stop = new AbortController();
    going.set(id, stop);
    try {
      const headers = { ...(m.type ? { 'Content-Type': m.type } : {}), ...(m.accept ? { Accept: m.accept } : {}) };
      const r = await ask(path, { method: m.method, body: m.body, headers, signal: stop.signal });
      port.postMessage({ id, url, status: r.status, text: r.statusText, headers: [...r.headers] });
      for (const reader = r.body?.getReader(); reader;) {
        const { done, value } = await reader.read();
        if (done) break;
        port.postMessage({ id, bytes: value });
      }
      port.postMessage({ id, end: true });
    } catch (e: any) {
      port.postMessage({ id, error: String(e?.message || e) });
    } finally { going.delete(id); }
  };
  return () => { going.forEach((s) => s.abort()); port.close(); };
}

// The first script in the frame, and the host's own. It is sent as text, so it may use nothing from
// around it. It speaks to the page around it through a port, which comes with the changed page:
//   out  { id, method, url, type, accept, body } a request, { id, stop } the end of one,
//        { again } the page asked to be loaded again, { said, where } an error, { blocked } a host
//   in   { id, status, text, url, headers }, then { id, bytes } each, then { id, end } or { id, error }
export function host() {
  const send = window.fetch.bind(window);
  const waiting = new Map<number, { resolve(r: Response): void; reject(e: unknown): void; body?: ReadableStreamDefaultController }>();
  const early: unknown[] = [];
  let port: MessagePort | null = null;
  let at = new URL('https://page.invalid/');
  let last = 0;
  const tell = (m: unknown, give: Transferable[] = []) => { if (port) port.postMessage(m, give); else early.push(m); };
  const ours = (address: string) => { try { return new URL(address, at).origin === at.origin; } catch { return false; } };

  const ask = (request: Request) => new Promise<Response>((resolve, reject) => {
    if (request.signal.aborted) { reject(request.signal.reason); return; }
    const id = ++last;
    const w = { resolve, reject, body: undefined as ReadableStreamDefaultController | undefined };
    waiting.set(id, w);
    request.signal.addEventListener('abort', () => {
      if (!waiting.delete(id)) return;
      tell({ id, stop: true });
      if (w.body) w.body.error(request.signal.reason); else reject(request.signal.reason);
    });
    const go = (body: ArrayBuffer | null) => tell({ id, method: request.method, url: request.url, body,
      type: request.headers.get('content-type'), accept: request.headers.get('accept') }, body ? [body] : []);
    if (request.method === 'GET' || request.method === 'HEAD') go(null); else request.arrayBuffer().then(go, reject);
  });
  const answered = (m: any) => {
    const w = waiting.get(m.id);
    if (!w) return;
    if (m.status) {
      const bare = [204, 205, 304].includes(m.status);
      const body = bare ? null : new ReadableStream({ start: (c) => { w.body = c; },
        cancel: () => { if (waiting.delete(m.id)) tell({ id: m.id, stop: true }); } });
      if (bare) waiting.delete(m.id);
      const response = new Response(body, { status: m.status, statusText: m.text, headers: m.headers });
      Object.defineProperty(response, 'url', { value: m.url });
      w.resolve(response);
      return;
    }
    if (m.bytes) { w.body?.enqueue(m.bytes); return; }
    waiting.delete(m.id);
    if (m.end) { w.body?.close(); return; }
    const why = new TypeError(m.error);
    if (w.body) w.body.error(why); else w.reject(why);
  };
  window.fetch = async (input: RequestInfo | URL, init?: RequestInit) => {
    const request = new Request(input instanceof Request ? input : new URL(String(input), at), init);
    return ours(request.url) ? ask(request) : send(request);
  };

  // A picture or a file of the agent's is asked for by its address, which the frame has no sign-in for.
  const swap = (e: Event) => {
    const img = e.target;
    if (!(img instanceof HTMLImageElement) || !ours(img.src)) return;
    e.stopImmediatePropagation();
    const { src } = img;
    window.fetch(src).then((r) => (r.ok ? r.blob() : Promise.reject(r)))
      .then((b) => URL.createObjectURL(b), () => 'data:,').then((to) => { if (img.src === src) img.src = to; });
  };
  window.addEventListener('error', swap, true);
  const Plain = window.Image;
  const Swapped = function Image(width?: number, height?: number) {
    const img = new Plain(width, height);
    img.addEventListener('error', swap);
    return img;
  };
  Swapped.prototype = Plain.prototype;
  window.Image = Swapped as unknown as typeof Image;
  window.addEventListener('click', (e) => {
    const link = e.target instanceof Element ? e.target.closest('a') : null;
    if (!link || !/^https?:/.test(link.href) || e.defaultPrevented) return;
    if (!ours(link.href) || !new URL(link.href).pathname.startsWith('/agent/')) {
      if (!link.target || link.target === '_self') link.target = '_blank';      // the frame itself goes nowhere
      return;
    }
    e.preventDefault();
    window.fetch(link.href).then(async (r) => {
      if (!r.ok) throw new Error(`${new URL(link.href).pathname} answered ${r.status}`);
      const named = /filename\*?=(?:UTF-8'')?"?([^";]+)/i.exec(r.headers.get('content-disposition') || '');
      const file = document.createElement('a');
      file.href = URL.createObjectURL(await r.blob());
      file.download = named ? decodeURIComponent(named[1]) : link.download || 'download';
      file.click();
    }).catch((why) => report(why));
  });

  // The page's own functions: a library's were shortened before they came here, to `Tb$1` and the like.
  const names = (stack: unknown) => [...String(stack || '').matchAll(/^\s*at (?:async )?(?:new )?([\w$.]+) \(/gm)]
    .map((m) => m[1]).filter((n) => /^[A-Za-z_]\w{3,}$/.test(n)).slice(0, 4).join(', ');
  const report = (error: any, words = '') => {
    const said = String(error?.message || error || words || 'an error');
    if (error?.name === 'AbortError' || /^ResizeObserver loop/.test(said)) return;
    tell({ said: said.slice(0, 500), where: names(error?.stack) });
  };
  window.addEventListener('error', (e) => { if (e.message) report(e.error, e.message); });
  window.addEventListener('unhandledrejection', (e) => report(e.reason));
  window.addEventListener('securitypolicyviolation', (e) => {
    if (!ours(e.blockedURI)) tell({ blocked: /^\w+:\/\/([^/]+)/.exec(e.blockedURI)?.[1] || `${e.blockedURI} (${e.effectiveDirective})` });
  });

  const kept = (given: Record<string, string>) => {
    const all = new Map(Object.entries(given));
    return { getItem: (k: string) => all.get(String(k)) ?? null, setItem: (k: string, v: string) => { all.set(String(k), String(v)); },
      removeItem: (k: string) => { all.delete(String(k)); }, clear: () => all.clear(),
      key: (i: number) => [...all.keys()][i] ?? null, get length() { return all.size; } };
  };
  const start = (page: { address: string; saved: Record<string, string>; script: string; style: string }) => {
    at = Object.assign(new URL(page.address), { assign: () => {}, replace: () => {}, reload: () => tell({ again: true }) });
    Object.defineProperty(window, '__page_location', { get: () => at, set: () => {} });
    Object.defineProperty(window, 'localStorage', { value: kept(page.saved) });
    Object.defineProperty(window, 'sessionStorage', { value: kept({}) });
    for (const name of ['pushState', 'replaceState'] as const) {
      const real = window.history[name].bind(window.history);
      window.history[name] = (state: unknown, _title: string, to?: string | URL | null) => {
        real(state, '');
        if (to != null) at.href = new URL(to, at).href;
      };
    }
    const style = document.createElement('style');
    style.textContent = page.style;
    // Not `import()`: the build tools put helpers of their own around it, which are not in this text.
    const script = document.createElement('script');
    script.type = 'module';
    script.src = URL.createObjectURL(new Blob([page.script], { type: 'text/javascript' }));
    document.head.append(style, script);
  };
  window.addEventListener('message', (e) => {
    if (port || e.source !== window.parent || e.data?.iguide !== 'try' || !e.ports[0]) return;
    port = e.ports[0];
    port.onmessage = ({ data }) => answered(data);
    early.splice(0).forEach((m) => tell(m));
    start(e.data);
  });
  window.parent.postMessage({ iguide: 'try' }, '*');
}

// The frame between: it passes on what each side says, with the port, and nothing else.
const PASS = `<script>(() => {
  const inner = document.getElementById('page');
  addEventListener('message', (e) => {
    if (e.source === inner.contentWindow) parent.postMessage(e.data, '*');
    else if (e.source === parent) inner.contentWindow.postMessage(e.data, '*', [...e.ports]);
  });
})();</script>`;

const attr = (s: string) => s.replace(/&/g, '&amp;').replace(/"/g, '&quot;');

/** The document of the frame this page draws. The changed page's script and styles are not in it:
 *  they come with the port. */
export function frameDocument(page: Pick<ChangedPage, 'html' | 'hosts'>, here: string): string {
  const rule = `<!doctype html><meta http-equiv="Content-Security-Policy" content="${policy(page.hosts, here)}">`;
  const first = `<script>(${String(host).replace(/<\//g, '<\\/')})();</script>`;
  return `${rule}<style>html,body{margin:0;height:100%}iframe{border:0;width:100%;height:100%;display:block}</style>`
    + `<iframe id="page" title="The changed page" sandbox="${FLAGS}" allow="${MAY}" srcdoc="${attr(rule + first + page.html)}"></iframe>${PASS}`;
}

export const FRAME = { sandbox: FLAGS, allow: MAY };
