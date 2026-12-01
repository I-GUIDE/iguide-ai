// A plugin's view: the frame it runs in, and the only door out of it (plugin-system-plan.md,
// "Frontend contributions", level 3; architecture stage 139).
//
// A view is a page its author wrote, which here means a user, or the agent in create mode. The
// app's own page is signed in as the user, so that page can never run in it. It runs in a frame
// that has no cookie, no storage, no network and no reach into the page around it, and it asks
// for anything outside itself by a message. This module is that boundary's two halves, both pure
// so `npm run check:views` holds them without a browser:
//
// - `frameDocument` builds what goes into the frame.
// - `decide` says what one message from the frame may do.
//
// What was measured before choosing this shape (stage 139, in Chromium): a sandboxed frame with
// its own content policy blocked cookies, storage, the parent page, fetch, XHR, images, beacons,
// sockets, forms, pop-ups and navigating the top page, and ONE request still reached an outside
// server: the frame navigating itself, with data in the address. A frame's own policy does not
// govern where it navigates; its parent's does. So the view sits in a second, host-written frame
// whose policy allows it no frame address at all, and that request was blocked.

/** What a view may ask for, as its manifest declares it (agent_runtime/sandboxed_plugins.py
 *  VIEW_CAPABILITIES is the same list, with the words the install card shows). */
export const CAPABILITIES = ['files.read', 'files.save', 'composer.stage'] as const;
export type Capability = typeof CAPABILITIES[number];

export const MAX_FILE_BYTES = 2 * 1024 * 1024;
export const MAX_STAGE_CHARS = 4000;
export const SAVE_EXTENSIONS = ['csv', 'tsv', 'txt', 'json', 'geojson', 'md'];

// The view's own document. Nothing loads from anywhere: scripts and styles are inline, images
// only from data the page already holds. `connect-src`, `frame-src`, `object-src` and the rest
// fall under `default-src 'none'`.
export const VIEW_CSP = "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
  + "img-src data: blob:; font-src data:; form-action 'none'; base-uri 'none'";
// The host's own frame around it. `frame-src 'none'` is what stops the view navigating itself to
// another address; a frame given as `srcdoc` still loads.
export const WRAPPER_CSP = "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; frame-src 'none'";
/** The frame may run script, and nothing else: no same origin, no forms, no pop-ups, no
 *  downloads, no navigating the top page. */
export const SANDBOX = 'allow-scripts';

const attr = (s: string) => s.replace(/&/g, '&amp;').replace(/"/g, '&quot;');

// The messages. A request is `{ iguide: 1, req, type, params }` and its answer is
// `{ iguide: 1, re: req, ok, result }` or `{ iguide: 1, re: req, ok: false, error }`. The
// request's number and the answer's fields have names of their own, so a parameter called `id`
// or a result called `ok` cannot collide with them.
//
// Put in the view's page before its own content: `iguide.call(type, params)` returns a promise
// of the host's answer. A convenience for the author; the page can post the messages itself, and
// nothing here is trusted by the host.
const BOOTSTRAP = `<script>(() => {
  let n = 0; const waiting = new Map();
  addEventListener('message', (e) => {
    const d = e.data;
    if (!d || d.iguide !== 1 || !waiting.has(d.re)) return;
    const [resolve, reject] = waiting.get(d.re); waiting.delete(d.re);
    if (d.ok) resolve(d.result || {}); else reject(new Error(d.error || 'refused'));
  });
  window.iguide = { call: (type, params) => new Promise((resolve, reject) => {
    const req = ++n; waiting.set(req, [resolve, reject]);
    parent.postMessage({ iguide: 1, req, type, params: params || {} }, '*');
  }) };
  // The page's own uncaught errors, reported to the host (stage 154), with the line in the page
  // as its author wrote it: the lines this document adds before it are taken off.
  const report = (message, where) => parent.postMessage({ iguide: 1, req: 'e' + (++n), type: 'error',
    params: { message: String(message || 'an error').slice(0, 500), where: where || '' } }, '*');
  addEventListener('error', (e) => report(e.message || e.error,
    e.lineno ? 'line ' + Math.max(1, e.lineno - __OFFSET__) : ''));
  addEventListener('unhandledrejection', (e) => report((e.reason && e.reason.message) || e.reason, 'a promise'));
})();</script>`;

const PREFIX_RAW = `<!doctype html><meta http-equiv="Content-Security-Policy" content="${VIEW_CSP}">${BOOTSTRAP}`;
/** How many lines the host puts before the author's page: an error's line in the document, less
 *  this, is its line in what the author wrote. */
export const PREFIX_LINES = PREFIX_RAW.split('\n').length - 1;
const PREFIX = PREFIX_RAW.replace('__OFFSET__', String(PREFIX_LINES));

/** The view's page as the inner frame loads it: the policy first, so it governs everything the
 *  author wrote, then the helper, then the page. */
export function viewDocument(html: string): string {
  return `${PREFIX}${html}`;
}

// The wrapper passes messages both ways and does nothing else. It checks which window a message
// came from, so the view cannot pose as the page to itself, nor the page's messages be forged
// by a third window.
const RELAY = `<script>(() => {
  const inner = document.getElementById('v');
  addEventListener('message', (e) => {
    if (e.source === inner.contentWindow) parent.postMessage(e.data, '*');
    else if (e.source === parent) inner.contentWindow.postMessage(e.data, '*');
  });
})();</script>`;

/** What the page puts in its own (outer) frame's `srcdoc`: the host's wrapper, holding the view
 *  in an inner frame. The view's text is carried as an attribute value, escaped, so nothing in it
 *  can close the attribute and become part of the wrapper. */
export function frameDocument(html: string): string {
  return `<!doctype html><meta http-equiv="Content-Security-Policy" content="${WRAPPER_CSP}">`
    + '<style>html,body{margin:0;height:100%}iframe{border:0;width:100%;height:100%;display:block}</style>'
    + `<iframe id="v" sandbox="${SANDBOX}" srcdoc="${attr(viewDocument(html))}"></iframe>${RELAY}`;
}

// --- what one message may do ---------------------------------------------------------------------

export type Decision =
  | { act: 'ready' }
  | { act: 'files.list' }
  | { act: 'files.read'; id: string }
  | { act: 'files.save'; name: string; text: string }
  | { act: 'composer.stage'; text: string }
  | { act: 'error'; message: string; where: string }
  | { act: 'refuse'; error: string }
  | { act: 'ignore' };

/** A file name the page may save under: one plain name, with an extension from the list. */
export function saveName(raw: unknown): string | null {
  const name = String(raw ?? '').trim().replace(/[\\/\u0000-\u001f]+/g, '_').replace(/^\.+/, '').slice(0, 120);
  const ext = /\.([A-Za-z0-9]+)$/.exec(name)?.[1]?.toLowerCase();
  return name && ext && SAVE_EXTENSIONS.includes(ext) ? name : null;
}

const bytes = (text: string) => new TextEncoder().encode(text).length;

/** What the page does about one message from a view that declared `granted`. `ignore` is for
 *  what is not a request at all (another script's message); `refuse` is answered, with the
 *  reason, so the view's author can see it. Nothing here touches the app: the caller acts. */
export function decide(msg: unknown, granted: readonly string[]): Decision {
  if (!msg || typeof msg !== 'object') return { act: 'ignore' };
  const m = msg as Record<string, unknown>;
  if (m.iguide !== 1 || typeof m.type !== 'string' || (typeof m.req !== 'number' && typeof m.req !== 'string')) {
    return { act: 'ignore' };
  }
  const needs: Record<string, Capability | null> = {
    'ready': null, 'error': null, 'files.list': 'files.read', 'files.read': 'files.read',
    'files.save': 'files.save', 'composer.stage': 'composer.stage',
  };
  if (!Object.prototype.hasOwnProperty.call(needs, m.type)) {
    return { act: 'refuse', error: `unknown request "${m.type.slice(0, 40)}"` };
  }
  const cap = needs[m.type];
  if (cap && !granted.includes(cap)) {
    return { act: 'refuse', error: `this view did not declare "${cap}", so it may not ${m.type}` };
  }
  const p = (m.params && typeof m.params === 'object' ? m.params : {}) as Record<string, unknown>;
  switch (m.type) {
    case 'ready': return { act: 'ready' };
    case 'error':
      // A report, not a request: nothing is done for it but showing it to the user, as text. The
      // view can only report its own errors, true or not, so nothing is decided on it.
      return {
        act: 'error',
        message: String(p.message ?? '').replace(/\s+/g, ' ').trim().slice(0, 300) || 'an error',
        where: String(p.where ?? '').replace(/\s+/g, ' ').trim().slice(0, 40),
      };
    case 'files.list': return { act: 'files.list' };
    case 'files.read':
      // Only an id the store minted: the page then fetches it as the user, and the server's own
      // owner check decides whether it exists for them.
      return typeof p.id === 'string' && /^file_[0-9a-f]{12}$/.test(p.id)
        ? { act: 'files.read', id: p.id }
        : { act: 'refuse', error: 'files.read needs the id of a file from files.list' };
    case 'files.save': {
      const name = saveName(p.name);
      if (!name) return { act: 'refuse', error: `a saved file needs a name ending in ${SAVE_EXTENSIONS.map((e) => '.' + e).join(', ')}` };
      if (typeof p.text !== 'string') return { act: 'refuse', error: 'files.save needs text' };
      if (bytes(p.text) > MAX_FILE_BYTES) return { act: 'refuse', error: `a saved file is at most ${MAX_FILE_BYTES / 1024 / 1024} MB` };
      return { act: 'files.save', name, text: p.text };
    }
    default: {
      if (typeof p.text !== 'string' || !p.text.trim()) return { act: 'refuse', error: 'composer.stage needs text' };
      return { act: 'composer.stage', text: p.text.slice(0, MAX_STAGE_CHARS) };
    }
  }
}

/** The answer posted back to the view for request `req`. */
export function answer(req: unknown, result: Record<string, unknown>): Record<string, unknown> {
  return { iguide: 1, re: req, ok: true, result };
}
export function refusal(req: unknown, error: string): Record<string, unknown> {
  return { iguide: 1, re: req, ok: false, error };
}
