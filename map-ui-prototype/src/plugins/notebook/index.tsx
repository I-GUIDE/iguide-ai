// Jupyter notebooks beside the chat, as a frontend plugin (architecture stages 210 and NB1,
// merged in 210.2).
//
// It fronts the agent's `notebook` plugin. The agent sends a `notebook` stream event after every
// notebook tool call, the agent's in a turn or the pane's own (live.py); this plugin keeps the
// latest view of each notebook, shows it in the pane beside the chat (the `main` slot, taking
// turns with the map), and saves it with the conversation. From the pane the user runs and edits
// cells, and stages questions about them, through the controls the backend declares
// (NotebookPane). No plugin code of a user's runs here, and this page can do nothing the declared
// controls do not.
//
// Cells the user selects in the pane go with their next messages (stage 210.4): a chip above the
// message box says which, and the request names the notebook and the cells, never their text. The
// agent reads the cells from the saved file (agent_runtime/plugins/packages/notebook/selection.py).
import { useEffect } from 'react';
import type { StreamEvent, TabMarks } from './model';
import { Icon } from './icons';
import { chipText, notes, placeholderFor, selectionRequest, tabMove } from './model';
import { HubBrowser } from './HubBrowser';
import { NotebookPane, downloadBook, press } from './NotebookPane';
import { EMPTY, KEY, clearSelection, hubWrite, loadPanel, nbStore, openBook, quietRead, receive, showHub } from './store';
import { savePlan } from './hub';
import { toolControl } from './model';
import { copyText, type MenuEntry } from '../../contextMenu';
import { host } from '../../shell/host';
import { baseKey, instanceOf, tabKey } from '../../shell/tabs';
import { useShell } from '../../shell/ShellContext';
import { useStore } from '../../shell/store';
import type { ComposerApi, FrontendPlugin, Shell } from '../../shell/plugin';
import '../tools';        // for the type of `panel.widgets`, the slot it declares

export { KEY };

declare module '../../sessionStore' {
  interface StoredSession {
    /** The notebook plugin's part of a saved conversation: the latest view of each notebook. */
    notebooks?: Record<string, unknown>;
  }
}

/** The tab showing this notebook: one tab per notebook (stage 212). */
export const bookTab = (path: string | null | undefined) => tabKey(KEY, path);

/** The notebook a tab of this plugin shows: its own, or in the plugin's own tab the one picked. */
export const pathOf = (key: string | null | undefined) =>
  key && baseKey(key) === KEY ? instanceOf(key) ?? nbStore.get().open : null;

/** A notebook was sent in a turn. It goes through the pane's tab model (stage 212): a notebook the
 *  agent edits or runs comes to the front beside the map, once a turn; one it reads opens behind.
 *  The map, or whatever else is open, stays open in its own tab. */
function onNotebook(payload: StreamEvent, marks: TabMarks) {
  receive(payload);
  const move = tabMove(payload, marks);
  if (!move || 'notebooks' in payload) return;
  const shell = host.shell();
  // The plugin's own tab, picked to this notebook, becomes the notebook's tab.
  if (shell.openMains.includes(KEY) && nbStore.get().open === payload.path) shell.closeMain(KEY);
  shell.openMain(bookTab(payload.path), { background: move === 'behind' });
}

/** Open a notebook's tab in front, loading it first if this page has not seen it. */
export function showBook(shell: Shell, path: string) {
  if (path in nbStore.get().books) openBook(path); else void quietRead(shell, path);
  shell.openMain(bookTab(path));
}

/** The tab's name: the notebook's file name, or "Notebook" for the plugin's own tab. */
function useTabLabel(instance?: string): string {
  const open = useStore(nbStore, (s) => s.open);
  const path = instance ?? open;
  return path ? path.split('/').pop() || path : 'Notebook';
}

/** A notebook tab's right-click menu (stage 327): the pane's header buttons, for that notebook. */
function tabMenu(instance: string | undefined, shell: Shell): MenuEntry[] {
  const s = nbStore.get();
  const path = instance ?? s.open;
  const book = path ? s.books[path] : undefined;
  if (!path || !book) return [];
  const has = (label: string) => !!toolControl(s.panel, label);
  const busy = s.running !== null ? 'Wait for the running cell to finish' : undefined;
  const live = book.kernel?.state === 'running';
  const items: MenuEntry[] = [];
  if (has('Run all')) items.push({ label: 'Restart and run all', disabled: busy,
    run: () => void press(shell, 'Run all', { path }, `Restart and run all of ${path}`, 'all') });
  if (has('Interrupt')) items.push({ label: 'Interrupt the kernel', disabled: live ? undefined : 'No kernel is running',
    run: () => void press(shell, 'Interrupt', { path }, `Interrupt the kernel of ${path}`, null) });
  if (has('Restart')) items.push({ label: 'Restart the kernel', disabled: busy || (live ? undefined : 'No kernel is running'),
    run: () => void press(shell, 'Restart', { path }, `Restart the kernel of ${path}`, null) });
  items.push('sep', { label: 'Download (.ipynb)', run: () => downloadBook(path) });
  if (s.hubPanel) {
    const plan = savePlan(path, s.hub.listing?.path ?? '');
    items.push({ label: `Save to JupyterHub as ${plan.to}`, disabled: busy || (shell.busy ? 'Wait for the answer to finish' : undefined),
      run: () => { showHub(true); void hubWrite(shell, plan.label, plan.values, `Save ${path} to ${plan.to} on JupyterHub`); } });
  }
  items.push({ label: 'Copy the notebook\'s name', run: () => void copyText(path) });
  return items;
}

/** Beside Map in the composer, once the conversation has a notebook. */
function NotebookButton() {
  const shell = useShell();
  const any = useStore(nbStore, (s) => Object.keys(s.books).length > 0);
  if (!any) return null;
  const on = shell.mainOpen && !!shell.mainKey && baseKey(shell.mainKey) === KEY;
  // Off: the notebook tab opened last comes forward, or one for the notebook picked last.
  const toggle = () => {
    if (on) { shell.closeMain(shell.mainKey!); return; }
    const tab = [...shell.openMains].reverse().find((k) => baseKey(k) === KEY);
    shell.openMain(tab ?? bookTab(nbStore.get().open ?? Object.keys(nbStore.get().books)[0]));
  };
  return (
    <button type="button" className={`circle nb ${on ? 'on' : ''}`} aria-pressed={on} aria-label="Notebook"
            title={on ? 'Close this notebook\'s tab' : 'Show the notebook'} onClick={toggle}>
      <svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" strokeWidth="1.8"
           strokeLinecap="round" strokeLinejoin="round">
        <rect x="5" y="3" width="14" height="18" rx="2" /><path d="M9 3v18M12 8h4M12 12h4" />
      </svg>
    </button>
  );
}

/** Inside the composer, above the box: the selected cells, which go with the next message. */
function SelectionChip() {
  const shell = useShell();
  const sel = useStore(nbStore, (s) => s.selected);
  const cells = useStore(nbStore, (s) => (s.selected ? s.books[s.selected.path]?.notebook.cells : undefined));
  if (!sel) return null;
  const text = chipText(sel, cells);
  return (
    <div className="nb-chip-row">
      <span className="nb-chip" title="Sent with your message: the agent reads these cells from the saved notebook">
        <button type="button" className="nb-chip-open" aria-label={`Show ${text} in the notebook`}
                onClick={() => showBook(shell, sel.path)}>
          <Icon name="notebook" size={14} /> {text}
        </button>
        <button type="button" className="nb-chip-x" aria-label={`Remove ${text} from the message`}
                title="Remove from the message" onClick={clearSelection}><Icon name="close" size={13} /></button>
      </span>
    </div>
  );
}

function usePlaceholder(): string | null {
  const sel = useStore(nbStore, (s) => s.selected);
  const cells = useStore(nbStore, (s) => (s.selected ? s.books[s.selected.path]?.notebook.cells : undefined));
  return sel ? placeholderFor(sel, cells) : null;
}

/** Above the composer while the plugin's panel is open under Tools: what a run does, the
 *  conversation's notebooks, and a button to show the pane (stage NB1). */
function NotebookWidget({ composer }: { composer: ComposerApi }) {
  const shell = useShell();
  const panel = useStore(nbStore, (s) => s.panel);
  const list = useStore(nbStore, (s) => s.list);
  const books = useStore(nbStore, (s) => s.books);
  useEffect(() => { void loadPanel(shell).then(() => quietRead(shell, null)); }, [shell.live]); // eslint-disable-line react-hooks/exhaustive-deps
  const paths = Array.from(new Set([...Object.keys(books), ...(list || []).map((n) => n.path)]));
  const show = (p: string) => {
    showBook(shell, p);
    shell.foldSidebarIfNarrow();
  };
  return (
    <div className="declpanel nb-widget" aria-label="Notebook panel">
      <div className="declpanel-title">Notebook</div>
      {notes(panel).map((t) => <p key={t} className="declpanel-text">{t}</p>)}
      <div className="declpanel-actions">
        {paths.length ? paths.map((p) => (
          <button key={p} type="button" className="rsbtn" disabled={composer.busy} onClick={() => show(p)}>{p}</button>
        )) : <span className="declpanel-text">{list === null ? 'Looking for notebooks…'
          : 'No notebook in this conversation yet. Attach a .ipynb, or ask the agent to write one.'}</span>}
      </div>
    </div>
  );
}

/** The platform_jupyter plugin's widget under Tools (stage 193.4): its declared text and the hub
 *  browser. Opening a notebook from it shows the notebook beside the chat. */
function HubWidget() {
  const shell = useShell();
  const hubPanel = useStore(nbStore, (s) => s.hubPanel);
  useEffect(() => { void loadPanel(shell); }, [shell.live]); // eslint-disable-line react-hooks/exhaustive-deps
  return (
    <div className="declpanel nb-widget" aria-label="JupyterHub panel">
      <div className="declpanel-title">JupyterHub</div>
      {notes(hubPanel).map((t) => <p key={t} className="declpanel-text">{t}</p>)}
      {hubPanel ? <HubBrowser closable={false} />
        : <p className="declpanel-text">The hub's files are offered in local and dev mode, with the hub configured.</p>}
    </div>
  );
}

export const plugin: FrontendPlugin = {
  id: 'notebook',
  setup(h) {
    h.add('main', { Component: NotebookPane, useLabel: useTabLabel, tabMenu, stoppedNote: 'The kernel keeps what already ran.' },
          { key: KEY, order: 30 });
    h.add('composer.buttons', { Component: NotebookButton }, { order: 20 });
    h.add('composer.top', { Component: SelectionChip }, { order: 20 });
    h.add('composer.placeholder', { usePlaceholder }, { order: 20 });
    h.add('panel.widgets', {
      Component: HubWidget,
      suggestions: ['List the notebooks in my JupyterHub home'],
      onOpen(shell) { void loadPanel(shell); },
    }, { key: 'hub-files' });
    h.add('panel.widgets', {
      Component: NotebookWidget,
      suggestions: ['Make a notebook that plots y = x² for x from 0 to 10, building it a cell at a time'],
      onOpen(shell) { shell.openMain(bookTab(nbStore.get().open)); },
    }, { key: 'notebook' });
    // Every turn and every panel run: the notebook event updates the view. A turn that ran tools
    // and sent no notebook (a file changed by other means) is followed by a quiet re-read of the
    // notebook on screen (stage NB1).
    h.add('turn', (turn) => {
      let got = false;
      let ran = false;
      const marks: TabMarks = new Map();
      return {
        // Selected cells go with each message the user sends (a panel button's run asks no
        // request), until cleared: where they are, for the agent to read; and a sentence naming them,
        // so the question's record says what it was about.
        request(req) {
          // The notebook on screen goes with every message (stage 328), so "this notebook" is the
          // one the user is looking at. Only its path: the agent reads the file itself.
          const shell = host.shell();
          const shown = shell.mainOpen ? pathOf(shell.mainKey) : null;
          if (shown && shown in nbStore.get().books) req.extra.notebookOpen = { path: shown };
          const sel = nbStore.get().selected;
          if (!sel) return;
          const { field, hint } = selectionRequest(sel);
          req.extra.notebookSelection = field;
          req.hints.push(hint);
          turn.addTrace({ text: hint, kind: 'node' });
        },
        events: { notebook: (payload: StreamEvent) => { got = true; onNotebook(payload, marks); } },
        toolCall: () => { ran = true; },
        settle: async () => {
          const shell = host.shell();
          const open = shell.mainOpen ? pathOf(shell.mainKey) : null;
          if (!got && ran && open) await quietRead(turn.shell, open);
        },
      };
    });
    h.add('session', {
      snapshot: () => (Object.keys(nbStore.get().books).length ? { notebooks: nbStore.get().books } : {}),
      async restore(rec) {
        const books = (rec.notebooks && typeof rec.notebooks === 'object' ? rec.notebooks : {}) as typeof EMPTY.books;
        const paths = Object.keys(books);
        nbStore.set((s) => ({ ...EMPTY, panel: s.panel, hubPanel: s.hubPanel, books, open: paths[0] ?? null }));
        return [];
      },
      reset() { nbStore.set((s) => ({ ...EMPTY, panel: s.panel, hubPanel: s.hubPanel })); },
    });
  },
};
