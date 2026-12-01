// Which frontend plugins this page loads (architecture stage 134).
//
// Each is a separate chunk, fetched only when it is on: a page without the map never downloads
// MapLibre or deck.gl. A plugin is left out by the build (`VITE_UI_WITHOUT=map`) or by the
// address (`?ui-without=map`), and with it every plugin that needs it.
//
// To add one: a directory here with `index.tsx` exporting `plugin`, and a line below.
import { fetchPlugins, type AgentConfig, type PluginList } from '../agentClient';
import { REPLAY_KEY } from '../components/ReplayStrip';
import type { ShellHost } from '../shell/host';
import type { FrontendPlugin } from '../shell/plugin';
import { backendLeftOut, plan } from '../shell/plan';

/** `backend`: the agent's plugin this page plugin fronts. When the agent leaves that one out (a
 *  profile, AGENT_PLUGINS_DISABLED), this one is left out of the page too (stage 158). */
interface Available { id: string; needs?: string[]; backend?: string; load: () => Promise<{ plugin: FrontendPlugin }> }

export const AVAILABLE: Available[] = [
  { id: 'map', backend: 'map', load: () => import('./map') },
  { id: 'tools', load: () => import('./tools') },
  { id: 'workflows', load: () => import('./workflows') },
  { id: 'rs-embed', needs: ['map', 'tools'], backend: 'rs_embed', load: () => import('./rs-embed') },
  { id: 'views', needs: ['tools'], load: () => import('./views') },
  { id: 'create', needs: ['tools'], backend: 'create_mode', load: () => import('./create') },
];

/** How long the page waits for the agent's plugin list before it loads every page plugin, as it
 *  did before it asked. */
export const ASK_AGENT_MS = 1500;

/** The agent's plugin list, asked with the connection the page has saved; null in a replay, in
 *  local (offline) mode, or when the agent does not answer in time. */
async function agentPlugins(): Promise<PluginList | null> {
  if (REPLAY_KEY) return null;
  let saved: { mode?: string; cfg?: Partial<AgentConfig> } = {};
  try { saved = JSON.parse(localStorage.getItem('iguide-map-ui') || '{}'); } catch { /* */ }
  if (saved.mode === 'local') return null;
  const cfg: AgentConfig = { endpoint: '/agent/chat/stream', uploadEndpoint: '/agent/files/upload', apiKey: '',
                             ...(saved.cfg || {}) } as AgentConfig;
  const late = new Promise<null>((resolve) => setTimeout(() => resolve(null), ASK_AGENT_MS));
  return Promise.race([fetchPlugins(cfg, true), late]);
}

const split = (v: string | null | undefined) => (v || '').split(',').map((x) => x.trim()).filter(Boolean);

/** The ids left out, from the build and from the address. */
export function withoutIds(search: string = typeof location === 'undefined' ? '' : location.search): Set<string> {
  return new Set([
    ...split(import.meta.env.VITE_UI_WITHOUT),
    ...split(new URLSearchParams(search).get('ui-without')),
  ]);
}

/** Load and install every plugin that is on. One that fails to load or to install is left out
 *  and reported; the page still starts, as a chat page if need be. */
export async function loadPlugins(host: ShellHost): Promise<void> {
  const byAgent = backendLeftOut(AVAILABLE, await agentPlugins());
  const { load, leftOut } = plan(AVAILABLE, new Set([...withoutIds(), ...Object.keys(byAgent)]));
  host.leftOut.push(...leftOut.map((l) => (byAgent[l.id] ? { id: l.id, why: byAgent[l.id] } : l)));
  for (const id of load) {
    const entry = AVAILABLE.find((p) => p.id === id)!;
    const missing = (entry.needs || []).find((n) => !host.installed.includes(n));
    if (missing) { host.leftOut.push({ id, why: `needs ${missing}, which did not load` }); continue; }
    try {
      host.install((await entry.load()).plugin);
    } catch (e: any) {
      console.error(`plugin ${id} was not loaded:`, e);
      host.leftOut.push({ id, why: String(e?.message || e) });
    }
  }
}
