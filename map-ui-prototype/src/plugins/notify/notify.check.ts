// npm run check:notify — what the browser notifications say, and when (stage 330).
import { BODY_CHARS, badgeTitle, bellTitle, noticeFor, plainLine, shouldNotify } from './model';

let failed = 0;
function ok(cond: unknown, what: string) {
  if (cond) console.log(`✓ ${what}`);
  else { failed += 1; console.error(`✗ ${what}`); }
}

const approval = noticeFor({ answer: 'Run `rm -r out`?', question: { kind: 'approval', question: 'Run `rm -r out` on the hub?', call: { name: 'hub_shell' } } });
ok(approval?.kind === 'approval' && /approval/.test(approval.title), 'an approval says the agent is waiting for one');
ok(noticeFor({ question: { kind: 'approval', question: 'Run `rm -r build` in ~/my_proj?' } })?.body === 'Run rm -r build in ~/my_proj?',
   'a path keeps its ~ and _');
ok(approval?.body === 'Run rm -r out on the hub?', 'its body is the question, as plain text');
const asked = noticeFor({ answer: 'x', question: { kind: 'ask_user', question: 'Which county?' } });
ok(asked?.kind === 'question' && asked.body === 'Which county?', 'the agent asking is a question');
ok(noticeFor({ answer: 'fine', question: { kind: 'ask_user', question: '  ' } })?.kind === 'answered',
   'an empty question is not one: the answer stands');
ok(noticeFor({ error: 'Request failed: 502' })?.kind === 'failed', 'a result with an error is a failure');
ok(noticeFor(null, 'broke')?.kind === 'failed', 'a stream that broke is a failure');
ok(noticeFor(null) === null, 'no result and no failure: nothing to say');
const answered = noticeFor({ answer: '## Result\n\nThe **mean** is [12 m](https://x.y/z).' });
ok(answered?.kind === 'answered' && answered.body === 'Result The mean is 12 m.', 'an answer is reduced to one plain line');
ok(noticeFor({ answer: '' })?.body === 'The answer is ready.', 'an empty answer still says it is ready');
ok(plainLine('a'.repeat(500)).length === BODY_CHARS, 'a long answer is cut to a line');
ok(plainLine('before\n```python\nsecret = 1\n```\nafter') === 'before after', 'code blocks are left out');

ok(shouldNotify(true, true, false, false), 'on and hidden: notify');
ok(shouldNotify(true, false, false, false), 'on and another window has focus: notify');
ok(!shouldNotify(true, false, true, false), 'on but the user is looking: no');
ok(!shouldNotify(false, true, false, false), 'off: no');
ok(!shouldNotify(true, true, false, true), 'a replay: no');

ok(badgeTitle('I-GUIDE', 0, false) === 'I-GUIDE', 'nothing waiting: the title is unchanged');
ok(badgeTitle('I-GUIDE', 2, false) === '(2) I-GUIDE', 'answers waiting are counted');
ok(badgeTitle('I-GUIDE', 1, true) === '● (1) I-GUIDE', 'one that needs the user is marked');

ok(/^Notify me/.test(bellTitle(false, 'default')), 'off: the bell offers it');
ok(/blocks/.test(bellTitle(true, 'denied')), 'blocked: the bell says where to allow it');
ok(/https/.test(bellTitle(true, 'unsupported')), 'no API: the bell says why');

if (failed) { console.error(`${failed} failed`); process.exit(1); }
console.log('notify: all checks pass');
