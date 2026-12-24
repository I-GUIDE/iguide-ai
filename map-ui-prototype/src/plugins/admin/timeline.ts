// What an admin run's pane shows, from what the server recorded (architecture stage 174). Pure
// functions, so `npm run check:admin` holds them without a page: the run's events made into the
// rows of a timeline (each tool call beside the result that answers it), a one-line reading of a
// call and of its result, and the change's unified diff split into files.
import type { DiffLine } from '../../components/DiffLines';

export interface AdminEvent {
  n: number; t: number; kind: string;
  state?: string; error?: string; pr_url?: string; task?: string; dry_run?: boolean;
  text?: string; calls?: { id?: string; name?: string; args?: Record<string, unknown> }[];
  id?: string; name?: string; ok?: boolean | null; result?: unknown;
  steps?: number; package?: string | null; written?: string[];
  verdict?: string; reasons?: string[]; head?: string; branch?: string; base?: string;
  round?: number; files?: string[]; partial?: boolean;
  because?: string; reason?: string; chars?: number; attempt?: number; temperature?: number | string | null;
  /** A message said while the run was under way: which of the run's messages it is. */
  index?: number;
  /** How many of the run's messages the engine has been told. */
  messages?: number;
  question?: string; options?: string[]; pictures?: Shown[];
}

/** A kept picture of the page, as the admin is shown it (stage 408). `shows`: what it is, in the engine's words;
 *  otherwise it is of the view that `steps`, `part` and `phone` name, and `before` is that view without the change. */
export interface Shown { picture: string; shows?: string; before?: string; steps?: Record<string, unknown>[]; part?: string; phone?: boolean }

export interface ToolRow {
  type: 'tool'; key: string; name: string; args: Record<string, unknown>; t: number;
  /** Absent while the call runs. */
  result?: { ok: boolean; value: unknown; t: number };
}
export type Row =
  | { type: 'state'; key: string; state: string; t: number; error?: string; pr_url?: string }
  | { type: 'say'; key: string; text: string; t: number }
  | { type: 'check'; key: string; text: string; t: number }
  | { type: 'engine'; key: string; ok: boolean; steps: number; written: string[]; error?: string; t: number }
  | { type: 'graded'; key: string; verdict: string; reasons: string[]; t: number }
  /** `because`: the run says this of itself to the admin (stage 346); without it, a detail. */
  | { type: 'note'; key: string; text: string; t: number; because?: string }
  /** A check of the grade, by its name in the gate's report: it begins, or ends with `ok` (stage 347). */
  | { type: 'checking'; key: string; name: string; ok?: boolean; t: number }
  /** `index`: it was said while the run was under way, and is read at the `heard` that counts it (stage 348). */
  | { type: 'user'; key: string; text: string; round: number; t: number; index?: number }
  | { type: 'heard'; key: string; messages: number; t: number }
  /** The engine's one question to the admin, which ends its round. */
  | { type: 'question'; key: string; text: string; options: string[]; pictures?: Shown[]; t: number }
  /** What the page looks like with the change as the engine left it. */
  | { type: 'shown'; key: string; pictures: Shown[]; t: number }
  | ToolRow;

/** The rows of the timeline, in the order things happened. A result is put on its call's row,
 *  so a call shows as running until its result arrives. */
export function buildRows(events: AdminEvent[]): Row[] {
  const rows: Row[] = [];
  const byCall = new Map<string, ToolRow>();
  for (const e of events) {
    const key = `e${e.n}`;
    if (e.kind === 'state' && e.state) rows.push({ type: 'state', key, state: e.state, t: e.t, error: e.error, pr_url: e.pr_url });
    else if (e.kind === 'say') {
      if (e.text && e.text.trim()) rows.push({ type: 'say', key, text: e.text.trim(), t: e.t });
      (e.calls || []).forEach((c, i) => {
        const row: ToolRow = { type: 'tool', key: `${key}.${i}`, name: c.name || '?', args: c.args || {}, t: e.t };
        rows.push(row);
        if (c.id) byCall.set(c.id, row);
      });
    } else if (e.kind === 'result') {
      const row = e.id ? byCall.get(e.id) : undefined;
      const result = { ok: e.ok !== false, value: e.result, t: e.t };
      if (row) row.result = result;
      else rows.push({ type: 'tool', key, name: e.name || '?', args: {}, t: e.t, result });
    } else if (e.kind === 'check' && e.text) rows.push({ type: 'check', key, text: e.text, t: e.t });
    else if (e.kind === 'engine') rows.push({ type: 'engine', key, ok: !!e.ok, steps: e.steps || 0, written: e.written || [], error: e.error, t: e.t });
    else if (e.kind === 'graded') rows.push({ type: 'graded', key, verdict: e.verdict || 'fail', reasons: e.reasons || [], t: e.t });
    else if (e.kind === 'cloned') rows.push({ type: 'note', key, text: `Cloned at ${(e.base || '').slice(0, 12)}`, t: e.t });
    else if (e.kind === 'committed') rows.push({ type: 'note', key, text: `Committed ${(e.head || '').slice(0, 12)} on ${e.branch || 'a branch'}${e.partial ? ' (what was written before it broke off, not graded)' : ''}`, t: e.t });
    else if (e.kind === 'user' && e.text) rows.push({ type: 'user', key, text: e.text, round: e.round || 2, t: e.t, index: e.index });
    else if (e.kind === 'heard') rows.push({ type: 'heard', key, messages: e.messages || 0, t: e.t });
    else if (e.kind === 'question' && e.question) rows.push({ type: 'question', key, text: e.question, options: e.options || [], pictures: e.pictures, t: e.t });
    else if (e.kind === 'shown' && e.pictures?.length) rows.push({ type: 'shown', key, pictures: e.pictures, t: e.t });
    else if (e.kind === 'carried') {
      const n = (e.files || []).length;
      rows.push({ type: 'note', key, text: n ? `Carried the change so far into the clone: ${n} file${n === 1 ? '' : 's'}` : 'There was no change to carry; starting from the base', t: e.t });
    } else if (e.kind === 'promote') rows.push({ type: 'note', key, text: 'Opening the graded change as it stands: no engine and no grade run again', t: e.t });
    else if (e.kind === 'stop') rows.push({ type: 'note', key, text: 'Stop requested', t: e.t });
    // What the run says of itself: it waits for its turn, or goes on by itself and why (stage 346).
    else if (e.kind === 'note' && e.text) rows.push({ type: 'note', key, text: e.text, t: e.t, because: e.because || 'said' });
    else if (e.kind === 'checking' && e.name) rows.push({ type: 'checking', key, name: e.name, ok: e.ok ?? undefined, t: e.t });
    else if (e.kind === 'runaway') rows.push({ type: 'note', key, text: runawayText(e), t: e.t });
  }
  return rows;
}

const str = (v: unknown) => (typeof v === 'string' ? v : v == null ? '' : JSON.stringify(v));

/** What a call does, as it runs and once it has. */
const VERBS: Record<string, [string, string]> = {
  read_repo_file: ['Reading', 'Read'], list_repo_files: ['Listing', 'Listed'], search_repo: ['Searching', 'Searched'],
  write_package_file: ['Writing', 'Wrote'], write_file: ['Writing', 'Wrote'],
  edit_package_file: ['Editing', 'Edited'], edit_file: ['Editing', 'Edited'],
  copy_attached: ['Putting into the change', 'Put into the change'],
  add_architecture_entry: ['Recording why', 'Recorded why'],
  run_package_tests: ['Testing', 'Tested'], run_tests: ['Testing', 'Tested'],
  check_change: ['Checking', 'Checked'], run_frontend_checks: ['Checking', 'Checked'],
  try_change: ['Trying', 'Tried'], open_page: ['Opening the page', 'Opened the page'], look_at: ['Looking at', 'Looked at'], ask_admin: ['Asking you', 'Asked you'],
};
export function callVerb(name: string, running = false): string {
  return VERBS[name]?.[running ? 0 : 1] || name.replace(/_/g, ' ');
}

/** What a call asked for, in a few words: the path it reads or writes, the pattern it searches. */
export function callSummary(name: string, args: Record<string, unknown>): string {
  const path = str(args.path);
  switch (name) {
    case 'read_repo_file': {
      const from = Number(args.start_line) || 1;
      return from > 1 ? `${path} from line ${from}` : path;
    }
    case 'list_repo_files': return `${str(args.directory) || '.'}${args.pattern ? ` matching ${str(args.pattern)}` : ''}`;
    case 'search_repo': return `/${str(args.pattern)}/ in ${str(args.directory) || '.'}${args.glob ? ` (${str(args.glob)})` : ''}`;
    case 'write_package_file': case 'write_file': return `${path} (${lines(lineCount(str(args.content)))})`;
    case 'edit_package_file': case 'edit_file': return path;
    case 'copy_attached': return `what you attached as ${str(args.name).replace(/^attached\//, '')}, at ${path}`;
    case 'add_architecture_entry': return firstLine(str(args.text));
    case 'run_package_tests': return str(args.package) || 'the package';
    case 'run_tests': return str(args.paths) || 'the tests near the change';
    case 'check_change': return 'the rules that need no test run';
    case 'run_frontend_checks': return 'the page';
    case 'try_change': return `\u201c${str(args.message)}\u201d`;
    case 'open_page': return [...(Array.isArray(args.steps) ? args.steps : []).map(stepSummary), args.part && `read \u201c${str(args.part)}\u201d`,
      args.phone && 'at a phone\u2019s width'].filter(Boolean).join(', ');
    case 'look_at': return `${(Array.isArray(args.pictures) ? args.pictures : []).map((p) => str(p).replace(/^attached\//, '')).join(', ')}: ${str(args.question)}`;
    case 'ask_admin': return str(args.question);
    default: return Object.entries(args).map(([k, v]) => `${k}=${str(v).slice(0, 40)}`).join(', ');
  }
}

/** One thing done on the page: `click “Tools”`, `type “Urbana” into “Search”`. */
const stepSummary = (step: Record<string, unknown>): string => Object.entries(step)
  .map(([does, what]) => `${does.replace('_', ' ')} \u201c${str(what)}\u201d`).join(' ');

/** The picture a step kept of the page, as the server names it (stage 350). */
export const pictureOf = (row: Row): string => {
  const made = row.type === 'tool' && row.name === 'open_page' ? (row.result?.value as { picture?: unknown } | null | undefined)?.picture : '';
  return typeof made === 'string' ? made : '';
};

/** What a picture that is shown to the admin is of: the engine's own words, or how that view is reached. */
export const captionOf = (s: Shown): string =>
  (s.shows || callSummary('open_page', { steps: s.steps, part: s.part, phone: s.phone }) || 'The page').replace(/^./, (c) => c.toUpperCase());

/** The picture of the last look in a stretch of work. An earlier one would show what is no longer so. */
export const lastPicture = (rows: Row[]): string => {
  const looks = rows.filter((r) => r.type === 'tool' && r.name === 'open_page' && r.result);
  return looks.length ? pictureOf(looks[looks.length - 1]) : '';
};

/** What came back, in a few words. A refusal reads as its error. */
export function resultSummary(name: string, value: unknown): string {
  if (value == null || typeof value !== 'object') return str(value).slice(0, 120);
  const r = value as Record<string, any>;
  if (r.ok === false && r.error) return String(r.error);
  switch (name) {
    case 'read_repo_file': {
      const from = r.from ?? 1, to = from + String(r.text || '').split('\n').length - 1;
      return `line${to > from ? `s ${from}–${to}` : ` ${from}`} of ${r.total_lines ?? '?'}`;
    }
    case 'list_repo_files': return `${r.count ?? 0} file${r.count === 1 ? '' : 's'}`;
    case 'search_repo': return `${r.count ?? (r.matches || []).length} match${(r.count ?? 0) === 1 ? '' : 'es'}`;
    case 'write_package_file': case 'write_file': return `${r.replaced ? 'replaced' : 'created'}, ${lines(r.lines ?? '?')}`;
    case 'edit_package_file': case 'edit_file': return 'edited';
    case 'copy_attached': return `${(r.bytes ?? 0).toLocaleString('en-US')} bytes`;
    case 'add_architecture_entry': return `appended ${r.appended_chars ?? '?'} characters`;
    case 'run_package_tests': case 'run_tests': case 'run_frontend_checks':
      return r.summary || `${r.passed ?? 0} passed, ${r.failed ?? 0} failed`;
    case 'check_change': return r.ok ? 'in order' : (r.reasons || []).join('; ') || 'not in order';
    case 'try_change': return usedTools((r.calls || []).map((c: { tool: string }) => c.tool));
    case 'open_page': return r.cut_off_at_an_edge?.length ? `cut off at an edge: ${r.cut_off_at_an_edge.join(', ')}` : 'no errors';
    case 'look_at': case 'ask_admin': return '';
    default: return r.ok === false ? 'failed' : 'done';
  }
}

/** What the changed agent did with a message, by the tools it called. */
export function usedTools(tools: string[]): string {
  return tools.length ? `used ${[...new Set(tools)].join(', ')}` : 'used no tool';
}

/** The engine's model ran away and the reply was stopped (stage 305): what happened, and what
 *  the host does next. */
export function runawayText(e: AdminEvent): string {
  const why = e.reason === 'length' ? 'went on past the length limit' : 'kept repeating itself';
  const size = `${(e.chars ?? 0).toLocaleString('en-US')} characters`;
  return e.attempt === 2
    ? `The model's reply ${why} again at the provider's default temperature (${size}): the run stops for your input`
    : `The model's reply ${why} without calling a tool (${size}): stopped, asking once more at the provider's default temperature`;
}

const lines = (n: number | string) => `${n} line${n === 1 ? '' : 's'}`;
function lineCount(text: string): number {
  return text ? text.split('\n').length - (text.endsWith('\n') ? 1 : 0) : 0;
}
function firstLine(text: string): string {
  const line = text.split('\n').map((l) => l.trim()).find((l) => l) || '';
  return line.replace(/^#+\s*/, '').slice(0, 90);
}

export interface DiffFile { path: string; added: number; removed: number; isNew: boolean; lines: DiffLine[] }

/** A `git diff --stat --patch` split into files. The stat before the first file is dropped: the
 *  counts are read from the lines themselves, so a cut diff still counts what it shows. */
export function parseDiff(diff: string): DiffFile[] {
  const files: DiffFile[] = [];
  let cur: DiffFile | null = null;
  let inHunk = false;
  for (const line of (diff || '').split('\n')) {
    const head = /^diff --git a\/(.+?) b\/(.+)$/.exec(line);
    if (head) {
      cur = { path: head[2], added: 0, removed: 0, isNew: false, lines: [] };
      files.push(cur); inHunk = false;
      continue;
    }
    if (!cur) continue;
    if (line.startsWith('@@')) { inHunk = true; cur.lines.push({ kind: 'hunk', text: line }); continue; }
    if (!inHunk) {
      if (line.startsWith('new file mode')) cur.isNew = true;
      if (line.startsWith('Binary files')) cur.lines.push({ kind: 'meta', text: 'Not text, so it is not shown here.' });
      continue;                 // index, ---, +++ and mode lines say nothing the header does not
    }
    if (line.startsWith('+')) { cur.added += 1; cur.lines.push({ kind: 'add', text: line.slice(1) }); }
    else if (line.startsWith('-')) { cur.removed += 1; cur.lines.push({ kind: 'del', text: line.slice(1) }); }
    else if (line.startsWith('\\')) cur.lines.push({ kind: 'meta', text: line });
    else if (line.startsWith('… (cut at')) cur.lines.push({ kind: 'meta', text: line });   // admin_run.change_diff's note
    else cur.lines.push({ kind: 'ctx', text: line.slice(1) });
  }
  // A trailing blank from the final newline is not a context line.
  for (const f of files) {
    while (f.lines.length && f.lines[f.lines.length - 1].kind === 'ctx' && f.lines[f.lines.length - 1].text === '') f.lines.pop();
  }
  return files;
}
