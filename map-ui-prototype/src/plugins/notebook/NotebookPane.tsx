// The notebook beside the chat (architecture stage 194): the notebook the agent is working on, as
// it stands after its last tool call, with a live kernel's state. The user can run a cell, run
// everything from a fresh kernel, interrupt, restart, edit a cell and save the notebook.
//
// Every action is a tool call the notebook plugin's panel declares (`actions` in its manifest),
// sent through `shell.runTool`, the panel-run path (agent_runtime/panel_run.py): the same guards
// and ledger as the agent's own calls, and the agent's next turn sees what the user ran. The
// result's `notebook` event comes back through the same handler a turn's does.
import { useMemo, useState } from 'react';
import type { ReactNode } from 'react';
import { useShell } from '../../shell/ShellContext';
import { useStore } from '../../shell/store';
import { cellsArg, htmlFrame, htmlHeight, ipynbText, joined, markdownBlocks, shown, spans,
         type NbCell, type Shown } from './nb';
import { nbStore, openBook } from './store';

export const PLUGIN_ID = 'notebook';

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
    return <pre className="nb-out nb-err"><strong>{s.title}</strong>{s.text ? `\n${s.text}` : ''}</pre>;
  }
  return <pre className={`nb-out${s.stream === 'stderr' ? ' nb-stderr' : ''}`}>{s.text}</pre>;
}

function Cell({ cell, index, running, run, save }: {
  cell: NbCell; index: number; running: number | 'all' | null;
  run(i: number): void; save(i: number, source: string): void;
}) {
  const source = joined(cell.source);
  const [draft, setDraft] = useState<string | null>(null);
  const busy = running !== null;
  if (cell.cell_type === 'markdown' && draft === null) {
    return (
      <div className="nb-cell nb-mdcell" onDoubleClick={() => setDraft(source)} title="Double-click to edit">
        <Markdown src={source} />
      </div>
    );
  }
  const count = cell.cell_type === 'code'
    ? (running === index ? '*' : cell.execution_count ?? ' ') : '';
  return (
    <div className={`nb-cell nb-${cell.cell_type}${running === index ? ' nb-running' : ''}`}>
      <div className="nb-gutter">
        {cell.cell_type === 'code' && <span className="nb-count">[{count}]</span>}
        {cell.cell_type === 'code' && draft === null && (
          <button type="button" className="nb-run" disabled={busy} title={`Run cell ${index} in the kernel`}
                  aria-label={`Run cell ${index}`} onClick={() => run(index)}>▶</button>
        )}
      </div>
      <div className="nb-body">
        {draft === null ? (
          <pre className="nb-src" onDoubleClick={() => setDraft(source)} title="Double-click to edit">
            {source || ' '}
          </pre>
        ) : (
          <div className="nb-edit">
            <textarea value={draft} spellCheck={false} aria-label={`Edit cell ${index}`}
                      rows={Math.min(24, Math.max(3, draft.split('\n').length + 1))}
                      onChange={(e) => setDraft(e.target.value)}
                      onKeyDown={(e) => {
                        if (e.key === 'Enter' && (e.shiftKey || e.metaKey || e.ctrlKey)) {
                          e.preventDefault(); save(index, draft); setDraft(null);
                        } else if (e.key === 'Escape') setDraft(null);
                      }} />
            <div className="nb-edit-actions">
              <button type="button" disabled={busy} onClick={() => { save(index, draft); setDraft(null); }}>Save</button>
              <button type="button" onClick={() => setDraft(null)}>Cancel</button>
              <span className="nb-hint">Shift+Enter saves</span>
            </div>
          </div>
        )}
        {(cell.outputs ?? []).flatMap((o) => shown(o)).map((s, i) => <Output key={i} s={s} />)}
      </div>
    </div>
  );
}

export function NotebookPane() {
  const shell = useShell();
  const books = useStore(nbStore, (s) => s.books);
  const open = useStore(nbStore, (s) => s.open);
  const running = useStore(nbStore, (s) => s.running);
  const book = open ? books[open] : undefined;

  if (!book) {
    return (
      <div className="viewpane nbpane">
        <div className="viewpane-head"><strong>Notebook</strong>
          <span className="viewpane-from" />
          <button type="button" className="demoback" onClick={() => shell.closeMain()}>Close</button>
        </div>
        <p className="viewpane-empty">No notebook yet. Ask the agent to write or open one, and it shows here as it works.</p>
      </div>
    );
  }
  const path = book.path;
  const call = async (tool: string, args: Record<string, unknown>, label: string, mark: number | 'all' | null) => {
    if (mark !== null) nbStore.set((s) => ({ ...s, running: mark }));
    try { await shell.runTool(PLUGIN_ID, tool, { path, ...args }, label); }
    finally { if (mark !== null) nbStore.set((s) => ({ ...s, running: null })); }
  };
  const run = (i: number) => void call('notebook_execute', { cells: cellsArg(i) }, `Run cell ${i} of ${path}`, i);
  const save = (i: number, source: string) =>
    void call('notebook_edit', { action: 'replace', index: i, source }, `Edit cell ${i} of ${path}`, null);
  const kernel = book.kernel?.state ?? 'none';
  const download = () => {
    const blob = new Blob([ipynbText(book)], { type: 'application/x-ipynb+json' });
    const a = document.createElement('a');
    a.href = URL.createObjectURL(blob);
    a.download = path.split('/').pop() || 'notebook.ipynb';
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 1000);
  };
  const paths = Object.keys(books);
  return (
    <div className="viewpane nbpane">
      <div className="viewpane-head">
        {paths.length > 1 ? (
          <select className="nb-pick" value={path} aria-label="Notebook" onChange={(e) => openBook(e.target.value)}>
            {paths.map((p) => <option key={p} value={p}>{p}</option>)}
          </select>
        ) : <strong title={path}>{path}</strong>}
        <span className={`nb-kernel nb-k-${kernel}`}
              title={kernel === 'running' ? `A live kernel (${book.kernel.backend}) keeps this notebook's variables. ${book.kernel.cells_run ?? 0} cell(s) run in it.`
                : 'No kernel yet: running a cell starts one.'}>
          {running !== null ? 'busy' : kernel === 'running' ? 'kernel idle' : 'no kernel'}
        </span>
        <span className="viewpane-from" />
        <button type="button" disabled={running !== null} title="Restart the kernel and run every cell from the top"
                onClick={() => void call('notebook_execute', { cells: cellsArg(), restart: true }, `Restart and run all of ${path}`, 'all')}>
          Run all
        </button>
        <button type="button" disabled={kernel !== 'running'} title="Interrupt the running cell"
                onClick={() => void call('notebook_kernel', { action: 'interrupt' }, `Interrupt the kernel of ${path}`, null)}>
          Interrupt
        </button>
        <button type="button" disabled={kernel !== 'running' || running !== null} title="Restart the kernel: every variable is lost"
                onClick={() => void call('notebook_kernel', { action: 'restart' }, `Restart the kernel of ${path}`, null)}>
          Restart
        </button>
        <button type="button" title="Save the notebook with its outputs" onClick={download}>Download</button>
        <button type="button" className="demoback" onClick={() => shell.closeMain()}>Close</button>
      </div>
      <div className="nb-cells">
        {book.notebook.cells.map((c, i) => (
          <Cell key={c.id ?? i} cell={c} index={i} running={running} run={run} save={save} />
        ))}
        {!book.notebook.cells.length && <p className="viewpane-empty">This notebook has no cells yet.</p>}
      </div>
    </div>
  );
}
