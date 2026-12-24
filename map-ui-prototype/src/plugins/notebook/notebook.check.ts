// The notebook panel's rules (model.ts) and drawing helpers (nb.ts, through nb.check.ts).
// Run: npm run check:notebook
import './nb.check';
import { NO_HUB, actionControl, badName, crumbs, hubAvailable, hubProblem, joinPath, parseFetched, parseListing, rowActions, savePlan, sizeText } from './hub';
import type { PanelDecl } from '../../panels';
import { describeRun, runPanelTool } from '../../panelRun';
import type { NbCell, NotebookEvent } from './nb';
import { CELL_ACT_BUTTON, EMPTY_STATE, type TabMarks, applyEvent, argsFor, cellActValues, cellMenu, cellValues, cellsPhrase, chipText, keepSelection, kernelChip, notes,
         placeholderFor, runLine, selectCells, selectionRequest, tabMove, toolControl, paneNotes, whereLine } from './model';

let failed = 0;
const eq = (name: string, got: unknown, want: unknown) => {
  const ok = JSON.stringify(got) === JSON.stringify(want);
  if (!ok) { failed += 1; console.error(`✗ ${name}\n   got  ${JSON.stringify(got)}\n   want ${JSON.stringify(want)}`); }
  else console.log(`✓ ${name}`);
};

// The shape of the backend's declaration (agent_runtime/plugins/packages/notebook PANEL).
const panel: PanelDecl = {
  title: 'Notebook', slot: 'composer', widget: 'notebook',
  controls: [
    { type: 'text', text: 'Cells run in a live kernel that keeps its variables between runs.' },
    { type: 'input', id: 'path', label: 'Notebook' },
    { type: 'input', id: 'index', label: 'Cell' },
    { type: 'source', id: 'source', label: 'Cell source', language: 'python' },
    { type: 'button', label: 'Open', action: 'tool', tool: 'notebook_read', args: { path: '{path}' } },
    { type: 'button', label: 'Run this cell', action: 'tool', tool: 'notebook_execute', args: { path: '{path}', cells: '{index}' } },
    { type: 'button', label: 'Run all', action: 'tool', tool: 'notebook_execute', args: { path: '{path}', restart: true } },
    { type: 'button', label: 'Interrupt', action: 'tool', tool: 'notebook_kernel', args: { path: '{path}', action: 'interrupt' } },
    { type: 'button', label: 'Save cell', action: 'tool', tool: 'notebook_edit',
      args: { path: '{path}', action: 'replace', index: '{index}', source: '{source}' } },
  ],
};
const code = (src: string, outputs: NbCell['outputs'] = []): NbCell =>
  ({ cell_type: 'code', source: src, outputs, execution_count: null });
const broken = code('print(totl)\n', [{ output_type: 'error', ename: 'NameError', evalue: "name 'totl' is not defined",
                                        traceback: ['\u001b[0;31mNameError\u001b[0m: name \'totl\' is not defined'] }]);
const book = (path: string, cells: NbCell[]): NotebookEvent => ({ path, notebook: { cells }, kernel: { state: 'none' } });

eq('the declared text is shown as it is', notes(panel), ['Cells run in a live kernel that keeps its variables between runs.']);
eq('a declared control is found by its label', toolControl(panel, 'Save cell')?.tool, 'notebook_edit');
eq('an undeclared one is not', toolControl(panel, 'Delete cell'), null);
eq('no declaration, no buttons', toolControl(null, 'Run all'), null);

const v = cellValues('a.ipynb', 1, broken);
eq('Save sends the cell exactly, its index as a number, and the declared action',
   argsFor(toolControl(panel, 'Save cell')!, cellValues('a.ipynb', 1, broken, 'print(total)\n')),
   { path: 'a.ipynb', action: 'replace', index: 1, source: 'print(total)\n' });
eq('Run this cell sends the cell as text, which notebook_execute takes', argsFor(toolControl(panel, 'Run this cell')!, v),
   { path: 'a.ipynb', cells: '1' });
eq('Run all sends the path and the pinned restart', argsFor(toolControl(panel, 'Run all')!, { path: 'a.ipynb' }),
   { path: 'a.ipynb', restart: true });
eq('Interrupt sends its pinned action', argsFor(toolControl(panel, 'Interrupt')!, { path: 'a.ipynb' }),
   { path: 'a.ipynb', action: 'interrupt' });
eq('Open with no notebook sends nothing, which lists them', argsFor(toolControl(panel, 'Open')!, { path: '' }), {});

// Selecting cells (stage 210.4).
let pick = selectCells(null, null, 'a.ipynb', 1, false);
eq('a click selects one cell', pick, { sel: { path: 'a.ipynb', cells: [1] }, anchor: 1 });
pick = selectCells(pick.sel, pick.anchor, 'a.ipynb', 3, true);
eq('shift-click selects the range from the anchor', pick.sel, { path: 'a.ipynb', cells: [1, 2, 3] });
eq('shift-click backwards too', selectCells(pick.sel, pick.anchor, 'a.ipynb', 0, true).sel?.cells, [0, 1]);
eq('a plain click in a range selects that cell alone', selectCells(pick.sel, pick.anchor, 'a.ipynb', 2, false).sel?.cells, [2]);
eq('clicking the selected cell keeps it (a double-click to edit starts with a click)',
   selectCells({ path: 'a.ipynb', cells: [2] }, 2, 'a.ipynb', 2, false), { sel: { path: 'a.ipynb', cells: [2] }, anchor: 2 });
eq('shift-click in another notebook starts there', selectCells(pick.sel, pick.anchor, 'b.ipynb', 4, true).sel,
   { path: 'b.ipynb', cells: [4] });
eq('cells are said from 1', [cellsPhrase([0]), cellsPhrase([1, 2, 3]), cellsPhrase([1, 4])],
   ['cell 1', 'cells 2–4', 'cells 2, 5']);
eq('the chip names the file, the cells, and an error', chipText({ path: 'work/demo.ipynb', cells: [1] }, [code('x'), broken]),
   'demo.ipynb · cell 2 · error');
eq('the placeholder asks why a failed cell failed, and leaves naming the cells to the chip',
   [placeholderFor({ path: 'a.ipynb', cells: [1] }, [code('x'), broken]), placeholderFor({ path: 'a.ipynb', cells: [0] }, [code('x')]),
    placeholderFor({ path: 'a.ipynb', cells: [0, 1] }, [code('x'), broken])],
   ['Why did it fail?', 'Ask about it…', 'Ask about them…']);
eq('the request names where, not what', selectionRequest({ path: 'a.ipynb', cells: [1, 2] }),
   { field: { path: 'a.ipynb', cells: [1, 2] }, hint: 'About cells 2–3 of the notebook a.ipynb, selected in the notebook pane.' });
eq('cells the notebook no longer has leave the selection',
   [keepSelection({ path: 'a.ipynb', cells: [0, 5] }, { 'a.ipynb': book('a.ipynb', [code('x')]) }),
    keepSelection({ path: 'a.ipynb', cells: [5] }, { 'a.ipynb': book('a.ipynb', [code('x')]) }),
    keepSelection({ path: 'z.ipynb', cells: [5] }, {})],
   [{ path: 'a.ipynb', cells: [0] }, null, { path: 'z.ipynb', cells: [5] }]);

let st = applyEvent(EMPTY_STATE, { notebooks: [{ path: 'a.ipynb', where: 'working directory' }] });
eq('a listing fills the picker and opens nothing it has not seen', [st.state.list?.length, st.state.open], [1, null]);
st = applyEvent(st.state, book('a.ipynb', [broken]));
eq('the first view of a notebook opens it, and is fresh', [st.state.open, st.fresh], ['a.ipynb', true]);
st = applyEvent(st.state, book('b.ipynb', [code('1')]));
eq('the agent working on another notebook does not take this one away', [st.state.open, Object.keys(st.state.books)],
   ['a.ipynb', ['a.ipynb', 'b.ipynb']]);
eq('a second view of a notebook is not fresh', applyEvent(st.state, book('a.ipynb', [])).fresh, false);
st = applyEvent({ ...EMPTY_STATE, list: [{ path: 'up.ipynb', where: 'conversation files', file_id: 'file_1' }] },
                book('up.ipynb', []));
eq('an attached notebook once read is listed as in the working directory', st.state.list,
   [{ path: 'up.ipynb', where: 'working directory' }]);
eq('the run lines', [runLine({ ok: true }), runLine({ ok: false, error_cell: 2 }), runLine({ timed_out: true }), runLine(null)],
   [null, 'The run stopped at cell 3 with an error.',
    'The run timed out; the cell was interrupted and the kernel kept its other state.', null]);
eq('a run that failed in a cell says so in words, not [object Object], and ends its sentence',
   describeRun('Run all', { status: 'ran', tool: 'notebook_execute', ok: true, callId: 'c', events: [],
     content: JSON.stringify({ ok: false, error: { cell: 3, ename: 'NameError', evalue: "name 'totl' is not defined" } }) }, 0),
   "Ran `notebook_execute` from the panel button \"Run all\". It failed: cell 4: NameError: name 'totl' is not defined. The agent will see the result in your next message.");

// Stage 212: what the agent's notebook event does to the notebook's tab.
{
  const marks: TabMarks = new Map();
  const ev = (path: string, tool: string) => ({ ...book(path, []), tool });
  eq('a read opens the tab behind', tabMove(ev('a.ipynb', 'notebook_read'), marks), 'behind');
  eq('a second read in the turn leaves it alone', tabMove(ev('a.ipynb', 'notebook_read'), marks), null);
  eq('an edit brings it to the front', tabMove(ev('a.ipynb', 'notebook_edit'), marks), 'front');
  eq('the next run in the same turn does not take the front back', tabMove(ev('a.ipynb', 'notebook_run'), marks), null);
  eq('another notebook executed comes to the front', tabMove(ev('b.ipynb', 'notebook_execute'), marks), 'front');
  eq('a kernel action opens behind', tabMove(ev('c.ipynb', 'notebook_kernel'), marks), 'behind');
  eq('a listing touches no tab', tabMove({ notebooks: [{ path: 'a.ipynb', where: 'working directory' }] }, marks), null);
  eq('nothing to show touches no tab', tabMove({ ...book('', []), tool: 'notebook_edit' }, marks), null);
}

eq('the pane says where the kernel runs, from its state (stage 193.3)',
   [whereLine({ state: 'running', backend: 'hub' })?.startsWith('This kernel runs on JupyterHub'),
    whereLine({ state: 'running', backend: 'docker' })?.includes('no network'),
    whereLine({ state: 'running', backend: 'local-unsafe' })?.includes('not in a sandbox'),
    whereLine({ state: 'none' }), whereLine(undefined)], [true, true, true, null, null]);

eq('the pane leaves out the run note it says itself',
   paneNotes(['the cell was interrupted (KeyboardInterrupt); the kernel kept its other state',
              'this kernel runs on the hub, with its packages and network; a file a cell writes is there']),
   ['the cell was interrupted (KeyboardInterrupt); the kernel kept its other state']);

// The hub browser (stage 193.4).
eq('the breadcrumb starts at home', crumbs('work/data').map((c) => [c.label, c.path]),
   [['Home', ''], ['work', 'work'], ['data', 'work/data']]);
eq('home alone', crumbs(''), [{ label: 'Home', path: '' }]);
eq('sizes read as a person reads them', [sizeText(512), sizeText(2048), sizeText(5 * 1024 * 1024), sizeText(undefined)],
   ['512 B', '2.0 KB', '5.0 MB', '']);
eq('a listing is read, a refusal says why, anything else is not a listing',
   [parseListing(JSON.stringify({ ok: true, path: 'w', entries: [{ name: 'a', path: 'w/a', type: 'file' }] })),
    parseListing(JSON.stringify({ ok: false, error: 'HTTP 404' })), parseListing('nope'), parseListing('{"ok": true}')],
   [{ path: 'w', entries: [{ name: 'a', path: 'w/a', type: 'file' }] }, { error: 'HTTP 404' }, null, null]);
eq('a fetch result is read, and an unreadable one is a failure',
   [parseFetched('{"ok": true, "path": "hub/a.ipynb", "type": "notebook"}').path, parseFetched('<html>').ok],
   ['hub/a.ipynb', false]);
eq('the browser shows only where the hub plugin declares its List button',
   [hubAvailable({ title: 'JupyterHub', slot: 'composer', widget: 'hub-files',
                   controls: [{ type: 'button', label: 'List', action: 'tool', tool: 'hub_files', args: { path: '{path}' } }] } as any),
    hubAvailable(null), hubAvailable(panel)], [true, false, false]);

// It read "hub_files is not available in this conversation (AGENT_PLATFORM_JUPYTER_URL, with _AUTH=jwt or …)" (stage 368).
const refusal = async (status: number, body: object) => {
  (globalThis as any).fetch = async () => ({ ok: false, status, json: async () => body });
  return runPanelTool({ endpoint: 'http://agent.example/agent/chat/stream', apiKey: '' } as any, 'platform_jupyter',
                      { tool: 'hub_files', args: {}, threadId: 't' }).then(() => 'ran', hubProblem);
};
eq('someone without a hub reads that, and any other trouble is told as it is',
   [await refusal(409, { error: 'hub_files is not available in this conversation (…)', reason: 'gate_closed' }),
    await refusal(409, { error: 'the hub plugin is switched off', reason: 'switched_off' }), await refusal(502, {})],
   [NO_HUB, 'the hub plugin is switched off', 'HTTP 502']);

// Writing to the hub (stage 193.6).
eq('names a person can type', [badName(''), badName('a/b'), badName('..'), badName('.secret'), badName(' ok ')],
   ['Type a name.', 'A name has no slashes; open the folder to put it there.', 'That name is taken by the folder itself.',
    'The hub hides names that start with a dot.', null]);
eq('paths join at the home and below', [joinPath('', 'a.ipynb'), joinPath('work', 'a.ipynb')], ['a.ipynb', 'work/a.ipynb']);
eq('a copy from the hub goes back over its original, which asks', savePlan('hub/work/a.ipynb', 'elsewhere'),
   { label: 'Replace on hub', values: { source: 'hub/work/a.ipynb', to: 'work/a.ipynb' }, to: 'work/a.ipynb' });
eq('another notebook goes into the folder on screen', savePlan('analysis.ipynb', 'work').values,
   { source: 'analysis.ipynb', to: 'work/analysis.ipynb' });
eq('a folder has no duplicate or restore point; delete is last',
   [rowActions({ name: 'd', path: 'd', type: 'directory' }).map((a) => a.key),
    rowActions({ name: 'a', path: 'a', type: 'notebook' }).map((a) => a.key)],
   [['open', 'rename', 'delete'], ['open', 'rename', 'duplicate', 'checkpoint', 'restore', 'delete']]);
eq('a row action presses its declared button with the row path',
   [actionControl('delete', { name: 'a', path: 'w/a', type: 'file' }), actionControl('restore', { name: 'a', path: 'w/a', type: 'notebook' })],
   [{ label: 'Delete', values: { path: 'w/a' } }, { label: 'Revert', values: { path: 'w/a' } }]);

// The kernel chip says what the kernel is doing (stage 325): a kernel-only event changes the chip
// and nothing else, and the chip reads busy for a run the pane did not start.
{
  const one: NotebookEvent = { path: 'k.ipynb', notebook: { cells: [{ cell_type: 'code', source: 'x' }] },
                               kernel: { state: 'running', backend: 'hub', activity: 'idle' }, tool: 'notebook_read' };
  const shown = applyEvent(EMPTY_STATE, one).state;
  const busy = applyEvent(shown, { path: 'k.ipynb', kernel: { state: 'running', backend: 'hub', activity: 'busy', cell: 4 } });
  eq('a kernel-only event changes the kernel and keeps the cells',
     [busy.state.books['k.ipynb'].kernel.activity, busy.state.books['k.ipynb'].notebook.cells.length, busy.fresh],
     ['busy', 1, false]);
  eq('a kernel-only event for a notebook not shown adds nothing',
     Object.keys(applyEvent(shown, { path: 'other.ipynb', kernel: { state: 'running' } }).state.books), ['k.ipynb']);
  eq('a kernel-only event moves no tab', tabMove({ path: 'k.ipynb', kernel: { state: 'running' } }, new Map()), null);
  eq('the chip says busy while the agent runs a cell, numbered from 1',
     [kernelChip(busy.state.books['k.ipynb'].kernel, false).label, kernelChip(busy.state.books['k.ipynb'].kernel, false).title.startsWith('Running cell 5.')],
     ['busy', true]);
  eq('the chip is busy for the pane\'s own run, idle when nothing runs',
     [kernelChip({ state: 'running', activity: 'idle' }, true).kind, kernelChip({ state: 'running', activity: 'idle' }, false).label,
      kernelChip({ state: 'running' }, false).label],
     ['busy', 'idle', 'idle']);
  eq('starting, and what the hub says besides busy and idle, are shown as they are',
     [kernelChip({ state: 'starting' }, false).label, kernelChip({ state: 'running', activity: 'restarting' }, false).label],
     ['starting', 'restarting']);
  eq('no kernel says why when a start failed',
     [kernelChip(undefined, false).label, kernelChip({ state: 'none', error: 'every kernel slot is in use' }, false).title],
     ['no kernel', 'No kernel: every kernel slot is in use']);
}

// The cell menu and the add-cell buttons (stage 327).
{
  const full: PanelDecl = { ...panel, controls: [...(panel.controls || []),
    { type: 'button', label: 'Run from here', action: 'tool', tool: 'notebook_execute', args: { path: '{path}', cells: '{index}-{last}' } },
    { type: 'button', label: 'Run up to here', action: 'tool', tool: 'notebook_execute', args: { path: '{path}', cells: '0-{index}' } },
    { type: 'button', label: 'Insert cell', action: 'tool', tool: 'notebook_edit', args: { path: '{path}', action: 'insert', index: '{index}', cell_type: '{cell_type}' } },
    { type: 'button', label: 'Move cell', action: 'tool', tool: 'notebook_edit', args: { path: '{path}', action: 'move', index: '{index}', to: '{to}' } },
    { type: 'button', label: 'Change cell type', action: 'tool', tool: 'notebook_edit', args: { path: '{path}', action: 'replace', index: '{index}', source: '{source}', cell_type: '{cell_type}' } },
    { type: 'button', label: 'Delete cell', action: 'tool', tool: 'notebook_edit', args: { path: '{path}', action: 'delete', index: '{index}' } },
  ] };
  const acts = (rows: ReturnType<typeof cellMenu>) => rows.map((r) => (r === 'sep' ? '-' : r.act));
  const md: NbCell = { cell_type: 'markdown', source: '# Title' };
  eq('a middle code cell offers every row',
     acts(cellMenu(code('x = 1'), 1, 3, full, false, false)),
     ['run', 'runFrom', 'runTo', '-', 'edit', 'codeAbove', 'codeBelow', 'mdAbove', 'mdBelow', '-', 'up', 'down', 'retype', '-',
      'copy', 'select', '-', 'delete']);
  eq('a markdown cell has nothing to run and changes to code',
     cellMenu(md, 0, 3, full, false, false).filter((r) => r !== 'sep' && ['run', 'runFrom', 'runTo', 'retype'].includes(r.act))
       .map((r) => r !== 'sep' && r.label), ['Change to code']);
  eq('the first cell cannot move up, and says why',
     cellMenu(code('x'), 0, 3, full, false, false).filter((r) => r !== 'sep' && (r.act === 'up' || r.act === 'down')).map((r) => r !== 'sep' && (r.disabled ?? null)),
     ['It is the first cell', null]);
  eq('while a cell runs, runs and edits wait; copy and select do not',
     cellMenu(code('x'), 1, 3, full, true, false).filter((r) => r !== 'sep' && !r.disabled).map((r) => r !== 'sep' && r.act),
     ['copy', 'select']);
  eq('a panel that declares only Save offers edit, copy and select',
     acts(cellMenu(code('x'), 1, 3, panel, false, true)), ['run', '-', 'edit', '-', 'copy', 'select']);
  eq('run from here fills the last index',
     argsFor(toolControl(full, CELL_ACT_BUTTON.runFrom!)!, cellActValues('runFrom', 'a.ipynb', 1, 4, code('x'))),
     { path: 'a.ipynb', cells: '1-3' });
  eq('insert below goes after the cell, as code',
     argsFor(toolControl(full, CELL_ACT_BUTTON.codeBelow!)!, cellActValues('codeBelow', 'a.ipynb', 1, 4, code('x'))),
     { path: 'a.ipynb', action: 'insert', index: 2, cell_type: 'code' });
  eq('move up sends the index above as a number',
     argsFor(toolControl(full, CELL_ACT_BUTTON.up!)!, cellActValues('up', 'a.ipynb', 2, 4, code('x'))),
     { path: 'a.ipynb', action: 'move', index: 2, to: 1 });
  eq('changing type keeps the source',
     argsFor(toolControl(full, CELL_ACT_BUTTON.retype!)!, cellActValues('retype', 'a.ipynb', 0, 4, md)),
     { path: 'a.ipynb', action: 'replace', index: 0, source: '# Title', cell_type: 'code' });
}

// The agent's run, cell by cell (stage 328).
{
  const start = applyEvent(EMPTY_STATE, book('r.ipynb', [code('x = 1'), code('print(x)', [{ output_type: 'stream', name: 'stdout', text: ['old\n'] }])])).state;
  const busy = { state: 'running', activity: 'busy', cell: 1 };
  const cleared = applyEvent(start, { path: 'r.ipynb', cell: { index: 1, source: 'print(x)', outputs: [], execution_count: null }, kernel: busy }).state;
  eq('a cell starting clears its old outputs, as Jupyter does', cleared.books['r.ipynb'].notebook.cells[1].outputs, []);
  eq('and the kernel says which cell runs', cleared.books['r.ipynb'].kernel, busy);
  const printing = applyEvent(cleared, { path: 'r.ipynb', cell: { index: 1, source: ['print(x)'], outputs: [{ output_type: 'stream', name: 'stdout', text: ['1\n'] }], execution_count: null } }).state;
  eq('output shows while the cell runs (a list source is the same source)',
     printing.books['r.ipynb'].notebook.cells[1].outputs, [{ output_type: 'stream', name: 'stdout', text: ['1\n'] }]);
  eq('a cell event without a kernel keeps the kernel', printing.books['r.ipynb'].kernel, busy);
  eq('the first cell is untouched', printing.books['r.ipynb'].notebook.cells[0], code('x = 1'));
  const edited = applyEvent(printing, { path: 'r.ipynb', cell: { index: 0, source: 'x = 2', outputs: [{ output_type: 'stream', name: 'stdout', text: ['2\n'] }], execution_count: 3 } }).state;
  eq('a cell whose source on screen differs is left alone', edited.books['r.ipynb'].notebook.cells[0], code('x = 1'));
  const elsewhere = applyEvent(printing, { path: 'other.ipynb', cell: { index: 0, source: 'a', outputs: [], execution_count: null } });
  eq('a notebook the page has not loaded is not added by a cell', Object.keys(elsewhere.state.books), ['r.ipynb']);
  eq('a cell event moves no tab', tabMove({ path: 'r.ipynb', cell: { index: 0, source: 'x = 1', outputs: [], execution_count: null } }, new Map()), null);
  eq('the run\'s whole notebook as it starts brings it forward',
     tabMove({ ...book('r.ipynb', [code('x = 1')]), tool: 'notebook_execute' }, new Map()), 'front');
}

if (failed) { console.error(`${failed} check(s) failed`); process.exit(1); }
console.log('all notebook checks pass');
