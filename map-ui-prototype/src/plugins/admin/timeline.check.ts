// Admin mode's run pane, read from what the server recorded (stage 174). Run: npm run check:admin
import { returnAddress, takeReturn } from './github';
import { buildRows, callSummary, callVerb, captionOf, lastPicture, parseDiff, pictureOf, resultSummary, runawayText, type AdminEvent } from './timeline';
import { FINAL, STOPPABLE, told, type AdminJob, type GateReport, type Person, type Pull, type Said } from './api';
import { byRole, extras, limitFrom, mayOf, nameOf, named, no, rules, yes } from './access';
import { ago, checksOf, conversation, duration, fitsBoth, groupJobs, handOver, handOverCheck, isMoving, layout, limitOf, newest, placesOf, plain, problemOf, sentence, standing, standingOf, tally, titleOf, viewsOf, waitsFor, type Block } from './standing';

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
eq('or the one line there is', resultSummary('read_repo_file', { ok: true, from: 1, total_lines: 1, text: '1  Slope' }), 'line 1 of 1');
eq('a refusal reads as its error', resultSummary('write_package_file', { ok: false, error: 'outside' }), 'outside');
eq('what was attached goes into the change', [callVerb('copy_attached'), callSummary('copy_attached', { name: 'attached/codes.csv', path: 'p/codes.csv' })].join(' '),
   'Put into the change what you attached as codes.csv, at p/codes.csv');
eq('and how much that is', resultSummary('copy_attached', { ok: true, path: 'p/codes.csv', bytes: 1200000 }), '1,200,000 bytes');
{
  const plain = told({ text: 'Go on' });
  eq('a message alone is JSON', [plain.method, plain.body], ['POST', '{"text":"Go on"}']);
  const form = told({ text: 'Read this' }, [new File(['a,b'], 'codes.csv'), new File(['x'], 'soil.pdf')]).body as FormData;
  eq('with files it is a form that names each', [form.get('text'), form.getAll('files').map((f) => (f as File).name)], ['Read this', ['codes.csv', 'soil.pdf']]);
}
eq('a file that is not text says so', parseDiff('diff --git a/p/x.tif b/p/x.tif\nnew file mode 100644\nindex 0..1\nBinary files /dev/null and b/p/x.tif differ\n').map((f) => [f.path, f.isNew, f.lines]),
   [['p/x.tif', true, [{ kind: 'meta', text: 'Not text, so it is not shown here.' }]]]);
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
  eq('and has words on the page', standing('needs_input').words, 'Needs your answer');
}

// --- stage 347: what the page says of a change ---------------------------------------------------
{
  eq('every state the server can leave a change in has words of its own',
    [...FINAL, ...STOPPABLE, 'opening'].filter((s) => standing(s).words === s.replace(/_/g, ' ') || !standing(s).words), []);
  eq('a state is moving or final, never both', [...FINAL].filter(isMoving).concat([...STOPPABLE].filter((s) => !isMoving(s))), []);
  eq('and says what comes next', [...FINAL, ...STOPPABLE, 'opening'].filter((s) => !standing(s).next), []);
  eq('what went wrong is said without the names of the parts', [
    sentence('AdminRunError: the engine changed nothing'), sentence('the engine did not finish: the engine used all 120 of its model calls'),
    sentence("the engine's model kept repeating itself. Its last words: \u201cso\u201d"), sentence('stopped by the admin'), sentence('')],
  ['It changed nothing.', 'It used all 120 of its model calls.', 'The model kept repeating itself. Its last words: \u201cso\u201d', 'Stopped by the admin.', '']);
  eq('and so is what the server refuses', problemOf(new Error('at most 10 files can go along with one message')), 'At most 10 files can go along with one message.');

  const job = (id: string, state: string, updated: number) => ({ id, task: id, state, updated }) as AdminJob;
  eq('the list leads with what moves, then with what waits for the admin, the newest first',
    groupJobs([job('a', 'opened', 9), job('b', 'graded', 3), job('c', 'working', 1), job('d', 'rejected', 7), job('e', 'stopped', 8)])
      .map((g) => [g.group, g.jobs.map((j) => j.id)]),
    [['Working', ['c']], ['For you', ['d', 'b']], ['Earlier', ['a', 'e']]]);
  eq('a change is called by the first line of what was asked', [titleOf({ task: '\n Add x\nmore' }), titleOf(undefined)], ['Add x', 'A change']);
  eq('times', [duration(7), duration(133), duration(1210), duration(7800), ago(100, 130), ago(0, 7300), ago(0, 90000)],
    ['7 s', '2 min 13 s', '20 min', '2 h 10 min', 'just now', '2 h ago', '1 day ago']);
}

{
  // Two rounds: the first fails its checks and goes on by itself, the second passes.
  let n = 0;
  const e = (kind: string, more: object = {}): AdminEvent => ({ n: (n += 1), t: n, kind, ...more }) as AdminEvent;
  const read = (id: string, path: string) => e('say', { text: '', calls: [{ id, name: 'read_repo_file', args: { path } }] });
  const first = [
    e('state', { state: 'queued' }), e('state', { state: 'cloning' }), e('cloned', { base: 'abc' }), e('state', { state: 'working' }),
    read('1', 'a.py'), e('result', { id: '1', ok: true, result: { ok: true } }), read('2', 'b.py'), read('3', 'a.py'),
    e('say', { text: 'Writing it.', calls: [{ id: '4', name: 'write_file', args: { path: 'c.py', content: 'x' } }] }),
    e('result', { id: '4', ok: true, result: { ok: true } }),
    e('say', { text: '', calls: [{ id: '5', name: 'run_tests', args: {} }] }),
    e('say', { text: 'It is done: it doubles.', calls: [] }), e('engine', { ok: true, steps: 5, written: ['c.py'] }),
    e('committed', { head: 'def', branch: 'admin/x' }), e('state', { state: 'grading' }), e('checking', { name: 'base_suite', ok: null }),
  ];
  const now = conversation('Add a doubler', buildRows(first));
  eq('a conversation: asked, worked, said, checked', now.map((b) => b.type), ['you', 'work', 'said', 'checks']);
  eq('a stretch of work in one line', tally((now[1] as Extract<Block, { type: 'work' }>).steps), 'read 2 files, wrote 1 file, ran tests once');
  eq('the engine\'s last words are its report, not a step of its work',
    [(now[2] as any).text, (now[1] as any).steps.filter((s: any) => s.type === 'say').map((s: any) => s.text)], ['It is done: it doubles.', ['Writing it.']]);
  eq('a check that has begun is running', (now[3] as any).parts, [{ name: 'base_suite' }]);
  const atOnce = conversation('', buildRows([e('state', { state: 'grading' }), e('checking', { name: 'frontend' }), e('checking', { name: 'base_suite' }),
    e('checking', { name: 'validators_bench' }), e('checking', { name: 'own_tests' }), e('checking', { name: 'validators_bench', ok: true })]));
  eq('checks at work at the same time are listed in one order, each as it stands', (atOnce[0] as any).parts,
    [{ name: 'base_suite' }, { name: 'own_tests' }, { name: 'validators_bench', ok: true }, { name: 'frontend' }]);

  const later = [...first, e('checking', { name: 'base_suite', ok: true }), e('checking', { name: 'own_tests', ok: null }),
    e('checking', { name: 'own_tests', ok: false }), e('graded', { verdict: 'fail', reasons: ['r'] }),
    e('state', { state: 'queued' }), e('note', { because: 'checks', text: 'One check failed. It goes on by itself (1 of 3).' }), e('state', { state: 'cloning' }),
    e('carried', { files: ['c.py'] }), e('state', { state: 'working' }), read('6', 'c.py'), e('say', { text: 'Fixed.', calls: [] }),
    e('engine', { ok: true }), e('state', { state: 'grading' }), e('graded', { verdict: 'pass', reasons: [] }), e('state', { state: 'graded' })];
  const all = conversation('Add a doubler', buildRows(later));
  eq('a round it went on with by itself says why', all.map((b) => b.type), ['you', 'work', 'said', 'checks', 'note', 'work', 'said', 'checks']);
  eq('each part of a grade ended as it did', (all[3] as any).parts, [{ name: 'base_suite', ok: true }, { name: 'own_tests', ok: false }]);

  const end = (events: AdminEvent[]) => conversation('', buildRows(events)).map((b) => (b.type === 'end' ? `${b.state}: ${b.text}` : b.type));
  eq('checks that were cut say nothing, what cut them does',
    end([e('state', { state: 'grading' }), e('checking', { name: 'base_suite' }), e('state', { state: 'stopped', error: 'stopped by the admin' })]),
    ['stopped: stopped by the admin']);
  eq('a verdict is not said twice', end([e('graded', { verdict: 'fail', reasons: ['r'] }), e('state', { state: 'rejected', error: 'r' })]), ['checks']);
  eq('a round that left a failed change as it was says it did', end([e('state', { state: 'cloning' }), e('state', { state: 'rejected', error: 'r' })]), ['rejected: r']);
  eq('a proposal that GitHub refused is said, though the change still passes',
    end([e('graded', { verdict: 'pass' }), e('promote'), e('state', { state: 'opening' }), e('state', { state: 'graded', error: 'HTTP 422' })]),
    ['checks', 'graded: HTTP 422']);
  eq('one that opened is said', end([e('graded', { verdict: 'pass' }), e('state', { state: 'opening' }), e('state', { state: 'opened', pr_url: 'u' })]), ['checks', 'opened: ']);
}

{
  eq('the gate\'s reasons, for a reader who does not know its parts', [
    plain("the base commit's suite does not pass on this change: 40 passed, 2 failed, 0 errors, 1 skipped (pytest's report)"),
    plain("the change's own tests: 0 passed, 0 failed, 1 errors, 0 skipped (pytest's report)"),
    plain("the base commit's harness check validators_bench does not pass on this change: 3 cases differ"),
    plain('the frontend: tsc fails'),
    plain("outside the core scope: agent_runtime/identity.py: protected (identity), it needs its owner's review"),
  ], ["The agent's own tests: 2 failed, 40 passed", "The change's own tests: 1 failed, 0 passed",
    'The answer checks: they judge the recorded turns differently now', 'The page: tsc fails',
    "It may not change agent_runtime/identity.py: protected (identity), it needs its owner's review"]);

  const report: GateReport = { verdict: 'fail', reasons: ['x'], package: 'doubler', changed: [{ status: 'A', path: 'agent_runtime/plugins/packages/doubler/__init__.py' }],
    doc: { ok: true }, tests: {
      base_suite: { ok: false, passed: 7064, failed: 2, errors: 0, failing: ['t1', 't2'], failures: [{ test: 't1', output: 'boom' }], fail_on_base_too: ['t2'] },
      own_tests: { ok: true, passed: 3, failed: 0, errors: 0 }, own_tests_on_base: { ran: true, fails_without_the_change: false },
      harness: [{ name: 'validators_bench', ok: true, summary: '| the last line of a table | 1 |' }] } };
  eq('the checks a person reads, in the order they ran', checksOf(report).map((c) => [c.title, c.ok, c.says]), [
    ['What it touches', true, '1 file: the plugin doubler'], ['The record of why it was made', true, 'It adds its entry'],
    ["The agent's own tests", false, '2 failed, 7,064 passed. One fails without the change too'],
    ["The change's tests", true, '3 passed. They pass without the change too, so they may not test it'],
    ['The answer checks', true, 'They judge the recorded turns as before']]);
  eq('what it touches, by where the files are', [
    placesOf(['docs/a.md', 'AGENTS.md', 'rag_pipeline/tests/test_x.py', 'agent_runtime/plugins/packages/doubler/__init__.py', 'tests/test_y.py',
      'api/server.py', 'map-ui-prototype/src/App.tsx', 'map-ui-prototype/src/x.check.ts', 'skills/s/SKILL.md', 'agent_runtime/plugins/host.py']),
    placesOf(['docs/a.md', 'docs/b.md']), placesOf([])],
  ["10 files: the agent's own code (2), this page (1), the plugin doubler (1), skills (1), tests (3), documents (2)", '2 files: documents', '0 files']);
  eq('what a request cannot ask for here', [limitOf(undefined), limitOf({ scope: 'core', page: true }), limitOf({ scope: 'core', page: false }),
    limitOf({ scope: 'plugin', page: true })], ['', '', 'On this server a change cannot touch this page.',
    'On this server a change adds or changes one plugin, and nothing else.']);
  eq('a failed check keeps what it printed, and names the rest', checksOf(report)[2].detail, 't1\nboom\n\nt2');
  const outside = checksOf({ verdict: 'fail', reasons: ['outside the plugin scope: api/x.py', 'no entry'], changed: [], doc: { ok: false, reason: 'no entry' }, tests: { skipped: 's' } });
  eq('a change that broke a rule ran no tests', outside.map((c) => [c.ok, c.says]), [[false, 'It may not change api/x.py'], [false, 'No entry'],
    [null, 'Not run: the change has to keep the rules above first'], [null, 'Not run: the change has to keep the rules above first']]);
  const page = checksOf({ reasons: [], tests: {}, frontend: { ok: false, tsc: { ok: true }, base_checks: [{ name: 'check:tabs', ok: false, tail: 'no' }] } }).pop();
  eq('the page\'s checks are one row', [page?.says, page?.detail], ['check:tabs failed', 'check:tabs\nno']);
  const itself = (seen: object | null) => {
    const row = checksOf({ reasons: [], tests: {}, frontend: { ok: !seen || (seen as { ok: boolean }).ok, tsc: { ok: true },
      base_checks: [{ name: 'check:tabs', ok: true }, { name: 'check:map', ok: true }], page: seen as any } }).pop();
    return [row?.ok, row?.says, row?.detail];
  };
  eq('what is said of the page is what was done with it', [itself(null), itself({ ok: true, opened: false, wrong: {} }), itself({ ok: true, opened: true, wrong: {} })],
    [[true, '2 checks pass', null], [true, 'It builds, and 2 checks pass', null], [true, 'It builds and opens, and 2 checks pass', null]]);
  eq('a page that breaks says how', itself({ ok: false, opened: true, wrong: { 'TypeError: x is not a function (in Panel)': '' } }),
    [false, 'TypeError: x is not a function (in Panel)', null]);
  eq('and one that does not build, what was said of it', itself({ ok: false, opened: false, wrong: { 'it does not build': 'src/App.tsx (1:1): no' } }),
    [false, 'It does not build', 'src/App.tsx (1:1): no']);
}

{
  const passed = { report: { verdict: 'pass' } } as AdminJob;
  eq('a view is there once it has something to show', [viewsOf(undefined, 'working', 0), viewsOf(undefined, 'grading', 2), viewsOf(passed, 'graded', 2)],
    [[], ['files', 'checks', 'try'], ['files', 'checks', 'try', 'propose']]);
  const at = (state: string, width: number, picked: Parameters<typeof layout>[3] = null, views = viewsOf(passed, state, 2)) => layout(state, views, width, picked);
  eq('with nothing to show yet, the conversation alone', at('working', 2000, null, []), { left: null, talk: true });
  eq('a change opens on what is next: try it, see what failed, propose it', [at('graded', 1400), at('rejected', 1400), at('opening', 1400), at('opened', 1400)],
    [{ left: 'try', talk: true }, { left: 'checks', talk: true }, { left: 'propose', talk: true }, { left: 'files', talk: true }]);
  const there = { ...passed, pr_url: 'u' };
  eq('a proposed change opens on its pull request, which stays through the rounds after it',
    [at('opened', 1400, null, viewsOf(there, 'opened', 2)).left, viewsOf(there, 'working', 2), viewsOf(there, 'rejected', 2)],
    ['propose', ['files', 'checks', 'try', 'propose'], ['files', 'checks', 'try', 'propose']]);
  eq('asked for more, it stays on what the admin was looking at until there is something newer',
    [layout('working', viewsOf(passed, 'working', 2), 1400, null, 'try'), layout('grading', viewsOf(passed, 'grading', 2), 1400, null, 'try')],
    [{ left: 'try', talk: true }, { left: 'checks', talk: true }]);
  eq('while it is checked, the checks are beside the conversation', at('grading', 1100), { left: 'checks', talk: true });
  eq('a try is a whole page and needs more room beside the conversation', [fitsBoth(1100, 'try'), fitsBoth(1100, 'files')], [false, true]);
  eq('where both do not fit it is the conversation, until the admin picks a view', [at('graded', 1100), at('graded', 1100, 'try'), at('grading', 390), at('graded', 390, 'files'), at('graded', 390, 'talk')],
    [{ left: null, talk: true }, { left: 'try', talk: false }, { left: null, talk: true }, { left: 'files', talk: false }, { left: null, talk: true }]);
  eq('the admin\'s own choice holds while it can be shown', [at('graded', 1100, 'files'), at('working', 1100, 'propose')], [{ left: 'files', talk: true }, { left: 'files', talk: true }]);
}

{
  eq('a call reads as what is being done, and as what was done', [callVerb('read_repo_file', true), callVerb('edit_file'), callVerb('some_new_tool')], ['Reading', 'Edited', 'some new tool']);
  eq('the core tools read like the package ones', [callSummary('write_file', { path: 'a.py', content: 'x\n' }), callSummary('run_tests', {}),
    resultSummary('run_tests', { ok: false, summary: '1 failed' }), resultSummary('check_change', { ok: false, reasons: ['no entry'] }), resultSummary('check_change', { ok: true })],
  ['a.py (1 line)', 'the tests near the change', '1 failed', 'no entry', 'in order']);
  const asked = { message: 'double 21' };
  eq('a try reads as what was asked of it and what it used', [callVerb('try_change', true), callSummary('try_change', asked),
    resultSummary('try_change', { ok: true, calls: [{ tool: 'double' }, { tool: 'double' }] }), resultSummary('try_change', { ok: true, calls: [] }),
    resultSummary('try_change', { ok: false, error: 'the changed agent did not start' })],
  ['Trying', '\u201cdouble 21\u201d', 'used double', 'used no tool', 'the changed agent did not start']);
  const steps = [{ click: 'Tools' }, { type: 'Urbana', into: 'Search' }, { wait_for: 'Found' }];
  eq('an opened page reads as what was done on it', [callVerb('open_page', true), callSummary('open_page', { steps, part: '.adm-head', phone: true }), callSummary('open_page', {})],
    ['Opening the page', 'click \u201cTools\u201d, type \u201cUrbana\u201d into \u201cSearch\u201d, wait for \u201cFound\u201d, read \u201c.adm-head\u201d, at a phone\u2019s width', '']);
  eq('and what it showed', [resultSummary('open_page', { ok: true, shows: '- button' }), resultSummary('open_page', { ok: true, cut_off_at_an_edge: ['Admin'] }),
    resultSummary('open_page', { ok: false, error: 'the page broke: TypeError: x' })], ['no errors', 'cut off at an edge: Admin', 'the page broke: TypeError: x']);
  const looks = buildRows([{ n: 1, t: 1, kind: 'say', calls: [{ id: 'a', name: 'open_page' }, { id: 'b', name: 'open_page' }, { id: 'c', name: 'try_change' }] },
    { n: 2, t: 2, kind: 'result', id: 'a', ok: true, result: { ok: true, picture: '3.png' } }, { n: 3, t: 3, kind: 'result', id: 'c', ok: true, result: { picture: 'x' } }]);
  eq('a look that kept a picture names it', looks.map(pictureOf), ['3.png', '', '']);
  const broke = buildRows([{ n: 1, t: 1, kind: 'say', calls: [{ id: 'a', name: 'open_page' }, { id: 'b', name: 'open_page' }] },
    { n: 2, t: 2, kind: 'result', id: 'a', ok: true, result: { ok: true, picture: '3.png' } }, { n: 3, t: 3, kind: 'result', id: 'b', ok: false, result: { ok: false, error: 'the page broke' } }]);
  eq('the picture shown is the last look\'s, and none when that showed nothing', [lastPicture(looks), lastPicture(broke), lastPicture([])], ['3.png', '', '']);
  eq('a stretch of work says how often the page was opened', tally(looks), 'tried it once, opened the page twice');
}

// --- stage 348: the admin while it works, and the engine's question ------------------------------
{
  let n = 0;
  const e = (kind: string, more: object = {}): AdminEvent => ({ n: (n += 1), t: n, kind, ...more }) as AdminEvent;
  const call = (id: string, name: string) => e('say', { text: '', calls: [{ id, name, args: { path: id } }] });
  const seen = (events: AdminEvent[]) => conversation('Add it', buildRows(events)).slice(1)
    .map((b) => (b.type === 'you' ? `${b.unread ? 'unread' : 'read'}: ${b.text}` : b.type === 'end' || b.type === 'note' ? `${b.type}: ${b.text}` : b.type));
  const work = [e('state', { state: 'working' }), call('1', 'read_repo_file'), e('user', { text: 'Also halve', index: 1, round: 1 })];
  eq('what is said while it works stands at the end until the engine reads it', seen([...work, call('2', 'read_repo_file')]), ['work', 'unread: Also halve']);
  const heard = [...work, e('heard', { messages: 1 }), e('result', { id: '1', ok: true }), call('2', 'read_repo_file')];
  eq('and then where it read it', seen(heard), ['work', 'read: Also halve', 'work']);
  const stopped = [...work, e('stop'), e('state', { state: 'stopped', error: 'stopped by the admin' })];
  eq('a run that ends first leaves it unread', seen(stopped), ['work', 'unread: Also halve', 'end: stopped by the admin']);
  eq('until the run goes on', seen([...stopped, e('user', { text: 'Go on', round: 2 }), e('state', { state: 'queued' }), e('heard', { messages: 2 }), call('3', 'read_repo_file')]),
    ['work', 'read: Also halve', 'end: stopped by the admin', 'read: Go on', 'work']);
  const cut = [e('state', { state: 'grading' }), e('checking', { name: 'base_suite' }), e('user', { text: 'Not that', index: 1, round: 1 })];
  eq('said during the checks, the checks still show until they end', seen(cut), ['checks', 'unread: Not that']);
  eq('and are still where the run stands', newest(conversation('', buildRows(cut)))?.type, 'checks');
  eq('and then the run says that it goes back to work', seen([...cut, e('note', { because: 'said', text: 'The checks were stopped.' }), e('state', { state: 'cloning' }), e('heard', { messages: 1 })]),
    ['read: Not that', 'note: The checks were stopped.']);

  const ends = (events: AdminEvent[]) => conversation('', buildRows(events)).filter((b) => b.type === 'end').map((b: any) => [b.text, b.options]);
  const asks = [e('question', { question: 'Halve too?', options: ['Yes', 'No'] }), e('engine', { ok: false }), e('state', { state: 'needs_input', error: 'Halve too?' })];
  eq('a question ends the round with its answers to choose from', ends(asks), [['Halve too?', ['Yes', 'No']]]);
  eq('which are of that question alone', ends([...asks, e('user', { text: 'No' }), e('state', { state: 'queued' }), e('state', { state: 'needs_input', error: 'It wrote nothing' })]).pop(),
    ['It wrote nothing', undefined]);
  eq('a stretch of work says how often it was tried', tally(buildRows([call('a', 'write_file'), call('b', 'try_change'), call('c', 'try_change')])), 'wrote 1 file, tried it twice');
}

// --- stage 408: what the admin is shown of the page ---------------------------------------------
{
  let n = 0;
  const e = (kind: string, more: object = {}): AdminEvent => ({ n: (n += 1), t: n, kind, ...more }) as AdminEvent;
  const view = { picture: '4.png', before: '3.png', steps: [{ click: 'Tools' }], part: '', phone: true };
  eq('a picture says what it is of', [captionOf(view), captionOf({ picture: '1.png' }), captionOf({ ...view, shows: 'The ring' })],
    ['Click \u201cTools\u201d, at a phone\u2019s width', 'The page', 'The ring']);
  const reported = [e('state', { state: 'working' }), e('say', { text: 'It has a ring now.' }), e('shown', { pictures: [view] }), e('engine', { ok: true }), e('state', { state: 'grading' })];
  eq('the page before and after stands under the report', conversation('', buildRows(reported)).map((b) => (b.type === 'shown' ? b.pictures : b.type)),
    ['said', [view], 'checks']);
  const pictures = [{ picture: '1.png', shows: 'The ring' }];
  const asks = (more: object) => [e('question', { question: 'Which?', ...more }), e('engine', { ok: false }), e('state', { state: 'needs_input', error: 'Which?' })];
  const ends = (events: AdminEvent[]) => conversation('', buildRows(events)).filter((b) => b.type === 'end').map((b: any) => [b.options, b.pictures]);
  eq('a question has its pictures, and the one after it has its own', ends([...asks({ options: ['This'], pictures }), e('user', { text: 'This' }), ...asks({ options: [] })]),
    [[['This'], pictures], [undefined, undefined]]);
  eq('a look at a picture reads as what was asked of it', [callVerb('look_at', true), callSummary('look_at', { pictures: ['attached/sketch.png', '4.png'], question: 'What differs?' }),
    resultSummary('look_at', { ok: true, looks: 'x' }), resultSummary('look_at', { ok: false, error: 'it did not answer' })],
  ['Looking at', 'sketch.png, 4.png: What differs?', '', 'it did not answer']);
  eq('and is counted', tally(buildRows([e('say', { text: '', calls: [{ id: 'l', name: 'look_at', args: {} }] })])), 'looked at pictures once');
}

// --- stage 357: a change goes on after its pull request is open -----------------------------------
{
  const said = (more: Partial<Said>): Said => ({ url: 'u', who: 'ada', at: 1, text: 'Name it', verdict: '', where: '', new: true, ...more });
  const pull = (more: Partial<Pull>): Pull => ({ number: 9, url: 'u', state: 'open', into: 'dev', conflicts: false, pushed: false, checks: [], said: [], ...more });
  const checks = (...states: ('passed' | 'failed' | 'running')[]) => states.map((state, id) => ({ id, name: state, url: '', state }));
  eq('what a proposed change waits for from the admin, the most pressing first', [
    waitsFor(undefined), waitsFor(pull({ said: null, checks: null })),
    waitsFor(pull({ said: [said({}), said({ new: false }), said({ verdict: 'approves it' })], checks: checks('passed', 'running') })),
    waitsFor(pull({ said: [said({}), said({ verdict: 'asks for changes' })], checks: checks('failed', 'passed'), conflicts: true, pushed: true })),
    waitsFor(pull({ state: 'merged', said: [said({})] }))],
  [[], [], ['1 comment'], ['2 comments', '1 check failed on GitHub', 'it conflicts with dev', 'somebody pushed to it'], []]);

  const at = (state: string, more?: Partial<Pull>) => { const s = standingOf(state, true, more && pull(more)); return [s.words, s.tone, s.next]; };
  eq('where it stands is what GitHub has and what the server has of it', [
    at('opened')[0], at('opened', {})[1], at('opened', { said: [said({})] }), at('opened', { conflicts: true, pushed: true })[2],
    at('opened', { state: 'merged' }), at('opened', { state: 'closed' })[0], at('graded')[2], at('opening')[0], at('working', { said: [said({})] })[0],
    standingOf('graded', false).next],
  ['Proposed', 'good', ['Proposed: 1 comment', 'ask', 'Say what to do about it.'], 'And somebody pushed to it. Say what to do about it.',
    ['Merged', 'good', 'It is part of dev. The agent in use has it after the next deployment.'], 'Closed on GitHub', 'Try it, then update the pull request.',
    'Being updated', 'Being written', 'Try it, then open the pull request.']);
  const jobs = ['a', 'b'].map((id, i) => ({ id, task: id, state: 'opened', pr_url: 'u', updated: i })) as AdminJob[];
  eq('one that waits for the admin is with the others that do', groupJobs(jobs, { a: { pull: pull({ said: [said({})] }) } }).map((g) => [g.group, g.jobs.map((j) => j.id)]),
    [['For you', ['a']], ['Earlier', ['b']]]);
  eq('what others said becomes the admin\'s own words, and says whose they were', handOver([said({ where: 'a.py:2', text: 'Name it\nplease' }), said({ who: 'bo' })]),
    'Take care of what ada says on a.py:2:\n> Name it\n> please\n\nTake care of what bo says:\n> Name it');
  eq('and so does what a failed check printed', [handOverCheck('tests', '1 failed\nexit code 1'), handOverCheck('tests', '')],
    ['Take care of the check "tests", which failed on GitHub:\n> 1 failed\n> exit code 1', 'Take care of the check "tests", which failed on GitHub. What it printed could not be read.']);

  let n = 0;
  const e = (kind: string, more: object = {}): AdminEvent => ({ n: (n += 1), t: n, kind, ...more }) as AdminEvent;
  const states = (...names: string[]) => names.map((state) => e('state', { state, ...(state === 'opened' ? { pr_url: 'u' } : {}) }));
  const ends = (events: AdminEvent[]) => conversation('', buildRows(events)).flatMap((b) => (b.type === 'end' ? [`${b.state}${b.again ? ' again' : ''}`] : []));
  const first = [...states('queued', 'graded', 'opening', 'opened'), e('user', { text: 'Why?', round: 2 })];
  eq('it was proposed once, a question leaves it so, and then it is updated',
    ends([...first, ...states('queued', 'working', 'grading', 'opened'), e('user', { text: 'Name it', round: 3 }), ...states('queued', 'graded', 'opening', 'opened')]),
    ['opened', 'opened again']);
}

// Who may use the agent, and what they may do in it (stage 365).
{
  const roles = { use: 'contributor', create: 'admin', share: 'nobody', moderate: 'content moderator' };
  const ada: Person = { id: 'http://cilogon.org/serverE/users/7', note: '', rights: [], asked: { right: 'use', note: 'Ada, hydrology', at: 1, role: 8, roleName: 'Trusted user' } };
  const bo: Person = { id: 'http://cilogon.org/serverE/users/8', note: 'Bo', rights: ['use', 'share', 'moderate'], asked: null };
  eq('who has a right by their role', ['nobody', 'everyone', 'super admin', 'admin', 'trusted user plus', 'role 6'].map(byRole),
    ['nobody: it is off here', 'everyone signed in', 'super admins', 'admins and above', 'trusted users plus and above', 'role 6 and above']);
  eq('the rules are told for all four', rules(roles).map((r) => r.who), ['contributors and above', 'admins and above', 'nobody: it is off here', 'content moderators and above']);
  eq('a person is named only for what that changes', [extras(roles), extras({ ...roles, create: 'everyone', share: 'contributor' })].map((all) => all.map((e) => e.right)),
    [['create', 'moderate'], ['share', 'moderate']]);
  eq('a person goes by their note, then what they wrote, then their account', [nameOf(bo), nameOf(ada), nameOf({ ...bo, note: '' })], ['Bo', 'Ada, hydrology', 'serverE/users/8']);
  eq('what a person may', [mayOf(bo), mayOf({ ...bo, rights: ['use'] })], ['shares them · reviews what others share', 'uses the agent']);
  eq('yes gives what was asked, under the name they gave', yes(ada), { id: ada.id, rights: ['use'], note: 'Ada, hydrology' });
  eq('no leaves them what they had, which is nothing', no(ada), { id: ada.id, rights: [], note: '' });
  const more: Person = { ...bo, rights: ['use'], asked: { right: 'create', note: 'for my class', at: 2, role: 4 } };
  eq('and to someone let in already, no takes nothing and yes adds', [no(more), yes(more)],
    [{ id: bo.id, rights: ['use'], note: 'Bo' }, { id: bo.id, rights: ['use', 'create'], note: 'Bo' }]);
  eq('a right that is off now stays with who has it', named(' x ', ' Bo ', ['moderate'], bo.rights, ['create', 'moderate']), { id: 'x', note: 'Bo', rights: ['use', 'moderate', 'share'] });
  eq('and one taken away goes', named('x', '', [], ['use', 'create'], ['create', 'moderate']).rights, ['use']);
  eq('a limit as typed', ['', ' 5 ', '0', 'Unlimited', 'five', '-1', 'Infinity'].map((typed) => String(limitFrom(typed))),
     ['null', '5', '0', 'unlimited', 'undefined', 'undefined', 'undefined']);
}

if (failed) { console.error(`${failed} failed`); process.exit(1); }
console.log('all passed');
