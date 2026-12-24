// The notebook pane's state (architecture stages 210 and NB1, merged in 210.2): the rules are
// model.ts's; this holds them outside React, because the stream handler that fills it runs
// outside any component. Also here: the backend's panel declaration, and the quiet read through
// its Open control.
import { fetchPlugins } from '../../agentClient';
import type { PanelDecl } from '../../panels';
import { runPanelTool } from '../../panelRun';
import type { Shell } from '../../shell/plugin';
import { createStore } from '../../shell/store';
import { tabKey } from '../../shell/tabs';
import type { KernelState } from './nb';
import { HUB_BACKEND, type Fetched, type HubListing, hubAvailable, hubProblem, parseFetched, parseListing } from './hub';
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
  /** The JupyterHub plugin's panel, when the hub browser is available (stage 193.4). */
  hubPanel: PanelDecl | null;
  hub: HubState;
  /** The hub's kernels for the notebook in front, and the one it starts (stage 193.8), or null
   *  where notebooks do not run on the hub. */
  kernels: KernelChoice | null;
  /** A cell whose editor opens when it is drawn: one just added by an add-cell button (stage 327). */
  editAt: { path: string; index: number } | null;
}

export interface KernelSpec { name: string; display_name: string; language: string; default?: boolean }
export interface KernelChoice { path: string; kernels: KernelSpec[]; kernel: string; busy?: boolean; error?: string }

/** The hub browser: shown or not, the folder listed, and what it is doing. */
export interface HubState {
  shown: boolean;
  listing: HubListing | null;
  working: string | null;
  error: string | null;
  /** The last file copied in, for its line and its download. */
  fetched: Fetched | null;
}

const NO_HUB: HubState = { shown: false, listing: null, working: null, error: null, fetched: null };

export const EMPTY: Store = { ...EMPTY_STATE, panel: null, working: null, error: null, selected: null, anchor: null,
                               hubPanel: null, hub: NO_HUB, kernels: null, editAt: null };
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

/** Open the editor on a cell when it is next drawn (stage 327). */
export function requestEdit(path: string, index: number | null): void {
  nbStore.set((s) => ({ ...s, editAt: index === null ? null : { path, index } }));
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
  // The hub plugin's panel too, when it is on here: its buttons are the hub browser's.
  const hub = list?.plugins.find((p) => p.id === HUB_BACKEND);
  const hubPanel = hub && hub.state === 'on' && hubAvailable(hub.panel) ? hub.panel ?? null : null;
  if (panel || hubPanel) nbStore.set((s) => ({ ...s, panel: panel ?? s.panel, hubPanel }));
  return panel;
}

const setHub = (up: Partial<HubState>) => nbStore.set((s) => ({ ...s, hub: { ...s.hub, ...up } }));

export function showHub(shown: boolean): void {
  setHub({ shown });
}

/** List a hub folder. Quiet, like opening a notebook: no transcript line for each folder looked
 *  at, though panel_run still records it for the agent's next turn. */
export async function listHub(shell: Shell, path: string): Promise<void> {
  const control = toolControl(nbStore.get().hubPanel, 'List');
  if (!control) return;
  setHub({ working: path ? `Listing ${path}…` : 'Listing your hub home…', error: null });
  try {
    const res = await runPanelTool(shell.agentConfig(), HUB_BACKEND,
      { tool: control.tool, args: argsFor(control, { path }), threadId: shell.threadId() });
    if (res.status !== 'ran') { setHub({ error: res.status === 'refused' ? res.reason : res.question }); return; }
    const got = parseListing(res.content);
    if (!got) setHub({ error: 'The hub sent no listing.' });
    else if ('error' in got) setHub({ error: got.error });
    else setHub({ listing: got });
  } catch (e: any) {
    setHub({ error: hubProblem(e) });
  } finally {
    setHub({ working: null });
  }
}

/** The working directory's files hub_save can send (stage 193.6), newest first. Quiet, like a
 *  folder listing: looking is not an action. */
export async function sendableFiles(shell: Shell): Promise<{ path: string; size: number }[]> {
  const control = toolControl(nbStore.get().hubPanel, 'Files to send');
  if (!control) return [];
  try {
    const res = await runPanelTool(shell.agentConfig(), HUB_BACKEND,
      { tool: control.tool, args: argsFor(control, {}), threadId: shell.threadId() });
    if (res.status !== 'ran') return [];
    const got = JSON.parse(res.content);
    return Array.isArray(got?.files) ? got.files : [];
  } catch {
    return [];
  }
}

/** One of the hub panel's write buttons (stage 193.6), through the shell's panel run: a line in the
 *  transcript says what was done, and an overwrite, a delete or a revert asks first (the plugin's
 *  guard; the page asks with a confirm). The folder on screen is listed again after. Returns the
 *  tool's answer, or null when nothing ran. */
export async function hubWrite(shell: Shell, label: string, values: Record<string, string>, line: string): Promise<any | null> {
  const control = toolControl(nbStore.get().hubPanel, label);
  if (!control) { setHub({ error: `The agent declares no "${label}" for the hub here.` }); return null; }
  setHub({ working: `${line}…`, error: null });
  try {
    const res = await shell.runTool(HUB_BACKEND, control.tool, argsFor(control, values), line);
    if (!res || res.status !== 'ran') {
      setHub({ error: !res ? 'Not done.' : res.status === 'refused' ? res.reason : 'Not done: you did not approve it.' });
      return null;
    }
    let got: any = null;
    try { got = JSON.parse(res.content); } catch { /* */ }
    if (!got || got.ok === false) { setHub({ error: String(got?.error || 'The hub did not do it.') }); return got; }
    setHub({ fetched: null });
    return got;
  } finally {
    setHub({ working: null });
    const here = nbStore.get().hub.listing?.path;
    if (here !== undefined) await listHub(shell, here);
  }
}

/** Copy a hub file into the conversation. Not quiet: a line in the transcript says what came in,
 *  and where. A notebook then opens in its own tab. */
export async function openFromHub(shell: Shell, path: string, again = false): Promise<Fetched | null> {
  const control = toolControl(nbStore.get().hubPanel, again ? 'Copy again' : 'Open');
  if (!control) return null;
  setHub({ working: `Copying ${path}…`, error: null });
  try {
    const res = await shell.runTool(HUB_BACKEND, control.tool, argsFor(control, { path }),
                                    `${again ? 'Copy again' : 'Open'} ${path} from JupyterHub`);
    if (!res || res.status !== 'ran') {
      setHub({ error: !res ? 'Not copied.' : res.status === 'refused' ? res.reason : res.question });
      return null;
    }
    const got = parseFetched(res.content);
    setHub({ fetched: got, error: got.ok ? null : got.error || 'Not copied.' });
    if (got.ok && got.type === 'notebook' && got.path) {
      await quietRead(shell, got.path);
      openBook(got.path);
      shell.openMain(tabKey(KEY, got.path));
    }
    return got;
  } finally {
    setHub({ working: null });
  }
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

function setKernel(path: string, kernel: KernelState): void {
  nbStore.set((s) => {
    const book = s.books[path];
    return book ? { ...s, books: { ...s.books, [path]: { ...book, kernel } } } : s;
  });
}

/** Start the notebook's kernel ('Start kernel', as Jupyter does when a notebook opens) or ask how
 *  it is ('Kernel status', the chip's poll). Quiet: no transcript line. A start goes in the ledger
 *  like any panel run; the poll's button is declared record: false, so it leaves none. */
export async function kernelCall(shell: Shell, path: string, label: 'Start kernel' | 'Kernel status'): Promise<void> {
  if (!shell.live) return;
  const control = toolControl(nbStore.get().panel, label);
  if (!control) return;
  const start = label === 'Start kernel';
  if (start) setKernel(path, { state: 'starting' });
  try {
    const res = await runPanelTool(shell.agentConfig(), BACKEND,
      { tool: control.tool, args: argsFor(control, { path }), threadId: shell.threadId() });
    if (res.status !== 'ran') {
      if (start) setKernel(path, { state: 'none', error: res.status === 'refused' ? res.reason : 'it needs approval' });
      return;
    }
    const got = (() => { try { return JSON.parse(res.content); } catch { return null; } })();
    if (got?.kernel && typeof got.kernel === 'object') {
      setKernel(path, { ...got.kernel, ...(got.ok === false && got.error ? { error: String(got.error) } : {}) });
    }
  } catch (e: any) {
    if (start) setKernel(path, { state: 'none', error: String(e?.message || e) });
  }
}

/** The hub's kernels and the one this notebook starts (stage 193.8). Quiet, like a listing. Where
 *  notebooks do not run on the hub the tool is not bound, panel_run refuses, and there is no
 *  selector. */
export async function loadKernels(shell: Shell, path: string): Promise<void> {
  const control = toolControl(nbStore.get().hubPanel, 'Kernels');
  if (!control || !path) { nbStore.set((s) => ({ ...s, kernels: null })); return; }
  try {
    const res = await runPanelTool(shell.agentConfig(), HUB_BACKEND,
      { tool: control.tool, args: argsFor(control, { path }), threadId: shell.threadId() });
    const got = res.status === 'ran' ? JSON.parse(res.content) : null;
    nbStore.set((s) => ({ ...s, kernels: got?.ok && Array.isArray(got.kernels)
      ? { path, kernels: got.kernels, kernel: String(got.kernel || 'python3') } : null }));
  } catch {
    nbStore.set((s) => ({ ...s, kernels: null }));
  }
}

/** Make the notebook start another of the hub's kernels: a line in the transcript says so, and
 *  its running kernel is stopped by the tool. */
export async function chooseKernel(shell: Shell, path: string, name: string): Promise<void> {
  const control = toolControl(nbStore.get().hubPanel, 'Use kernel');
  const have = nbStore.get().kernels;
  if (!control || !have) return;
  const label = have.kernels.find((k) => k.name === name)?.display_name || name;
  nbStore.set((s) => ({ ...s, kernels: s.kernels && { ...s.kernels, busy: true, error: undefined } }));
  try {
    const res = await shell.runTool(HUB_BACKEND, control.tool, argsFor(control, { path, kernel: name }),
                                    `Use the ${label} kernel for ${path}`);
    const got = res && res.status === 'ran' ? JSON.parse(res.content) : null;
    nbStore.set((s) => ({ ...s, kernels: s.kernels && (got?.ok
      ? { ...s.kernels, kernel: String(got.kernel), busy: false }
      : { ...s.kernels, busy: false, error: String(got?.error || 'Not changed.') }) }));
  } catch (e: any) {
    nbStore.set((s) => ({ ...s, kernels: s.kernels && { ...s.kernels, busy: false, error: String(e?.message || e) } }));
  }
}
