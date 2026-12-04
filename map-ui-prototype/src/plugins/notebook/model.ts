// The notebook panel's state and the rules for its buttons, apart from React so a check can run
// them (notebook.check.ts; architecture stage NB1).
//
// Nothing here decides what a button may do. The backend plugin declares its controls
// (agent_runtime/plugins/packages/notebook PANEL); a button here is drawn only when a control
// declares it, and its arguments are that control's, filled from the cell. The server runs only
// what a control declares (panel_run), so a control this page has no button for is simply unused.
import { type PanelDecl, type PanelElement, type ToolButton, fillTemplate, toolArgs } from '../../panels';

export interface NbOutput {
  type: string;          // stdout | stderr | execute_result | display_data | error
  text?: string;
  png?: string;          // base64
  image_omitted?: string;
  ename?: string;
  evalue?: string;
  traceback?: string;
}

export interface NbCell {
  index: number;
  type: 'code' | 'markdown' | 'raw';
  source: string;
  execution_count?: number | null;
  outputs?: NbOutput[];
}

export interface NbRun { ok?: boolean; upto?: number | null; timed_out?: boolean; stderr?: string; error_cell?: number }

export interface NbListed { path: string; where: string; file_id?: string }

export interface NotebookState {
  /** The conversation's notebooks; null until listed. */
  list: NbListed[] | null;
  /** The notebook on screen. */
  path: string | null;
  cells: NbCell[] | null;
  /** The last run's outcome, for the notebook on screen. */
  run: NbRun | null;
  /** Cell sources the user changed and has not saved, by index. */
  drafts: Record<number, string>;
  /** Which tool updated the view last, and when (ms), for "updated by the agent" notices. */
  updated: { by: string; at: number } | null;
  error: string | null;
}

export const EMPTY_STATE: NotebookState = {
  list: null, path: null, cells: null, run: null, drafts: {}, updated: null, error: null,
};

/** What the `notebook` stream event carries: a listing, or one notebook whole. */
export type NotebookEvent =
  | { notebooks: NbListed[] }
  | { path: string; cells: NbCell[]; by?: string; run?: NbRun };

/** The state after a `notebook` event. A notebook other than the one on screen is added to the
 *  list, and replaces the view only when none is open: the agent working on another file does
 *  not take the user's away. A view of the open notebook drops the drafts it makes stale: a
 *  saved cell's draft goes, and so do all drafts when the cells' count changed. */
export function applyEvent(state: NotebookState, ev: NotebookEvent, now = Date.now()): NotebookState {
  if ('notebooks' in ev) {
    const list = ev.notebooks;
    const path = state.path ?? (list.length === 1 ? list[0].path : null);
    return { ...state, list, path };
  }
  // A notebook the tools read is in the working directory now (an attachment is copied there).
  const known = state.list ?? [];
  const list = known.some((n) => n.path === ev.path)
    ? known.map((n) => (n.path === ev.path ? { path: n.path, where: 'working directory' } : n))
    : [...known, { path: ev.path, where: 'working directory' }];
  if (state.path && state.path !== ev.path) return { ...state, list };
  const sameShape = state.cells?.length === ev.cells.length;
  const drafts: Record<number, string> = {};
  if (sameShape) {
    for (const [k, v] of Object.entries(state.drafts)) {
      const cell = ev.cells[Number(k)];
      if (cell && cell.source !== v) drafts[Number(k)] = v;
    }
  }
  return {
    ...state, list, path: ev.path, cells: ev.cells, drafts, error: null,
    run: ev.by === 'notebook_run' ? (ev.run ?? null) : savedError(ev.cells),
    updated: { by: ev.by || 'notebook_read', at: now },
  };
}

/** What the saved file says about its last run, for a view that is not a run's own: the first
 *  cell holding an error, else nothing. A status kept from an earlier run would describe outputs
 *  the file may no longer have (the agent may have edited or replaced it since). */
export function savedError(cells: NbCell[]): NbRun | null {
  const bad = cells.find((c) => (c.outputs || []).some((o) => o.type === 'error'));
  return bad ? { ok: false, error_cell: bad.index } : null;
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

/** The declared text the panel shows as it is (the run's honesty note). */
export function notes(panel: PanelDecl | null | undefined): string[] {
  return (panel?.controls || []).flatMap((c) => (c.type === 'text' ? [c.text] : []));
}

/** The field values a cell fills: the notebook, the cell's index, where to run to, and its
 *  source as on screen (the draft, when there is one). */
export function cellValues(path: string, cell: NbCell, draft?: string): Record<string, string> {
  return { path, index: String(cell.index), upto: String(cell.index), source: draft ?? cell.source };
}

/** A tool control's arguments for a cell. An argument that is one field whole takes the field's
 *  value untrimmed, so a saved cell keeps its exact text; an index is sent as a number, which is
 *  what the tool's schema takes. The server pins every value the control writes as it is. */
export function argsFor(button: ToolButton, values: Record<string, string>): Record<string, string | number | boolean> {
  const out = toolArgs(button, values);
  for (const [k, v] of Object.entries(button.args)) {
    const whole = typeof v === 'string' ? /^\{([a-z][a-z0-9_]*)\}$/.exec(v) : null;
    if (!whole) continue;
    const raw = values[whole[1]] ?? '';
    if (!raw.trim()) { delete out[k]; continue; }
    out[k] = /^(index|upto)$/.test(whole[1]) && /^\d+$/.test(raw.trim()) ? Number(raw.trim()) : raw;
  }
  return out;
}

/** A prompt control's text for a cell (fillTemplate trims each value: only the blank lines
 *  around the source go). */
export function promptFor(template: string, values: Record<string, string>): string {
  return fillTemplate(template, values);
}

/** A cell's outputs as plain text, for comparing what is on screen with the saved file. */
export function outputsText(cell: NbCell): string[] {
  return (cell.outputs || []).map((o) => o.type === 'error' ? `${o.ename}: ${o.evalue}`
    : o.png ? '[image/png]' : o.image_omitted ? `[${o.image_omitted}]` : (o.text || ''));
}

/** One line about the last run, or null. */
export function runLine(run: NbRun | null): string | null {
  if (!run) return null;
  if (run.timed_out) return 'The run timed out; the cells before it kept their outputs.';
  if (run.error_cell !== undefined && run.error_cell !== null) return `The run stopped at cell ${run.error_cell} with an error.`;
  if (run.ok) return run.upto === null || run.upto === undefined ? 'Ran every code cell from the top.' : `Ran from the top up to cell ${run.upto}.`;
  return run.stderr ? `The run did not finish: ${run.stderr.slice(0, 300)}` : 'The run did not finish.';
}
