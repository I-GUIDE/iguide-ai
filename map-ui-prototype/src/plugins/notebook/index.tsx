// The notebook panel, as a frontend plugin (architecture stage NB1).
//
// The backend plugin `notebook` (agent_runtime/plugins/packages/notebook) declares a panel whose
// widget is `notebook`, with controls: what its buttons may run (notebook_read, notebook_run,
// notebook_edit, through panel_run) and the prompts they stage. This plugin draws it:
//
// - above the composer, while its panel is open under Tools: a picker over the conversation's
//   notebooks, and the run's honesty note;
// - beside the chat (the `main` slot, key `notebook`): the cells, markdown rendered and code in an
//   editor, each with its outputs (text, errors, image/png), and the buttons a control declares.
//
// It refreshes from the `notebook` stream event, which the backend sends after ANY notebook tool
// ran, the agent's in a turn or this panel's own; a turn that ran tools and sent none is followed
// by a quiet re-read. So what is on screen is the saved .ipynb. No plugin code of a user's runs
// here, and this page can do nothing the declared controls do not.
import { useEffect, useMemo, useState } from 'react';
import { fetchPlugins } from '../../agentClient';
import { renderMarkdown } from '../../markdown';
import type { PanelDecl } from '../../panels';
import { runPanelTool } from '../../panelRun';
import { useShell } from '../../shell/ShellContext';
import type { ComposerApi, FrontendPlugin, Shell } from '../../shell/plugin';
import { createStore, useStore } from '../../shell/store';
import '../tools';        // for the type of `panel.widgets`, the slot it declares
import {
  EMPTY_STATE, type NbCell, type NbOutput, type NotebookEvent, type NotebookState, applyEvent, argsFor,
  cellValues, notes, promptControls, promptFor, runLine, toolControl,
} from './model';

export const KEY = 'notebook';
const BACKEND = 'notebook';

interface Store extends NotebookState { panel: PanelDecl | null; working: string | null }

const store = createStore<Store>({ ...EMPTY_STATE, panel: null, working: null });
const apply = (ev: NotebookEvent) => store.set((s) => ({ ...s, ...applyEvent(s, ev) }));

/** The backend's declaration of this panel: its controls are what the buttons may do. */
async function loadPanel(shell: Shell): Promise<PanelDecl | null> {
  const have = store.get().panel;
  if (have) return have;
  const list = await fetchPlugins(shell.agentConfig());
  const panel = list?.plugins.find((p) => p.id === BACKEND)?.panel ?? null;
  if (panel) store.set((s) => ({ ...s, panel }));
  return panel;
}

/** A read that puts no line in the transcript (opening, listing, refreshing). It still goes
 *  through panel_run, so the ledger records that the user looked. */
async function quietRead(shell: Shell, path: string | null): Promise<void> {
  if (!shell.live) return;
  const panel = await loadPanel(shell);
  const open = toolControl(panel, 'Open');
  if (!open) { store.set((s) => ({ ...s, error: 'The agent declares no notebook panel here.' })); return; }
  store.set((s) => ({ ...s, working: path ? `Opening ${path}…` : 'Looking for notebooks…' }));
  try {
    const res = await runPanelTool(shell.agentConfig(), BACKEND,
      { tool: open.tool, args: argsFor(open, { path: path || '' }), threadId: shell.threadId() });
    if (res.status !== 'ran') {
      store.set((s) => ({ ...s, error: res.status === 'refused' ? res.reason : res.question }));
      return;
    }
    for (const ev of res.events) if (ev.event === 'notebook') apply(ev.data);
    const parsed = (() => { try { return JSON.parse(res.content); } catch { return null; } })();
    if (parsed && parsed.ok === false) store.set((s) => ({ ...s, error: String(parsed.error || 'not read') }));
  } catch (e: any) {
    store.set((s) => ({ ...s, error: String(e?.message || e) }));
  } finally {
    store.set((s) => ({ ...s, working: null }));
  }
}

/** Open a notebook, or list them when none is chosen. */
function openNotebook(shell: Shell, path: string | null) {
  store.set((s) => ({ ...s, path, cells: path === s.path ? s.cells : null, run: path === s.path ? s.run : null,
                      drafts: path === s.path ? s.drafts : {}, error: null }));
  return quietRead(shell, path);
}

function Picker({ shell }: { shell: Shell }) {
  const list = useStore(store, (s) => s.list);
  const path = useStore(store, (s) => s.path);
  return (
    <select className="nb-picker" aria-label="Notebook" value={path || ''}
            onChange={(e) => void openNotebook(shell, e.target.value || null)}>
      <option value="">{list === null ? 'Notebooks…' : list.length ? 'Choose a notebook' : 'No notebooks yet'}</option>
      {(list || []).map((n) => (
        <option key={n.path} value={n.path}>{n.path}{n.where === 'conversation files' ? ' (attached)' : ''}</option>
      ))}
    </select>
  );
}

/** Above the composer while the panel is open under Tools. */
function NotebookWidget({ composer }: { composer: ComposerApi }) {
  const shell = useShell();
  const panel = useStore(store, (s) => s.panel);
  const path = useStore(store, (s) => s.path);
  useEffect(() => { void loadPanel(shell); }, [shell.live]); // eslint-disable-line react-hooks/exhaustive-deps
  const showing = shell.mainOpen && shell.mainKey === KEY;
  return (
    <div className="declpanel nb-widget" aria-label="Notebook panel">
      <div className="declpanel-title">Notebook</div>
      {notes(panel).map((t) => <p key={t} className="declpanel-text">{t}</p>)}
      <div className="declpanel-actions">
        <Picker shell={shell} />
        <button type="button" className="rsbtn" disabled={composer.busy}
                onClick={() => { showing ? shell.closeMain(KEY) : shell.openMain(KEY); if (!showing) void openNotebook(shell, path); }}>
          {showing ? 'Close the notebook' : 'Show beside the chat'}
        </button>
      </div>
    </div>
  );
}

function Output({ o }: { o: NbOutput }) {
  if (o.type === 'error') {
    return <pre className="nb-out nb-err" role="alert">{`${o.ename}: ${o.evalue}\n${o.traceback || ''}`.trim()}</pre>;
  }
  return (
    <>
      {o.png && <img className="nb-img" alt="cell output" src={`data:image/png;base64,${o.png}`} />}
      {o.image_omitted && <p className="nb-note">An image ({o.image_omitted}) is in the saved notebook but too large to show here.</p>}
      {o.text && !o.png && <pre className={`nb-out${o.type === 'stderr' ? ' nb-stderr' : ''}`}>{o.text}</pre>}
    </>
  );
}

function Cell({ cell, shell }: { cell: NbCell; shell: Shell }) {
  const panel = useStore(store, (s) => s.panel);
  const path = useStore(store, (s) => s.path)!;
  const draft = useStore(store, (s) => s.drafts[cell.index]);
  const anyDraft = useStore(store, (s) => Object.keys(s.drafts).length > 0);
  const busy = useStore(store, (s) => !!s.working) || shell.busy;
  const failed = useStore(store, (s) => s.run?.error_cell === cell.index);
  const [editing, setEditing] = useState(false);
  const values = cellValues(path, cell, draft);
  const save = toolControl(panel, 'Save cell');
  const upto = toolControl(panel, 'Run up to here');
  const dirty = draft !== undefined && draft !== cell.source;
  const setDraft = (v: string) => store.set((s) => {
    const drafts = { ...s.drafts };
    if (v === cell.source) delete drafts[cell.index]; else drafts[cell.index] = v;
    return { ...s, drafts };
  });
  const run = (label: string, args: Record<string, unknown>) => {
    store.set((s) => ({ ...s, working: `${label}…` }));
    void shell.runTool(BACKEND, label === 'Save cell' ? 'notebook_edit' : 'notebook_run', args, label)
      .finally(() => store.set((s) => ({ ...s, working: null })));
  };
  const html = useMemo(() => (cell.type === 'markdown' ? renderMarkdown(cell.source, shell.resolveUrl) : ''),
                       [cell.type, cell.source, shell.resolveUrl]);
  const lines = (draft ?? cell.source).split('\n').length;
  const showEditor = cell.type !== 'markdown' || editing || dirty;
  return (
    <section className={`nb-cell nb-${cell.type}${failed ? ' nb-failed' : ''}`} aria-label={`Cell ${cell.index}`} data-cell={cell.index}>
      <div className="nb-cell-head">
        <span className="nb-idx">[{cell.index}]</span>
        <span className="nb-kind">{cell.type}{cell.type === 'code' && cell.execution_count ? ` · In [${cell.execution_count}]` : ''}</span>
        <span className="nb-spacer" />
        {cell.type === 'markdown' && !dirty && (
          <button type="button" className="rsbtn" onClick={() => setEditing((e) => !e)}>{editing ? 'Done' : 'Edit'}</button>
        )}
        {save && (
          <button type="button" className="rsbtn" disabled={!dirty || busy}
                  title={dirty ? 'Save this cell into the notebook' : 'Change the cell first'}
                  onClick={() => run('Save cell', argsFor(save, values))}>Save cell</button>
        )}
        {upto && cell.type === 'code' && (
          <button type="button" className="rsbtn" disabled={busy || anyDraft}
                  title={anyDraft ? 'Save your changes first: a run reads the saved notebook'
                                  : 'Run the code cells from the top down to this one, in a fresh sandbox'}
                  onClick={() => run('Run up to here', argsFor(upto, values))}>Run up to here</button>
        )}
        {promptControls(panel).map((p) => (
          <button key={p.label} type="button" className="rsbtn nb-ask" disabled={shell.busy}
                  title={`Put a question about this cell in the message box`}
                  onClick={() => { shell.ask(promptFor(p.template, values), false); shell.foldSidebarIfNarrow(); }}>
            {p.label}
          </button>
        ))}
      </div>
      {showEditor ? (
        <textarea className="nb-src" aria-label={`Source of cell ${cell.index}`} spellCheck={false}
                  rows={Math.min(30, Math.max(2, lines))} value={draft ?? cell.source}
                  onChange={(e) => setDraft(e.target.value)} />
      ) : (
        <div className="nb-md md" dangerouslySetInnerHTML={{ __html: html }} onDoubleClick={() => setEditing(true)} />
      )}
      {dirty && <p className="nb-note">Not saved: the notebook still has the old source.</p>}
      {(cell.outputs || []).length > 0 && (
        <div className="nb-outputs" aria-label={`Outputs of cell ${cell.index}`}>
          {cell.outputs!.map((o, i) => <Output key={i} o={o} />)}
        </div>
      )}
    </section>
  );
}

/** Beside the chat: the notebook itself. */
function NotebookPane() {
  const shell = useShell();
  const st = useStore(store, (s) => s);
  useEffect(() => {
    void loadPanel(shell).then(() => { if (store.get().list === null) void quietRead(shell, store.get().path); });
  }, [shell.live]); // eslint-disable-line react-hooks/exhaustive-deps
  const runAll = toolControl(st.panel, 'Run all');
  const anyDraft = Object.keys(st.drafts).length > 0;
  const status = runLine(st.run);
  return (
    <div className="viewpane nbpane" aria-label="Notebook">
      <div className="viewpane-head">
        <strong>Notebook</strong>
        <Picker shell={shell} />
        <span className="viewpane-from">{st.working || ''}</span>
        <button type="button" className="rsbtn" disabled={!!st.working} title="Read the notebook again"
                onClick={() => void quietRead(shell, st.path)}>Refresh</button>
        {runAll && (
          <button type="button" className="rsbtn" disabled={!st.path || !!st.working || shell.busy || anyDraft}
                  title={anyDraft ? 'Save your changes first: a run reads the saved notebook' : 'Run every code cell from the top, in a fresh sandbox'}
                  onClick={() => {
                    store.set((s) => ({ ...s, working: 'Running…' }));
                    void shell.runTool(BACKEND, runAll.tool, argsFor(runAll, { path: st.path! }), 'Run all')
                      .finally(() => store.set((s) => ({ ...s, working: null })));
                  }}>Run all</button>
        )}
        <button type="button" className="rsbtn" aria-label="Close the notebook" onClick={() => shell.closeMain(KEY)}>×</button>
      </div>
      <div className="nb-body">
        {notes(st.panel).map((t) => <p key={t} className="nb-honest">{t}</p>)}
        {status && <p className={`nb-status${st.run?.ok ? '' : ' bad'}`} role="status">{status}</p>}
        {st.error && <p className="nb-status bad" role="alert">{st.error}</p>}
        {!shell.live && <p className="nb-note">The notebook panel needs the live agent.</p>}
        {shell.live && st.list !== null && st.list.length === 0 && !st.path && (
          <p className="nb-note">No notebooks in this conversation yet. Attach a .ipynb, or ask the agent to make one.</p>
        )}
        {st.path && !st.cells && !st.error && <p className="nb-note">Opening {st.path}…</p>}
        {st.cells?.length === 0 && <p className="nb-note">This notebook has no cells.</p>}
        {st.cells?.map((c) => <Cell key={`${st.path}:${c.index}`} cell={c} shell={shell} />)}
      </div>
    </div>
  );
}

export const plugin: FrontendPlugin = {
  id: 'notebook',
  setup(h) {
    h.add('panel.widgets', {
      Component: NotebookWidget,
      suggestions: ['Make a notebook that plots y = x² for x from 0 to 10, and run it'],
      onOpen(shell) { shell.openMain(KEY); void openNotebook(shell, store.get().path); },
    }, { key: 'notebook' });
    h.add('main', { Component: NotebookPane, label: 'Notebook' }, { key: KEY, order: 60 });
    // Every turn and every panel run: the notebook event updates the view. A turn that ran tools
    // and sent no notebook (a chat-only page, or a file changed by other means) is followed by a
    // quiet re-read of the notebook on screen.
    h.add('turn', (turn) => {
      let got = false;
      let ran = false;
      return {
        events: { notebook: (payload: NotebookEvent) => { got = true; apply(payload); } },
        toolCall: () => { ran = true; },
        settle: async () => {
          const { path } = store.get();
          if (!got && ran && path && turn.shell.mainOpen && turn.shell.mainKey === KEY) await quietRead(turn.shell, path);
        },
      };
    });
    h.add('session', {
      snapshot: () => ({}),
      async restore() { store.set((s) => ({ ...EMPTY_STATE, panel: s.panel, working: null })); return []; },
      reset() { store.set((s) => ({ ...EMPTY_STATE, panel: s.panel, working: null })); },
    });
  },
};
