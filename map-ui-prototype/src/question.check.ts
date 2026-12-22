// The `question` event, as the UI reads it. Run: npm run check:question
import { describeCall, parseQuestion, plainText, wholeCall } from './question';

let failed = 0;
const eq = (name: string, got: unknown, want: unknown) => {
  const ok = JSON.stringify(got) === JSON.stringify(want);
  if (!ok) { failed += 1; console.error(`✗ ${name}\n   got  ${JSON.stringify(got)}\n   want ${JSON.stringify(want)}`); }
  else console.log(`✓ ${name}`);
};

eq('a question with options',
  parseQuestion({ kind: 'ask_user', question: 'Which Springfield?', options: [{ label: 'Illinois' }, { label: 'Missouri' }], sequence: 7 }),
  { kind: 'ask_user', question: 'Which Springfield?', options: [{ label: 'Illinois' }, { label: 'Missouri' }] });
eq('wrapped in an agent_trace detail',
  parseQuestion({ agent: 'analyze', detail: { question: 'Which year?', options: [] } }),
  { kind: 'ask_user', question: 'Which year?', options: [] });
eq('options as plain strings, blanks and repeats dropped, at most four',
  parseQuestion({ question: 'Pick', options: ['a', ' ', 'a', 'b', 'c', 'd', 'e'] })?.options.map((o) => o.label),
  ['a', 'b', 'c', 'd']);
eq('an option keeps its description',
  parseQuestion({ question: 'Pick', options: [{ label: 'IDW', description: 'fast' }] })?.options,
  [{ label: 'IDW', description: 'fast' }]);
eq('an approval carries the waiting call',
  parseQuestion({ kind: 'approval', question: 'Run it?', options: [{ label: 'Approve' }, { label: 'Decline' }],
                  call: { name: 'embed_zones', args: { file_id: 'file_1' } } }),
  { kind: 'approval', question: 'Run it?', options: [{ label: 'Approve' }, { label: 'Decline' }],
    call: { name: 'embed_zones', args: { file_id: 'file_1' } } });
eq('an unknown kind is a plain question', parseQuestion({ kind: 'other', question: 'Q?' })?.kind, 'ask_user');
eq('no question text is no question', parseQuestion({ options: ['a'] }), null);
eq('an empty question is no question', parseQuestion({ question: '   ' }), null);
eq('garbage is no question', [parseQuestion(null), parseQuestion('x'), parseQuestion(3)], [null, null, null]);
eq('the waiting call in one line', describeCall({ name: 'embed_zones', args: { file_id: 'file_1', max_tiles: 40 } }),
  'embed_zones(file_id: "file_1", max_tiles: 40)');
eq('a long call is cut', describeCall({ name: 't', args: { x: 'y'.repeat(300) } }, 40).length, 40);

// What the user approves is what they read (stage 363).
eq('a call the line shows whole has nothing more to open', wholeCall({ name: 't', args: { x: 1 } }), null);
const code = `${'print(1)\n'.repeat(60)}rm("x")`;
eq('a cut call opens to every argument, whole', wholeCall({ name: 'hub_run_code', args: { code, limits: { seconds: 5 } } }),
  [{ name: 'code', value: code }, { name: 'limits', value: '{\n  "seconds": 5\n}' }]);
eq('characters that do not show, or reorder the line, are written out',
  [describeCall({ name: 't', args: { x: 'a\u202eb\u200bc' } }), wholeCall({ name: 't', args: { x: `${'y'.repeat(300)}\u202e\r\n\t.` } })![0].value.slice(300)],
  ['t(x: "a\\u202eb\\u200bc")', '\\u202e\\u000d\n\t.']);
eq('a question as plain text for the browser\'s dialog',
  plainText('Run `a b` in `x`?\n\n````sh\nls\n```\n````\n\nIt can change files.'),
  'Run a b in x?\n\nls\n```\n\nIt can change files.');

if (failed) { console.error(`\n${failed} failed`); process.exit(1); }
console.log('\nall question checks passed');
