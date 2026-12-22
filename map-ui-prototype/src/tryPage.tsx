// `?try=<run id>` where the change is to the page itself (architecture stage 349): the changed page,
// in a frame (`tryFrame.ts`), in place of this one. This page keeps the admin's sign-in and asks for
// the changed page what that one asks for.
import { useLayoutEffect, useMemo, useRef, useState } from 'react';
import { CREDENTIALS, absoluteUrl, authHeaders, fetchUiConfig, type AgentConfig } from './agentClient';
import { authErrorFrom, refreshAccessToken } from './auth';
import { TryStrip } from './components/TryStrip';
import { FRAME, frameDocument, serve, type ChangedPage } from './tryFrame';

const SAVED = 'iguide-map-ui';

/** This page's settings, for the changed page to begin with, at its chat. The key and the addresses
 *  stay here. */
function settings(): { cfg: AgentConfig; saved: Record<string, string> } {
  let all: any = {};
  try { all = JSON.parse(localStorage.getItem(SAVED) || '{}'); } catch { /* */ }
  const { apiKey = '', endpoint = '/agent/chat/stream', uploadEndpoint = '/agent/files/upload', ...rest } = all.cfg || {};
  return { cfg: { apiKey, endpoint, uploadEndpoint }, saved: { [SAVED]: JSON.stringify({ ...all, cfg: rest, panelSection: null }) } };
}

/** A request to the deployed agent as the admin, asked again once where the sign-in had aged out. */
async function signed(cfg: AgentConfig, path: string, init: RequestInit & { headers?: Record<string, string> } = {}): Promise<Response> {
  const ask = () => fetch(absoluteUrl(path, cfg), { ...init, credentials: CREDENTIALS,
                                                    headers: { ...authHeaders(cfg, false), ...init.headers } });
  const r = await ask();
  return r.status === 401 && (await authErrorFrom(r)).isExpired && await refreshAccessToken() ? ask() : r;
}

function Framed({ run, page }: { run: string; page: ChangedPage }) {
  const [{ cfg, saved }] = useState(settings);
  const [times, setTimes] = useState(0);
  const [error, setError] = useState<{ said: string; where: string; more: number } | null>(null);
  const [blocked, setBlocked] = useState<string[]>([]);
  const frame = useRef<HTMLIFrameElement>(null);
  const shown = useMemo(() => frameDocument(page, location.hostname), [page]);
  // Listening before the frame can speak. Each load of it asks for the page anew.
  useLayoutEffect(() => {
    let end = () => {};
    const hear = (e: MessageEvent) => {
      const to = frame.current?.contentWindow;
      if (!to || e.source !== to || e.data?.iguide !== 'try') return;
      end();
      const { port1, port2 } = new MessageChannel();
      end = serve(port1, run, location.origin, (path, init) => signed(cfg, path, init), {
        again: () => setTimes((n) => n + 1),
        said: (said, where) => setError((was) => (was ? { ...was, more: was.more + 1 } : { said, where, more: 0 })),
        blocked: (host) => setBlocked((all) => (all.includes(host) ? all : [...all, host])),
      });
      to.postMessage({ iguide: 'try', address: location.href, saved, script: page.script, style: page.style }, '*', [port2]);
    };
    window.addEventListener('message', hear);
    return () => { window.removeEventListener('message', hear); end(); };
  }, [cfg, saved, run, page]);

  const where = error?.where ? ` (in ${error.where})` : '';
  const beside = window.parent !== window;           // in its run's pane, where a fix can be asked for
  return (
    <div className="try-page">
      <TryStrip run={run} cfg={cfg} />
      {error && (
        <div className="try-note" role="alert">
          <p><strong>The page reported an error.</strong> {error.said}<small>{where}{error.more > 0 && ` And ${error.more} more after it.`}</small></p>
          {beside && <button type="button" onClick={() => window.parent.postMessage({ iguide: 'try', run,
            fix: `The page reported an error while I used it: ${error.said}${where}. Find why and fix it.` }, location.origin)}>Ask for a fix</button>}
          <button type="button" onClick={() => setError(null)}>Hide</button>
        </div>)}
      {blocked.length > 0 && (
        <div className="try-note" role="status">
          <p><strong>Not loaded while it is tried:</strong> {blocked.join(', ')}</p>
          <button type="button" onClick={() => setBlocked([])}>Hide</button>
        </div>)}
      <iframe key={times} ref={frame} title="The changed page" srcDoc={shown} {...FRAME} />
    </div>
  );
}

/** The changed page, where the change has one that is ready, and null where this page is the one to
 *  use. One that does not load says so: this page in its place would pass for it. */
export async function changedPage(run: string) {
  const { cfg } = settings();
  await fetchUiConfig(cfg);                          // where this browser renews its sign-in
  const about = `/agent/admin/changes/${run}/try`;
  const trial = await signed(cfg, about).catch(() => null);
  if (!trial?.ok || (await trial.json()).page !== 'built') return null;
  const page = await signed(cfg, `${about}/page/page.json`).then((r) => (r.ok ? r.json() : null)).catch(() => null);
  return page ? <Framed run={run} page={page} /> : (
    <div className="try-page">
      <TryStrip run={run} cfg={cfg} />
      <div className="try-note" role="alert"><p><strong>The changed page did not load.</strong> Reload to try again.</p></div>
    </div>
  );
}
