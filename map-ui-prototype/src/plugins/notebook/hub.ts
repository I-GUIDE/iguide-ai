// The JupyterHub browser's rules (architecture stage 193.4), apart from React so notebook.check.ts
// can run them. The backend is the platform_jupyter plugin: its panel declares the buttons the
// browser may press (List a folder, Open a file, Copy again), and its tools answer them.
import type { PanelDecl } from '../../panels';

export const HUB_BACKEND = 'platform_jupyter';

export interface HubEntry { name: string; path: string; type: 'directory' | 'notebook' | 'file'; size?: number; modified?: string }

export interface HubListing { path: string; parent?: string; entries: HubEntry[]; more?: number;
  /** This folder in JupyterLab, for a new tab with the user's own hub sign-in (stage 193.5). */
  lab?: string }

/** A hub_files result, or null when it is not one. */
export function parseListing(content: string): HubListing | { error: string } | null {
  let got: any;
  try { got = JSON.parse(content); } catch { return null; }
  if (!got || typeof got !== 'object') return null;
  if (got.ok === false) return { error: String(got.error || 'the hub did not answer') };
  if (!Array.isArray(got.entries)) return null;
  const lab = typeof got.lab === 'string' && /^https?:\/\//.test(got.lab) ? got.lab : undefined;
  return { path: String(got.path ?? ''), parent: got.parent, entries: got.entries, more: got.more, ...(lab ? { lab } : {}) };
}

/** What a hub_fetch result says: where the copy is, and its download. */
export interface Fetched {
  ok: boolean; error?: string; path?: string; hub_path?: string; type?: string;
  already_here?: boolean; note?: string; file_id?: string; filename?: string; download_url?: string;
}

export function parseFetched(content: string): Fetched {
  try {
    const got = JSON.parse(content);
    return got && typeof got === 'object' ? got : { ok: false, error: 'no answer' };
  } catch {
    return { ok: false, error: 'the answer was not readable' };
  }
}

/** The breadcrumb of a folder: home first, then each folder down to it. */
export function crumbs(path: string): { label: string; path: string }[] {
  const parts = path.split('/').filter(Boolean);
  return [{ label: 'Home', path: '' }, ...parts.map((p, i) => ({ label: p, path: parts.slice(0, i + 1).join('/') }))];
}

export function sizeText(n?: number): string {
  if (n === undefined || n === null) return '';
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(n < 10 * 1024 ? 1 : 0)} KB`;
  return `${(n / 1024 / 1024).toFixed(1)} MB`;
}

/** Whether the browser can do anything here: the hub plugin is on and declares its buttons. */
export function hubAvailable(panel: PanelDecl | null | undefined): boolean {
  return !!panel?.controls?.some((c) => c.type === 'button' && c.action === 'tool' && c.tool === 'hub_files');
}

/** For someone who has no hub here (stage 368). The first time a hub turns them away, it says why in its own words. */
export const NO_HUB = 'There is no JupyterHub here for you: this agent has none, or yours does not let you in now.';

/** What stopped the browser, in words for its user. */
export const hubProblem = (e: any): string => (e?.reason === 'gate_closed' ? NO_HUB : String(e?.message || e));

// --- writes (stage 193.6) --------------------------------------------------------------------

export const joinPath = (folder: string, name: string): string => (folder ? `${folder}/${name}` : name);
export const baseName = (path: string): string => path.split('/').pop() || path;
export const folderOf = (path: string): string => (path.includes('/') ? path.slice(0, path.lastIndexOf('/')) : '');

/** Why a name typed for a new folder or a rename cannot be used, or null. */
export function badName(name: string): string | null {
  const n = name.trim();
  if (!n) return 'Type a name.';
  if (n.includes('/') || n.includes('\\')) return 'A name has no slashes; open the folder to put it there.';
  if (n === '.' || n === '..') return 'That name is taken by the folder itself.';
  if (n.startsWith('.')) return 'The hub hides names that start with a dot.';
  return null;
}

/** How a notebook in the conversation goes to the hub: a copy taken from the hub (hub/<path>)
 *  goes back over its original, which asks first ("Replace on hub"); any other goes into the
 *  folder the browser shows, under its own name. */
export function savePlan(nbPath: string, folder: string): { label: string; values: Record<string, string>; to: string } {
  if (nbPath.startsWith('hub/')) {
    const to = nbPath.slice(4);
    return { label: 'Replace on hub', values: { source: nbPath, to }, to };
  }
  const to = joinPath(folder, baseName(nbPath));
  return { label: 'Save to hub', values: { source: nbPath, to }, to };
}

export type RowAction = 'open' | 'rename' | 'duplicate' | 'delete' | 'checkpoint' | 'restore';

/** What a row's menu offers. Restore points are a file's or a notebook's, not a folder's. */
export function rowActions(e: HubEntry): { key: RowAction; label: string }[] {
  const out: { key: RowAction; label: string }[] = [
    { key: 'open', label: e.type === 'directory' ? 'Open folder' : 'Copy into this conversation' },
    { key: 'rename', label: 'Rename or move…' },
  ];
  if (e.type !== 'directory') out.push({ key: 'duplicate', label: 'Duplicate' });
  if (e.type !== 'directory') {
    out.push({ key: 'checkpoint', label: 'Save a restore point' }, { key: 'restore', label: 'Revert to the restore point…' });
  }
  out.push({ key: 'delete', label: 'Delete…' });
  return out;
}

/** The panel button a row action presses, and the values it fills. */
export function actionControl(a: Exclude<RowAction, 'open'>, e: HubEntry, to?: string): { label: string; values: Record<string, string> } {
  const label = { rename: 'Rename', duplicate: 'Duplicate', delete: 'Delete', checkpoint: 'Save restore point', restore: 'Revert' }[a];
  return { label, values: { path: e.path, ...(to !== undefined ? { to } : {}) } };
}
