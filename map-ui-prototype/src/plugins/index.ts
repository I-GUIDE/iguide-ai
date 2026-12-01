// Which frontend plugins this page loads (architecture stage 134).
//
// Each is a separate chunk, fetched only when it is on: a page without the map never downloads
// MapLibre or deck.gl. A plugin is left out by the build (`VITE_UI_WITHOUT=map`) or by the
// address (`?ui-without=map`), and with it every plugin that needs it.
//
// To add one: a directory here with `index.tsx` exporting `plugin`, and a line below.
import type { ShellHost } from '../shell/host';
import type { FrontendPlugin } from '../shell/plugin';
import { plan } from '../shell/plan';

interface Available { id: string; needs?: string[]; load: () => Promise<{ plugin: FrontendPlugin }> }

export const AVAILABLE: Available[] = [
  { id: 'map', load: () => import('./map') },
  { id: 'tools', load: () => import('./tools') },
  { id: 'workflows', load: () => import('./workflows') },
  { id: 'rs-embed', needs: ['map', 'tools'], load: () => import('./rs-embed') },
  { id: 'views', needs: ['tools'], load: () => import('./views') },
  { id: 'create', needs: ['tools'], load: () => import('./create') },
];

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
  const { load, leftOut } = plan(AVAILABLE, withoutIds());
  host.leftOut.push(...leftOut);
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
