/* Run: npm run check:views
 * The two halves of a view's boundary that can be held without a browser: what goes into the
 * frame, and what one message from it may do. What the frame itself blocks is measured in a
 * browser (architecture stage 139). */
import {
  CAPABILITIES, MAX_FILE_BYTES, MAX_STAGE_CHARS, PREFIX_LINES, SANDBOX, VIEW_CSP, WRAPPER_CSP, answer,
  decide, frameDocument, refusal, saveName, viewDocument,
} from './bridge';
import { viewAction } from './key';

let failed = 0;
const eq = (name: string, got: unknown, want: unknown) => {
  const ok = JSON.stringify(got) === JSON.stringify(want);
  if (!ok) { failed++; console.error(`FAIL ${name}\n  got  ${JSON.stringify(got)}\n  want ${JSON.stringify(want)}`); }
  else console.log(`ok   ${name}`);
};
const ALL = [...CAPABILITIES];
const req = (type: string, params: unknown = {}, extra: Record<string, unknown> = {}) => ({ iguide: 1, req: 7, type, params, ...extra });

// --- the frame
eq('the frame may run script and nothing else', SANDBOX, 'allow-scripts');
eq('the view loads nothing from anywhere', [
  VIEW_CSP.includes("default-src 'none'"), /connect-src|frame-src|https?:|\*/.test(VIEW_CSP), VIEW_CSP.includes("form-action 'none'"),
], [true, false, true]);
eq('the wrapper allows its frame no address, which is what stops the view navigating away',
   WRAPPER_CSP.includes("frame-src 'none'") && WRAPPER_CSP.includes("default-src 'none'"), true);
const doc = viewDocument('<p>hi</p>');
eq('the policy comes before anything the author wrote', doc.indexOf('Content-Security-Policy') < doc.indexOf('<p>hi</p>'), true);
eq('...and so does the helper', doc.indexOf('window.iguide') < doc.indexOf('<p>hi</p>'), true);
// Stage 154: the view's own errors are reported, with lines counted from the author's first line.
eq('the error listener is in place before the page', doc.indexOf("addEventListener('error'") < doc.indexOf('<p>hi</p>'), true);
eq('the host adds this many lines before the page', doc.split('\n').length - 1, PREFIX_LINES);
eq('the offset is filled in, not left as a placeholder', [doc.includes('__OFFSET__'), doc.includes(`e.lineno - ${PREFIX_LINES}`)], [false, true]);
eq('an error report needs no capability, and is cleaned and capped',
   decide(req('error', { message: '  TypeError:\n  x is null ' + 'y'.repeat(400), where: 'line 12' }), []),
   { act: 'error', message: ('TypeError: x is null ' + 'y'.repeat(400)).slice(0, 300), where: 'line 12' });
eq('an error report with nothing in it still reads as one', decide(req('error', {}), []), { act: 'error', message: 'an error', where: '' });
// A page that tries to close the attribute it is carried in and become part of the wrapper.
const hostile = '"></iframe><script>parent.parent.postMessage("escaped","*")</script><iframe srcdoc="';
const frame = frameDocument(hostile);
// The attribute's value runs to the first unescaped quote. What follows it must be the wrapper's
// own closing tag and relay, and the value, unescaped, must be the whole view document.
const carried = /srcdoc="([^"]*)"(.*)$/s.exec(frame)!;
const unescaped = carried[1].replace(/&quot;/g, '"').replace(/&amp;/g, '&');
eq('a view cannot close the attribute it is carried in', [
  carried[2].startsWith('></iframe><script>(() => {\n  const inner'), unescaped === viewDocument(hostile),
  carried[1].includes('"'),
], [true, true, false]);
eq('the inner frame is sandboxed too', new RegExp(`<iframe id="v" sandbox="${SANDBOX}" srcdoc="`).test(frame), true);
eq('an ampersand survives the attribute', frameDocument('a &amp; b').includes('a &amp;amp; b'), true);

// --- what is not a request
for (const [name, msg] of [['nothing', null], ['a string', 'hello'], ['another script\'s message', { type: 'files.read' }],
                           ['no number', { iguide: 1, type: 'ready' }], ['the wrong mark', { iguide: 2, req: 1, type: 'ready' }]] as const) {
  eq(`ignored: ${name}`, decide(msg, ALL), { act: 'ignore' });
}

// --- capabilities
eq('ready needs none', decide(req('ready'), []), { act: 'ready' });
eq('an unknown request is refused, and answered', decide(req('page.cookies'), ALL), { act: 'refuse', error: 'unknown request "page.cookies"' });
eq('a name from Object.prototype is not a request', decide(req('constructor'), ALL).act, 'refuse');
for (const [type, cap] of [['files.list', 'files.read'], ['files.read', 'files.read'], ['files.save', 'files.save'], ['composer.stage', 'composer.stage']] as const) {
  const without = ALL.filter((c) => c !== cap);
  eq(`${type} is refused without ${cap}`, decide(req(type, { id: 'file_0123456789ab', name: 'a.csv', text: 'x' }), without),
     { act: 'refuse', error: `this view did not declare "${cap}", so it may not ${type}` });
}
eq('declaring one capability grants only it', [
  decide(req('files.list'), ['files.read']).act, decide(req('files.save', { name: 'a.csv', text: 'x' }), ['files.read']).act,
], ['files.list', 'refuse']);

// --- shapes and limits
eq('a file is read by an id the store minted', decide(req('files.read', { id: 'file_0123456789ab' }), ALL), { act: 'files.read', id: 'file_0123456789ab' });
for (const bad of ['../../etc/passwd', '/agent/whoami', 'file_xyz', '', 42, 'file_0123456789ab/../x']) {
  eq(`not a file id: ${JSON.stringify(bad)}`, decide(req('files.read', { id: bad }), ALL).act, 'refuse');
}
eq('the request\'s own number is not its file', decide({ iguide: 1, req: 'file_0123456789ab', type: 'files.read', params: {} }, ALL).act, 'refuse');
eq('a save keeps its name and text', decide(req('files.save', { name: 'edited.csv', text: 'a,b\n1,2\n' }), ALL),
   { act: 'files.save', name: 'edited.csv', text: 'a,b\n1,2\n' });
eq('a saved name is one plain name with a listed extension', [
  saveName('edited.csv'), saveName('../../x.csv'), saveName('a/b\\c.json'), saveName('.hidden.txt'), saveName('run.py'),
  saveName('page.html'), saveName('noext'), saveName(''), saveName('DATA.CSV'),
], ['edited.csv', '_.._x.csv', 'a_b_c.json', 'hidden.txt', null, null, null, null, 'DATA.CSV']);
eq('a save without text, or over the limit, is refused', [
  decide(req('files.save', { name: 'a.csv' }), ALL).act,
  decide(req('files.save', { name: 'a.csv', text: 'x'.repeat(MAX_FILE_BYTES + 1) }), ALL).act,
  decide(req('files.save', { name: 'a.csv', text: 'x'.repeat(MAX_FILE_BYTES) }), ALL).act,
], ['refuse', 'refuse', 'files.save']);
eq('a staged question is cut to length and never empty', [
  (decide(req('composer.stage', { text: 'y'.repeat(MAX_STAGE_CHARS + 50) }), ALL) as { text: string }).text.length,
  decide(req('composer.stage', { text: '   ' }), ALL).act,
], [MAX_STAGE_CHARS, 'refuse']);
eq('there is no request that sends a message, runs a tool or reads the page',
   ['composer.send', 'tool.run', 'page.read', 'files.delete', 'fetch'].map((t) => decide(req(t), ALL).act),
   ['refuse', 'refuse', 'refuse', 'refuse', 'refuse']);

// --- answers
eq('an answer names the request it answers', [answer(7, { files: [] }), refusal(7, 'no')],
   [{ iguide: 1, re: 7, ok: true, result: { files: [] } }, { iguide: 1, re: 7, ok: false, error: 'no' }]);

// --- whose row offers the view (stage 297)
const v = (o: object) => ({ kind: 'plugin', view: {}, ...o });
eq('the author opens it installed and previews it otherwise',
   [viewAction(v({ mine: true, installed: true })), viewAction(v({ mine: true }))], ['Open its view', 'Preview its view']);
eq('someone else opens it only when their version is approved',
   [viewAction(v({ installed: true })), viewAction(v({ installed: true, view: { held: true } })), viewAction(v({}))], ['Open its view', null, null]);
eq('a moderator opens the one they decide about, installed or not',
   [viewAction(v({ review: 'a1' })), viewAction(v({ review: 'a1', installed: true, view: { held: true } }))],
   ['Open its view', 'Open its view']);
eq('no view, no button', [viewAction({ kind: 'plugin', mine: true }), viewAction({ kind: 'skill', view: {} } as any)], [null, null]);

if (failed) { console.error(`\n${failed} failed`); process.exit(1); }
console.log('\nall view checks passed');
