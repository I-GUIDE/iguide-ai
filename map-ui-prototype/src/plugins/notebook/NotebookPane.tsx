// The notebook beside the chat (architecture stages 210 and NB1, merged in 210.2): the notebook
// the agent is working on, as it stands after its last tool call, with its live kernel's state.
// The user runs a cell, runs everything from a fresh kernel, interrupts, restarts, edits a cell,
// downloads the notebook, or stages a question about a cell (Explain, Fix, Extend).
//
// Every button is a control the notebook plugin's panel declares (its manifest's `controls`). A
// tool button goes through `shell.runTool`, the panel-run path (agent_runtime/panel_run.py): the
// same guards and ledger as the agent's own calls, a value the control writes as it is pinned,
// and the agent's next turn sees what the user ran. Its `notebook` event comes back through the
// same handler a turn's does. A prompt button puts its text in the composer for the user to send.
import { useEffect, useMemo, useState } from 'react';
import type { ReactNode } from 'react';
import { useShell } from '../../shell/ShellContext';
import type { Shell } from '../../shell/plugin';
import { useStore } from '../../shell/store';
import { tabKey } from '../../shell/tabs';
import { argsFor, cellValues, notes, promptControls, promptFor, runLine, toolControl } from './model';
import { htmlFrame, htmlHeight, ipynbText, joined, markdownBlocks, shown, spans,
         type NbCell, type Shown } from './nb';
import { BACKEND, KEY, loadPanel, nbStore, openBook, quietRead } from './store';

function Inline({ text }: { text: string }) {
  return <>{spans(text).map((s, i) => s.code ? <code key={i}>{s.t}</code>
    : s.b ? <strong key={i}>{s.t}</strong> : s.i ? <em key={i}>{s.t}</em> : <span key={i}>{s.t}</span>)}</>;
}

function Markdown({ src }: { src: string }) {
  const blocks = useMemo(() => markdownBlocks(src), [src]);
  const out: ReactNode[] = [];
  let list: { ordered: boolean; items: string[] } | null = null;
  const endList = () => {
    if (!list) return;
    const items = list.items.map((t, i) => <li key={i}><Inline text={t} /></li>);
    out.push(list.ordered ? <ol key={out.length}>{items}</ol> : <ul key={out.length}>{items}</ul>);
    list = null;
  };
  for (const b of blocks) {
    if (b.kind === 'li') {
      if (!list || list.ordered !== b.ordered) { endList(); list = { ordered: b.ordered, items: [] }; }
      list.items.push(b.text);
      continue;
    }
    endList();
    if (b.kind === 'h') {
      const H = `h${Math.min(6, b.level + 1)}` as 'h2';
      out.push(<H key={out.length}><Inline text={b.text} /></H>);
    } else if (b.kind === 'code') out.push(<pre key={out.length}>{b.text}</pre>);
    else out.push(<p key={out.length}><Inline text={b.text} /></p>);
  }
  endList();
  return <div className="nb-md">{out}</div>;
}

function Output({ s }: { s: Shown }) {
  if (s.kind === 'image') return <img className="nb-img" src={s.src} alt={s.alt} />;
  if (s.kind === 'html') {
    return <iframe className="nb-html" sandbox="" title="cell output" srcDoc={htmlFrame(s.html)}
                   style={{ height: htmlHeight(s.html) }} />;
  }
  if (s.kind === 'error') {
    return <pre className="nb-out nb-err" role="alert"><strong>{s.title}</strong>{s.text ? `\n${s.text}` : ''}</pre>;
  }
  return <pre className={`nb-out${s.stream === 'stderr' ? ' nb-stderr' : ''}`}>{s.text}</pre>;
}

/** Runs one declared tool control for the open notebook, marking what is running meanwhile. */
async function press(shell: Shell, label: string, values: Record<string, string>, line: string,
                     mark: number | 'all' | null): Promise<void> {
  const control = toolControl(nbStore.get().panel, label);
  if (!control) return;
  if (mark !== null) nbStore.set((s) => ({ ...s, running: mark }));
  try { await shell.runTool(BACKEND, control.tool, argsFor(control, values), line); }
  finally { if (mark !== null) nbStore.set((s) => ({ ...s, running: null })); }
}

function Cell({ cell, index, path, shell }: { cell: NbCell; index: number; path: string; shell: Shell }) {
  const panel = useStore(nbStore, (s) => s.panel);
  const running = useStore(nbStore, (s) => s.running);
  const source = joined(cell.source);
  const [draft, setDraft] = useState<string | null>(null);
  const busy = running !== null;
  const values = cellValues(path, index, cell, draft ?? undefined);
  const canRun = cell.cell_type === 'code' && !!toolControl(panel, 'Run this cell');
  const canSave = !!toolControl(panel, 'Save cell');
  const save = () => {
    if (draft !== null && draft !== source) void press(shell, 'Save cell', values, `Edit cell ${index} of ${path}`, null);
    setDraft(null);
  };
  const asks = promptControls(panel).map((p) => (
    <button key={p.label} type="button" className="nb-ask" disabled={shell.busy}
            title="Put a question about this cell in the message box"
            onClick={() => { shell.ask(promptFor(p.template, values), false); shell.foldSidebarIfNarrow(); }}>
      {p.label}
    </button>
  ));
  const failed = (cell.outputs || []).some((o) => o.output_type === 'error');
  const count = cell.cell_type === 'code' ? (running === index ? '*' : cell.execution_count ?? ' ') : '';
  return (
    <section className={`nb-cell nb-${cell.cell_type}${running === index ? ' nb-running' : ''}${failed ? ' nb-failed' : ''}`}
             aria-label={`Cell ${index}`} data-cell={index}>
      <div className="nb-gutter">
        {cell.cell_type === 'code' && <span className="nb-count">[{count}]</span>}
        {canRun && draft === null && (
          <button type="button" className="nb-run" disabled={busy} title={`Run cell ${index} in the kernel`}
                  aria-label={`Run cell ${index}`}
                  onClick={() => void press(shell, 'Run this cell', values, `Run cell ${index} of ${path}`, index)}>▶</button>
        )}
      </div>
      <div className="nb-body">
        {draft === null ? (
          cell.cell_type === 'markdown'
            ? <div onDoubleClick={() => canSave && setDraft(source)} title={canSave ? 'Double-click to edit' : undefined}><Markdown src={source} /></div>
            : <pre className="nb-src" onDoubleClick={() => canSave && setDraft(source)} title={canSave ? 'Double-click to edit' : undefined}>{source || ' '}</pre>
        ) : (
          <div className="nb-edit">
            <textarea value={draft} spellCheck={false} aria-label={`Edit cell ${index}`}
                      rows={Math.min(24, Math.max(3, draft.split('\n').length + 1))}
                      onChange={(e) => setDraft(e.target.value)}
                      onKeyDown={(e) => {
                        if (e.key === 'Enter' && (e.shiftKey || e.metaKey || e.ctrlKey)) { e.preventDefault(); save(); }
                        else if (e.key === 'Escape') setDraft(null);
                      }} />
            <div className="nb-edit-actions">
              <button type="button" disabled={busy} onClick={save}>Save</button>
              <button type="button" onClick={() => setDraft(null)}>Cancel</button>
              <span className="nb-hint">Shift+Enter saves</span>
            </div>
          </div>
        )}
        {(cell.outputs ?? []).flatMap((o) => shown(o)).map((s, i) => <Output key={i} s={s} />)}
        {asks.length > 0 && <div className="nb-asks">{asks}</div>}
      </div>
    </section>
  );
}

/** One notebook's tab (`instance` is its path, stage 212), or the plugin's own tab, which shows
 *  the notebook picked last and offers the others. */
export function NotebookPane({ instance }: { instance?: string }) {
  const shell = useShell();
  const books = useStore(nbStore, (s) => s.books);
  const list = useStore(nbStore, (s) => s.list);
  const picked = useStore(nbStore, (s) => s.open);
  const open = instance ?? picked;
  const self = tabKey(KEY, instance);
  const running = useStore(nbStore, (s) => s.running);
  const panel = useStore(nbStore, (s) => s.panel);
  const working = useStore(nbStore, (s) => s.working);
  const error = useStore(nbStore, (s) => s.error);
  // The declaration says what the buttons may do; ask for it, and for the list, once shown.
  useEffect(() => {
    void loadPanel(shell).then(() => { if (nbStore.get().list === null) void quietRead(shell, null); });
  }, [shell.live]); // eslint-disable-line react-hooks/exhaustive-deps
  const book = open ? books[open] : undefined;
  const paths = Array.from(new Set([...Object.keys(books), ...(list || []).map((n) => n.path)]));
  // Choosing another notebook opens its tab (or brings it forward); the plugin's own tab, which
  // only offered the choice, gives way to it.
  const pick = (p: string) => {
    if (p in books) openBook(p); else void quietRead(shell, p);
    shell.openMain(tabKey(KEY, p));
    if (!instance) shell.closeMain(self);
  };
  const picker = paths.length > 1 || (paths.length === 1 && !book) ? (
    <select className="nb-pick" value={open || ''} aria-label="Notebook" onChange={(e) => e.target.value && pick(e.target.value)}>
      {!book && <option value="">Choose a notebook</option>}
      {paths.map((p) => <option key={p} value={p}>{p}{p in books ? '' : ' (attached)'}</option>)}
    </select>
  ) : book ? <strong title={book.path}>{book.path}</strong> : <strong>Notebook</strong>;
  const close = <button type="button" className="demoback" onClick={() => shell.closeMain(self)}>Close</button>;

  if (!book) {
    return (
      <div className="viewpane nbpane">
        <div className="viewpane-head">{picker}<span className="viewpane-from">{working || ''}</span>{close}</div>
        {error && <p className="nb-status bad" role="alert">{error}</p>}
        <p className="viewpane-empty">{shell.live
          ? 'No notebook open. Choose one, or ask the agent to write one; it shows here as it works.'
          : 'The notebook panel needs the live agent.'}</p>
      </div>
    );
  }
  const path = book.path;
  const kernel = book.kernel?.state ?? 'none';
  const status = runLine(book.run);
  const has = (label: string) => !!toolControl(panel, label);
  const download = () => {
    const blob = new Blob([ipynbText(book)], { type: 'application/x-ipynb+json' });
    const a = document.createElement('a');
    a.href = URL.createObjectURL(blob);
    a.download = path.split('/').pop() || 'notebook.ipynb';
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 1000);
  };
  return (
    <div className="viewpane nbpane">
      <div className="viewpane-head">
        {picker}
        <span className={`nb-kernel nb-k-${kernel}`}
              title={kernel === 'running' ? `A live kernel (${book.kernel.backend}) keeps this notebook's variables. ${book.kernel.cells_run ?? 0} cell(s) run in it.`
                : 'No kernel yet: running a cell starts one.'}>
          {running !== null ? 'busy' : kernel === 'running' ? 'kernel idle' : 'no kernel'}
        </span>
        <span className="viewpane-from">{working || ''}</span>
        {has('Run all') && (
          <button type="button" disabled={running !== null} title="Restart the kernel and run every cell from the top"
                  onClick={() => void press(shell, 'Run all', { path }, `Restart and run all of ${path}`, 'all')}>Run all</button>
        )}
        {has('Interrupt') && (
          <button type="button" disabled={kernel !== 'running'} title="Interrupt the running cell"
                  onClick={() => void press(shell, 'Interrupt', { path }, `Interrupt the kernel of ${path}`, null)}>Interrupt</button>
        )}
        {has('Restart') && (
          <button type="button" disabled={kernel !== 'running' || running !== null} title="Restart the kernel: every variable is lost"
                  onClick={() => void press(shell, 'Restart', { path }, `Restart the kernel of ${path}`, null)}>Restart</button>
        )}
        <button type="button" title="Save the notebook with its outputs" onClick={download}>Download</button>
        {close}
      </div>
      <div className="nb-cells">
        {notes(panel).map((t) => <p key={t} className="nb-honest">{t}</p>)}
        {status && <p className="nb-status bad" role="status">{status}</p>}
        {(book.run?.notes || []).map((n) => <p key={n} className="nb-status" role="status">{n}</p>)}
        {error && <p className="nb-status bad" role="alert">{error}</p>}
        {book.notebook.cells.map((c, i) => (
          <Cell key={`${path}:${c.id ?? i}`} cell={c} index={i} path={path} shell={shell} />
        ))}
        {!book.notebook.cells.length && <p className="viewpane-empty">This notebook has no cells yet.</p>}
      </div>
    </div>
  );
}
