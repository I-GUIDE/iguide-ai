// What the notebook pane draws, from the notebook the agent sends (architecture stage 210). Pure
// functions only, so `nb.check.ts` can hold them to their rules without a browser.

/** A notebook's kernel (live_kernels.LiveKernel.status): ``state`` none, starting, running or dead;
 *  while running, ``activity`` busy or idle (or what the hub says, e.g. starting after a restart),
 *  and ``cell`` the index a run is on. ``error`` is why the pane could not start one. */
export interface KernelState { state: string; backend?: string; cells_run?: number; idle_seconds?: number;
                               activity?: string; cell?: number; error?: string }

/** One `notebook` stream event (agent_runtime/plugins/packages/notebook/live.py). */
export interface NotebookEvent {
  path: string;
  notebook: { cells: NbCell[]; metadata?: Record<string, unknown> };
  kernel: KernelState;
  tool?: string;
  ok?: boolean;
}

export interface NbCell {
  cell_type: 'code' | 'markdown' | 'raw';
  source: string | string[];
  outputs?: NbOutput[];
  execution_count?: number | null;
  id?: string;
}

export interface NbOutput {
  output_type: string;
  name?: string;
  text?: string | string[];
  data?: Record<string, string | string[]>;
  ename?: string;
  evalue?: string;
  traceback?: string[];
}

/** An output as the pane shows it. HTML is never put into the page: it goes in a frame with no
 *  scripts (`sandbox=""`), and an image only ever as an <img> from a data URL. */
export type Shown =
  | { kind: 'text'; text: string; stream?: 'stdout' | 'stderr' }
  | { kind: 'error'; title: string; text: string }
  | { kind: 'image'; src: string; alt: string }
  | { kind: 'html'; html: string };

export const joined = (v: string | string[] | undefined | null): string =>
  Array.isArray(v) ? v.join('') : String(v ?? '');

// eslint-disable-next-line no-control-regex
const ANSI = /\u001b\[[0-9;]*[A-Za-z]/g;
export const stripAnsi = (s: string): string => s.replace(ANSI, '');

const IMAGE_TYPES = ['image/png', 'image/jpeg', 'image/gif', 'image/svg+xml'];

/** What to draw for one output, the richest form first, as Jupyter does. */
export function shown(out: NbOutput): Shown[] {
  if (out.output_type === 'stream') {
    return [{ kind: 'text', text: joined(out.text), stream: out.name === 'stderr' ? 'stderr' : 'stdout' }];
  }
  if (out.output_type === 'error') {
    return [{ kind: 'error', title: `${out.ename ?? 'Error'}: ${out.evalue ?? ''}`,
              text: stripAnsi((out.traceback ?? []).join('\n')) }];
  }
  const data = out.data ?? {};
  for (const mime of IMAGE_TYPES) {
    if (data[mime]) {
      const raw = joined(data[mime]);
      const src = mime === 'image/svg+xml'
        ? `data:image/svg+xml;charset=utf-8,${encodeURIComponent(raw)}`
        : `data:${mime};base64,${raw.replace(/\s+/g, '')}`;
      return [{ kind: 'image', src, alt: joined(data['text/plain']) || 'figure' }];
    }
  }
  if (data['text/html']) return [{ kind: 'html', html: joined(data['text/html']) }];
  if (data['text/markdown']) return [{ kind: 'text', text: joined(data['text/markdown']) }];
  if (data['text/plain'] !== undefined) return [{ kind: 'text', text: joined(data['text/plain']) }];
  return [];
}

/** A whole HTML document for an output's frame: the output's HTML, readable table styles, and a
 *  policy that loads nothing (the frame also has no scripts). */
export function htmlFrame(html: string): string {
  return '<!doctype html><html><head><meta charset="utf-8">'
    + '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; style-src \'unsafe-inline\'; img-src data:">'
    + '<style>body{margin:0;font:13px system-ui,sans-serif;color:#1f2933}table{border-collapse:collapse}'
    + 'th,td{border:1px solid #d9dee5;padding:2px 6px;text-align:right}th{background:#f3f5f8}</style>'
    + `</head><body>${html}</body></html>`;
}

/** A height for an output's frame. A frame with no scripts and no shared origin cannot be
 *  measured, so it is estimated from the HTML: a table's rows (a DataFrame is most of what a
 *  notebook shows as HTML), else its lines. Resizable by the user either way. */
export function htmlHeight(html: string): number {
  const rows = (html.match(/<tr[\s>]/gi) || []).length;
  const est = rows ? rows * 21 + 26 : html.split(/<br|<p|<div|<li|\n/i).length * 18 + 16;
  return Math.max(48, Math.min(420, est));
}

/** Markdown, enough for a notebook's prose: headings, lists, paragraphs, code blocks, and
 *  **bold**, *italic* and `code` inline. Returned as blocks of plain strings; the pane turns them
 *  into elements, so nothing a cell holds is ever parsed as HTML. */
export type MdBlock =
  | { kind: 'h'; level: number; text: string }
  | { kind: 'p'; text: string }
  | { kind: 'li'; text: string; ordered: boolean }
  | { kind: 'code'; text: string; lang?: string };

export function markdownBlocks(src: string): MdBlock[] {
  const out: MdBlock[] = [];
  const lines = src.replace(/\r\n/g, '\n').split('\n');
  let para: string[] = [];
  const flush = () => { if (para.length) { out.push({ kind: 'p', text: para.join(' ') }); para = []; } };
  for (let i = 0; i < lines.length; i++) {
    const line = lines[i];
    if (/^```/.test(line)) {
      flush();
      const body: string[] = [];
      const lang = line.slice(3).trim().toLowerCase();
      for (i += 1; i < lines.length && !/^```/.test(lines[i]); i++) body.push(lines[i]);
      out.push(lang ? { kind: 'code', text: body.join('\n'), lang } : { kind: 'code', text: body.join('\n') });
      continue;
    }
    const h = /^(#{1,6})\s+(.*)$/.exec(line);
    if (h) { flush(); out.push({ kind: 'h', level: h[1].length, text: h[2] }); continue; }
    const li = /^\s*([-*+]|\d+[.)])\s+(.*)$/.exec(line);
    if (li) { flush(); out.push({ kind: 'li', text: li[2], ordered: /\d/.test(li[1]) }); continue; }
    if (!line.trim()) { flush(); continue; }
    para.push(line.trim());
  }
  flush();
  return out;
}

/** Inline spans of a markdown line: plain, bold, italic, code. */
export type Span = { t: string; b?: boolean; i?: boolean; code?: boolean };

export function spans(text: string): Span[] {
  const out: Span[] = [];
  const re = /(`[^`]+`|\*\*[^*]+\*\*|\*[^*]+\*)/g;
  let last = 0;
  for (let m = re.exec(text); m; m = re.exec(text)) {
    if (m.index > last) out.push({ t: text.slice(last, m.index) });
    const tok = m[0];
    if (tok.startsWith('`')) out.push({ t: tok.slice(1, -1), code: true });
    else if (tok.startsWith('**')) out.push({ t: tok.slice(2, -2), b: true });
    else out.push({ t: tok.slice(1, -1), i: true });
    last = m.index + tok.length;
  }
  if (last < text.length) out.push({ t: text.slice(last) });
  return out;
}

/** The cells a "Run all" asks for: the whole notebook. A single cell is its index. */
export const cellsArg = (index?: number): string => (index === undefined ? '' : String(index));

/** The notebook as a file to save, outputs included. */
export function ipynbText(ev: NotebookEvent): string {
  return JSON.stringify(ev.notebook, null, 1);
}
