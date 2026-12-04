// The notebook pane's state (architecture stages 210 and NB1, merged in 210.2): the rules are
// model.ts's; this holds them outside React, because the stream handler that fills it runs
// outside any component. Also here: the backend's panel declaration, and the quiet read through
// its Open control.
import { fetchPlugins } from '../../agentClient';
import type { PanelDecl } from '../../panels';
import { runPanelTool } from '../../panelRun';
import type { Shell } from '../../shell/plugin';
import { createStore } from '../../shell/store';
import { EMPTY_STATE, type NotebookState, type Selection, type StreamEvent, applyEvent, argsFor, keepSelection,
         selectCells, toolControl } from './model';

export const BACKEND = 'notebook';
/** The key of the plugin's entry in the pane (`main`); a notebook's tab is `notebook#<path>`. */
export const KEY = 'notebook';

export interface Store extends NotebookState {
  /** The backend plugin's panel: its controls are what the pane's buttons may do. */
  panel: PanelDecl | null;
  /** A line about what the pane is doing (opening, listing), or null. */
  working: string | null;
  error: string | null;
  /** Cells the user selected, sent with their next messages until cleared (stage 210.4). */
  selected: Selection | null;
  /** Where a shift-click range starts. */
  anchor: number | null;
}

export const EMPTY: Store = { ...EMPTY_STATE, panel: null, working: null, error: null, selected: null, anchor: null };
export const nbStore = createStore<Store>(EMPTY);

/** A `notebook` event. Returns true when it is a notebook this conversation had not shown yet. */
export function receive(ev: StreamEvent): boolean {
  let fresh = false;
  nbStore.set((s) => {
    const next = applyEvent(s, ev);
    fresh = next.fresh;
    const selected = keepSelection(s.selected, next.state.books);
    return { ...s, ...next.state, selected, anchor: selected ? s.anchor : null,
             error: next.fresh || 'notebooks' in ev ? null : s.error };
  });
  return fresh;
}

/** A click on a cell (shift for a range). */
export function clickCell(path: string, index: number, shift: boolean): void {
  nbStore.set((s) => ({ ...s, ...(({ sel, anchor }) => ({ selected: sel, anchor }))(
    selectCells(s.selected, s.anchor, path, index, shift)) }));
}

export function clearSelection(): void {
  nbStore.set((s) => (s.selected ? { ...s, selected: null, anchor: null } : s));
}

export function openBook(path: string): void {
  nbStore.set((s) => ({ ...s, open: path }));
}

/** The backend's declaration of the panel, asked once. */
export async function loadPanel(shell: Shell): Promise<PanelDecl | null> {
  const have = nbStore.get().panel;
  if (have) return have;
  const list = await fetchPlugins(shell.agentConfig()).catch(() => null);
  const panel = list?.plugins.find((p) => p.id === BACKEND)?.panel ?? null;
  if (panel) nbStore.set((s) => ({ ...s, panel }));
  return panel;
}

/** A read that puts no line in the transcript: opening a notebook the pane has not shown (an
 *  attachment), or listing them with no path. It still goes through panel_run, so the ledger
 *  records that the user looked (stage NB1). */
export async function quietRead(shell: Shell, path: string | null): Promise<void> {
  if (!shell.live) return;
  const open = toolControl(await loadPanel(shell), 'Open');
  if (!open) { nbStore.set((s) => ({ ...s, error: 'The agent declares no notebook panel here.' })); return; }
  nbStore.set((s) => ({ ...s, working: path ? `Opening ${path}…` : 'Looking for notebooks…' }));
  try {
    const res = await runPanelTool(shell.agentConfig(), BACKEND,
      { tool: open.tool, args: argsFor(open, { path: path || '' }), threadId: shell.threadId() });
    if (res.status !== 'ran') {
      nbStore.set((s) => ({ ...s, error: res.status === 'refused' ? res.reason : res.question }));
      return;
    }
    for (const ev of res.events) if (ev.event === 'notebook') receive(ev.data);
    const parsed = (() => { try { return JSON.parse(res.content); } catch { return null; } })();
    if (parsed && parsed.ok === false) nbStore.set((s) => ({ ...s, error: String(parsed.error || 'not read') }));
    if (path) openBook(path);
  } catch (e: any) {
    nbStore.set((s) => ({ ...s, error: String(e?.message || e) }));
  } finally {
    nbStore.set((s) => ({ ...s, working: null }));
  }
}
