// node check for planEdit (stage 183): which turns the server keeps and which files leave.
import { planEdit } from './rewind';
import { withoutPageNotices } from './sessionStore';
import type { ChatMessage } from './components/ChatPanel';

let failed = 0;
const eq = (name: string, got: unknown, want: unknown) => {
  const ok = JSON.stringify(got) === JSON.stringify(want);
  if (!ok) { failed++; console.error(`FAIL ${name}: got ${JSON.stringify(got)}, want ${JSON.stringify(want)}`); }
  else console.log(`ok   ${name}`);
};

const msgs: ChatMessage[] = [
  { role: 'agent', text: 'hello' },                                         // greeting, not a turn
  { role: 'user', text: 'one', attachments: [{ name: 'a.csv', file_id: 'file_a' }] },
  { role: 'agent', text: 'answer one' },
  { role: 'agent', text: 'Uploaded …' },                                    // a notice, not a turn
  { role: 'user', text: 'two', attachments: [{ name: 'b.csv', file_id: 'file_b' }, { name: 'c.png', file_id: 'file_c' }] },
  { role: 'agent', text: 'answer two' },
  { role: 'user', text: 'three', attachments: [{ name: 'd.csv', file_id: 'file_d' }] },
  { role: 'agent', text: 'answer three' },
];
const all = ['file_a', 'file_b', 'file_c', 'file_d'];

const second = planEdit(msgs, 4, [{ name: 'c.png', file_id: 'file_c' }], all, []);
eq('editing the second message keeps one turn', second.rewindTo, 1);
eq('its dropped files leave the conversation, the kept one stays', second.sessionFileIds, ['file_a', 'file_c']);
eq('the kept file is attached again', second.pendingFileIds, ['file_c']);
eq('the dropped messages are the edited one on', second.dropped.map((m) => m.text), ['two', 'answer two', 'three', 'answer three']);

const first = planEdit(msgs, 1, [], all, ['file_a']);
eq('editing the first keeps none', first.rewindTo, 0);
eq('nothing is attached once every file is removed', [first.sessionFileIds, first.pendingFileIds], [[], []]);

const last = planEdit(msgs, 6, [{ name: 'd.csv', file_id: 'file_d' }], all, []);
eq('editing the last keeps two', last.rewindTo, 2);
eq('keeping every file changes no file', last.sessionFileIds, all);

// --- stage 183.1: the page's own lines are not part of the conversation ---------------------
{
  const saved = [
    { role: 'user' as const, text: 'q' },
    { role: 'agent' as const, text: 'Continuing "q" — 2 messages, 1 layer(s) restored.' },
    { role: 'agent' as const, markdown: 'an answer', text: 'an answer' },
    { role: 'agent' as const, text: 'Continuing "q" — 3 messages, 1 layer(s) restored, 1 file(s) re-attached.' },
    { role: 'agent' as const, notice: true, text: '⚠ The message was not edited: …' },
    { role: 'agent' as const, markdown: 'Continuing "the analysis" — 2 messages was the plan', text: 'Continuing "the analysis" — 2 messages was the plan' },
  ];
  const kept = withoutPageNotices(saved);
  eq('a reopened conversation drops the old Continuing lines and page notices',
    kept.map((m) => m.text), ['q', 'an answer', 'Continuing "the analysis" — 2 messages was the plan']);
}

{
  // Stage 183 saved the refused-edit line as a plain message (prototype server, stage 184.1).
  const saved: ChatMessage[] = [
    { role: 'user', text: 'q' },
    { role: 'agent', text: '⚠ The message was not edited: This conversation\'s turns cannot be lined up' },
    { role: 'agent', text: 'an answer', markdown: 'an answer' },
    { role: 'agent', text: '⚠ The upload failed: offline. Nothing was sent.' },
  ];
  eq('the old refused-edit line is dropped, other warnings stay',
    withoutPageNotices(saved).map((m) => m.text), ['q', 'an answer', '⚠ The upload failed: offline. Nothing was sent.']);
}
if (failed) { console.error(`${failed} failed`); process.exit(1); }
