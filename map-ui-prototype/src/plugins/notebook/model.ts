// The notebook panel's state and the rules for its buttons, apart from React so a check can run
// them (notebook.check.ts; architecture stages NB1 and 210.2).
//
// Nothing here decides what a button may do. The backend plugin declares its controls
// (agent_runtime/plugins/packages/notebook PANEL); a button here is drawn only when a control
// declares it, and its arguments are that control's, filled from the cell. The server runs only
// what a control declares (panel_run), so a control this page has no button for is simply unused.
import { type PanelDecl, type PanelElement, type ToolButton, fillTemplate, toolArgs } from '../../panels';
import { joined, stripAnsi, type NbCell, type NotebookEvent } from './nb';

export interface NbListed { path: string; where: string; file_id?: string }

/** A run's outcome as the backend reports it with the notebook (live.py). */
export interface NbRun { ok?: boolean; tool?: string; error_cell?: number; timed_out?: boolean; notes?: string[]; error?: string }

/** What the `notebook` stream event carries: a listing, or one notebook whole with its kernel. */
export type StreamEvent = { notebooks: NbListed[] } | (NotebookEvent & { run?: NbRun });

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
  if (!ev || 'notebooks' in ev || typeof ev.path !== 'string' || !ev.path) return null;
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

/** The prompt controls, in the order declared (Explain, Fix, Extend). */
export function promptControls(panel: PanelDecl | null | undefined) {
  return (panel?.controls || []).filter((c): c is Extract<PanelElement, { action: 'prompt' }> =>
    c.type === 'button' && c.action === 'prompt');
}

/** The declared text the panel shows as it is (what a run does). */
export function notes(panel: PanelDecl | null | undefined): string[] {
  return (panel?.controls || []).flatMap((c) => (c.type === 'text' ? [c.text] : []));
}

/** A cell's error as the Fix prompt quotes it: name, value and the traceback's last lines, or a
 *  line saying it raised none here. */
export function errorOf(cell: NbCell): string {
  const err = (cell.outputs || []).find((o) => o.output_type === 'error');
  if (!err) return 'It raised no error in its last run here.';
  const tb = stripAnsi((err.traceback || []).join('\n')).trim().split('\n').slice(-12).join('\n');
  return `The error it raised:\n\n\`\`\`\n${err.ename}: ${err.evalue}${tb ? `\n${tb}` : ''}\n\`\`\``;
}

/** The field values a cell fills: the notebook, the cell's index, its source as on screen (the
 *  draft, when there is one), and its error. */
export function cellValues(path: string, index: number, cell: NbCell, draft?: string): Record<string, string> {
  return { path, index: String(index), source: draft ?? joined(cell.source), error: errorOf(cell) };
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
    out[k] = k === 'index' && /^\d+$/.test(raw.trim()) ? Number(raw.trim()) : raw;
  }
  return out;
}

/** A prompt control's text for a cell (fillTemplate trims each value: only the blank lines
 *  around the source go). */
export function promptFor(template: string, values: Record<string, string>): string {
  return fillTemplate(template, values);
}

/** One line about the last run, or null. */
export function runLine(run: NbRun | null | undefined): string | null {
  if (!run) return null;
  if (run.timed_out) return 'The run timed out; the cell was interrupted and the kernel kept its other state.';
  if (run.error_cell !== undefined && run.error_cell !== null) return `The run stopped at cell ${run.error_cell} with an error.`;
  if (run.ok) return null;
  return run.error ? `The run did not start: ${run.error.slice(0, 300)}` : 'The run did not finish.';
}
