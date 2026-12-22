// What owners and moderators are told about an item's listing, and what the page asks the server for
// (architecture stage 367). The rule itself is the server's: rag_pipeline/tests/test_catalogue.py.
import {
  type OwnedItem, StoreRefused, askToList, askedNote, changeLines, decide, ownersLine, report, reviewLine, withdraw,
} from './catalogue';

let failed = 0;
const eq = (name: string, got: unknown, want: unknown) => {
  if (JSON.stringify(got) === JSON.stringify(want)) return;
  failed += 1;
  console.error(`✗ ${name}\n   got  ${JSON.stringify(got)}\n   want ${JSON.stringify(want)}`);
};

const anyone = { share: true, moderate: false }, moderator = { share: true, moderate: true };
const nobody = { share: false, moderate: false };
const tool = (over: Partial<OwnedItem> = {}): OwnedItem => (
  { kind: 'plugin', visibility: 'private', listing: { listed: false, current: false }, ...over });
/** The chip, what it says, and the labels of the two buttons. */
const read = (item: OwnedItem, may = anyone) => {
  const l = ownersLine(item, may);
  return [l.chip, l.says, l.ask?.label ?? null, l.back?.label ?? null];
};
const listing = (over: object) => ({ listing: { listed: false, current: false, ...over } });

eq('a private one says so and can be asked for', read(tool()), ['private', '', 'Ask to list', null]);
eq('one that goes by link', read(tool({ visibility: 'link' })), ['shared by link', '', 'Ask to list', null]);
eq('one that waits is taken back', read(tool(listing({ asked: { current: true } }))),
  ['waiting', 'This waits for a moderator.', null, 'Take back']);
eq('an edit while it waits can be asked for in its place', read(tool(listing({ asked: { current: false } }))),
  ['waiting', 'An earlier version waits for a moderator. Ask again to have this one read instead.', 'Ask to list this version', 'Take back']);
eq('a listed one is only taken off', read(tool({ visibility: 'public', ...listing({ listed: true, current: true }) })),
  ['listed', '', null, 'Unlist']);
const edited = { visibility: 'public', ...listing({ listed: true }) } as const;
eq('an edit of a listed one changes nothing until it is asked for', read(tool(edited)),
  ['listed', 'Everyone sees an earlier version, which a moderator approved.', 'Ask to list this version', 'Unlist']);
eq('and says so while it waits', read(tool({ visibility: 'public', ...listing({ listed: true, asked: { current: true } }) })),
  ['waiting', 'This waits for a moderator. Everyone sees the version before it.', null, 'Take back']);
eq('one sent back says why', read(tool(listing({ sentBack: { current: true, reason: 'Name the data source.' } }))),
  ['sent back', 'A moderator sent this back. They wrote: “Name the data source.”', 'Ask to list', null]);
eq('and so after an edit', read(tool(listing({ listed: true, sentBack: { current: false, reason: 'No.' } }))),
  ['sent back', 'A moderator sent an earlier version back. Everyone sees the version before it. They wrote: “No.”', 'Ask to list this version', 'Unlist']);
eq('going back to the listed version needs nothing', read(tool(listing({ listed: true, current: true, sentBack: { current: false, reason: 'No.' } }))),
  ['listed', '', null, 'Unlist']);
eq('one taken down offers nothing', read(tool({ takenDown: true, ...listing({ sentBack: { current: true, reason: 'Unsafe.' } }) })),
  ['taken down', 'A moderator took this down, and only you see it. They wrote: “Unsafe.”', null, null]);
eq('one taken down without a word', read(tool({ takenDown: true }))[1], 'A moderator took this down, and only you see it.');

eq('a moderator lists their own at once', [read(tool(), moderator)[2], ownersLine(tool(), moderator).ask!.title],
  ['List', 'Everyone finds it in the Market at once: you are a moderator']);
eq('where sharing is off a tool is only taken off', [read(tool(), nobody)[2], read(tool(edited), nobody).slice(2)], [null, [null, 'Unlist']]);
eq('and a workflow only a moderator lists', [nobody, { share: false, moderate: true }].map((may) => read(tool({ kind: 'workflow' }), may)[2]), [null, 'List']);
eq('a workflow is found beside the built-in ones', ownersLine(tool({ kind: 'workflow' }), anyone).ask!.title,
  'A moderator reads it first. Then everyone finds it beside the built-in examples');
eq('what asking came to', [askedNote('x', tool(listing({ asked: { current: true } }))), askedNote('x', tool(listing({ listed: true, current: true })))],
  ['Sent x to the moderators. Everyone sees it once one of them approves it.', 'Listed. Everyone sees x now.']);

// --- the moderators' side
const row = (wants: '' | 'listing' | 'update' | 'review', takenDown = false) => reviewLine({ wants, takenDown, kind: 'plugin' });
eq('what approving would do', (['listing', 'update', 'review', ''] as const).map((w) => row(w).approve ?? null),
  ['Approve and list', 'Approve this version', 'Approve', null]);
eq('nothing to approve in one that is down', row('listing', true), { says: 'Only its owner sees it.' });
eq('the kind has the word people use', row('').says, 'People reported this tool.');
eq('a change is drawn line by line',
  changeLines({ path: 'tool.py', change: 'changed', diff: '@@ -1,2 +1,2 @@\n def run():\n-    return 1\n+    return 2' }),
  [{ kind: 'hunk', text: '@@ -1,2 +1,2 @@' }, { kind: 'ctx', text: 'def run():' }, { kind: 'del', text: '    return 1' }, { kind: 'add', text: '    return 2' }]);
eq('data is not', changeLines({ path: 'a.png', change: 'added', diff: null }).map((l) => l.kind), ['meta']);

// --- what is sent
const sent: [string, string, unknown][] = [];
let answer: [number, unknown] = [200, {}];
(globalThis as any).fetch = async (url: string, init: RequestInit = {}) => {
  sent.push([init.method ?? 'GET', new URL(url).pathname, init.body ? JSON.parse(String(init.body)) : null]);
  return new Response(JSON.stringify(answer[1]), { status: answer[0], headers: { 'Content-Type': 'application/json' } });
};
const cfg = { endpoint: 'http://agent.example/agent/chat/stream', apiKey: '' } as any;
(async () => {
  await askToList(cfg, 'sk_1'); await withdraw(cfg, 'sk_1'); await report(cfg, 'ex_1', 'Wrong.');
  await decide(cfg, 'sk_1', 'send_back', { version: 'a1', reason: 'No.' });
  eq('one address for every kind', sent, [
    ['POST', '/agent/catalogue/sk_1/listing', null], ['DELETE', '/agent/catalogue/sk_1/listing', null],
    ['POST', '/agent/catalogue/ex_1/report', { reason: 'Wrong.' }],
    ['POST', '/agent/catalogue/sk_1/review', { action: 'send_back', version: 'a1', reason: 'No.' }]]);
  answer = [409, { error: 'read it again', issues: [{ level: 'error', message: 'x' }] }];
  const refused = await askToList(cfg, 'sk_1').catch((e) => e);
  eq('a refusal says why', [refused instanceof StoreRefused, refused.message, refused.status, refused.issues.length], [true, 'read it again', 409, 1]);
  answer = [403, { error: 'sign in first', reason: 'skills_need_sign_in' }];
  eq('having nobody to own it is an answer, not a lost session', (await report(cfg, 'sk_1', 'x').catch((e) => e)) instanceof StoreRefused, true);
  if (failed) { console.error(`${failed} check(s) failed`); process.exit(1); }
  console.log('all catalogue checks passed');
})();
