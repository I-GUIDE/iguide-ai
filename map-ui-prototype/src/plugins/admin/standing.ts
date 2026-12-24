// What the admin page says of a change, from what the server recorded (architecture stage 347): where
// it stands and what to do next, its place in the list, the conversation made of its timeline, the
// checks made of the gate's report, and which of the pane's views fit. Pure functions, held by
// `npm run check:admin`.
import type { About, AdminJob, GateReport, Pull, Said, TestRun } from './api';
import type { Row, Shown } from './timeline';

// --- where it stands --------------------------------------------------------------------------

/** `ask`: it waits for the admin; `quiet`: it ended and asks for nothing. */
export type Tone = 'busy' | 'good' | 'bad' | 'ask' | 'quiet';
export interface Standing { words: string; tone: Tone; next: string }

const STANDING: Record<string, Standing> = {
  queued: { words: 'Waiting to start', tone: 'busy', next: 'It starts by itself.' },
  cloning: { words: 'Getting the code', tone: 'busy', next: 'Then it is written, and checked.' },
  working: { words: 'Being written', tone: 'busy', next: 'It is checked once it is written.' },
  grading: { words: 'Being checked', tone: 'busy', next: 'You can already try it.' },
  opening: { words: 'Being proposed', tone: 'busy', next: 'It becomes a draft pull request on GitHub.' },
  graded: { words: 'Passed its checks', tone: 'good', next: 'Try it, then open the pull request.' },
  opened: { words: 'Proposed', tone: 'good', next: 'A person reviews and merges it on GitHub. What they say shows here.' },
  rejected: { words: 'Did not pass its checks', tone: 'bad', next: 'Let it try again, or say what to do.' },
  failed: { words: 'Broke off', tone: 'bad', next: 'What was written is kept.' },
  stopped: { words: 'Stopped', tone: 'quiet', next: 'What was written is kept.' },
  needs_input: { words: 'Needs your answer', tone: 'ask', next: 'Answer it, and it goes on.' },
};

export function standing(state: string): Standing {
  return STANDING[state] || { words: state.replace(/_/g, ' '), tone: 'quiet', next: '' };
}
export const isMoving = (state: string): boolean => standing(state).tone === 'busy';

/** What a proposed change waits for from the admin, the most pressing first (stage 357). */
export function waitsFor(pull?: Pull): string[] {
  if (!pull || pull.state === 'merged' || pull.state === 'closed') return [];
  const said = (pull.said || []).filter((s) => s.new && s.verdict !== 'approves it').length;
  const failed = (pull.checks || []).filter((c) => c.state === 'failed').length;
  return [said ? count(said, 'comment') : '', failed ? `${count(failed, 'check')} failed on GitHub` : '',
    pull.conflicts ? `it conflicts with ${pull.into}` : '', pull.pushed ? 'somebody pushed to it' : ''].filter(Boolean);
}

const quote = (text: string) => text.split('\n').map((line) => `> ${line}`).join('\n');
/** What others said, as the admin's words to the engine: who said it, of what, and all of it (stage 357). */
export const handOver = (said: Said[]): string =>
  said.map((s) => `Take care of what ${s.who} says${s.where ? ` on ${s.where}` : ''}:\n${quote(s.text)}`).join('\n\n');
/** A check that failed on GitHub, with what it printed where that could be read. */
export const handOverCheck = (name: string, printed: string): string =>
  `Take care of the check "${name}", which failed on GitHub${printed ? `:\n${quote(printed)}` : '. What it printed could not be read.'}`;

/** Where a change stands once it may have a pull request: what is on GitHub, and what the server has of it. */
export function standingOf(state: string, proposed: boolean, pull?: Pull): Standing {
  const at = standing(state);
  if (!proposed) return at;
  if (state === 'graded') return { ...at, next: 'Try it, then update the pull request.' };
  if (state === 'opening') return { ...at, words: 'Being updated', next: 'Its pull request gets this version.' };
  if (state !== 'opened') return at;
  if (pull?.state === 'merged') return { words: 'Merged', tone: 'good', next: `It is part of ${pull.into}. The agent in use has it after the next deployment.` };
  if (pull?.state === 'closed') return { words: 'Closed on GitHub', tone: 'quiet', next: 'It was not merged.' };
  const [first, ...more] = waitsFor(pull);
  return first ? { words: `Proposed: ${first}`, tone: 'ask', next: `${more.length ? `And ${more.join(', ')}. ` : ''}Say what to do about it.` } : at;
}

/** The server's word for what went wrong, as a sentence without the names of its parts. */
export function sentence(error: string): string {
  const text = error.replace(/^\w*(Error|Exception|Timeout|Refusal): /, '').replace(/^the engine did not finish: /, '')
    .replace(/^the engine's model /, 'the model ').replace(/^the engine /, 'it ').trim();
  return text && `${text[0].toUpperCase()}${text.slice(1)}${/[.!?:)”]$/.test(text) ? '' : '.'}`;
}

/** What went wrong with a request to the server. */
export const problemOf = (e: unknown): string => sentence(String((e as Error)?.message || e));

/** What a change is called: the first line of what was asked. */
export const titleOf = (job?: { task?: string }): string => (job?.task || '').trim().split('\n')[0] || 'A change';

/** What a request cannot ask for on this server, said before one is written: '' where there is no such thing. */
export function limitOf(about?: Pick<About, 'scope' | 'page'>): string {
  if (about?.scope === 'plugin') return 'On this server a change adds or changes one plugin, and nothing else.';
  return about && !about.page ? 'On this server a change cannot touch this page.' : '';
}

export type Group = 'Working' | 'For you' | 'Earlier';
const GROUPS: Group[] = ['Working', 'For you', 'Earlier'];
/** A change that is with its reviewers or was stopped asks for nothing more; the rest wait for the admin. */
export function groupOf(state: string, pull?: Pull): Group {
  if (isMoving(state)) return 'Working';
  return state === 'stopped' || (state === 'opened' && !waitsFor(pull).length) ? 'Earlier' : 'For you';
}
export function groupJobs(jobs: AdminJob[], pulls: Record<string, { pull?: Pull }> = {}): { group: Group; jobs: AdminJob[] }[] {
  const at = (j: AdminJob) => j.updated || j.created || 0;
  return GROUPS.map((group) => ({ group, jobs: jobs.filter((j) => groupOf(j.state, pulls[j.id]?.pull) === group).sort((a, b) => at(b) - at(a)) }))
    .filter((g) => g.jobs.length);
}

export function duration(seconds: number): string {
  const s = Math.max(0, Math.round(seconds));
  if (s < 60) return `${s} s`;
  if (s < 600) return `${Math.floor(s / 60)} min ${s % 60} s`;
  return s < 5400 ? `${Math.round(s / 60)} min` : `${Math.floor(s / 3600)} h ${Math.round((s % 3600) / 60)} min`;
}
export function ago(t: number, now: number): string {
  const s = now - t;
  if (s < 60) return 'just now';
  if (s < 3600) return `${Math.floor(s / 60)} min ago`;
  if (s < 86400) return `${Math.floor(s / 3600)} h ago`;
  const days = Math.floor(s / 86400);
  return days < 14 ? `${days} day${days === 1 ? '' : 's'} ago` : new Date(t * 1000).toLocaleDateString();
}

// --- the conversation -------------------------------------------------------------------------

export type Part = { name: string; ok?: boolean };
export type Block =
  /** `unread`: it was said while the run was under way, and the engine has not been told yet. */
  | { type: 'you'; key: string; text: string; unread?: boolean }
  /** What the engine did between two things worth reading, folded into one line. */
  | { type: 'work'; key: string; steps: Row[]; from: number; until: number }
  | { type: 'said'; key: string; text: string }
  | { type: 'checks'; key: string; parts: Part[]; verdict?: string; reasons: string[] }
  | { type: 'note'; key: string; text: string }
  /** The page before and after, with what the engine reported (stage 408). */
  | { type: 'shown'; key: string; pictures: Shown[] }
  /** `options`: the answers to choose from, when the run ended with a question, and the `pictures` it is about. `again`: the pull request
   *  was there already and has a new version. */
  | { type: 'end'; key: string; state: string; text: string; pr_url?: string; options?: string[]; pictures?: Shown[]; again?: boolean };

/** The run's timeline as a conversation: what the admin asked, what was done about it, what the
 *  engine reported, how the checks went. Clones, commits and the states in between are left out. */
export function conversation(task: string, rows: Row[]): Block[] {
  const out: Block[] = task ? [{ type: 'you', key: 'task', text: task }] : [];
  let work: Extract<Block, { type: 'work' }> | null = null;
  let checks: Extract<Block, { type: 'checks' }> | null = null;
  let judged = false;                    // whether this round's change has been graded
  let opening = false;                   // and whether it was on its way to GitHub
  let proposed = false;
  let asked: { options?: string[]; pictures?: Shown[] } = {};
  let shown: Extract<Block, { type: 'shown' }> | null = null;
  // What was said while the run was under way stands where the engine read it, and until then at the end.
  const unread: { index: number; block: Extract<Block, { type: 'you' }>; placed: boolean }[] = [];
  const place = () => unread.forEach((m) => { if (!m.placed) { out.push(m.block); m.placed = true; } });
  const step = (row: Row) => {
    if (!work) { work = { type: 'work', key: `w${row.key}`, steps: [], from: row.t, until: row.t }; out.push(work); }
    work.steps.push(row);
    work.until = Math.max(row.t, row.type === 'tool' ? row.result?.t ?? row.t : row.t);
  };
  // Checks that never came to a verdict were cut, and what comes next says by what.
  const settle = () => {
    work = null;
    if (checks && !checks.verdict) out.splice(out.indexOf(checks), 1);
    checks = null;
  };
  const checking = (key: string) => {
    if (!checks) { work = null; checks = { type: 'checks', key: `c${key}`, parts: [], reasons: [] }; out.push(checks); }
    return checks;
  };
  for (const row of rows) {
    if (row.type === 'say' || row.type === 'tool' || row.type === 'check') step(row);
    else if (row.type === 'user' && row.index) {
      unread.push({ index: row.index, block: { type: 'you', key: row.key, text: row.text, unread: true }, placed: false });
    } else if (row.type === 'user') { settle(); judged = false; out.push({ type: 'you', key: row.key, text: row.text }); }
    else if (row.type === 'heard') {
      while (unread.length && unread[0].index <= row.messages) {
        const { block, placed } = unread.shift()!;
        delete block.unread;
        if (!placed) { work = null; out.push(block); }
      }
    } else if (row.type === 'question') asked = { ...(row.options.length ? { options: row.options } : {}), ...(row.pictures?.length ? { pictures: row.pictures } : {}) };
    else if (row.type === 'shown') shown = { type: 'shown', key: row.key, pictures: row.pictures };
    else if (row.type === 'note') {
      if (row.because) {
        settle();
        if (row.because === 'said') place();
        out.push({ type: 'note', key: row.key, text: row.text });
      }
      else if (work) step(row);
    } else if (row.type === 'engine') {
      // The engine's last words, when it called nothing after them, are its report.
      const did = work as Extract<Block, { type: 'work' }> | null;
      const last = did?.steps[did.steps.length - 1];
      if (did && last?.type === 'say') {
        did.steps.pop();
        if (!did.steps.length) out.splice(out.indexOf(did), 1);
        out.push({ type: 'said', key: last.key, text: last.text });
      }
      if (shown) out.push(shown);
      shown = null;
      work = null;
    } else if (row.type === 'checking') {
      const block = checking(row.key);
      const part = block.parts.find((p) => p.name === row.name);
      if (part) part.ok = row.ok;
      else {
        block.parts.push({ name: row.name, ok: row.ok });
        block.parts.sort((a, b) => ORDER.indexOf(a.name) - ORDER.indexOf(b.name));
      }
    } else if (row.type === 'graded') {
      Object.assign(checking(row.key), { verdict: row.verdict, reasons: row.reasons });
      judged = true;
    } else if (row.type === 'state') {
      if (row.state === 'grading') checking(row.key);
      else if (row.state === 'opening') opening = true;
      else if (isMoving(row.state)) { if (row.state !== 'working') { settle(); judged = false; } }
      else {
        settle();
        place();
        // The checks have said how it went, unless this round ended without them or something broke after. A
        // proposed change that a round left as it was says nothing more.
        if (row.state === 'rejected' ? !judged : row.state === 'opened' ? opening || row.error : row.state !== 'graded' || row.error) {
          out.push({ type: 'end', key: row.key, state: row.state, text: row.error || '', pr_url: row.pr_url,
            ...(row.state === 'needs_input' ? asked : {}), ...(proposed ? { again: true } : {}) });
        }
        proposed ||= row.state === 'opened';
        opening = false;
        asked = {};
      }
    }
  }
  place();
  return out;
}

/** The block that says where the run stands. A message nobody has read yet says nothing of it. */
export const newest = (blocks: Block[]): Block | undefined =>
  [...blocks].reverse().find((b) => !(b.type === 'you' && b.unread));

const count = (n: number, one: string, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;
const times = (n: number) => (n === 1 ? 'once' : n === 2 ? 'twice' : `${n} times`);

/** What a stretch of work came to: "read 6 files, searched 3 times, wrote 1 file, ran tests twice". */
export function tally(steps: Row[]): string {
  const read = new Set<string>();
  const wrote = new Set<string>();
  let searched = 0;
  let tested = 0;
  let tried = 0;
  let opened = 0;
  let looked = 0;
  for (const s of steps) {
    if (s.type !== 'tool') continue;
    const path = String(s.args.path ?? s.name);
    if (s.name === 'read_repo_file') read.add(path);
    else if (s.name === 'search_repo' || s.name === 'list_repo_files') searched += 1;
    else if (/^(write|edit)_/.test(s.name) || s.name === 'add_architecture_entry') { if (s.result?.ok !== false) wrote.add(path); }
    else if (/tests|checks/.test(s.name)) tested += 1;
    else if (s.name === 'try_change') tried += 1;
    else if (s.name === 'open_page') opened += 1;
    else if (s.name === 'look_at') looked += 1;
  }
  return [read.size && `read ${count(read.size, 'file')}`, searched && `searched ${times(searched)}`,
    wrote.size && `wrote ${count(wrote.size, 'file')}`, tested && `ran tests ${times(tested)}`,
    tried && `tried it ${times(tried)}`, opened && `opened the page ${times(opened)}`, looked && `looked at pictures ${times(looked)}`].filter(Boolean).join(', ');
}

// --- the checks -------------------------------------------------------------------------------

const TITLES: Record<string, string> = {
  base_suite: "The agent's own tests",
  own_tests: "The change's tests",
  validators_bench: 'The answer checks',
  frontend: 'The page',
};
/** They run at the same time (stage 356) and are listed as here, whichever began first. */
const ORDER = Object.keys(TITLES);
export const checkTitle = (name: string): string => TITLES[name] || name.replace(/_/g, ' ');

/** What a harness check found. Its own last line is the end of a long report, which says nothing alone. */
const harness = (ok: boolean) => (ok ? 'They judge the recorded turns as before' : 'They judge the recorded turns differently now');

const PYTEST = /(\d+) passed, (\d+) failed, (\d+) errors, (\d+) skipped(?: \(pytest's report\))?/;
/** The gate's words for a reader who does not know its parts: "the agent's own tests: 2 failed, 40 passed". */
export function plain(reason: string): string {
  return reason
    .replace("the base commit's suite does not pass on this change: ", "the agent's own tests: ")
    .replace(/the base commit's harness check (\S+) does not pass on this change: .*/,
      (_all, name: string) => `${checkTitle(name).replace(/^The/, 'the')}: ${harness(false).replace(/^T/, 't')}`)
    .replace(/^the frontend: /, 'the page: ')
    .replace(/^outside the (plugin|core) scope: /, 'it may not change ')
    .replace(PYTEST, (_all, passed, failed, errors) => counts({ passed: +passed, failed: +failed, errors: +errors }))
    .replace(/^./, (c) => c.toUpperCase());
}

function counts(run: TestRun): string {
  const bad = (run.failed || 0) + (run.errors || 0);
  const good = `${(run.passed || 0).toLocaleString('en-US')} passed`;
  return bad ? `${bad.toLocaleString('en-US')} failed, ${good}` : good;
}

/** Where a change's files are, in words, the code first. Nobody chose beforehand what it would touch (stage 355). */
const PLACES: [RegExp, string][] = [
  [/^(rag_pipeline\/)?tests\/|\.check\.ts$/, 'tests'], [/^agent_runtime\/plugins\/packages\/([^/]+)\/.*/, 'the plugin $1'],
  [/^map-ui-prototype\//, 'this page'], [/^skills\//, 'skills'], [/^docs\/|\.md$/, 'documents'],
];
const SHOWN = ["the agent's own code", 'this page', 'the plugin', 'skills', 'tests', 'documents'];
export function placesOf(paths: string[]): string {
  const found = new Map<string, number>();
  for (const path of paths) {
    const place = PLACES.find(([rx]) => rx.test(path));
    const name = !place ? SHOWN[0] : place[1].includes('$1') ? path.replace(place[0], place[1]) : place[1];
    found.set(name, (found.get(name) || 0) + 1);
  }
  const rank = (name: string) => SHOWN.findIndex((s) => name.startsWith(s));
  const rows = [...found].sort(([a], [b]) => rank(a) - rank(b));
  return count(paths.length, 'file') + (rows.length ? `: ${rows.map(([name, n]) => (rows.length > 1 ? `${name} (${n})` : name)).join(', ')}` : '');
}

/** One check: `ok` is null when it did not run. `detail` is what it printed, where that was kept. */
export interface Check { key: string; title: string; ok: boolean | null; says: string; detail?: string }

/** The gate's report as the checks a person reads, in the order they ran. */
export function checksOf(report: GateReport): Check[] {
  const out: Check[] = [];
  const reasons = report.reasons || [];
  const { doc, tests, frontend: page } = report;
  const why = doc && !doc.ok ? doc.reason || 'It adds no entry to the record of changes.' : '';
  // The rules come first, and the tests run only on a change that keeps them.
  const broken = !tests || tests.skipped ? reasons.filter((r) => r !== why) : [];
  out.push({ key: 'scope', title: 'What it touches', ok: !broken.length,
    says: broken.map(plain).join(' ') || placesOf((report.changed || []).map((r) => r.path)) });
  if (doc) out.push({ key: 'doc', title: 'The record of why it was made', ok: doc.ok, says: plain(why) || 'It adds its entry' });
  const ran = (key: string, run: TestRun | undefined, more = '') => {
    if (!run) { out.push({ key, title: checkTitle(key), ok: null, says: 'Not run: the change has to keep the rules above first' }); return; }
    const said = (run.failures || []).map((f) => `${f.test}\n${f.output}`);
    const named = (run.failing || []).filter((t) => !(run.failures || []).some((f) => f.test === t));
    out.push({ key, title: checkTitle(key), ok: !!run.ok, says: (run.passed || run.failed || run.errors ? counts(run) : plain(run.summary || '')) + more,
      detail: [...said, ...(named.length ? [named.join('\n')] : [])].join('\n\n') || undefined });
  };
  const without = tests?.base_suite?.fail_on_base_too?.length || 0;
  ran('base_suite', tests?.base_suite, without ? `. ${without === 1 ? 'One fails' : `${without} fail`} without the change too` : '');
  const alone = tests?.own_tests_on_base;
  ran('own_tests', tests?.own_tests, alone?.ran && !alone.fails_without_the_change
    ? '. They pass without the change too, so they may not test it' : '');
  if (tests?.rewritten_tests) out.push({ key: 'rewritten', title: 'The tests it rewrote', ok: tests.rewritten_tests.ok,
    says: counts(tests.rewritten_tests), detail: (tests.rewritten_tests.failing || []).join('\n') || undefined });
  for (const h of tests?.harness || []) out.push({ key: h.name, title: checkTitle(h.name), ok: h.ok, says: harness(h.ok), detail: h.tail });
  if (page) {
    const rows = [...(page.tsc ? [{ ...page.tsc, name: 'tsc' }] : []), ...(page.base_checks || []), ...(page.own_checks || [])];
    const bad = rows.filter((r) => !r.ok);
    const itself = page.page;
    const wrong = Object.entries(itself?.wrong || {});
    const passed = `${count(rows.length - 1, 'check')} pass`;
    out.push({ key: 'frontend', title: checkTitle('frontend'), ok: page.ok,
      says: page.reason || (bad.length ? `${bad.map((r) => r.name).join(', ')} failed` : wrong.length ? plain(wrong.map(([what]) => what).join('; '))
        : itself ? `It builds${itself.opened ? ' and opens' : ''}, and ${passed}` : passed),
      detail: [...bad.map((r) => `${r.name}\n${r.tail || ''}`), ...wrong.map(([, said]) => said)].filter(Boolean).join('\n\n') || undefined });
  }
  return out;
}

// --- the pane's views -------------------------------------------------------------------------

export type View = 'talk' | 'files' | 'checks' | 'try' | 'propose';

/** The views that have something to show, in the order of the work. A proposed change keeps its pull request
 *  through every later round. */
export function viewsOf(job: AdminJob | undefined, state: string, files: number): View[] {
  return [
    ...(files ? ['files' as const] : []),
    ...(state === 'grading' || job?.report?.verdict ? ['checks' as const] : []),
    ...(files ? ['try' as const] : []),
    ...(job?.pr_url || state === 'graded' || state === 'opening' ? ['propose' as const] : []),
  ];
}

/** The conversation beside the view, or one at a time. A change being tried is a whole page, and 760
 *  is what that page needs to show its chat and its map side by side (src/App.tsx). */
export const TALK_W = 400;
export const fitsBoth = (width: number, view: View): boolean => width >= (view === 'try' ? 760 : 440) + TALK_W;

/** What the admin has to look at next, which is what a change opens on. */
const NEXT: Record<string, View> = { grading: 'checks', graded: 'try', rejected: 'checks', opening: 'propose', opened: 'propose' };

/** What the pane shows: `left` of the conversation (null: the conversation alone), and whether the
 *  conversation is there too. `picked` is the admin's own choice, while there is one; without one the
 *  conversation is always there, and its last card leads on to the rest. `last`: what was on the left
 *  until now, which stays while there is nothing newer to look at. */
export function layout(state: string, views: View[], width: number, picked: View | null,
                       last: View | null = null): { left: View | null; talk: boolean } {
  const has = (v: View | null | undefined): v is View => !!v && views.includes(v);
  const left = [picked, NEXT[state], last, views[0]].find(has) ?? null;
  if (left && fitsBoth(width, left)) return { left, talk: true };
  return has(picked) ? { left: picked, talk: false } : { left: null, talk: true };
}
