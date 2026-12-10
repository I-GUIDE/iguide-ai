// The notebook panel's state, the rules for its buttons and for selecting cells, apart from React
// so a check can run them (notebook.check.ts; architecture stages NB1, 210.2 and 210.4).
//
// Nothing here decides what a button may do. The backend plugin declares its controls
// (agent_runtime/plugins/packages/notebook PANEL); a button here is drawn only when a control
// declares it, and its arguments are that control's, filled from the cell. The server runs only
// what a control declares (panel_run), so a control this page has no button for is simply unused.
import { type PanelDecl, type ToolButton, toolArgs } from '../../panels';
import { joined, type KernelState, type NbCell, type NotebookEvent } from './nb';
import { tidy } from '../../contextMenu';

export interface NbListed { path: string; where: string; file_id?: string }

/** A run's outcome as the backend reports it with the notebook (live.py). */
export interface NbRun { ok?: boolean; tool?: string; error_cell?: number; timed_out?: boolean; notes?: string[]; error?: string }

/** What the `notebook` stream event carries: a listing, or one notebook whole with its kernel. */
export type StreamEvent = { notebooks: NbListed[] } | (NotebookEvent & { run?: NbRun }) | KernelEvent | CellEvent;

/** A kernel's state alone (live.kernel_event): sent after a status or start. */
export interface KernelEvent { path: string; kernel: KernelState; notebook?: undefined; tool?: undefined; cell?: undefined }

/** One cell as the agent's run leaves it (live.cell_event, stage 328): cleared as it starts, its
 *  output so far while it runs, its outputs as saved when it ends; with the kernel's state. */
export interface CellEvent {
  path: string;
  cell: { index: number; source: string | string[]; outputs: NbCell['outputs']; execution_count: number | null };
  kernel?: KernelState;
  notebook?: undefined;
  tool?: undefined;
}

export interface NotebookState {
  /** The conversation's notebooks; null until listed. */
  list: NbListed[] | null;
  /** By path, the latest view of each notebook the agent or the user has opened. */
  books: Record<string, NotebookEvent & { run?: NbRun }>;
  /** The notebook on screen. */
  open: string | null;
  /** What the user started from the pane and is waiting on: a cell's index, or 'all'. */
  running: number | 'all' | null;
}

export const EMPTY_STATE: NotebookState = { list: null, books: {}, open: null, running: null };

/** The state after a `notebook` event. A notebook other than the one on screen is kept and
 *  listed, and replaces the view only when none is open: the agent working on another file does
 *  not take the user's away. Returns whether it was a notebook this conversation had not shown. */
export function applyEvent(state: NotebookState, ev: StreamEvent): { state: NotebookState; fresh: boolean } {
  if ('notebooks' in ev) {
    const list = ev.notebooks;
    const open = state.open ?? (list.length === 1 && list[0].path in state.books ? list[0].path : null);
    return { state: { ...state, list, open }, fresh: false };
  }
  if (ev && typeof ev.path === 'string' && !ev.notebook && 'cell' in ev && ev.cell && typeof ev.cell === 'object') {
    // One cell of a run (stage 328). It replaces the cell on screen only while that cell still has
    // the source that ran: a cell the user is editing, or one an edit moved, is left alone, and the
    // notebook the call sends when it returns settles it either way.
    const book = state.books[ev.path];
    if (!book) return { state, fresh: false };
    const { index, source, outputs, execution_count } = ev.cell;
    const cells = book.notebook.cells;
    const here = cells[index];
    const same = !!here && here.cell_type === 'code' && joined(here.source) === joined(source);
    const next = same
      ? cells.map((c, i) => (i === index ? { ...c, outputs: outputs || [], execution_count } : c))
      : cells;
    return { state: { ...state, books: { ...state.books, [ev.path]: {
      ...book, notebook: same ? { ...book.notebook, cells: next } : book.notebook,
      kernel: ev.kernel && typeof ev.kernel === 'object' ? ev.kernel : book.kernel } } }, fresh: false };
  }
  if (ev && typeof ev.path === 'string' && !ev.notebook && ev.kernel && typeof ev.kernel === 'object') {
    // Only the kernel changed: the view stays as it is, and a notebook not shown yet is not added.
    const book = state.books[ev.path];
    return { state: book ? { ...state, books: { ...state.books, [ev.path]: { ...book, kernel: ev.kernel } } } : state,
             fresh: false };
  }
  if (!ev || typeof ev.path !== 'string' || !ev.notebook || !Array.isArray(ev.notebook.cells)) {
    return { state, fresh: false };
  }
  // A notebook the tools read is in the working directory now (an attachment is copied there).
  const known = state.list ?? [];
  const list = known.some((n) => n.path === ev.path)
    ? known.map((n) => (n.path === ev.path ? { path: n.path, where: 'working directory' } : n))
    : [...known, { path: ev.path, where: 'working directory' }];
  const fresh = !(ev.path in state.books);
  return { state: { ...state, list, books: { ...state.books, [ev.path]: ev }, open: state.open ?? ev.path }, fresh };
}

/** The agent's tools that change a notebook: one of these brings its tab to the front. */
export const CHANGES = ['notebook_edit', 'notebook_run', 'notebook_execute'];

/** What a turn has done with each notebook's tab so far, by path. */
export type TabMarks = Map<string, 'behind' | 'front'>;

/** What the agent's `notebook` event does to the notebook's tab (stage 212). A notebook the agent
 *  changes (edits or runs) comes to the front, once a turn: switch away and its next edit in the
 *  same turn leaves you where you are. One it only reads, or whose kernel it starts or stops, gets
 *  a tab behind the one you are looking at, once a turn: close it and it stays closed. A listing
 *  touches no tab. Updates `marks`. */
export function tabMove(ev: StreamEvent, marks: TabMarks): 'front' | 'behind' | null {
  if (!ev || 'notebooks' in ev || typeof ev.path !== 'string' || !ev.path || !ev.notebook) return null;
  const had = marks.get(ev.path);
  if (CHANGES.includes(ev.tool || '')) {
    if (had === 'front') return null;
    marks.set(ev.path, 'front');
    return 'front';
  }
  if (had) return null;
  marks.set(ev.path, 'behind');
  return 'behind';
}

/** The tool control with this label, if the plugin declares it. */
export function toolControl(panel: PanelDecl | null | undefined, label: string): ToolButton | null {
  const el = (panel?.controls || []).find((c) => c.type === 'button' && c.action === 'tool' && c.label === label);
  return (el as ToolButton) || null;
}

/** The declared text the panel shows as it is (what a run does). */
export function notes(panel: PanelDecl | null | undefined): string[] {
  return (panel?.controls || []).flatMap((c) => (c.type === 'text' ? [c.text] : []));
}

/** The field values a cell fills: the notebook, the cell's index (from 0, as the tools count),
 *  and its source as on screen (the draft, when there is one). */
export function cellValues(path: string, index: number, cell: NbCell, draft?: string): Record<string, string> {
  return { path, index: String(index), source: draft ?? joined(cell.source) };
}

export const hasError = (cell: NbCell | undefined): boolean =>
  !!cell && (cell.outputs || []).some((o) => o.output_type === 'error');

/** Cells selected in the pane, as context for the user's next message (stage 210.4). Indexes
 *  from 0, sorted; the page and the chip say them from 1. */
export interface Selection { path: string; cells: number[] }

/** The selection after a click on a cell. A plain click selects that cell alone; shift-click
 *  selects from the anchor to it, in one notebook. A click never clears: double-clicking to edit
 *  starts with a click, so "click again to clear" unselected a cell the user had just edited and
 *  then clicked to ask about (measured in the browser, stage 210.4). Esc, the chip's × and Clear
 *  clear it. */
export function selectCells(sel: Selection | null, anchor: number | null, path: string, index: number,
                            shift: boolean): { sel: Selection | null; anchor: number | null } {
  if (shift && sel && sel.path === path && anchor !== null) {
    const lo = Math.min(anchor, index);
    const hi = Math.max(anchor, index);
    return { sel: { path, cells: Array.from({ length: hi - lo + 1 }, (_, k) => lo + k) }, anchor };
  }
  return { sel: { path, cells: [index] }, anchor: index };
}

/** "cell 2", "cells 2–4", "cells 2, 5": numbered from 1, as the pane shows them. */
export function cellsPhrase(cells: number[]): string {
  const n = cells.map((i) => i + 1);
  if (n.length === 1) return `cell ${n[0]}`;
  const run = n.every((v, k) => k === 0 || v === n[k - 1] + 1);
  return `cells ${run ? `${n[0]}–${n[n.length - 1]}` : n.join(', ')}`;
}

/** The chip above the message box: the notebook's name, the cells, and "error" when one of them
 *  holds one. */
export function chipText(sel: Selection, cells: NbCell[] | undefined): string {
  const name = sel.path.split('/').pop() || sel.path;
  const failed = sel.cells.some((i) => hasError(cells?.[i]));
  return `${name} · ${cellsPhrase(sel.cells)}${failed ? ' · error' : ''}`;
}

/** The message box's placeholder while cells are selected. It does not name the cells: the chip
 *  right above it does, and "Ask why cell 3 failed…" (158 px) wrapped in the 144 px the box has
 *  beside the map, notebook, attach and send buttons (stage 210.5). */
export function placeholderFor(sel: Selection, cells: NbCell[] | undefined): string {
  if (sel.cells.length > 1) return 'Ask about them…';
  return hasError(cells?.[sel.cells[0]]) ? 'Why did it fail?' : 'Ask about it…';
}

/** What goes with the message: the request field (where; the server reads the cells from the
 *  file), and a sentence for the question's record naming them. */
export function selectionRequest(sel: Selection): { field: Selection; hint: string } {
  return { field: { path: sel.path, cells: [...sel.cells] },
           hint: `About ${cellsPhrase(sel.cells)} of the notebook ${sel.path}, selected in the notebook pane.` };
}

/** A selection still pointing at cells the notebook has: cells past its end are dropped (the
 *  agent deleted some), and nothing is left when none remain. */
export function keepSelection(sel: Selection | null, books: Record<string, NotebookEvent>): Selection | null {
  if (!sel) return null;
  const n = books[sel.path]?.notebook.cells.length;
  if (n === undefined) return sel;
  const cells = sel.cells.filter((i) => i < n);
  return cells.length ? { path: sel.path, cells } : null;
}

/** A tool control's arguments. An argument that is one field whole takes the field's value
 *  untrimmed, so a saved cell keeps its exact text. The `index` argument is sent as a number,
 *  which is what notebook_edit's schema takes; `cells` stays text, as notebook_execute's does.
 *  The server pins every value the control writes as it is. */
export function argsFor(button: ToolButton, values: Record<string, string>): Record<string, string | number | boolean> {
  const out = toolArgs(button, values);
  for (const [k, v] of Object.entries(button.args)) {
    const whole = typeof v === 'string' ? /^\{([a-z][a-z0-9_]*)\}$/.exec(v) : null;
    if (!whole) continue;
    const raw = values[whole[1]] ?? '';
    if (!raw.trim()) { delete out[k]; continue; }
    out[k] = (k === 'index' || k === 'to') && /^\d+$/.test(raw.trim()) ? Number(raw.trim()) : raw;
  }
  return out;
}

/** A run's notes as the pane shows them: the note saying where the kernel runs is for the agent;
 *  the pane says that itself, from the kernel's state (whereLine). */
export function paneNotes(notes: string[] | undefined): string[] {
  return (notes || []).filter((n) => !/^this kernel runs on the /.test(n));
}

/** Where this notebook's kernel runs, from its state (stage 193.3): the sandbox has no network
 *  and keeps files in the conversation; a hub kernel has the hub's packages and keeps files there. */
export function whereLine(kernel: { state?: string; backend?: string } | undefined): string | null {
  const backend = kernel?.state === 'running' ? kernel.backend : undefined;
  if (!backend) return null;
  if (backend === 'hub') {
    return 'This kernel runs on JupyterHub, with the hub\'s packages and network. Files its cells write are on the hub, not in this conversation.';
  }
  if (backend === 'local-unsafe') {
    return 'This kernel runs as a process on the agent\'s own machine (local mode), not in a sandbox. Files its cells write are in this conversation.';
  }
  return 'This kernel runs in the sandbox, with no network. Files its cells write are in this conversation.';
}

/** One line about the last run, or null. Cells are counted from 1 here, as a reader counts. */
export function runLine(run: NbRun | null | undefined): string | null {
  if (!run) return null;
  if (run.timed_out) return 'The run timed out; the cell was interrupted and the kernel kept its other state.';
  if (run.error_cell !== undefined && run.error_cell !== null) return `The run stopped at cell ${run.error_cell + 1} with an error.`;
  if (run.ok) return null;
  return run.error ? `The run did not start: ${run.error.slice(0, 300)}` : 'The run did not finish.';
}

/** The kernel chip: what the kernel is doing now. Busy while the pane runs a cell, or while the
 *  server says a request holds the kernel (the agent's run, a restart) or the hub says it is busy
 *  (a cell run from JupyterLab); starting while one starts; no kernel only when there is none. */
export function kernelChip(k: KernelState | undefined, paneRunning: boolean):
    { kind: 'busy' | 'running' | 'starting' | 'none'; label: string; title: string } {
  const state = k?.state ?? 'none';
  const where = k?.backend === 'hub' ? 'on JupyterHub' : k?.backend ? `(${k.backend})` : '';
  if (state === 'running') {
    const ran = `${k?.cells_run ?? 0} cell(s) run in it.`;
    if (paneRunning || k?.activity === 'busy') {
      const cell = typeof k?.cell === 'number' ? `Running cell ${k.cell + 1}. ` : '';
      return { kind: 'busy', label: 'busy', title: `${cell}The kernel ${where} is running code. ${ran}`.replace(/  +/g, ' ') };
    }
    if (k?.activity && k.activity !== 'idle') {
      return { kind: 'starting', label: k.activity, title: `The kernel ${where} is ${k.activity}.`.replace(/  +/g, ' ') };
    }
    return { kind: 'running', label: 'idle', title: `A live kernel ${where} keeps this notebook's variables. ${ran}`.replace(/  +/g, ' ') };
  }
  if (paneRunning) return { kind: 'busy', label: 'busy', title: 'Starting a kernel to run the cell.' };
  if (state === 'starting') return { kind: 'starting', label: 'starting', title: 'The kernel is starting.' };
  return { kind: 'none', label: 'no kernel',
           title: k?.error ? `No kernel: ${k.error}` : 'No kernel yet: running a cell starts one.' };
}

// --- the cell menu and the add-cell buttons (stage 327) --------------------------------------

export type CellAct = 'run' | 'runFrom' | 'runTo' | 'edit' | 'codeAbove' | 'codeBelow' | 'mdAbove' | 'mdBelow'
  | 'up' | 'down' | 'retype' | 'copy' | 'select' | 'delete';
export type CellMenuRow = { act: CellAct; label: string; disabled?: string; danger?: boolean; hint?: string } | 'sep';

/** What a cell's right-click menu offers, from what the panel declares. A row the panel gives no
 *  button for is left out; one that cannot run now says why. */
export function cellMenu(cell: NbCell, index: number, total: number, panel: PanelDecl | null | undefined,
                         busy: boolean, selected: boolean): CellMenuRow[] {
  const has = (label: string) => !!toolControl(panel, label);
  const wait = busy ? 'Wait for the running cell to finish' : undefined;
  const code = cell.cell_type === 'code';
  const n = index + 1;
  const rows: CellMenuRow[] = [];
  if (code && has('Run this cell')) rows.push({ act: 'run', label: `Run cell ${n}`, disabled: wait });
  if (code && has('Run from here') && index < total - 1) rows.push({ act: 'runFrom', label: `Run cells ${n} to ${total}`, disabled: wait });
  if (code && has('Run up to here') && index > 0) rows.push({ act: 'runTo', label: `Run cells 1 to ${n}`, disabled: wait });
  rows.push('sep');
  if (has('Save cell')) rows.push({ act: 'edit', label: 'Edit', hint: 'double-click', disabled: wait });
  if (has('Insert cell')) {
    rows.push({ act: 'codeAbove', label: 'Insert code cell above', disabled: wait },
              { act: 'codeBelow', label: 'Insert code cell below', disabled: wait },
              { act: 'mdAbove', label: 'Insert markdown cell above', disabled: wait },
              { act: 'mdBelow', label: 'Insert markdown cell below', disabled: wait });
  }
  rows.push('sep');
  if (has('Move cell')) {
    rows.push({ act: 'up', label: 'Move up', disabled: wait || (index === 0 ? 'It is the first cell' : undefined) },
              { act: 'down', label: 'Move down', disabled: wait || (index >= total - 1 ? 'It is the last cell' : undefined) });
  }
  if (has('Change cell type') && (code || cell.cell_type === 'markdown')) {
    rows.push({ act: 'retype', label: code ? 'Change to markdown' : 'Change to code', disabled: wait });
  }
  rows.push('sep');
  rows.push({ act: 'copy', label: 'Copy the cell\'s text' });
  rows.push({ act: 'select', label: selected ? 'Remove from the chat\'s selection' : 'Select for the chat',
              hint: 'click' });
  if (has('Delete cell')) rows.push('sep', { act: 'delete', label: 'Delete cell', danger: true, disabled: wait });
  return tidy(rows);
}

/** The values a cell menu row's button is filled from. */
export function cellActValues(act: CellAct, path: string, index: number, total: number, cell: NbCell): Record<string, string> {
  const base = cellValues(path, index, cell);
  switch (act) {
    case 'runFrom': return { ...base, last: String(total - 1) };
    case 'codeAbove': return { path, index: String(index), cell_type: 'code' };
    case 'codeBelow': return { path, index: String(index + 1), cell_type: 'code' };
    case 'mdAbove': return { path, index: String(index), cell_type: 'markdown' };
    case 'mdBelow': return { path, index: String(index + 1), cell_type: 'markdown' };
    case 'up': return { path, index: String(index), to: String(index - 1) };
    case 'down': return { path, index: String(index), to: String(index + 1) };
    case 'retype': return { ...base, cell_type: cell.cell_type === 'code' ? 'markdown' : 'code' };
    default: return base;
  }
}

/** The panel button each row presses, or null for a row the page does itself. */
export const CELL_ACT_BUTTON: Partial<Record<CellAct, string>> = {
  run: 'Run this cell', runFrom: 'Run from here', runTo: 'Run up to here',
  codeAbove: 'Insert cell', codeBelow: 'Insert cell', mdAbove: 'Insert cell', mdBelow: 'Insert cell',
  up: 'Move cell', down: 'Move cell', retype: 'Change cell type', delete: 'Delete cell',
};
