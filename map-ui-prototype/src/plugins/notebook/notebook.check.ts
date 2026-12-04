// The notebook panel's state and buttons (model.ts; stage NB1). Run: npm run check:notebook
import type { PanelDecl } from '../../panels';
import { describeRun } from '../../panelRun';
import { EMPTY_STATE, applyEvent, argsFor, cellValues, notes, outputsText, promptControls, promptFor, runLine, toolControl,
         type NbCell } from './model';

let failed = 0;
const eq = (name: string, got: unknown, want: unknown) => {
  const ok = JSON.stringify(got) === JSON.stringify(want);
  if (!ok) { failed += 1; console.error(`✗ ${name}\n   got  ${JSON.stringify(got)}\n   want ${JSON.stringify(want)}`); }
  else console.log(`✓ ${name}`);
};

// The backend's declaration, as /agent/plugins serves it (its shape is held by
// rag_pipeline/tests/plugin_packages/notebook/test_notebook_panel.py).
const panel: PanelDecl = {
  title: 'Notebook', slot: 'composer', widget: 'notebook', controls: [
    { type: 'text', text: 'Each run restarts from the top in a fresh sandbox with no network.' },
    { type: 'input', id: 'path', label: 'Notebook' },
    { type: 'input', id: 'index', label: 'Cell' },
    { type: 'input', id: 'upto', label: 'Run up to cell' },
    { type: 'source', id: 'source', label: 'Cell source', language: 'python' },
    { type: 'button', label: 'Open', action: 'tool', tool: 'notebook_read', args: { path: '{path}' } },
    { type: 'button', label: 'Run all', action: 'tool', tool: 'notebook_run', args: { path: '{path}' } },
    { type: 'button', label: 'Run up to here', action: 'tool', tool: 'notebook_run', args: { path: '{path}', upto: '{upto}' } },
    { type: 'button', label: 'Save cell', action: 'tool', tool: 'notebook_edit',
      args: { path: '{path}', action: 'replace', index: '{index}', source: '{source}' } },
    { type: 'button', label: 'Explain', action: 'prompt', template: 'Explain cell {index} of the notebook {path}.\n\n```\n{source}\n```' },
    { type: 'button', label: 'Fix', action: 'prompt', template: 'Fix cell {index} of {path}.\n\n```\n{source}\n```' },
  ],
};

const cells: NbCell[] = [
  { index: 0, type: 'markdown', source: '# T' },
  { index: 1, type: 'code', source: '    x = 1\nprint(x)\n', execution_count: 1,
    outputs: [{ type: 'stdout', text: '1\n' }] },
];

// Buttons come from the declaration only.
eq('the honesty note is the declared text', notes(panel), ['Each run restarts from the top in a fresh sandbox with no network.']);
eq('a declared control is found by its label', toolControl(panel, 'Save cell')?.tool, 'notebook_edit');
eq('an undeclared one is not', toolControl(panel, 'Delete cell'), null);
eq('no declaration, no buttons', [toolControl(null, 'Run all'), promptControls(undefined).length], [null, 0]);
eq('the prompt buttons, in order', promptControls(panel).map((p) => p.label), ['Explain', 'Fix']);

const values = cellValues('a.ipynb', cells[1]);
eq('Save sends the cell exactly, its index as a number, and the declared action',
   argsFor(toolControl(panel, 'Save cell')!, { ...values, source: '    x = 2\nprint(x)\n' }),
   { path: 'a.ipynb', action: 'replace', index: 1, source: '    x = 2\nprint(x)\n' });
eq('Run up to here sends the cell as upto', argsFor(toolControl(panel, 'Run up to here')!, values), { path: 'a.ipynb', upto: 1 });
eq('Run all sends the path alone', argsFor(toolControl(panel, 'Run all')!, { path: 'a.ipynb' }), { path: 'a.ipynb' });
eq('Open with no notebook sends nothing, which lists them', argsFor(toolControl(panel, 'Open')!, { path: '' }), {});
eq('a draft is what a button sends', cellValues('a.ipynb', cells[1], 'y = 2').source, 'y = 2');
eq('Fix carries the cell index and source',
   promptFor(promptControls(panel)[1].template, values), 'Fix cell 1 of a.ipynb.\n\n```\nx = 1\nprint(x)\n```');

// Events.
let s = applyEvent(EMPTY_STATE, { notebooks: [{ path: 'a.ipynb', where: 'working directory' }] }, 1);
eq('one notebook listed opens it', s.path, 'a.ipynb');
s = applyEvent(s, { path: 'a.ipynb', cells, by: 'notebook_read' }, 2);
eq('a notebook event shows its cells', [s.cells?.length, s.updated], [2, { by: 'notebook_read', at: 2 }]);
s = { ...s, drafts: { 1: 'x = 99' } };
s = applyEvent(s, { path: 'b.ipynb', cells: [], by: 'notebook_edit' }, 3);
eq('the agent working on another notebook does not take this one away',
   [s.path, s.cells?.length, s.drafts, s.list?.map((n) => n.path)], ['a.ipynb', 2, { 1: 'x = 99' }, ['a.ipynb', 'b.ipynb']]);
s = applyEvent(s, { path: 'a.ipynb', cells: [cells[0], { ...cells[1], source: 'x = 99' }], by: 'notebook_edit' }, 4);
eq('a saved draft goes', s.drafts, {});
s = { ...s, drafts: { 1: 'unsaved' } };
s = applyEvent(s, { path: 'a.ipynb', cells: [cells[0]], by: 'notebook_edit' }, 5);
eq('a changed cell count drops the drafts, which no longer line up', s.drafts, {});
s = applyEvent(s, { path: 'a.ipynb', cells, by: 'notebook_run', run: { ok: false, error_cell: 1 } }, 6);
eq('a run says where it stopped', runLine(s.run), 'The run stopped at cell 1 with an error.');
s = applyEvent(s, { path: 'a.ipynb', cells, by: 'notebook_edit' }, 7);
eq('an edit clears the last run, whose outputs it cleared', s.run, null);
s = applyEvent(s, { path: 'a.ipynb', by: 'notebook_read', cells: [cells[0], { ...cells[1], outputs: [{ type: 'error', ename: 'E', evalue: 'v' }] }] }, 8);
eq('a read says what the saved file holds', runLine(s.run), 'The run stopped at cell 1 with an error.');
s = applyEvent(s, { path: 'a.ipynb', cells, by: 'notebook_read' }, 9);
eq('and a file with no error says nothing', s.run, null);
eq('the run lines', [runLine({ ok: true, upto: null }), runLine({ ok: true, upto: 3 }), runLine({ timed_out: true })],
   ['Ran every code cell from the top.', 'Ran from the top up to cell 3.', 'The run timed out; the cells before it kept their outputs.']);
eq('outputs as text, for comparing with the file',
   outputsText({ index: 0, type: 'code', source: '', outputs: [{ type: 'stdout', text: 'a' }, { type: 'error', ename: 'E', evalue: 'v' }, { type: 'display_data', png: 'AA' }] }),
   ['a', 'E: v', '[image/png]']);

s = applyEvent({ ...EMPTY_STATE, list: [{ path: 'up.ipynb', where: 'conversation files', file_id: 'file_1' }] },
               { path: 'up.ipynb', cells, by: 'notebook_read' }, 10);
eq('an attached notebook once read is listed as in the working directory', s.list, [{ path: 'up.ipynb', where: 'working directory' }]);
eq('a run that failed in a cell says so in words, not [object Object]',
   describeRun('Run all', { status: 'ran', tool: 'notebook_run', ok: true, callId: 'c', events: [],
     content: JSON.stringify({ ok: false, error: { cell: 3, ename: 'NameError', evalue: "name 'totl' is not defined" } }) }, 0),
   "Ran `notebook_run` from the panel button \"Run all\". It failed: cell 3: NameError: name 'totl' is not defined. The agent will see the result in your next message.");

if (failed) { console.error(`${failed} check(s) failed`); process.exit(1); }
console.log('all notebook checks pass');
