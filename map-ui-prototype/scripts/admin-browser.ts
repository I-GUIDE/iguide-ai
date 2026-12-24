// A change in admin mode, in the real page (architecture stages 407 and 408).
//   npm run browser:admin                (npm runs it from the package root)
//   npm run browser:admin -- --no-build  reuse dist-admin/ as it is
//
// The page's own build with a small fake of the agent API that has two changes. `check:admin` holds what the page
// makes of a change's record; what a press does and what is drawn show only here.
//
//   1. a change's work unfolds, and a file in it; folded again, only the file is;
//   2. a question about the page's look comes with its pictures, one opens large, and a choice is sent;
//   3. the report of a change stands with the page before and after.
import { drivePage, eq } from './servedPage';

const at = (events: object[]) => events.map((e, i) => ({ n: i + 1, t: 1_700_000_000 + i, ...e }));
const RUNS: Record<string, { job: Record<string, unknown>; events: any[] }> = {
  abcdefabcde1: {
    job: { task: 'Show the balance around the send button', state: 'needs_input' },
    events: at([
      { kind: 'state', state: 'working' },
      { kind: 'say', text: 'I look at the plugins first.', calls: [
        { id: 'a', name: 'read_repo_file', args: { path: 'agent_runtime/plugins/builtin.py' } },
        { id: 'b', name: 'read_repo_file', args: { path: 'AGENTS.md' } }] },
      { kind: 'result', id: 'a', name: 'read_repo_file', ok: true, result: { ok: true, text: '    1  the built-in plugins', total_lines: 1, from: 1 } },
      { kind: 'result', id: 'b', name: 'read_repo_file', ok: true, result: { ok: true, text: '    1  the rules', total_lines: 1, from: 1 } },
      { kind: 'question', question: 'Which one?', options: ['The ring', 'The bar'], pictures: [{ picture: '1.png', shows: 'The ring' }, { picture: '2.png', shows: 'The bar' }] },
      { kind: 'engine', ok: false, steps: 2, error: 'Which one?' }, { kind: 'state', state: 'needs_input', error: 'Which one?' }]),
  },
  abcdefabcde2: {
    job: { task: 'Make the send button larger', state: 'graded' },
    events: at([
      { kind: 'state', state: 'working' }, { kind: 'say', text: 'It is larger now.' },
      { kind: 'shown', pictures: [{ picture: '2.png', before: '1.png', steps: [], part: '', phone: true }] },
      { kind: 'engine', ok: true, steps: 1, written: ['x'] }, { kind: 'state', state: 'graded' }]),
  },
};
const JOBS = Object.entries(RUNS).map(([id, { job }], i) => ({ id, created: 1, updated: 9 - i, rounds: 1, ...job }));
const said: string[] = [];
const picture = (name: string) => `<svg xmlns="http://www.w3.org/2000/svg" width="640" height="400"><rect width="640" height="400" fill="#eef"/><text x="40" y="200" font-size="60">${name}</text></svg>`;

await drivePage('admin', ({ req, res, url, json }) => {
  const [, id, what, name] = url.pathname.replace('/agent/admin/changes', '').split('/');
  if (!url.pathname.startsWith('/agent/admin/changes')) return false;
  const job = JOBS.find((j) => j.id === id);
  if (!id) json({ jobs: JOBS, about: { repo: 'o/r', base: 'dev', scope: 'core', page: true, sees: true, why_not: '' } });
  else if (!job) return false;
  else if (what === 'events') json({ events: RUNS[id].events.filter((e) => e.n > Number(url.searchParams.get('after'))), state: job.state, done: true });
  else if (what === 'pictures') { res.writeHead(200, { 'content-type': 'image/svg+xml' }); res.end(picture(name)); }
  else if (what === 'messages') { req.on('data', (d) => said.push(JSON.parse(String(d)).text)); req.on('end', () => json(job)); }
  else if (what) return false;
  else json(job);
  return true;
}, async (page) => {
  const open = async (id: string) => {
    if (!await page.getByLabel('What to change').isVisible()) await page.getByRole('tab', { name: 'Admin', exact: true }).click();
    await page.locator('.chats-open', { hasText: String(RUNS[id].job.task) }).click();
  };
  const drawn = (where: string) => page.waitForFunction((sel) => {
    const all = [...document.querySelectorAll<HTMLImageElement>(`${sel} .adm-shot img`)];
    return all.length > 1 && all.every((i) => i.naturalWidth > 0 && i.getBoundingClientRect().height > 100);
  }, where, { timeout: 10_000 });

  await open('abcdefabcde1');
  const work = page.locator('.adm-work');
  await work.locator('> details > summary').click();
  const [file, other] = [work.locator('.tl-tool').nth(0), work.locator('.tl-tool').nth(1)];
  await file.locator('summary').click();
  await other.locator('summary').click();
  eq('a file of the work unfolds', await file.locator('.tl-body').innerText(), '    1  the built-in plugins');
  await file.locator('summary').click();
  await page.waitForTimeout(300);
  eq('folded again, it is folded and nothing else is', [await work.locator('.tl-tool').count(),
    await file.getAttribute('open'), await other.getAttribute('open')], [2, null, '']);

  await drawn('.adm-card.ask');
  eq('a question shows its pictures, each with what it is', await page.locator('.adm-card.ask figcaption').allInnerTexts(), ['The ring', 'The bar']);
  await page.locator('.adm-card.ask .adm-shot').nth(1).click();
  const large = page.locator('dialog.adm-large[open]');
  eq('one of them opens large', [await large.count(), await large.getAttribute('aria-label')], [1, 'The bar']);
  await large.click();
  eq('and closes', await large.count(), 0);
  if (process.env.SHOTS) await page.screenshot({ path: `${process.env.SHOTS}/question.png` });
  await page.locator('.adm-card.ask').getByRole('button', { name: 'The bar', exact: true }).last().click();
  await page.waitForTimeout(300);
  eq('a choice is sent as the answer', said, ['The bar']);

  await open('abcdefabcde2');
  await drawn('.adm-talk > .transcript > .adm-shown');
  eq('the report stands with the page before and after', [await page.locator('.adm-shown span').allInnerTexts(), await page.locator('.adm-shown figcaption').innerText()],
    [['Before', 'After'], 'At a phone’s width']);
  const tops = await page.locator('.adm-shown .adm-shot').evaluateAll((all) => all.map((e) => Math.round(e.getBoundingClientRect().top)));
  eq('side by side', new Set(tops).size, 1);
  if (process.env.SHOTS) await page.screenshot({ path: `${process.env.SHOTS}/report.png` });
}, 'the admin page does what a press asks for');
