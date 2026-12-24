// A change in admin mode, in the real page (architecture stage 407).
//   npm run browser:admin                (npm runs it from the package root)
//   npm run browser:admin -- --no-build  reuse dist-admin/ as it is
//
// The page's own build with a small fake of the agent API that has one change. `check:admin` holds what the page
// makes of a change's record; what a press does shows only here.
//
//   1. the change's work unfolds, and a file in it; folded again, only the file is.
import { drivePage, eq } from './servedPage';

const ID = 'abcdefabcdef';
const EVENTS = [
  { kind: 'state', state: 'working' },
  { kind: 'say', text: 'I look at the plugins first.', calls: [
    { id: 'a', name: 'read_repo_file', args: { path: 'agent_runtime/plugins/builtin.py' } },
    { id: 'b', name: 'read_repo_file', args: { path: 'AGENTS.md' } }] },
  { kind: 'result', id: 'a', name: 'read_repo_file', ok: true, result: { ok: true, text: '    1  the built-in plugins', total_lines: 1, from: 1 } },
  { kind: 'result', id: 'b', name: 'read_repo_file', ok: true, result: { ok: true, text: '    1  the rules', total_lines: 1, from: 1 } },
].map((e, i) => ({ n: i + 1, t: 1_700_000_000 + i, ...e }));
const JOB = { id: ID, task: 'Show the balance around the send button', state: 'working', created: 1, updated: 2, rounds: 1 };

await drivePage('admin', ({ url, json }) => {
  const at = url.pathname.replace('/agent/admin/changes', '');
  if (at === '') json({ jobs: [JOB], about: { repo: 'o/r', base: 'dev', scope: 'core', page: true, why_not: '' } });
  else if (at === `/${ID}`) json(JOB);
  else if (at === `/${ID}/events`) json({ events: EVENTS.filter((e) => e.n > Number(url.searchParams.get('after'))), state: JOB.state, done: false });
  else return false;
  return true;
}, async (page) => {
  await page.getByRole('tab', { name: 'Admin', exact: true }).click();
  await page.getByRole('button', { name: JOB.task }).first().click();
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
}, 'the admin page does what a press asks for');
