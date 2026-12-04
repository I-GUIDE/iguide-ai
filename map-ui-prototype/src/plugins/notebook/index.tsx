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
import type { StreamEvent } from './model';
import { Icon } from './icons';
import { chipText, notes, placeholderFor, selectionRequest } from './model';
import { NotebookPane } from './NotebookPane';
import { EMPTY, clearSelection, loadPanel, nbStore, openBook, quietRead, receive } from './store';
import { host } from '../../shell/host';
import { useShell } from '../../shell/ShellContext';
import { useStore } from '../../shell/store';
import type { ComposerApi, FrontendPlugin } from '../../shell/plugin';
import '../tools';        // for the type of `panel.widgets`, the slot it declares

export const KEY = 'notebook';

declare module '../../sessionStore' {
  interface StoredSession {
    /** The notebook plugin's part of a saved conversation: the latest view of each notebook. */
    notebooks?: Record<string, unknown>;
  }
}

/** A notebook was sent. The first time a conversation shows one, the pane opens on it: the user
 *  asked for a notebook and should see it being written. After that the pane is theirs to close. */
function onNotebook(payload: StreamEvent) {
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
                onClick={() => { openBook(sel.path); shell.openMain(KEY); }}>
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
    if (p in books) openBook(p); else void quietRead(shell, p);
    shell.openMain(KEY);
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
    h.add('main', { Component: NotebookPane, label: 'Notebook', stoppedNote: 'The kernel keeps what already ran.' },
          { key: KEY, order: 30 });
    h.add('composer.buttons', { Component: NotebookButton }, { order: 20 });
    h.add('composer.top', { Component: SelectionChip }, { order: 20 });
    h.add('composer.placeholder', { usePlaceholder }, { order: 20 });
    h.add('panel.widgets', {
      Component: NotebookWidget,
      suggestions: ['Make a notebook that plots y = x² for x from 0 to 10, building it a cell at a time'],
      onOpen(shell) { shell.openMain(KEY); },
    }, { key: 'notebook' });
    // Every turn and every panel run: the notebook event updates the view. A turn that ran tools
    // and sent no notebook (a file changed by other means) is followed by a quiet re-read of the
    // notebook on screen (stage NB1).
    h.add('turn', (turn) => {
      let got = false;
      let ran = false;
      return {
        // Selected cells go with each message the user sends (a panel button's run asks no
        // request), until cleared: where they are, for the agent to read; and a sentence naming them,
        // so the question's record says what it was about.
        request(req) {
          const sel = nbStore.get().selected;
          if (!sel) return;
          const { field, hint } = selectionRequest(sel);
          req.extra.notebookSelection = field;
          req.hints.push(hint);
          turn.addTrace({ text: hint, kind: 'node' });
        },
        events: { notebook: (payload: StreamEvent) => { got = true; onNotebook(payload); } },
        toolCall: () => { ran = true; },
        settle: async () => {
          const { open } = nbStore.get();
          if (!got && ran && open && turn.shell.mainOpen && turn.shell.mainKey === KEY) await quietRead(turn.shell, open);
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
