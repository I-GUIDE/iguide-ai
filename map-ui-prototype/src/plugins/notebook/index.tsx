// Jupyter notebooks beside the chat, as a frontend plugin (architecture stage 203).
//
// It fronts the agent's `notebook` plugin. The agent sends a `notebook` stream event after every
// notebook tool call (live.py); this plugin keeps the latest per notebook, shows it in the pane
// beside the chat (the `main` slot, taking turns with the map), and saves it with the
// conversation. From the pane the user runs and edits cells through the panel actions the backend
// declares (NotebookPane).
import type { NotebookEvent } from './nb';
import { NotebookPane } from './NotebookPane';
import { EMPTY, nbStore, openBook, receive } from './store';
import { host } from '../../shell/host';
import { useShell } from '../../shell/ShellContext';
import { useStore } from '../../shell/store';
import type { FrontendPlugin } from '../../shell/plugin';
import '../tools';        // for the type of `panel.widgets`, the slot it declares

export const KEY = 'notebook';

declare module '../../sessionStore' {
  interface StoredSession {
    /** The notebook plugin's part of a saved conversation: the latest view of each notebook. */
    notebooks?: Record<string, NotebookEvent>;
  }
}

/** A notebook was sent. The first time a conversation shows one, the pane opens on it: the user
 *  asked for a notebook and should see it being written. After that the pane is theirs to close. */
function onNotebook(payload: NotebookEvent) {
  if (!receive(payload)) return;
  const shell = host.shell();
  if (!(shell.mainOpen && shell.mainKey === KEY)) shell.openMain(KEY);
}

/** Beside Map in the composer, once the conversation has a notebook. */
function NotebookButton() {
  const shell = useShell();
  const any = useStore(nbStore, (s) => Object.keys(s.books).length > 0);
  if (!any) return null;
  const on = shell.mainOpen && shell.mainKey === KEY;
  return (
    <button type="button" className={`circle nb ${on ? 'on' : ''}`} aria-pressed={on} aria-label="Notebook"
            title={on ? 'Hide the notebook' : 'Show the notebook'} onClick={() => shell.toggleMain(KEY)}>
      <svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" strokeWidth="1.8"
           strokeLinecap="round" strokeLinejoin="round">
        <rect x="5" y="3" width="14" height="18" rx="2" /><path d="M9 3v18M12 8h4M12 12h4" />
      </svg>
    </button>
  );
}

/** Under Tools, the notebook plugin's panel: this conversation's notebooks, each opening the pane. */
function NotebookWidget() {
  const shell = useShell();
  const books = useStore(nbStore, (s) => s.books);
  const paths = Object.keys(books);
  return (
    <div className="plugin-panel nb-widget">
      {paths.length ? paths.map((p) => (
        <button key={p} type="button" onClick={() => { openBook(p); shell.openMain(KEY); }}>{p}</button>
      )) : <p>No notebook in this conversation yet. Ask the agent to write one; it opens beside the chat.</p>}
    </div>
  );
}

export const plugin: FrontendPlugin = {
  id: 'notebook',
  setup(h) {
    h.add('main', { Component: NotebookPane, stoppedNote: 'The kernel keeps what already ran.' },
          { key: KEY, order: 30 });
    h.add('composer.buttons', { Component: NotebookButton }, { order: 20 });
    h.add('panel.widgets', { Component: NotebookWidget, onOpen: (shell) => shell.openMain(KEY) },
          { key: 'notebook' });
    h.add('turn', () => ({ events: { notebook: onNotebook } }));
    h.add('session', {
      snapshot: () => (Object.keys(nbStore.get().books).length ? { notebooks: nbStore.get().books } : {}),
      async restore(rec) {
        const books = rec.notebooks && typeof rec.notebooks === 'object' ? rec.notebooks : {};
        const paths = Object.keys(books);
        nbStore.set({ ...EMPTY, books, open: paths[0] ?? null });
        return [];
      },
      reset() { nbStore.set(EMPTY); },
    });
  },
};
