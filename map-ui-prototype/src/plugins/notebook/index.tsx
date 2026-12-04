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
import { useEffect } from 'react';
import type { StreamEvent, TabMarks } from './model';
import { notes, tabMove } from './model';
import { NotebookPane } from './NotebookPane';
import { EMPTY, KEY, loadPanel, nbStore, openBook, quietRead, receive } from './store';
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

export const plugin: FrontendPlugin = {
  id: 'notebook',
  setup(h) {
    h.add('main', { Component: NotebookPane, useLabel: useTabLabel, stoppedNote: 'The kernel keeps what already ran.' },
          { key: KEY, order: 30 });
    h.add('composer.buttons', { Component: NotebookButton }, { order: 20 });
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
        nbStore.set((s) => ({ ...EMPTY, panel: s.panel, books, open: paths[0] ?? null }));
        return [];
      },
      reset() { nbStore.set((s) => ({ ...EMPTY, panel: s.panel })); },
    });
  },
};
