// Admin mode's run pane, read from what the server recorded (stage 174). Run: npm run check:admin
import { returnAddress, takeReturn } from './github';
import { buildRows, callSummary, parseDiff, resultSummary, runawayText, type AdminEvent } from './timeline';
import { CONTINUABLE, FINAL } from './api';
import { STATE_TEXT } from './preview';

let failed = 0;
const eq = (name: string, got: unknown, want: unknown) => {
  const ok = JSON.stringify(got) === JSON.stringify(want);
  if (!ok) { failed += 1; console.error(`✗ ${name}\n   got  ${JSON.stringify(got)}\n   want ${JSON.stringify(want)}`); }
  else console.log(`✓ ${name}`);
};

const events: AdminEvent[] = [
  { n: 1, t: 1, kind: 'state', state: 'queued' },
  { n: 2, t: 2, kind: 'state', state: 'working' },
  { n: 3, t: 3, kind: 'say', text: 'Reading the manifest first.', calls: [
    { id: 'a', name: 'read_repo_file', args: { path: 'agent_runtime/plugins/manifest.py' } },
    { id: 'b', name: 'search_repo', args: { pattern: 'context_overflow', directory: 'agent_runtime' } }] },
  { n: 4, t: 4, kind: 'result', id: 'a', name: 'read_repo_file', ok: true, result: { ok: true, from: 1, total_lines: 400, text: '1\n2\n3' } },
  { n: 5, t: 5, kind: 'say', text: '', calls: [{ id: 'c', name: 'write_package_file', args: { path: 'p/x.py', content: 'a\nb\n' } }] },
  { n: 6, t: 6, kind: 'result', id: 'c', name: 'write_package_file', ok: false, result: { ok: false, error: 'outside what this change may touch' } },
  { n: 7, t: 7, kind: 'graded', verdict: 'pass', reasons: [] },
];
const rows = buildRows(events);
eq('rows in order, an empty text makes no row', rows.map((r) => r.type), ['state', 'state', 'say', 'tool', 'tool', 'tool', 'graded']);
const tools = rows.filter((r) => r.type === 'tool') as any[];
eq('a result sits on the call it answers', tools.map((r) => [r.name, r.result?.ok ?? null]),
   [['read_repo_file', true], ['search_repo', null], ['write_package_file', false]]);
eq('a call with no result yet is still running', tools[1].result, undefined);

eq('a read names its path', callSummary('read_repo_file', { path: 'a.py' }), 'a.py');
eq('a read from a line says so', callSummary('read_repo_file', { path: 'a.py', start_line: 151 }), 'a.py from line 151');
eq('a search names pattern and directory', callSummary('search_repo', { pattern: 'x', directory: 'docs', glob: '*.md' }), '/x/ in docs (*.md)');
eq('a write counts its lines', callSummary('write_package_file', { path: 'p/x.py', content: 'a\nb\n' }), 'p/x.py (2 lines)');
eq('an entry shows its heading', callSummary('add_architecture_entry', { text: '\n## Stage 9: a word count\n\n**Why.**' }), 'Stage 9: a word count');

eq('a read result is the lines shown', resultSummary('read_repo_file', { ok: true, from: 1, total_lines: 400, text: '1\n2\n3' }), 'lines 1–3 of 400');
eq('a refusal reads as its error', resultSummary('write_package_file', { ok: false, error: 'outside' }), 'outside');
eq('one match is singular', resultSummary('search_repo', { ok: true, count: 1, matches: ['x'] }), '1 match');
eq('the tests read as pytest summed them', resultSummary('run_package_tests', { ok: true, summary: '3 passed in 0.2s' }), '3 passed in 0.2s');

const diff = [
  ' agent_runtime/plugins/packages/wc/__init__.py | 3 +++',
  ' docs/agent-architecture-changes.md            | 1 +',
  ' 2 files changed, 4 insertions(+)',
  '',
  'diff --git a/agent_runtime/plugins/packages/wc/__init__.py b/agent_runtime/plugins/packages/wc/__init__.py',
  'new file mode 100644',
  'index 0000000..1111111',
  '--- /dev/null',
  '+++ b/agent_runtime/plugins/packages/wc/__init__.py',
  '@@ -0,0 +1,3 @@',
  '+def count(text):',
  '+    return len(text.split())',
  '+',
  'diff --git a/docs/agent-architecture-changes.md b/docs/agent-architecture-changes.md',
  'index 2222222..3333333 100644',
  '--- a/docs/agent-architecture-changes.md',
  '+++ b/docs/agent-architecture-changes.md',
  '@@ -1,2 +1,3 @@',
  ' # Changes',
  '-old line',
  '+new line',
  '',
].join('\n');
const files = parseDiff(diff);
eq('one entry per file, the stat dropped', files.map((f) => f.path), ['agent_runtime/plugins/packages/wc/__init__.py', 'docs/agent-architecture-changes.md']);
eq('counts are read from the lines', files.map((f) => [f.added, f.removed, f.isNew]), [[3, 0, true], [1, 1, false]]);
eq('the lines of a hunk, by kind', files[1].lines.map((l) => l.kind), ['hunk', 'ctx', 'del', 'add']);
eq('an added line keeps its own text', files[0].lines[2].text, '    return len(text.split())');
eq('a cut diff keeps its note', parseDiff('diff --git a/x b/x\n@@ -1 +1 @@\n+a\n… (cut at 100,000 of 120,000 characters)\n')[0]?.lines.slice(-1)[0],
   { kind: 'meta', text: '… (cut at 100,000 of 120,000 characters)' });
eq('no diff, no files', parseDiff(''), []);

eq('a follow-up is the admin\'s row, then the change carried',
   buildRows([{ n: 1, t: 1, kind: 'user', text: 'Add halve', round: 2 }, { n: 2, t: 2, kind: 'carried', files: ['a', 'b'] },
              { n: 3, t: 3, kind: 'stop' }, { n: 4, t: 4, kind: 'committed', head: 'abc', branch: 'admin/x', partial: true }])
     .map((r: any) => [r.type, r.text]),
   [['user', 'Add halve'], ['note', 'Carried the change so far into the clone: 2 files'],
    ['note', 'Stop requested'],
    ['note', 'Committed abc on admin/x (what was written before it broke off, not graded)']]);

eq('what a run says of itself is a note (stage 346)',
   buildRows([{ n: 1, t: 1, kind: 'note', because: 'checks', text: '2 checks failed. It goes on by itself (1 of 3).' }, { n: 2, t: 2, kind: 'note' }])
     .map((r: any) => [r.type, r.text]),
   [['note', '2 checks failed. It goes on by itself (1 of 3).']]);
eq('opening a graded run is a note', buildRows([{ n: 1, t: 1, kind: 'promote' }]).map((r: any) => r.type), ['note']);

// Back from connecting a GitHub account (stage 207).
{
  const store = new Map<string, string>();
  let href = 'https://agent.example.org/app/?x=1&code=abc&state=s.sig';
  (globalThis as any).window = {
    get location() { return new URL(href); },
    sessionStorage: { getItem: (k: string) => store.get(k) ?? null, setItem: (k: string, v: string) => store.set(k, v),
      removeItem: (k: string) => store.delete(k) },
    history: { replaceState: (_s: unknown, _t: string, u: string) => { href = u; } },
  };
  eq('a code this browser did not ask for is ignored', takeReturn(), false);
  eq('and left where it was', href.includes('code=abc'), true);
  store.set('iguide.admin.github', '1');
  eq('a code it asked for is taken', takeReturn(), true);
  eq('and removed from the address, the rest kept', href, 'https://agent.example.org/app/?x=1');
  eq('once', takeReturn(), false);
  eq('the return address is the page without its query',
    returnAddress(new URL('https://agent.example.org/app/?x=1#h') as unknown as Location), 'https://agent.example.org/app/');
}

{
  // Stage 305: a reply that ran away is a row of the timeline, and a run that needs input ends and
  // takes a follow-up.
  const first = { n: 1, t: 1, kind: 'runaway', reason: 'repeats', chars: 41234, attempt: 1, temperature: 0 } as AdminEvent;
  const second = { n: 2, t: 2, kind: 'runaway', reason: 'length', chars: 80001, attempt: 2 } as AdminEvent;
  const rows = buildRows([first, second]);
  eq('each runaway is a note', rows.map((r) => r.type).join(','), 'note,note');
  eq('the first says it is asked again', runawayText(first),
    "The model's reply kept repeating itself without calling a tool (41,234 characters): stopped, asking once more at the provider's default temperature");
  eq('the second says the run stops', runawayText(second).endsWith('the run stops for your input'), true);
  eq('needs_input is an ended state', FINAL.has('needs_input'), true);
  eq('that a follow-up continues', CONTINUABLE.has('needs_input'), true);
  eq('and has words on the page', STATE_TEXT.needs_input, 'Needs your input: the engine got stuck');
}

if (failed) { console.error(`${failed} failed`); process.exit(1); }
console.log('all passed');
