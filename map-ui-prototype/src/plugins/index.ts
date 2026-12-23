// Which frontend plugins this page loads (architecture stage 134).
//
// Each is a separate chunk, fetched only when it is on: a page without the map never downloads
// MapLibre or deck.gl. A plugin is left out by the build (`VITE_UI_WITHOUT=map`) or by the
// address (`?ui-without=map`), and with it every plugin that needs it.
//
// To add one: a directory here with `index.tsx` exporting `plugin`, and a line below.
import { CREDENTIALS, absoluteUrl, authHeaders, fetchPlugins, type AgentConfig, type PluginList } from '../agentClient';
import { REPLAY_KEY } from '../components/ReplayStrip';
import type { ShellHost } from '../shell/host';
import type { FrontendPlugin } from '../shell/plugin';
import { backendLeftOut, plan } from '../shell/plan';
import { TRY_RUN } from '../tryRun';

/** `backend`: the agent's plugin this page plugin fronts. When the agent leaves that one out (a
 *  profile, AGENT_PLUGINS_DISABLED), this one is left out of the page too (stage 158).
 *  `allowed`: asks the agent whether this caller may use the plugin at all (stage 169). Unlike
 *  `backend` it fails closed: anything but a yes in time leaves the plugin out, since what it
 *  fronts is privileged and the server refuses everyone else anyway. `deniedWhy` says why. */
interface Available {
  id: string; needs?: string[]; backend?: string;
  allowed?: (cfg: AgentConfig) => Promise<boolean | null>; deniedWhy?: string;
  load: () => Promise<{ plugin: FrontendPlugin }>;
}

export const AVAILABLE: Available[] = [
  { id: 'map', backend: 'map', load: () => import('./map') },
  { id: 'tools', load: () => import('./tools') },
  { id: 'workflows', load: () => import('./workflows') },
  { id: 'rs-embed', needs: ['map', 'tools'], backend: 'rs_embed', load: () => import('./rs-embed') },
  { id: 'map-buttons', needs: ['map', 'tools'], load: () => import('./map-buttons') },
  { id: 'views', needs: ['tools'], load: () => import('./views') },
  { id: 'notebook', needs: ['tools'], backend: 'notebook', load: () => import('./notebook') },
  { id: 'create', needs: ['tools'], backend: 'create_mode', load: () => import('./create') },
  { id: 'hubfiles', needs: ['notebook'], backend: 'platform_jupyter', load: () => import('./hubfiles') },
  { id: 'autoapprove', needs: ['hubfiles'], backend: 'auto_approve', load: () => import('./autoapprove') },
  { id: 'notify', load: () => import('./notify') },
  { id: 'admin', allowed: (cfg) => routeAllows(cfg, '/agent/admin/changes'),
    deniedWhy: 'only an admin starts admin mode\'s runs', load: () => import('./admin') },
];

/** How long the page waits for the agent's plugin list before it loads every page plugin, as it
 *  did before it asked. */
export const ASK_AGENT_MS = 1500;

/** The connection the page has saved, or null in a replay or in local (offline) mode, where the
 *  page asks the agent nothing before it assembles itself. */
function savedConfig(): AgentConfig | null {
  if (REPLAY_KEY) return null;
  let saved: { mode?: string; cfg?: Partial<AgentConfig> } = {};
  try { saved = JSON.parse(localStorage.getItem('iguide-map-ui') || '{}'); } catch { /* */ }
  if (saved.mode === 'local' && !TRY_RUN) return null;
  return { endpoint: '/agent/chat/stream', uploadEndpoint: '/agent/files/upload', apiKey: '',
           ...(saved.cfg || {}) } as AgentConfig;
}

/** Whether a GET of ``path`` answers yes for this caller: true on 2xx, false on a refusal (401,
 *  403, 404), null when the agent could not say. Here, not in the plugin, so that asking fetches
 *  nothing of a plugin the caller may not have (stage 170). */
export async function routeAllows(cfg: AgentConfig, path: string): Promise<boolean | null> {
  try {
    const r = await fetch(absoluteUrl(path, cfg), { credentials: CREDENTIALS, headers: authHeaders(cfg, false) });
    if (r.ok) return true;
    return r.status === 401 || r.status === 403 || r.status === 404 ? false : null;
  } catch { return null; }
}

const inTime = <T,>(p: Promise<T>): Promise<T | null> =>
  Promise.race([p, new Promise<null>((resolve) => setTimeout(() => resolve(null), ASK_AGENT_MS))]);

/** The agent's plugin list, or null when there is no connection or it does not answer in time. */
async function agentPlugins(cfg: AgentConfig | null): Promise<PluginList | null> {
  return cfg ? inTime(fetchPlugins(cfg, true)) : null;
}

/** The page plugins whose `allowed` did not answer yes in time, with why (stage 169). */
export async function accessLeftOut(available: Available[], cfg: AgentConfig | null): Promise<Record<string, string>> {
  const out: Record<string, string> = {};
  await Promise.all(available.filter((p) => p.allowed).map(async (p) => {
    const yes = cfg ? await inTime(p.allowed!(cfg).catch(() => null)) : null;
    if (yes !== true) out[p.id] = p.deniedWhy || 'the agent did not allow it';
  }));
  return out;
}

const split = (v: string | null | undefined) => (v || '').split(',').map((x) => x.trim()).filter(Boolean);

/** The ids left out, from the build and from the address. */
export function withoutIds(search: string = typeof location === 'undefined' ? '' : location.search): Set<string> {
  return new Set([
    // A page that tries a change is one try, not a place to start others or to be notified from. A
    // changed page has its Admin section, with this one run to read: that may be what was changed.
    ...(TRY_RUN ? [...(globalThis.origin === 'null' ? [] : ['admin']), 'notify'] : []),
    ...split(import.meta.env.VITE_UI_WITHOUT),
    ...split(new URLSearchParams(search).get('ui-without')),
  ]);
}

/** Load and install every plugin that is on. One that fails to load or to install is left out
 *  and reported; the page still starts, as a chat page if need be. */
export async function loadPlugins(host: ShellHost): Promise<void> {
  const cfg = savedConfig();
  const [agent, denied] = await Promise.all([agentPlugins(cfg), accessLeftOut(AVAILABLE, cfg)]);
  const byAgent = { ...backendLeftOut(AVAILABLE, agent), ...denied };
  const { load, leftOut } = plan(AVAILABLE, new Set([...withoutIds(), ...Object.keys(byAgent)]));
  host.leftOut.push(...leftOut.map((l) => (byAgent[l.id] ? { id: l.id, why: byAgent[l.id] } : l)));
  const entries = load.map((id) => AVAILABLE.find((p) => p.id === id)!);
  // Fetched side by side, for nothing is drawn before all of them are here; installed in order.
  const files = await Promise.allSettled(entries.map((e) => e.load()));
  for (const [i, { id, needs }] of entries.entries()) {
    const missing = (needs || []).find((n) => !host.installed.includes(n));
    if (missing) { host.leftOut.push({ id, why: `needs ${missing}, which did not load` }); continue; }
    try {
      const file = files[i];
      if (file.status === 'rejected') throw file.reason;
      host.install(file.value.plugin);
    } catch (e: any) {
      console.error(`plugin ${id} was not loaded:`, e);
      host.leftOut.push({ id, why: String(e?.message || e) });
    }
  }
}
