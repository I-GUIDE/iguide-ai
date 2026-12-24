// The notebook beside the chat (architecture stages 210 and NB1, merged in 210.2): the notebook
// the agent is working on, as it stands after its last tool call, with its live kernel's state.
// The user runs a cell, runs everything from a fresh kernel, interrupts, restarts, edits a cell,
// or downloads the notebook. To ask the agent about cells, they select them (click, shift-click
// for a range; Esc or the chip's × clears) and write in the chat: the selection goes with the message, and the
// agent reads those cells from the saved file (stage 210.4; it replaced NB1's Explain, Fix and
// Extend buttons).
//
// Every button is a control the notebook plugin's panel declares (its manifest's `controls`). A
// tool button goes through `shell.runTool`, the panel-run path (agent_runtime/panel_run.py): the
// same guards and ledger as the agent's own calls, a value the control writes as it is pinned,
// and the agent's next turn sees what the user ran. Its `notebook` event comes back through the
// same handler a turn's does.
import { useEffect, useMemo, useRef, useState } from 'react';
import type { MouseEvent, ReactNode } from 'react';
import { useShell } from '../../shell/ShellContext';
import type { Shell } from '../../shell/plugin';
import type { PanelRunResult } from '../../panelRun';
import { copyText, isMenuKey, openMenu, type MenuEntry } from '../../contextMenu';
import { useStore } from '../../shell/store';
import { tabKey } from '../../shell/tabs';
import { HubBrowser } from './HubBrowser';
import { highlightPython, isPython } from './highlight';
import { Icon } from './icons';
import { CELL_ACT_BUTTON, type CellAct, argsFor, cellActValues, cellMenu, cellValues, cellsPhrase, kernelChip, notes, runLine, toolControl, paneNotes, whereLine } from './model';
import { htmlFrame, htmlHeight, ipynbText, joined, markdownBlocks, shown, spans,
         type NbCell, type Shown } from './nb';
import { savePlan } from './hub';
import { BACKEND, KEY, requestEdit, chooseKernel, clearSelection, clickCell, hubWrite, kernelCall, loadKernels, loadPanel, nbStore, openBook, quietRead,
         showHub } from './store';

/** How often the chip asks how a running kernel is (a run in progress also reports itself). */
const KERNEL_POLL_MS = 5000;

function Inline({ text }: { text: string }) {
  return <>{spans(text).map((s, i) => s.code ? <code key={i}>{s.t}</code>
    : s.b ? <strong key={i}>{s.t}</strong> : s.i ? <em key={i}>{s.t}</em> : <span key={i}>{s.t}</span>)}</>;
}

// Code with syntax colours (highlight.ts), or as plain text when it is not Python. The text in
// the page is the source unchanged: only spans around it are added.
function Code({ src, python }: { src: string; python: boolean }) {
  const tokens = useMemo(() => (python ? highlightPython(src) : null), [src, python]);
  if (!tokens) return <>{src}</>;
  return <>{tokens.map((t, i) => (t.k === 'plain' ? t.t : <span key={i} className={`hl-${t.k}`}>{t.t}</span>))}</>;
}

const PY_FENCES = new Set(['python', 'py', 'python3', 'ipython', 'ipython3']);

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
    } else if (b.kind === 'code') {
      out.push(<pre key={out.length}><Code src={b.text} python={!!b.lang && PY_FENCES.has(b.lang)} /></pre>);
    }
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
    return (
      <pre className="nb-out nb-err" role="alert">
        <strong><Icon name="alert" size={14} /> {s.title}</strong>{s.text ? `\n${s.text}` : ''}
      </pre>
    );
  }
  return <pre className={`nb-out${s.stream === 'stderr' ? ' nb-stderr' : ''}`}>{s.text}</pre>;
}

/** Runs one declared tool control for the open notebook, marking what is running meanwhile.
 *  Returns what the run answered, or null when the panel declares no such button. */
export async function press(shell: Shell, label: string, values: Record<string, string>, line: string,
                            mark: number | 'all' | null): Promise<PanelRunResult | null> {
  const control = toolControl(nbStore.get().panel, label);
  if (!control) return null;
  if (mark !== null) nbStore.set((s) => ({ ...s, running: mark }));
  try { return await shell.runTool(BACKEND, control.tool, argsFor(control, values), line); }
  finally { if (mark !== null) nbStore.set((s) => ({ ...s, running: null })); }
}

/** Whether a run's answer says the tool did it: ran, and not `ok: false`. */
function done(res: PanelRunResult | null): boolean {
  if (!res || res.status !== 'ran') return false;
  try { return JSON.parse(res.content)?.ok !== false; } catch { return true; }
}

/** The notebook as an .ipynb file, with its outputs, saved by the browser. */
export function downloadBook(path: string): void {
  const book = nbStore.get().books[path];
  if (!book) return;
  const blob = new Blob([ipynbText(book)], { type: 'application/x-ipynb+json' });
  const a = document.createElement('a');
  a.href = URL.createObjectURL(blob);
  a.download = path.split('/').pop() || 'notebook.ipynb';
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}

/** Add an empty cell at `at` and open its editor (stage 327). */
async function addCell(shell: Shell, path: string, at: number, type: 'code' | 'markdown'): Promise<void> {
  const res = await press(shell, 'Insert cell', { path, index: String(at), cell_type: type },
                          `Add a ${type === 'code' ? 'code' : 'markdown'} cell at position ${at + 1} of ${path}`, null);
  if (done(res)) requestEdit(path, at);
}

/** "+ Code" and "+ Markdown" between two cells, or after the last (stage 327). */
function AddCell({ path, at, always }: { path: string; at: number; always?: boolean }) {
  const shell = useShell();
  const can = useStore(nbStore, (s) => !!toolControl(s.panel, 'Insert cell'));
  const busy = useStore(nbStore, (s) => s.running !== null);
  if (!can) return null;
  const where = always ? 'at the end' : `before cell ${at + 1}`;
  return (
    <div className={`nb-add${always ? ' always' : ''}`} role="group" aria-label={`Add a cell ${where}`}>
      <button type="button" disabled={busy} aria-label={`Add a code cell ${where}`}
              onClick={() => void addCell(shell, path, at, 'code')}>+ Code</button>
      <button type="button" disabled={busy} aria-label={`Add a markdown cell ${where}`}
              onClick={() => void addCell(shell, path, at, 'markdown')}>+ Markdown</button>
    </div>
  );
}

/** Whether a click landed on something of its own (a button, the editor, an output's frame or
 *  a link), or ended a drag that selected text to copy: neither selects the cell. A drag is the
 *  mouse moving between press and release. Reading the page's text selection instead was wrong
 *  both ways: a shift-click leaves one behind, and the next click inside it read as copying
 *  (stage 210.4). */
let pressedAt: { x: number; y: number } | null = null;
function ownClick(e: MouseEvent): boolean {
  const t = e.target as HTMLElement;
  if (t.closest('button, textarea, input, select, a, iframe')) return true;
  return !!pressedAt && Math.hypot(e.clientX - pressedAt.x, e.clientY - pressedAt.y) > 4;
}

function Cell({ cell, index, total, path, shell, python }: { cell: NbCell; index: number; total: number; path: string; shell: Shell; python: boolean }) {
  const panel = useStore(nbStore, (s) => s.panel);
  const running = useStore(nbStore, (s) => s.running);
  const selected = useStore(nbStore, (s) => !!s.selected && s.selected.path === path && s.selected.cells.includes(index));
  const source = joined(cell.source);
  const [draft, setDraft] = useState<string | null>(null);
  const underlay = useRef<HTMLPreElement | null>(null);
  const [saveError, setSaveError] = useState<string | null>(null);
  const busy = running !== null;
  const values = cellValues(path, index, cell, draft ?? undefined);
  const canRun = cell.cell_type === 'code' && !!toolControl(panel, 'Run this cell');
  const canSave = !!toolControl(panel, 'Save cell');
  const n = index + 1;
  // A cell an add-cell button just made opens in its editor (stage 327).
  const editAt = useStore(nbStore, (s) => s.editAt);
  useEffect(() => {
    if (editAt && editAt.path === path && editAt.index === index) { setDraft(source); requestEdit(path, null); }
  }, [editAt]); // eslint-disable-line react-hooks/exhaustive-deps
  // The cell's right-click menu (stage 327), built when it opens from what the panel declares.
  const menu = (): MenuEntry[] => cellMenu(cell, index, total, nbStore.get().panel, nbStore.get().running !== null, selected)
    .map((r) => r === 'sep' ? 'sep' : { label: r.label, hint: r.hint, danger: r.danger, disabled: r.disabled, run: () => act(r.act) });
  const act = async (a: CellAct) => {
    if (a === 'edit') { setDraft(source); return; }
    if (a === 'copy') { await copyText(source); return; }
    if (a === 'select') { clickCell(path, index, false); return; }
    if (a === 'delete' && (source.trim() || (cell.outputs || []).length)
        && !window.confirm(`Delete cell ${n}? ${cell.outputs?.length ? 'Its text and outputs go' : 'Its text goes'} with it.`)) return;
    const label = CELL_ACT_BUTTON[a];
    if (!label) return;
    const values = cellActValues(a, path, index, total, cell);
    const line = {
      run: `Run cell ${n} of ${path}`, runFrom: `Run cells ${n} to ${total} of ${path}`, runTo: `Run cells 1 to ${n} of ${path}`,
      up: `Move cell ${n} of ${path} up`, down: `Move cell ${n} of ${path} down`,
      retype: `Make cell ${n} of ${path} ${cell.cell_type === 'code' ? 'markdown' : 'code'}`, delete: `Delete cell ${n} of ${path}`,
    }[a as string] ?? `Add a ${a.startsWith('md') ? 'markdown' : 'code'} cell ${a.endsWith('Above') ? 'above' : 'below'} cell ${n} of ${path}`;
    const mark = a === 'run' ? index : a === 'runFrom' || a === 'runTo' ? 'all' : null;
    const res = await press(shell, label, values, line, mark);
    if (['codeAbove', 'codeBelow', 'mdAbove', 'mdBelow'].includes(a) && done(res)) requestEdit(path, Number(values.index));
  };
  // A failed save keeps the editor open with the text, and says why (prototype, stage 210.3).
  const save = async () => {
    if (draft === null || draft === source) { setDraft(null); return; }
    const control = toolControl(nbStore.get().panel, 'Save cell');
    if (!control) { setSaveError('The agent declares no Save here.'); return; }
    try {
      const res = await shell.runTool(BACKEND, control.tool, argsFor(control, values), `Edit cell ${n} of ${path}`);
      const parsed = res && res.status === 'ran' ? (() => { try { return JSON.parse(res.content); } catch { return null; } })() : null;
      if (!res || res.status !== 'ran' || (parsed && parsed.ok === false)) {
        setSaveError(!res ? 'Not saved.' : res.status === 'refused' ? `Not saved: ${res.reason}`
          : res.status === 'ran' ? `Not saved: ${parsed?.error || 'the notebook refused the edit'}` : `Not saved: ${res.question}`);
        return;
      }
      setSaveError(null);
      setDraft(null);
    } catch (e: any) {
      setSaveError(`Not saved: ${e?.message || e}`);
    }
  };
  const failed = (cell.outputs || []).some((o) => o.output_type === 'error');
  // The agent's run marks its cell as Jupyter marks a running one (stage 328), as the pane's own does.
  const agentOn = useStore(nbStore, (s) => {
    const k = s.books[path]?.kernel;
    return !!k && k.activity === 'busy' && k.cell === index;
  });
  const on = running === index || agentOn;
  const count = cell.cell_type === 'code' ? (on ? '*' : cell.execution_count ?? ' ') : '';
  return (
    <section className={`nb-cell nb-${cell.cell_type}${on ? ' nb-running' : ''}${failed ? ' nb-failed' : ''}${selected ? ' nb-selected' : ''}`}
             aria-label={`Cell ${n}${selected ? ', selected' : ''}`} data-cell={index} tabIndex={0}
             onMouseDown={(e) => {
               pressedAt = { x: e.clientX, y: e.clientY };
               // Shift-click selects cells, not the text between two clicks.
               if (e.shiftKey && !(e.target as HTMLElement).closest('textarea, input')) e.preventDefault();
             }}
             onClick={(e) => { if (e.detail <= 1 && !ownClick(e)) clickCell(path, index, e.shiftKey); }}
             onContextMenu={(e) => { if (draft === null || !(e.target as HTMLElement).closest('.nb-edit')) openMenu(e, `Cell ${n}`, menu); }}
             onKeyDown={(e) => {
               if (e.target === e.currentTarget && e.key === 'Enter') { e.preventDefault(); clickCell(path, index, e.shiftKey); }
               else if (e.target === e.currentTarget && isMenuKey(e)) openMenu(e, `Cell ${n}`, menu);
             }}>
      <div className="nb-gutter">
        {cell.cell_type === 'code' && <span className="nb-count">[{count}]</span>}
        {canRun && draft === null && (
          <button type="button" className="nb-run nb-ibtn" disabled={busy} title={`Run cell ${n} in the kernel`}
                  aria-label={`Run cell ${n}`}
                  onClick={() => void press(shell, 'Run this cell', values, `Run cell ${n} of ${path}`, index)}>
            <Icon name="play" size={15} />
          </button>
        )}
      </div>
      <div className="nb-body">
        {draft === null ? (
          cell.cell_type === 'markdown'
            ? <div onDoubleClick={() => canSave && setDraft(source)} title={canSave ? 'Click to select, double-click to edit' : undefined}><Markdown src={source} /></div>
            : <pre className="nb-src" onDoubleClick={() => canSave && setDraft(source)} title={canSave ? 'Click to select, double-click to edit' : undefined}>{source ? <Code src={source} python={python && cell.cell_type === 'code'} /> : ' '}</pre>
        ) : (
          <div className="nb-edit">
            {/* The colours sit in a <pre> under a textarea whose own text is transparent: the user
                types in a plain textarea, and sees the same text coloured beneath its caret. */}
            <div className={`nb-editwrap${python && cell.cell_type === 'code' ? ' hl' : ''}`}>
            {python && cell.cell_type === 'code' && (
              <pre className="nb-editbg" aria-hidden="true" ref={underlay}><Code src={draft + '\n'} python /></pre>
            )}
            <textarea value={draft} spellCheck={false} aria-label={`Edit cell ${n}`} autoFocus
                      rows={Math.min(24, Math.max(3, draft.split('\n').length + 1))}
                      onScroll={(e) => { if (underlay.current) { underlay.current.scrollTop = e.currentTarget.scrollTop; underlay.current.scrollLeft = e.currentTarget.scrollLeft; } }}
                      onChange={(e) => setDraft(e.target.value)}
                      onKeyDown={(e) => {
                        // Ctrl/Cmd+Enter saves. Not Shift+Enter: a newline typed that way saved
                        // half an edit and closed the editor (prototype, stage 210.3).
                        if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) { e.preventDefault(); void save(); }
                        else if (e.key === 'Escape') { e.stopPropagation(); setDraft(null); setSaveError(null); }
                      }} />
            </div>
            <div className="nb-edit-actions">
              <button type="button" disabled={busy} onClick={() => void save()}>Save</button>
              <button type="button" onClick={() => { setDraft(null); setSaveError(null); }}>Cancel</button>
              <span className="nb-hint">Ctrl+Enter or ⌘+Enter saves</span>
            </div>
            {saveError && <p className="nb-status bad" role="alert">{saveError}</p>}
          </div>
        )}
        {(cell.outputs ?? []).flatMap((o) => shown(o)).map((s, i) => <Output key={i} s={s} />)}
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
  const selection = useStore(nbStore, (s) => s.selected);
  const hubOn = useStore(nbStore, (s) => !!s.hubPanel);
  const hubShown = useStore(nbStore, (s) => s.hub.shown);
  // The user's JupyterHub home (stage 193.4), when the hub plugin is on here.
  const hubButton = hubOn ? (
    <button type="button" className={`nb-ibtn${hubShown ? ' on' : ''}`} aria-pressed={hubShown}
            title={hubShown ? 'Hide your JupyterHub files' : 'Browse your JupyterHub files'}
            aria-label="Your JupyterHub files" onClick={() => showHub(!hubShown)}><Icon name="cloud" /></button>
  ) : null;
  // The declaration says what the buttons may do; ask for it, and for the list, once shown.
  useEffect(() => {
    void loadPanel(shell).then(() => { if (nbStore.get().list === null) void quietRead(shell, null); });
  }, [shell.live]); // eslint-disable-line react-hooks/exhaustive-deps
  // Which of the hub's kernels this notebook starts (stage 193.8), where notebooks run on the hub.
  const kernels = useStore(nbStore, (s) => s.kernels);
  useEffect(() => {
    if (hubOn && open && shell.live) void loadKernels(shell, open);
  }, [hubOn, open, shell.live]); // eslint-disable-line react-hooks/exhaustive-deps
  // The kernel chip says what the kernel is doing. Opening a notebook starts its kernel, as
  // Jupyter does: once per notebook and hub kernel choice, so a kernel the idle reaper stopped,
  // or one that would not start, is not started again and again. While a kernel is up the chip
  // asks how it is every few seconds (a run in progress also reports itself as it goes). Only the
  // tab in front does either: a person has few kernels, and a notebook may be open in two tabs.
  const front = shell.mainKey === self;
  const shownBook = open ? books[open] : undefined;
  const kernelState = shownBook?.kernel?.state ?? 'none';
  const choice = kernels && kernels.path === open ? kernels.kernel : '';
  const startedFor = useRef(new Set<string>());
  useEffect(() => {
    if (!front || !open || !shownBook || !shell.live || kernelState !== 'none' || !toolControl(panel, 'Start kernel')) return;
    const key = `${open}|${choice}`;
    if (startedFor.current.has(key)) return;
    startedFor.current.add(key);
    void kernelCall(shell, open, 'Start kernel');
  }, [front, open, !!shownBook, shell.live, kernelState, panel, choice]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    if (!front || !open || !shell.live || kernelState === 'none' || !toolControl(panel, 'Kernel status')) return;
    const timer = setInterval(() => {
      if (!document.hidden && nbStore.get().running === null) void kernelCall(shell, open, 'Kernel status');
    }, KERNEL_POLL_MS);
    return () => clearInterval(timer);
  }, [front, open, shell.live, kernelState === 'none', panel]); // eslint-disable-line react-hooks/exhaustive-deps
  // The cell a run is on stays in view as the run moves down the notebook (stage 328), unless the
  // user is typing in a cell.
  const runCell = shownBook?.kernel?.activity === 'busy' ? shownBook.kernel.cell : undefined;
  const cellsBox = useRef<HTMLDivElement | null>(null);
  useEffect(() => {
    const box = cellsBox.current;
    if (runCell === undefined || runCell === null || !box) return;
    const typing = document.activeElement;
    if (typing && box.contains(typing) && /^(TEXTAREA|INPUT)$/.test(typing.tagName)) return;
    const calm = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches;
    box.querySelector<HTMLElement>(`[data-cell="${runCell}"]`)?.scrollIntoView({ block: 'nearest', behavior: calm ? 'auto' : 'smooth' });
  }, [runCell, open]);
  const book = open ? books[open] : undefined;
  const python = isPython(book?.notebook.metadata);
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
  const close = (
    <button type="button" className="nb-ibtn" title="Close the notebook" aria-label="Close the notebook"
            onClick={() => shell.closeMain(self)}><Icon name="close" /></button>
  );

  if (!book) {
    return (
      <div className="viewpane nbpane">
        <div className="viewpane-head">{picker}<span className="viewpane-from">{working || ''}</span>{hubButton}{close}</div>
        {error && <p className="nb-status bad" role="alert">{error}</p>}
        {hubOn && hubShown && shell.live ? <div className="nb-cells"><HubBrowser /></div> : (
          <p className="viewpane-empty">{shell.live
            ? (hubOn ? 'No notebook open. Choose one, open one from your JupyterHub (the cloud button), or ask the agent to write one.'
                     : 'No notebook open. Choose one, or ask the agent to write one; it shows here as it works.')
            : 'The notebook panel needs the live agent.'}</p>
        )}
      </div>
    );
  }
  const path = book.path;
  const kernel = book.kernel?.state ?? 'none';
  const chip = kernelChip(book.kernel, running !== null);
  const status = runLine(book.run);
  const has = (label: string) => !!toolControl(panel, label);
  const download = () => downloadBook(path);
  return (
    <div className="viewpane nbpane" onKeyDown={(e) => { if (e.key === 'Escape') clearSelection(); }}>
      <div className="viewpane-head">
        {picker}
        <span className={`nb-kernel nb-k-${chip.kind}`} title={chip.title} role="status">
          <span className="nb-dot" aria-hidden="true" />{chip.label}
        </span>
        {kernels && kernels.path === path && (
          <select className="nb-kpick" value={kernels.kernel} aria-label="Kernel on JupyterHub"
                  title="The kernel this notebook starts on JupyterHub. Changing it stops the running one."
                  disabled={!!kernels.busy || running !== null || shell.busy}
                  onChange={(e) => void chooseKernel(shell, path, e.target.value)}>
            {!kernels.kernels.some((k) => k.name === kernels.kernel) && (
              <option value={kernels.kernel}>{kernels.kernel} (not on the hub)</option>)}
            {kernels.kernels.map((k) => <option key={k.name} value={k.name}>{k.display_name}</option>)}
          </select>
        )}
        <span className="viewpane-from">{working || ''}</span>
        {has('Run all') && (
          <button type="button" className="nb-ibtn" disabled={running !== null}
                  title="Run all: restart the kernel and run every cell" aria-label="Run all: restart the kernel and run every cell"
                  onClick={() => void press(shell, 'Run all', { path }, `Restart and run all of ${path}`, 'all')}><Icon name="runAll" /></button>
        )}
        {has('Interrupt') && (
          <button type="button" className="nb-ibtn" disabled={kernel !== 'running'}
                  title="Interrupt the running cell" aria-label="Interrupt the running cell"
                  onClick={() => void press(shell, 'Interrupt', { path }, `Interrupt the kernel of ${path}`, null)}><Icon name="stop" /></button>
        )}
        {has('Restart') && (
          <button type="button" className="nb-ibtn" disabled={kernel !== 'running' || running !== null}
                  title="Restart the kernel: every variable is lost" aria-label="Restart the kernel: every variable is lost"
                  onClick={() => void press(shell, 'Restart', { path }, `Restart the kernel of ${path}`, null)}><Icon name="restart" /></button>
        )}
        <span className="nb-divider" aria-hidden="true" />
        {hubOn && (() => {
          // Save to the hub (stage 193.6): a copy taken from the hub goes back over its original,
          // after asking; any other notebook goes into the folder the hub browser shows.
          const plan = savePlan(path, nbStore.get().hub.listing?.path ?? '');
          return (
            <button type="button" className="nb-ibtn" disabled={running !== null || shell.busy}
                    title={`Save to JupyterHub as ${plan.to}`} aria-label={`Save to JupyterHub as ${plan.to}`}
                    onClick={() => { showHub(true); void hubWrite(shell, plan.label, plan.values, `Save ${path} to ${plan.to} on JupyterHub`); }}>
              <Icon name="cloudUp" /></button>
          );
        })()}
        {hubButton}
        <button type="button" className="nb-ibtn" title="Download the notebook with its outputs"
                aria-label="Download the notebook with its outputs" onClick={download}><Icon name="download" /></button>
        {close}
      </div>
      <div className="nb-cells" ref={cellsBox}>
        {hubOn && hubShown && <HubBrowser />}
        {notes(panel).map((t) => <p key={t} className="nb-honest">{t}</p>)}
        {whereLine(book.kernel) && <p className="nb-honest">{whereLine(book.kernel)}</p>}
        {selection && selection.path === path ? (
          <p className="nb-honest" role="status">
            Selected: {cellsPhrase(selection.cells)}. Your messages are about {selection.cells.length === 1 ? 'it' : 'them'} until you clear it.
            {' '}<button type="button" className="nb-link" onClick={clearSelection}>Clear</button>
          </p>
        ) : <p className="nb-honest">Select a cell to ask the agent about it (shift-click for several).</p>}
        {status && <p className="nb-status bad" role="status">{status}</p>}
        {paneNotes(book.run?.notes).map((n) => <p key={n} className="nb-status" role="status">{n}</p>)}
        {error && <p className="nb-status bad" role="alert">{error}</p>}
        {kernels?.path === path && kernels.error && <p className="nb-status bad" role="alert">{kernels.error}</p>}
        {book.notebook.cells.map((c, i) => (
          <div key={`${path}:${c.id ?? i}`}>
            <AddCell path={path} at={i} />
            <Cell cell={c} index={i} total={book.notebook.cells.length} path={path} shell={shell} python={python} />
          </div>
        ))}
        {!book.notebook.cells.length && <p className="viewpane-empty">This notebook has no cells yet.</p>}
        <AddCell path={path} at={book.notebook.cells.length} always />
      </div>
    </div>
  );
}
