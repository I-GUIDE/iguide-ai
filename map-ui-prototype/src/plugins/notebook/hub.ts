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
