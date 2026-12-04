// The notebook panel's rules (model.ts) and drawing helpers (nb.ts, through nb.check.ts).
// Run: npm run check:notebook
import './nb.check';
import type { PanelDecl } from '../../panels';
import { describeRun } from '../../panelRun';
import type { NbCell, NotebookEvent } from './nb';
import { EMPTY_STATE, type TabMarks, applyEvent, tabMove, argsFor, cellValues, errorOf, notes, promptControls, promptFor, runLine,
         toolControl } from './model';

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
    { type: 'text', text: 'Cells run in a live kernel in the sandbox, with no network.' },
    { type: 'input', id: 'path', label: 'Notebook' },
    { type: 'input', id: 'index', label: 'Cell' },
    { type: 'input', id: 'error', label: 'The cell\'s error' },
    { type: 'source', id: 'source', label: 'Cell source', language: 'python' },
    { type: 'button', label: 'Open', action: 'tool', tool: 'notebook_read', args: { path: '{path}' } },
    { type: 'button', label: 'Run this cell', action: 'tool', tool: 'notebook_execute', args: { path: '{path}', cells: '{index}' } },
    { type: 'button', label: 'Run all', action: 'tool', tool: 'notebook_execute', args: { path: '{path}', restart: true } },
    { type: 'button', label: 'Interrupt', action: 'tool', tool: 'notebook_kernel', args: { path: '{path}', action: 'interrupt' } },
    { type: 'button', label: 'Save cell', action: 'tool', tool: 'notebook_edit',
      args: { path: '{path}', action: 'replace', index: '{index}', source: '{source}' } },
    { type: 'button', label: 'Explain', action: 'prompt', template: 'Explain cell {index} of {path}.\n\n```\n{source}\n```' },
    { type: 'button', label: 'Fix', action: 'prompt', template: 'Fix cell {index} of {path}.\n\n```\n{source}\n```\n\n{error}' },
  ],
};
const code = (src: string, outputs: NbCell['outputs'] = []): NbCell =>
  ({ cell_type: 'code', source: src, outputs, execution_count: null });
const broken = code('print(totl)\n', [{ output_type: 'error', ename: 'NameError', evalue: "name 'totl' is not defined",
                                        traceback: ['\u001b[0;31mNameError\u001b[0m: name \'totl\' is not defined'] }]);
const book = (path: string, cells: NbCell[]): NotebookEvent => ({ path, notebook: { cells }, kernel: { state: 'none' } });

eq('the declared text is shown as it is', notes(panel), ['Cells run in a live kernel in the sandbox, with no network.']);
eq('a declared control is found by its label', toolControl(panel, 'Save cell')?.tool, 'notebook_edit');
eq('an undeclared one is not', toolControl(panel, 'Delete cell'), null);
eq('no declaration, no buttons', [toolControl(null, 'Run all'), promptControls(undefined).length], [null, 0]);
eq('the prompt buttons, in order', promptControls(panel).map((p) => p.label), ['Explain', 'Fix']);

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
eq('Fix carries the error, not only the source',
   promptFor(promptControls(panel)[1].template, v),
   "Fix cell 1 of a.ipynb.\n\n```\nprint(totl)\n```\n\nThe error it raised:\n\n```\nNameError: name 'totl' is not defined\nNameError: name 'totl' is not defined\n```");
eq('a cell with no error says so', errorOf(code('x = 1')), 'It raised no error in its last run here.');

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
   [null, 'The run stopped at cell 2 with an error.',
    'The run timed out; the cell was interrupted and the kernel kept its other state.', null]);
eq('a run that failed in a cell says so in words, not [object Object], and ends its sentence',
   describeRun('Run all', { status: 'ran', tool: 'notebook_execute', ok: true, callId: 'c', events: [],
     content: JSON.stringify({ ok: false, error: { cell: 3, ename: 'NameError', evalue: "name 'totl' is not defined" } }) }, 0),
   "Ran `notebook_execute` from the panel button \"Run all\". It failed: cell 3: NameError: name 'totl' is not defined. The agent will see the result in your next message.");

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

if (failed) { console.error(`${failed} check(s) failed`); process.exit(1); }
console.log('all notebook checks pass');
