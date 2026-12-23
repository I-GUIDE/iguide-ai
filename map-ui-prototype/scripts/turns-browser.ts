// A turn that its page leaves and comes back to, in the real page (architecture stage 361).
//   npm run browser:turns                (npm runs it from the package root)
//   npm run browser:turns -- --no-build  reuse dist-turns/ as it is
//
// The fake agent below keeps a numbered log of each turn, as gateway/turn_jobs.py does, and this script says what each
// turn does and when, whether or not the page reads it. The page must show each reply once:
//
//   1. after a reload before the turn began, and one in the middle of it;
//   2. after the connection dropped, from where it stopped;
//   3. after another conversation was opened meanwhile, which must show nothing of the one that was left, while the
//      Chats list says that it is being answered and then that its answer is there;
//   4. once the user may read it again, if they came back signed out;
//   5. and a turn that a restart of the server cut must say so.
//
// A question that comes while the server is being updated waits for the new one, unless the user stops it or leaves the
// conversation (stage 380).
//
// An edit is of one message of one conversation (stage 369): another one that is opened meanwhile keeps all its
// messages, a question's choice is sent as it is, and files that could not be uploaded cost nothing.
//
// On a phone, with a button from each of several plugins and a long path in the answer, there must be room to write the
// next message, and Send must be on the screen (stage 364).
//
// Last, a plugin whose file does not arrive is left out, with those that need it, and the page comes up without it.
import type { ServerResponse } from 'node:http';
import type { Page } from 'playwright-core';
import { drivePage, eq } from './servedPage';

class Turn {
  events: string[] = [];
  state = 'running';
  readers = new Map<ServerResponse, () => void>();
  constructor(readonly key: string, readonly asked: string, readonly rewindTo?: number) {}

  say(event: string, data: unknown) {
    this.events.push(`event: ${event}\ndata: ${JSON.stringify(data)}\n\n`);
    for (const more of this.readers.values()) more();
  }
  begin() { this.say('turn', { turn_id: `id-${this.key}` }); this.say('node', { message: `Looking at ${this.asked}` }); }
  answer(question?: { question: string; options: { label: string }[] }) {
    const answer = question?.question ?? `Answer to: ${this.asked}`;
    this.state = 'ended';
    if (question) this.say('question', { kind: 'ask_user', ...question });
    this.say('answer', { type: 'completed', final_answer: answer });
    this.say('result', { answer, memoryId: `mem-${this.key}`, threadId: `thread-${this.key}` });
    this.close(': end\n\n');
  }
  cut() {
    this.state = 'cut';
    this.close(`event: error\ndata: ${JSON.stringify({ error: 'The server restarted.', code: 'turn_cut' })}\n\n: end\n\n`);
  }
  close(last: string) { for (const res of this.readers.keys()) res.end(last); this.readers.clear(); }
  drop() { for (const res of this.readers.keys()) res.destroy(); this.readers.clear(); }

  /** The events after number `after`, then those that follow. */
  read(res: ServerResponse, after: number) {
    res.writeHead(200, { 'content-type': 'text/event-stream', 'cache-control': 'no-cache' });
    let sent = after;
    const more = () => { for (; sent < this.events.length; sent += 1) res.write(`id: ${sent + 1}\n${this.events[sent]}`); };
    more();
    if (this.state !== 'running') { res.end(': end\n\n'); return; }
    res.flushHeaders();
    this.readers.set(res, more);
    res.on('close', () => this.readers.delete(res));
  }
}

const turns = new Map<string, Turn>();
let signedOut = false, uploads = false;
/** What the server answers a question with while it is being updated, and then while it is away. */
let away: [number, string] | undefined;
const UPDATING: [number, string] = [503, JSON.stringify({ error: 'The agent is being updated.', code: 'being_updated' })];
/** The turn that was asked with `text`, once the page has sent it. */
const sent = async (page: Page, text: string) => {
  for (let i = 0; i < 500; i += 1) {
    const turn = [...turns.values()].find((t) => t.asked === text);
    if (turn) return turn;
    await page.waitForTimeout(20);
  }
  throw new Error(`"${text}" was not sent`);
};
const asks = async (page: Page, text: string) => {
  await page.locator('textarea').first().fill(text);
  await page.keyboard.press('Enter');
};
const asked = async (page: Page, text: string) => { await asks(page, text); return sent(page, text); };
const times = async (page: Page, words: string) => (await page.locator('.transcript').innerText()).split(words).length - 1;
const steps = (page: Page, text: string) => page.getByText(`Looking at ${text}`);
const answered = async (page: Page, text: string) => {
  await page.getByText(`Answer to: ${text}`).first().waitFor();
  await page.getByRole('button', { name: 'Send', exact: true }).waitFor();
};
const waiting = (page: Page) => page.getByRole('button', { name: 'Stop', exact: true }).waitFor();
const row = (page: Page, title: string) => page.locator('.chats-row', { hasText: title });
const opens = (page: Page, title: string) => row(page, title).locator('.chats-open').click();
const reload = (page: Page) => page.reload({ waitUntil: 'domcontentloaded' });
const said = (page: Page) => page.locator('.bubble.user').allInnerTexts();
const edits = (page: Page, text: string) => page.locator('.row.right', { hasText: text }).getByRole('button', { name: 'Edit this message' }).click();
/** The message being edited, and what waits in the box: the text, and how many files. */
const inBox = async (page: Page) => [await page.locator('.bubble.is-editing').allInnerTexts(),
  await page.locator('.box textarea').inputValue(), await page.locator('.attach-row').getByText('wells.csv').count()];
const begins = async (page: Page, turn: Turn) => { turn.begin(); await steps(page, turn.asked).first().waitFor({ state: 'attached' }); };

await drivePage('turns', ({ req, res, url, json }) => {
  if (url.pathname === '/agent/chat/stream') {
    let body = '';
    req.on('data', (c) => { body += c; });
    req.on('end', () => {
      if (away) { res.writeHead(away[0]); res.end(away[1]); return; }
      const { turnKey, user_input, rewindTo } = JSON.parse(body);
      if (!turns.has(turnKey)) turns.set(turnKey, new Turn(turnKey, user_input, rewindTo));
      turns.get(turnKey)!.read(res, 0);
    });
    return true;
  }
  if (url.pathname === '/agent/files/upload' && uploads) {
    json({ files: [{ file_id: 'file_000000000001', filename: 'wells.csv', download_url: '/agent/files/file_000000000001/download' }] });
    return true;
  }
  const events = /^\/agent\/chat\/turns\/([\w-]+)\/events$/.exec(url.pathname);
  if (events && signedOut) {
    res.writeHead(403, { 'content-type': 'application/json' });
    res.end(JSON.stringify({ error: 'No sign-in.', reason: 'not_signed_in' }));
    return true;
  }
  if (events && turns.has(events[1])) { turns.get(events[1])!.read(res, Number(url.searchParams.get('after'))); return true; }
  if (url.pathname !== '/agent/chat/turns') return false;
  const known = (url.searchParams.get('keys') || '').split(',').filter((k) => turns.has(k));
  json({ turns: Object.fromEntries(known.map((k) => [k, turns.get(k)!.state])) });
  return true;
}, async (page) => {
  page.setDefaultTimeout(15_000);
  let turn = await asked(page, 'reloaded');
  await page.waitForTimeout(200);                 // the page keeps the question as it sends it
  await reload(page);
  await waiting(page);
  eq('a reload before the turn began comes back to its conversation', [await times(page, 'reloaded'), await times(page, 'Answer to')], [1, 0]);
  await begins(page, turn);
  await reload(page);
  await steps(page, 'reloaded').first().waitFor({ state: 'attached' });
  turn.answer();
  await answered(page, 'reloaded');
  eq('one in the middle of it finds what it did so far, and the reply once', [await steps(page, 'reloaded').count(), await times(page, 'Answer to')], [1, 1]);

  turn = await asked(page, 'cut');
  await begins(page, turn);
  turn.cut();
  await page.getByText('The server restarted.').waitFor();
  await page.getByRole('button', { name: 'Send', exact: true }).waitFor();
  eq('a turn that a restart cut says so', await times(page, 'Answer to: cut'), 0);

  away = UPDATING;
  await asks(page, 'stopped while it waits');
  const updating = page.locator('.tally', { hasText: 'The agent is being updated.' });
  await updating.waitFor();
  await page.getByRole('button', { name: 'Stop', exact: true }).click();
  await page.getByRole('button', { name: 'Send', exact: true }).waitFor();
  await page.getByRole('button', { name: 'New conversation' }).click();
  await asks(page, 'left while it waits');
  await updating.waitFor();
  await opens(page, 'reloaded');
  await page.getByText('Stopped').first().waitFor();
  await opens(page, 'left while it waits');
  await page.getByText('Ask it again.').waitFor();
  await opens(page, 'reloaded');
  await page.getByText('Stopped').first().waitFor();
  await asks(page, 'meanwhile');
  await updating.waitFor();
  away = [502, '<html>Bad Gateway</html>'];
  await page.waitForTimeout(1500);                // the server is away when the question is sent again
  away = undefined;
  turn = await sent(page, 'meanwhile');
  turn.answer();
  await answered(page, 'meanwhile');
  eq('a question that comes during an update is answered once, by the new server', await times(page, 'Answer to: meanwhile'), 1);
  eq('  ...and one that its user stopped or left is not sent any more',
    [...turns.values()].filter((t) => t.asked.includes('while it waits')).length, 0);

  await page.getByRole('button', { name: 'New conversation' }).click();
  turn = await asked(page, 'dropped');
  await begins(page, turn);
  turn.drop();
  turn.answer();
  await answered(page, 'dropped');
  eq('a dropped connection costs nothing, and repeats nothing', [await steps(page, 'dropped').count(), await times(page, 'Answer to')], [1, 1]);

  turn = await asked(page, 'left');
  await begins(page, turn);
  await opens(page, 'reloaded');
  await row(page, 'dropped').getByText('Answering…').waitFor();
  turn.answer();
  await row(page, 'dropped').getByText('New answer').waitFor();
  eq('another conversation is shown as it was, and the Chats list says when the reply is there',
    [await times(page, 'left'), await times(page, 'Stopped'), await times(page, 'The server restarted.')], [0, 1, 1]);

  signedOut = true;
  await opens(page, 'dropped');
  await page.getByText('not signed in').first().waitFor();
  await page.getByRole('button', { name: 'Send', exact: true }).waitFor();
  signedOut = false;
  await reload(page);
  await answered(page, 'left');
  await row(page, 'dropped').getByText('New answer').waitFor({ state: 'detached' });
  eq('a reply that could not be read is still there once it can be', [await times(page, 'Answer to: left'), await times(page, 'not signed in')], [1, 0]);

  await edits(page, 'left');
  eq('an edit puts the message back into the box', await inBox(page), [['left'], 'left', 0]);
  await opens(page, 'reloaded');
  await page.getByText('Answer to: reloaded').waitFor();
  eq('another conversation that is opened ends the edit', await inBox(page), [[], '', 0]);
  turn = await asked(page, 'more');
  turn.answer();
  await answered(page, 'more');
  eq('and keeps every message of its own', [turn.rewindTo, await said(page)],
    [undefined, ['reloaded', 'cut', 'stopped while it waits', 'meanwhile', 'more']]);

  turn = await asked(page, 'which');
  turn.answer({ question: 'Which county?', options: [{ label: 'Polk' }, { label: 'Dallas' }] });
  await page.getByRole('button', { name: 'Polk' }).waitFor();
  await edits(page, 'cut');
  await page.locator('.composer input[type=file]').setInputFiles({ name: 'wells.csv', mimeType: 'text/csv', buffer: Buffer.from('a,b\n1,2\n') });
  await page.getByRole('button', { name: 'Polk' }).click();
  turn = await sent(page, 'Polk');
  turn.answer();
  await answered(page, 'Polk');
  eq('a choice is sent as it is, and what is in the box stays there',
    [turn.rewindTo, (await said(page)).length, await inBox(page)], [undefined, 7, [['cut'], 'cut', 1]]);

  await page.locator('.box textarea').press('Enter');
  await page.getByText('The upload failed').waitFor();
  eq('a file that could not be uploaded costs no message, and the edit goes on',
    [(await said(page)).length, await inBox(page)], [7, [['cut'], 'cut', 1]]);
  uploads = true;
  await page.locator('.box textarea').fill('cut and mended');
  await page.locator('.box textarea').dispatchEvent('keydown', { key: 'Enter', isComposing: true });
  eq('the Enter that ends the composing of a character sends nothing', (await said(page)).length, 7);
  await page.locator('.box textarea').press('Enter');
  turn = await sent(page, 'cut and mended');
  turn.answer();
  await answered(page, 'cut and mended');
  eq('sent, it takes the place of its message and of what came after', [turn.rewindTo, await said(page)], [1, ['reloaded', 'cut and mended']]);

  await page.locator('.box textarea').fill('How many dams are there in the counties along the river, and who owns them?');
  await page.setViewportSize({ width: 390, height: 844 });
  await page.waitForTimeout(100);
  eq('the box grows with what is in it when the page becomes narrow',
    await page.locator('.box textarea').evaluate((e) => [e.clientHeight > 50, e.scrollHeight - e.clientHeight <= 1]), [true, true]);
  const path = `/data/${'a_long_name_without_a_space'.repeat(4)}.csv`;
  turn = await asked(page, path);
  turn.answer();
  await answered(page, path);
  eq('a long path in an answer breaks', await page.locator('.answer-card .md').last().evaluate((e) => e.scrollWidth <= e.clientWidth + 1), true);
  const box = async (buttons: number) => {
    await page.locator('.box > .circle.attach').first().evaluate((attach, n) => {
      const all = () => [...attach.parentElement!.querySelectorAll('.circle:not(.send)')];
      while (all().length < n) attach.before(attach.cloneNode(true));
      while (all().length > n) all()[0].remove();
    }, buttons);
    await page.waitForTimeout(100);
    const text = (await page.locator('.box textarea').boundingBox())!, send = (await page.locator('.circle.send').boundingBox())!;
    return { room: text.width >= 150, rows: text.height < 50 ? 1 : 2, sends: send.x + send.width <= 390 };
  };
  for (const n of [2, 3, 4, 6]) eq(`on a phone there is room to write beside ${n} buttons`, await box(n), { room: true, rows: 1, sends: true });

  await page.setViewportSize({ width: 1440, height: 900 });
  const sections = () => page.locator('.sidepanel-head [role=tab]').allInnerTexts();
  const all = await sections();
  await page.route(/\/assets\/tools-[^/]*\.js$/, (r) => r.abort());
  await page.reload();
  await page.locator('.box textarea').waitFor();
  eq('a plugin whose file does not arrive is left out with those that need it, and the page comes up',
    [all, await sections()], [['Chats', 'Tools', 'Workflows', 'Hub'], ['Chats', 'Workflows']]);
}, 'a turn goes on without its page, and the page finds it again');
