import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import type { ComponentType } from 'react';
import { describeCall, type AgentQuestion } from '../question';
import type { CodeProgress, FileRecord, ModelCatalogue, TraceLine } from '../agentClient';
import { runBarTitle } from '../codeRun';
import { SUGGESTIONS } from '../suggestions';
import { groupedSources, sourceHref, sourceThumb, type SourceGroup } from '../answerFormat';
import { hiddenNote } from '../modelChoice';
import { host } from '../shell/host';
import { SlotList, useShell } from '../shell/ShellContext';
import type { ComposerApi } from '../shell/plugin';
import { copyText, isMenuKey, openMenu, type MenuEntry } from '../contextMenu';

/** A file the user attached to a message. `preview` is a blob URL for an image, made in this tab
 *  (gone after a reload, when the thumbnail is fetched from `download_url` instead). */
export interface Attachment {
  name: string;
  size?: number;
  image?: boolean;
  file_id?: string;
  download_url?: string;
  preview?: string;
}

/** A file waiting in the composer: held in the page, uploaded only when the message is sent. */
export interface Attaching { file: File; preview?: string }

/** An earlier message being edited (stage 183): its place in the transcript, and the files it
 *  had that the user kept. Sending replaces it and every message after it. */
export interface EditRequest { index: number; keep: Attachment[] }

export interface ChatMessage {
  role: 'user' | 'agent';
  text?: string;
  /** A line the page wrote about the conversation, not part of it (stage 183.1): a refused edit,
   *  what a reopened conversation could not bring back. Shown, never saved or counted. */
  notice?: boolean;
  /** What the user attached to this message (user messages only). */
  attachments?: Attachment[];
  html?: string;
  /** The answer's markdown, kept beside its `html` so a reopened conversation is rendered by
   *  today's renderer rather than the one it was saved under (see rerenderMessages). */
  markdown?: string;
  trace?: TraceLine[];
  artifacts?: FileRecord[];
  layers?: { id: string; label: string; source: string }[];
  response?: any;
  streaming?: boolean;
  /** The question this turn ended on, when it ended on one (question.ts). Its options are
   *  buttons while it is the last message; once the user has replied it is just text. */
  question?: AgentQuestion;
  /** The sandbox run in progress, from its heartbeat; `at` is when that beat arrived. */
  progress?: CodeProgress & { at: number };
}

export type Mode = 'live' | 'local';
export interface AgentCfg { endpoint: string; uploadEndpoint: string; apiKey: string;
                            model?: string; provider?: string; reasoningEffort?: string;
                            orchestration?: string;
                            validation?: string }

// How tall the composer may grow before it starts scrolling. Four lines holds every staged
// operation question, and stops a pasted wall of text from eating the conversation above it.
const COMPOSER_MAX_ROWS = 4;

interface Props {
  messages: ChatMessage[];
  busy: boolean;
  models: ModelCatalogue | null;
  mode: Mode;
  cfg: AgentCfg;
  showSettings: boolean;
  resolveUrl: (u: string) => string;
  /** Sends a message with the files waiting in the composer. A promise of `false` means it was
   *  not sent (the upload failed), and the files go back into the composer. */
  onSend: (text: string, files?: Attaching[], edit?: EditRequest) => void | Promise<boolean | void>;
  /** Whether an earlier message can be edited here (the live agent); off hides the button. */
  canEdit?: boolean;
  onStop: () => void;
  onUpload: (files: File[]) => void;
  /** Fetches one of the agent's files as a blob URL (a saved image's thumbnail). */
  loadFile?: (url: string) => Promise<string>;
  onSetMode: (m: Mode) => void;
  onSetCfg: (c: AgentCfg) => void;
  /** A question handed in from outside the composer (the Demos sidebar): put in the composer,
   *  or sent as if typed when `send` is set. `n` changes on every hand-off, so the same question
   *  twice is two hand-offs. */
  seed?: { text: string; n: number; send: boolean } | null;
}

const GROUP_LABEL: Record<SourceGroup, string> = {
  internal: 'I-GUIDE knowledge base', external: 'External open-data catalogs', web: 'Open web',
};
const isImg = (f: FileRecord) => f.kind === 'image' || /\.(png|jpe?g|gif|webp|bmp|avif)$/i.test(f.filename || f.download_url || '');

function Sources({ response }: { response: any }) {
  const groups = groupedSources(response);
  const order: SourceGroup[] = ['internal', 'external', 'web'];
  if (!order.some((k) => groups[k].length)) return null;
  return (
    <div className="srcs">
      <h4>Sources used</h4>
      {order.filter((k) => groups[k].length).map((k) => (
        // Collapsed by default: three groups expanded pushed the answer far up the panel, and
        // sources are a thing you consult, not a thing you read. <details> matches the Reasoning
        // block above and gives keyboard + screen-reader behaviour for free.
        <details key={k} className="grp">
          <summary className="hd">{GROUP_LABEL[k]}<span className="n">{groups[k].length} item{groups[k].length === 1 ? '' : 's'}</span><span className="chev">▾</span></summary>
          {groups[k].slice(0, 12).map((s, i) => {
            const title = String(s.title || s.doc_id || '(untitled)');
            // sourceHref, not s.url: internal knowledge elements carry no url of their own and
            // would otherwise render as plain text while external hits beside them are links.
            const url = sourceHref(s);
            const snip = String(s.abstract || s.snippet || s.contents || '').trim();
            const thumb = sourceThumb(s);
            const body = (
              <>
                <div className="t">{/^https?:\/\//i.test(url) ? <a href={url} target="_blank" rel="noopener noreferrer">{title}</a> : title}</div>
                {snip && <div className="sn">{snip.length > 260 ? snip.slice(0, 260) + '…' : snip}</div>}
              </>
            );
            // No thumbnail -> exactly today's text row. One that fails to load removes itself,
            // so a dead image url degrades to the same row rather than a broken-image icon.
            if (!thumb) return <div key={i} className="it">{body}</div>;
            return (
              <div key={i} className="it has-thumb">
                <img className="th" src={thumb} alt="" loading="lazy" decoding="async"
                     referrerPolicy="no-referrer"
                     onError={(e) => { e.currentTarget.remove(); }} />
                <div className="bd">{body}</div>
              </div>
            );
          })}
          {groups[k].length > 12 && <div className="sn">+{groups[k].length - 12} more not shown</div>}
        </details>
      ))}
    </div>
  );
}

/** One rendered row: a line, plus any lines folded underneath it. */
type Row = { line: TraceLine; folded?: TraceLine[] };

/** What the transcript SHOWS, folded from what it stored.
 *
 * Two ladders, both of which used to print in full. A ReAct round emits an "asking the model"
 * line before every tool call — eight identical rows naming the same model, between the rows
 * that said what actually happened; only the first survives, because the model is worth
 * stating once. And the graph narrates its own traversal: measured on a one-tool turn, nine of
 * fifteen rows were routing bookkeeping ("Routing the request", "Routed to orchestrate",
 * "Orchestrator agent started", "supervisor -> analyze (decision)", "Running analysis
 * workflow"), five to start and four to stop, against three rows that carried information.
 * A consecutive run of those collapses to its first line with the rest one click away.
 *
 * The first line, not the last, because a run opens by saying what is beginning — the last
 * line of the closing run is "Supervisor graph completed", which is the least useful string
 * in the set.
 *
 * Folded at RENDER, not at ingest. The array keeps every event, so the stored transcript stays
 * complete and a later reader is not looking at an edited record. */
export function foldTrace(trace: TraceLine[]): Row[] {
  let seenModelLine = false;
  const kept = trace.filter((t) => {
    if (t.kind !== 'llm') return true;
    if (seenModelLine) return false;
    seenModelLine = true;
    return true;
  });
  const rows: Row[] = [];
  for (const line of kept) {
    const prev = rows[rows.length - 1];
    if (line.kind === 'node' && prev && prev.line.kind === 'node') {
      (prev.folded ||= []).push(line);
    } else {
      rows.push({ line });
    }
  }
  return rows;
}

/** How many rows the transcript shows: one per fold row plus the rows folded under it. */
export function visibleSteps(trace: TraceLine[]): number {
  return foldTrace(trace).reduce((n, r) => n + 1 + (r.folded?.length || 0), 0);
}

// How much of a trace line shows before it is clamped. A traceback or a tool's argument dict
// runs to hundreds of characters, and a transcript where every row is a paragraph is unreadable
// — but the interesting half of a stack trace is the part that got cut. Clamped, clickable.
const TRACE_CLAMP = 140;

/** What the agent is doing now, for a folded trace: its latest step, in words. */
export function currentStatus(trace: TraceLine[]): string {
  const last = [...trace].reverse().find((t) => (t.text || '').trim());
  const text = (last?.text || '').replace(/\s+/g, ' ').trim();
  if (!text) return 'thinking…';
  return text.length > STATUS_CLAMP ? `${text.slice(0, STATUS_CLAMP)}…` : text;
}
const STATUS_CLAMP = 90;
const stepCount = (n: number) => `${n} step${n === 1 ? '' : 's'}`;

const IMAGE_EXT = /\.(png|jpe?g|gif|webp|bmp|svg)$/i;
export function isImageFile(f: { name: string; type?: string }): boolean {
  return (f.type || '').startsWith('image/') || IMAGE_EXT.test(f.name);
}

function sizeText(n?: number): string {
  if (n == null) return '';
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${Math.round(n / 1024)} KB`;
  return `${(n / (1024 * 1024)).toFixed(1)} MB`;
}

/** One file waiting in the composer: an image as a thumbnail, anything else as a chip. */
function AttachChip({ name, size, preview, onRemove }: { name: string; size?: number; preview?: string;
                                                        onRemove: () => void }) {
  return (
    <div className={`attach-chip${preview ? ' img' : ''}`} title={name}>
      {preview ? <img src={preview} alt={name} /> : (
        <>
          <FileIcon name={name} />
          <span className="attach-text"><span className="attach-name">{name}</span>
            {size != null && <span className="attach-size">{sizeText(size)}</span>}</span>
        </>
      )}
      <button type="button" className="attach-x" onClick={onRemove} aria-label={`Remove ${name}`} title="Remove">×</button>
    </div>
  );
}

/** A sent image: the tab's own copy while it lasts, else fetched from the agent. */
function SentImage({ a, loadFile }: { a: Attachment; loadFile?: (url: string) => Promise<string> }) {
  const [src, setSrc] = useState(a.preview || '');
  const [failed, setFailed] = useState(false);
  const fetchIt = () => {
    if (!a.download_url || !loadFile) { setFailed(true); return; }
    loadFile(a.download_url).then(setSrc, () => setFailed(true));
  };
  useEffect(() => { if (!a.preview) fetchIt(); }, [a.preview, a.download_url]);  // eslint-disable-line react-hooks/exhaustive-deps
  if (failed || !src) {
    return <div className="sent-file"><FileIcon name={a.name} /><span className="attach-name">{a.name}</span></div>;
  }
  return <img className="sent-img" src={src} alt={a.name} title={a.name}
              onError={() => { if (src === a.preview && a.download_url) fetchIt(); else setFailed(true); }} />;
}

/** The files a user message carried, above its bubble. */
function SentFiles({ files, loadFile }: { files: Attachment[]; loadFile?: (url: string) => Promise<string> }) {
  return (
    <div className="sent-files">
      {files.map((a, i) => a.image
        ? <SentImage key={i} a={a} loadFile={loadFile} />
        : <div className="sent-file" key={i} title={a.name}><FileIcon name={a.name} />
            <span className="attach-text"><span className="attach-name">{a.name}</span>
              {a.size != null && <span className="attach-size">{sizeText(a.size)}</span>}</span></div>)}
    </div>
  );
}

function TraceRow({ row, debug }: { row: Row; debug?: boolean }) {
  const { folded } = row;
  // Debug mode shows each step as recorded (the raw tool call); the default shows it in words.
  const line = debug && row.line.raw ? { ...row.line, text: row.line.raw } : row.line;
  const long = line.text.length > TRACE_CLAMP;
  const run = folded?.length || 0;
  // TWO independent states, because the two things a row can hide are not the same thing.
  // A run of steps starts SHOWN: this trace is read to find out what the agent did, and a
  // reader who has to click to see the steps is being asked to guess whether there is
  // anything behind the click. Collapsing is the deliberate act, not expanding.
  // A long message still starts CLAMPED — that one hides a 4000-char traceback or an argument
  // dict, and printing those in full is what made the transcript unreadable to begin with.
  const [openRun, setOpenRun] = useState(true);
  const [openText, setOpenText] = useState(false);
  const toggle = run > 0 ? () => setOpenRun((v) => !v) : () => setOpenText((v) => !v);
  const open = run > 0 ? openRun : openText;
  const expandable = long || run > 0;
  const label = run > 0
    ? (openRun ? 'Collapse these steps' : `Show ${run} more step${run === 1 ? '' : 's'}`)
    : (openText ? 'Collapse' : 'Show the whole message');
  return (
    <>
      <div
        className={`ln ${line.kind || ''}${expandable ? ' clampable' : ''}${open ? ' open' : ''}`}
        onClick={expandable ? toggle : undefined}
        role={expandable ? 'button' : undefined}
        tabIndex={expandable ? 0 : undefined}
        onKeyDown={expandable ? (e) => {
          if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); toggle(); }
        } : undefined}
        title={expandable ? label : undefined}
      >
        {openText || !long ? line.text : `${line.text.slice(0, TRACE_CLAMP)}…`}
        {run > 0 && <span className="more">{openRun ? `−${run}` : `+${run}`}</span>}
      </div>
      {openRun && folded?.map((f, i) => (
        <div className={`ln ${f.kind || ''} sub`} key={i}>{f.text}</div>
      ))}
    </>
  );
}

/** The name to show for a download — never the placeholder.
 *
 * `collectDownloads` fills `filename` with the literal string "download" when a tool result
 * carried a url and an id but no name, and several tools did exactly that — so a list of four
 * artifacts read "download · download · download · download". The tools now send their names;
 * this is the fallback for anything that still does not, and an id is at least unique and
 * traceable where a repeated word is neither. */
function displayName(f: FileRecord): string {
  const n = (f.filename || '').trim();
  if (n && n.toLowerCase() !== 'download') return n;
  return f.file_id ? `unnamed file (${f.file_id})` : 'unnamed file';
}

/** Extension-aware file glyph. Inline SVG rather than an emoji or an icon font: it inherits
 *  currentColor, so it stays legible in both themes without a second asset to load. */
function FileIcon({ name }: { name: string }) {
  const ext = (name.split('.').pop() || '').toLowerCase();
  const tag = ({ tif: 'TIF', tiff: 'TIF', png: 'PNG', jpg: 'JPG', jpeg: 'JPG', csv: 'CSV',
                 geojson: 'GEO', json: 'JSON', npz: 'NPZ', zip: 'ZIP', pdf: 'PDF',
                 txt: 'TXT', md: 'MD', html: 'HTM' } as Record<string, string>)[ext] || '';
  return (
    <svg className="dl-ico" viewBox="0 0 24 24" width="18" height="18" aria-hidden="true"
         focusable="false">
      {/* A page with its corner turned. Two paths so the fold reads at 18px, where a single
          outline with a diagonal notch turns to mush. */}
      <path d="M14 2.5H7A1.5 1.5 0 0 0 5.5 4v16A1.5 1.5 0 0 0 7 21.5h10a1.5 1.5 0 0 0 1.5-1.5V7z"
            fill="none" stroke="currentColor" strokeWidth="1.4" strokeLinejoin="round" />
      <path d="M14 2.5V7h4.5" fill="none" stroke="currentColor" strokeWidth="1.4"
            strokeLinejoin="round" />
      {tag && <text x="12" y="17.4" textAnchor="middle" className="dl-ext">{tag}</text>}
    </svg>
  );
}

// After this long a run is offered a Stop of its own: three minutes of a spinner reads as hung.
const NUDGE_AFTER_S = 90;

const REVIEW_STATE: Record<string, string> = {
  waiting: 'review starts shortly',
  reviewing: 'being reviewed',
  ok: 'review found no critical problem',
  critical: 'review flagged a problem',
  stopped: 'review stopped it',
  failed: 'review unavailable',
};

function clock(s: number): string {
  const t = Math.max(0, Math.floor(s));
  return `${Math.floor(t / 60)}:${String(t % 60).padStart(2, '0')}`;
}

/** The sandbox run in progress: what it is, how long it has had of its limit, and the review.
 *  The heartbeat arrives every few seconds; the clock between beats is counted here. */
function CodeRunBar({ progress, onStop }: { progress: CodeProgress & { at: number };
                                            onStop?: () => void }) {
  const [now, setNow] = useState(Date.now());
  useEffect(() => {
    const id = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(id);
  }, []);
  const elapsed = (progress.elapsed_s || 0) + (now - progress.at) / 1000;
  const limit = progress.timeout_s || 0;
  const share = limit ? Math.min(1, elapsed / limit) : 0;
  const review = REVIEW_STATE[progress.review || ''];
  return (
    <div className="coderun" role="status" aria-live="polite">
      <div className="coderun-line">
        <span className="coderun-what">{runBarTitle(progress)}</span>
        <span className="coderun-time">{clock(elapsed)}{limit ? ` of ${clock(limit)}` : ''}</span>
      </div>
      {limit > 0 && <div className="coderun-track"><div className="coderun-fill" style={{ width: `${share * 100}%` }} /></div>}
      {review && <div className="coderun-review">{review}</div>}
      {elapsed >= NUDGE_AFTER_S && onStop && (
        <div className="coderun-nudge">
          This run is taking a while. Stopping it ends the turn; anything already on the map stays.
          <button type="button" className="coderun-stop" onClick={onStop}>Stop</button>
        </div>
      )}
    </div>
  );
}

const TRACE_DEBUG_KEY = 'iguide.trace.debug';

function readTraceDebug(): boolean {
  try { return localStorage.getItem(TRACE_DEBUG_KEY) === '1'; } catch { return false; }
}

/** Detailed (default): each step in words, with the model's reason above its calls. Debug: the
 *  raw tool calls as recorded. A per-browser choice, kept across reloads. */
function useTraceDebug(): [boolean, () => void] {
  const [debug, setDebug] = useState(readTraceDebug);
  const toggle = () => setDebug((v) => {
    try { localStorage.setItem(TRACE_DEBUG_KEY, v ? '0' : '1'); } catch { /* private window */ }
    return !v;
  });
  return [debug, toggle];
}

/** The choices of a question the agent asked. A choice is sent as the user's next message, the
 *  same as typing it, so a client without these buttons loses nothing. Shown only while the
 *  question is the last thing said: after a reply it is history, and a stale button would send
 *  an answer to a question nobody is asking any more. */
function QuestionChoices({ q, onAnswer, disabled }: { q: AgentQuestion; onAnswer: (text: string) => void;
                                                     disabled: boolean }) {
  return (
    <div className="question" role="group" aria-label="Answer the question">
      {q.kind === 'approval' && q.call && (
        <code className="question-call" title="The step waiting for your approval">{describeCall(q.call)}</code>
      )}
      {q.options.length > 0 && (
        <div className="question-options">
          {q.options.map((o) => (
            <button key={o.label} type="button" className="question-option" disabled={disabled}
                    title={o.description} onClick={() => onAnswer(o.label)}>
              {o.label}
            </button>
          ))}
        </div>
      )}
      <p className="question-hint">
        {q.options.length ? 'Pick one, or type your own answer below.' : 'Type your answer below.'}
      </p>
    </div>
  );
}

function AgentTurn({ m, index, resolveUrl, onStop, onAnswer, awaiting }: {
  m: ChatMessage; index?: number; resolveUrl: (u: string) => string; onStop?: () => void;
  /** Sends a choice as the next message. */
  onAnswer?: (text: string) => void;
  /** This turn's question is still waiting for the user (it is the last message). */
  awaiting?: boolean;
}) {
  const [debug, toggleDebug] = useTraceDebug();
  const imgs = (m.artifacts || []).filter(isImg).filter((f) => !(m.html || '').includes(f.file_id));
  const files = (m.artifacts || []).filter((f) => !isImg(f));
  const hasBody = m.html || m.text;
  // What plugins add to this card (the map's "this layer did not draw").
  const sections = host.list('answer.sections').filter((sec) => sec.has(m));
  return (
    <div className="turn" data-msg={index}>
      <div className="ai-label">I-GUIDE AI{m.streaming && <span className="spin" />}</div>
      {m.trace && m.trace.length > 0 && (
        // Folded by default (user, 2026-12-03), while it runs too: the header says what the agent
        // is doing now, and one click shows every step. Not tied to `streaming`, so a trace the
        // reader opened stays open when the answer arrives.
        <details className="reason">
          {/* The tally counts what is SHOWN. Counting the stored array called a turn with seven
              tool calls "28 steps", most of them the folded model lines. */}
          {/* Counts what is SHOWN, and runs now show expanded — so this is every row again,
              minus the folded model ladder. Counting the collapsed rows instead called a
              fifteen-row transcript "7 steps" while fifteen rows sat under it. */}
          <summary>Reasoning<span className="tally">{m.streaming ? currentStatus(m.trace) : stepCount(visibleSteps(m.trace))}</span><span className="chev">▾</span></summary>
          <div className="body">
            {m.trace.some((t) => t.raw) && (
              <button type="button" className="trace-mode" onClick={toggleDebug} aria-pressed={debug}
                      title="Debug mode shows each tool call with its raw arguments">
                {debug ? 'Show steps in words' : 'Show raw calls'}
              </button>
            )}
            {foldTrace(m.trace).map((r, j) => <TraceRow key={j} row={r} debug={debug} />)}
          </div>
        </details>
      )}
      {m.streaming && m.progress && <CodeRunBar progress={m.progress} onStop={onStop} />}
      {(hasBody || imgs.length > 0 || m.response || sections.length > 0) && (
        <div className="answer-card">
          {m.html ? <div className="md" dangerouslySetInnerHTML={{ __html: m.html }} /> : m.text ? <div className="md"><p>{m.text}</p></div> : null}
          {m.streaming && !m.html && <span className="cursor">▋</span>}
          {m.question && awaiting && !m.streaming && onAnswer && (
            <QuestionChoices q={m.question} onAnswer={onAnswer} disabled={false} />
          )}
          {sections.map((sec, i) => <sec.Component key={i} m={m} />)}
          {imgs.length > 0 && (
            <div className="art-imgs">
              {imgs.map((f) => (
                <figure className="art" key={f.file_id}>
                  <a href={resolveUrl(f.download_url)} target="_blank" rel="noopener noreferrer"><img src={resolveUrl(f.download_url)} alt={f.filename} loading="lazy" /></a>
                  <figcaption><span className="nm">{f.filename}</span></figcaption>
                </figure>
              ))}
            </div>
          )}
          {files.length > 0 && (
            // Folded by default (user, 2026-10-16): a turn can return a dozen files (scripts,
            // tables, layers), and the full list pushed the sources and the next turn off screen.
            // The header says how many there are; one click opens the list.
            <details className="dl">
              <summary className="dl-head">
                {files.length === 1 ? 'Download' : 'Downloads'}
                <span className="dl-count">{files.length} {files.length === 1 ? 'file' : 'files'}</span>
                <span className="chev">▾</span>
              </summary>
              <div className="dl-list">
                {files.map((f) => (
                  <a className="dl-item" key={f.file_id} href={resolveUrl(f.download_url)}
                     target="_blank" rel="noopener noreferrer" title={displayName(f)}>
                    <FileIcon name={displayName(f)} />
                    <span className="dl-name">{displayName(f)}</span>
                  </a>
                ))}
              </div>
            </details>
          )}
          {m.response && <Sources response={m.response} />}
        </div>
      )}
    </div>
  );
}

// How far from the bottom still counts as being AT the bottom. Never assume exactly 0:
// sub-pixel rounding and fractional device pixel ratios leave a residue of a pixel or two, and
// a reader a hair off the bottom still means "keep following".
const BOTTOM_SLACK_PX = 32;

export function ChatPanel(p: Props) {
  const [text, setText] = useState('');
  const [pending, setPending] = useState<Attaching[]>([]);
  const [sent, setSent] = useState(0);
  // The earlier message being edited, if one is (stage 183). Its files the user keeps are shown
  // as chips beside the new ones, and are sent again without uploading.
  const [editing, setEditing] = useState<EditRequest | null>(null);
  const shell = useShell();
  // The chat's own starter questions, unless a plugin has others for what is open now (a
  // panel's), and not on a tab that brings its own (the Workflows steps).
  const starters = host.list('chat.starters').map((pick) => pick(shell)).find((x) => x) ?? SUGGESTIONS;
  // A hook per entry; the list is fixed once the plugins have loaded, so the calls keep their order.
  const pluginPlaceholder = host.list('composer.placeholder').map((e) => e.usePlaceholder()).find((x) => x) ?? null;
  const showStarters = host.keyed('tabs', shell.tab)?.starters !== false;
  const composer: ComposerApi = {
    busy: p.busy, sent,
    stage: (t) => setText(t),
    focus: () => taRef.current?.focus(),
  };
  const scrollRef = useRef<HTMLDivElement>(null);
  // The composer grows with what is in it, to a ceiling of COMPOSER_MAX_ROWS lines. It was a
  // fixed 40px: a staged operation question runs to two or three lines, so the question you
  // were about to ask scrolled out of sight above the caret and could not be read before it was
  // sent — which is the entire point of staging it instead of firing it.
  const taRef = useRef<HTMLTextAreaElement>(null);
  // Whether the transcript is FOLLOWING new content. True while the reader is at the bottom,
  // false once they scroll up to read something. A ref, not state: it changes on every scroll
  // event and nothing renders from it, so re-rendering the transcript on each one would be
  // pure waste during a stream.
  const pinnedRef = useRef(true);
  // Until when a scroll may be treated as the READER's. Not every scroll event is one: the
  // browser re-anchors the scroll position by itself as streaming content reflows above the
  // viewport, and an earlier version of this took those for the reader scrolling away and
  // detached — permanently, because only a scroll back to the bottom re-attaches, and the
  // reader had never scrolled at all. So a scroll can only DETACH while the reader is
  // demonstrably driving; anything else can only ever re-attach.
  const drivingUntilRef = useRef(0);

  // Generous, to cover trackpad momentum after the last wheel event. Harmless if it is too
  // long: the only scrolls this window admits are ones that land away from the bottom, and a
  // programmatic follow always lands AT it.
  const markDriving = () => { drivingUntilRef.current = Date.now() + 1200; };

  const isAtBottom = () => {
    const el = scrollRef.current;
    if (!el) return true;
    return el.scrollHeight - el.scrollTop - el.clientHeight <= BOTTOM_SLACK_PX;
  };

  const onScroll = () => {
    // Landing at the bottom always re-attaches, whoever caused it.
    if (isAtBottom()) { pinnedRef.current = true; return; }
    // Away from the bottom detaches only if the reader put it there.
    if (Date.now() < drivingUntilRef.current) pinnedRef.current = false;
  };

  useEffect(() => {
    const el = scrollRef.current;
    // Follow only when the reader is already at the bottom. This used to scroll
    // unconditionally, and with the full trace on it fires constantly — every reasoning step
    // patches `messages` with a new array — so reading anything above the fold was impossible:
    // the view was dragged back down mid-sentence every few hundred milliseconds. It fired
    // even with the reasoning block COLLAPSED, because the steps still change the array
    // whether or not anything visible grew.
    if (!el || !pinnedRef.current) return;
    // Instant, not smooth. A smooth scroll animates THROUGH positions that are not at the
    // bottom, and the handler below would read those as the reader moving away and unpin — so
    // the next step would silently stop following. Nothing looks smooth anyway when steps
    // arrive faster than the animation can finish.
    el.scrollTop = el.scrollHeight;
  }, [p.messages, p.busy]);

  // The pane's width is the user's now, and a narrower chat re-wraps every paragraph taller
  // while the browser holds scrollTop: a transcript that was following new content silently ends
  // up short of the bottom, and only a scroll back down re-attaches it. Re-assert the follow when
  // the WIDTH changes — height changes are the stream's business, handled above — and only when
  // it was already following, so a reader who scrolled up is never yanked down.
  useEffect(() => {
    const el = scrollRef.current;
    if (!el || typeof ResizeObserver === 'undefined') return;
    let w = el.clientWidth;
    const ro = new ResizeObserver(() => {
      if (el.clientWidth === w) return;
      w = el.clientWidth;
      if (pinnedRef.current) el.scrollTop = el.scrollHeight;
    });
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  // Runs before paint, so a staged question that needs three lines is never shown at one and
  // then jumped. Measured from the element's own computed style rather than from hardcoded
  // pixels, so changing the composer's font or padding cannot silently move the ceiling.
  useLayoutEffect(() => {
    const el = taRef.current;
    if (!el) return;
    const cs = getComputedStyle(el);
    const line = parseFloat(cs.lineHeight) || 22;
    const max = line * COMPOSER_MAX_ROWS
      + parseFloat(cs.paddingTop) + parseFloat(cs.paddingBottom);
    const wasScrolledTo = el.scrollTop;
    // Collapse first. scrollHeight on an element already tall enough reports the ELEMENT, not
    // the content, so without this the box would only ever grow and never shrink back — most
    // visibly after sending, when the text is gone but the height would remain.
    el.style.height = 'auto';
    const needed = el.scrollHeight;
    el.style.height = `${Math.min(needed, max)}px`;
    // Only scroll once the ceiling is actually reached; below it there is nothing to scroll and
    // a permanent scrollbar steals a few pixels from the text on some platforms.
    el.style.overflowY = needed > max ? 'auto' : 'hidden';
    if (needed > max) {
      // Measuring costs the scroll position: collapsing to `auto` removes the overflow, which
      // zeroes scrollTop, and past the ceiling that leaves the caret off-screen BELOW. That is
      // the same "cannot see what you are typing" the fixed height caused, just at the other
      // end. Typing at the end is the common case and wants the bottom; an edit in the middle
      // wants the view it already had.
      const atEnd = el.selectionStart === el.value.length
        && el.selectionEnd === el.value.length;
      el.scrollTop = atEnd ? el.scrollHeight : wasScrolledTo;
    }
  }, [text]);

  const send = (t: string) => {
    const v = t.trim();
    if (!v || p.busy) return;
    const files = pending;
    const edit = editing;
    setText('');
    setPending([]);
    setEditing(null);
    // A panel above the composer hears that the question was asked, so it can forget what it
    // had staged.
    setSent((n) => n + 1);
    // Sending re-attaches. You asked the question; you want to watch the answer arrive, even
    // if you had scrolled up to re-read something before hitting enter.
    pinnedRef.current = true;
    const out = p.onSend(v, files.length ? files : undefined, edit ?? undefined);
    if ((files.length || edit) && out && typeof (out as Promise<unknown>).then === 'function') {
      void (out as Promise<boolean | void>).then((ok) => {
        if (ok === false) {
          setPending((now) => (now.length ? now : files));
          setText((now) => (now.trim() ? now : v));
          if (edit) setEditing((now) => now ?? edit);
        }
      });
    }
  };

  // Edit an earlier message: its text and its files go back into the composer, and sending
  // replaces it and everything after it (stage 183).
  const startEdit = (i: number) => {
    const m = p.messages[i];
    if (!m || m.role !== 'user' || p.busy) return;
    setEditing({ index: i, keep: (m.attachments || []).filter((a) => a.file_id) });
    setText(m.text || '');
    setPending([]);
    taRef.current?.focus();
  };
  const cancelEdit = () => { setEditing(null); setText(''); setPending([]); };

  // A message's right-click menu (stage 327): copy it, a selection in it or a code block, quote it
  // in the reply being written, and for your own messages edit or ask again. A link or an image
  // in an answer keeps the browser's menu.
  const quote = (t: string) => {
    const q = t.trim().split('\n').map((l) => `> ${l}`).join('\n');
    setText((now) => `${q}\n\n${now}`);
    taRef.current?.focus();
  };
  const msgMenu = (i: number, target: HTMLElement): MenuEntry[] => {
    const m = p.messages[i];
    if (!m || m.notice) return [];
    const box = target.closest('[data-msg]');
    const sel = window.getSelection();
    const picked = sel && !sel.isCollapsed && box && sel.anchorNode && box.contains(sel.anchorNode) ? sel.toString().trim() : '';
    const code = target.closest('pre')?.textContent?.replace(/\n$/, '') ?? '';
    const body = (m.role === 'user' ? m.text : m.markdown ?? m.text) || '';
    const mine = m.role === 'user';
    const wait = p.busy ? 'Wait for the answer to finish' : undefined;
    return [
      ...(picked ? [{ label: 'Copy the selection', run: () => void copyText(picked) },
                    { label: 'Quote the selection in your reply', run: () => quote(picked) }, 'sep' as const] : []),
      ...(code ? [{ label: 'Copy this code block', run: () => void copyText(code) }, 'sep' as const] : []),
      { label: mine ? 'Copy the message' : 'Copy the answer', disabled: body ? undefined : 'Nothing written yet', run: () => void copyText(body) },
      { label: 'Quote in your reply', disabled: body ? undefined : 'Nothing written yet', run: () => quote(body) },
      ...(mine ? ['sep' as const,
        ...(p.canEdit ? [{ label: 'Edit this message', disabled: wait, run: () => startEdit(i) }] : []),
        { label: 'Ask it again', disabled: wait || (body ? undefined : 'It has no text'), run: () => send(body) }] : []),
    ];
  };
  const onMsgMenu = (e: React.MouseEvent | React.KeyboardEvent) => {
    const el = (e.target as HTMLElement).closest<HTMLElement>('[data-msg]');
    if (!el || el.dataset.msg === undefined) return;
    if ('key' in e && !isMenuKey(e)) return;
    const i = Number(el.dataset.msg);
    openMenu(e, p.messages[i]?.role === 'user' ? 'Your message' : 'The answer', () => msgMenu(i, e.target as HTMLElement));
  };

  // Files wait in the composer until the message is sent, so one attached by mistake can be
  // taken out first. An image gets a thumbnail.
  const addFiles = (fs: File[]) => {
    if (!fs.length) return;
    setPending((now) => [...now, ...fs.map((file) => ({
      file, preview: isImageFile(file) ? URL.createObjectURL(file) : undefined }))]);
    taRef.current?.focus();
  };
  const removeFile = (i: number) => setPending((now) => {
    const gone = now[i];
    if (gone?.preview) URL.revokeObjectURL(gone.preview);
    return now.filter((_, j) => j !== i);
  });

  // The Demos sidebar asks through here, so a step is exactly a typed question: same trimming,
  // same busy check, same scroll pinning.
  useEffect(() => {
    if (!p.seed) return;
    if (p.seed.send) send(p.seed.text);
    else { setText(p.seed.text); taRef.current?.focus(); }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [p.seed?.n]);


  return (
    <section className="chat">
      {p.showSettings && (
        <div className="settings">
          <div className="grid">
            <label>Mode
              <select value={p.mode} onChange={(e) => p.onSetMode(e.target.value as Mode)}>
                <option value="live">Live agent (real backend)</option>
                <option value="local">Local demo (mock, offline)</option>
              </select>
            </label>
            <label>API key
              <input type="password" value={p.cfg.apiKey} placeholder="X-API-KEY (if required)" onChange={(e) => p.onSetCfg({ ...p.cfg, apiKey: e.target.value })} />
            </label>
            <label>Model
              <select value={p.cfg.model || ''}
                      onChange={(e) => {
                        const model = e.target.value;
                        // Carry the provider alongside the id: two providers could serve
                        // similarly-named models, and the server should not have to guess.
                        const owner = p.models?.providers.find(
                          (g: ModelCatalogue['providers'][number]) => g.models.includes(model));
                        // Repair the effort on switch. Leaving a stale value behind is how a
                        // pick of 'high' on one model turned every later turn into a 400 on a
                        // model that refuses any level once tools are attached — and the value
                        // persists to localStorage, so it outlived the reload too.
                        const legal = owner?.effort_options?.[model] || [];
                        const forced = owner?.effort_required?.[model];
                        const kept = forced
                          ? forced
                          : (p.cfg.reasoningEffort && legal.includes(p.cfg.reasoningEffort)
                              ? p.cfg.reasoningEffort : '');
                        p.onSetCfg({ ...p.cfg, model, provider: model ? (owner?.provider || '') : '',
                                     reasoningEffort: kept });
                      }}>
                <option value="">
                  Agent default{p.models ? ` (${p.models.default.model})` : ''}
                </option>
                {/* An unconfigured provider is shown DISABLED rather than dropped. Absent
                    reads as "this deployment cannot speak Claude", which is a different
                    thing from "nobody has put a key in yet" — and only one of those is
                    fixable from the .env. */}
                {(p.models?.providers || []).map((g: ModelCatalogue['providers'][number]) => (
                  <optgroup key={g.provider} disabled={!g.configured}
                    label={g.label
                      + (g.configured ? (g.caveat ? ` — ${g.caveat}` : '')
                                      : ` — needs ${g.needs || 'configuration'}`)
                      + (g.stale ? ' — list unavailable' : '')
                      + hiddenNote(g.hidden)}>
                    {g.models.map((m: string) => (
                      <option key={m} value={m} disabled={!g.configured}>{m}</option>
                    ))}
                  </optgroup>
                ))}
              </select>
            </label>
            {/* The legal efforts depend on the model AND on tools being attached, which they
                always are here. Offer exactly what the API accepts: a model with one forced
                value is shown as fixed, and a model with no options shows no control. */}
            {(() => {
              const owner = p.models?.providers.find(
                (g: ModelCatalogue['providers'][number]) => g.models.includes(p.cfg.model || ''));
              const legal = owner?.effort_options?.[p.cfg.model || ''] || [];
              const forced = owner?.effort_required?.[p.cfg.model || ''];
              if (!legal.length) return null;
              if (forced) {
                return (
                  <label>Reasoning effort
                    <select value={forced} disabled title={`${p.cfg.model} requires reasoning_effort='${forced}' when tools are attached`}>
                      <option value={forced}>{forced} (required)</option>
                    </select>
                  </label>
                );
              }
              return (
                <label>Reasoning effort
                  <select value={p.cfg.reasoningEffort || ''}
                          onChange={(e) => p.onSetCfg({ ...p.cfg, reasoningEffort: e.target.value })}>
                    <option value="">Model default</option>
                    {legal.map((v: string) => <option key={v} value={v}>{v}</option>)}
                  </select>
                </label>
              );
            })()}
            {/* Which SHAPE runs the turn: the supervisor routing between a search peer and
                an analyze peer, or one agent doing both in one context. Per-request so the
                two can be compared side by side rather than by restarting the deployment. */}
            <label>Orchestration
              <select value={p.cfg.orchestration || ''}
                      onChange={(e) => p.onSetCfg({ ...p.cfg, orchestration: e.target.value })}>
                <option value="">Server default (single loop)</option>
                <option value="single">Single loop</option>
                <option value="peers">Supervisor + peers (frozen)</option>
                <option value="unified">Unified agent (experimental)</option>
              </select>
            </label>
            {/* Whether the answer is checked against the turn's record once it is written
                (grounding audit, number scan, re-grounding). Off answers sooner, unchecked. */}
            <label>Answer validation
              <select value={p.cfg.validation || ''}
                      title="Off skips the checks that run after the answer is written: faster, but the answer is not checked"
                      onChange={(e) => p.onSetCfg({ ...p.cfg, validation: e.target.value })}>
                <option value="">Server default</option>
                <option value="on">On: check each answer</option>
                <option value="off">Off: answer sooner, unchecked</option>
              </select>
            </label>
            <label className="wide">Chat endpoint
              <input value={p.cfg.endpoint} onChange={(e) => p.onSetCfg({ ...p.cfg, endpoint: e.target.value })} />
            </label>
          </div>
          <SlotList name="settings.rows" />
        </div>
      )}

      <SlotList name="chat.toolbar" />

      <div className="transcript" ref={scrollRef}
        onScroll={onScroll}
        onWheel={markDriving} onTouchMove={markDriving}
        onMouseDown={markDriving} onKeyDown={(e) => { markDriving(); onMsgMenu(e); }}
        onContextMenu={onMsgMenu}
        onDragOver={(e) => e.preventDefault()}
        onDrop={(e) => { e.preventDefault(); addFiles(Array.from(e.dataTransfer.files || [])); }}>
        {p.messages.map((m, i) => m.role === 'user' ? (
          <div className="turn user" key={i} data-msg={i}>
            <div className="who you">You</div>
            {m.attachments && m.attachments.length > 0 && (
              <div className="row right"><SentFiles files={m.attachments} loadFile={p.loadFile} /></div>
            )}
            <div className="row right">
              {p.canEdit && !p.busy && (
                <button type="button" className="msg-edit" onClick={() => startEdit(i)}
                        title="Edit this message" aria-label="Edit this message">
                  <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="M12 20h9" /><path d="M16.5 3.5a2.1 2.1 0 013 3L7 19l-4 1 1-4z" /></svg>
                </button>
              )}
              <div className={`bubble user${editing?.index === i ? ' is-editing' : ''}`}>{m.text}</div>
            </div>
          </div>
        ) : <AgentTurn key={i} index={i} m={m} resolveUrl={p.resolveUrl} onStop={p.onStop}
                       onAnswer={send} awaiting={i === p.messages.length - 1 && !p.busy} />)}
        {p.busy && !p.messages.some((m) => m.streaming) && <div className="turn"><div className="ai-label">I-GUIDE AI<span className="spin" /></div></div>}
      </div>

      {p.messages.length <= 1 && showStarters && (
        <div className="suggest">
          {starters.map((s) => (
            <button key={s} className="chip" onClick={() => send(s)}>{s}</button>
          ))}
        </div>
      )}

      {/* Panels a plugin puts directly above the composer, where the eye already is when you go
          to type (the Tools plugin's open panel). */}
      {host.slots.entries('composer.above').map((e, i) => {
        const Above = (e.item as { Component: ComponentType<{ composer: ComposerApi }> }).Component;
        return <Above key={`${e.plugin}:${i}`} composer={composer} />;
      })}

      <div className="composer">
        <SlotList name="composer.top" />
        {editing && (
          <div className="edit-banner" role="status">
            <span>Editing an earlier message. Sending replaces it and everything after it.</span>
            <button type="button" className="demoback" onClick={cancelEdit}>Cancel</button>
          </div>
        )}
        <div className="box" onDragOver={(e) => e.preventDefault()}
             onDrop={(e) => { e.preventDefault(); addFiles(Array.from(e.dataTransfer.files || [])); }}>
          {(pending.length > 0 || (editing?.keep.length ?? 0) > 0) && (
            <div className="attach-row" aria-label="Files to send with this message">
              {/* The edited message's own files, already uploaded: kept unless removed. */}
              {editing?.keep.map((a, i) => (
                <AttachChip key={`kept:${a.file_id}:${i}`} name={a.name} size={a.size}
                            preview={a.image ? a.preview : undefined}
                            onRemove={() => setEditing((e) => e && { ...e, keep: e.keep.filter((_, j) => j !== i) })} />
              ))}
              {pending.map((a, i) => (
                <AttachChip key={`${a.file.name}:${i}`} name={a.file.name} size={a.file.size}
                            preview={a.preview} onRemove={() => removeFile(i)} />
              ))}
            </div>
          )}
          <SlotList name="composer.buttons" />
          <label className="circle attach" title="Attach files">
            <svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="M21 12.5l-8.5 8.5a5 5 0 01-7-7l9-9a3.5 3.5 0 015 5l-9 9a2 2 0 01-3-3l8-8" /></svg>
            <input type="file" multiple style={{ display: 'none' }} onChange={(e) => { addFiles(Array.from(e.target.files || [])); (e.target as HTMLInputElement).value = ''; }} />
          </label>
          <textarea ref={taRef} value={text} rows={1}
            placeholder={pluginPlaceholder || (pending.length ? 'Ask about the attached files…' : p.mode === 'live' ? 'Ask me anything…' : 'Offline demo — try “show hospitals here”')}
            onChange={(e) => setText(e.target.value)}
            onPaste={(e) => {
              // A pasted screenshot or copied file is attached like a picked one; pasted text is
              // left to the textarea.
              const fs = Array.from(e.clipboardData?.files || []);
              if (fs.length) { e.preventDefault(); addFiles(fs); }
            }}
            onKeyDown={(e) => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); send(text); } }} />
          {p.busy ? (
            <button className="circle stop" onClick={p.onStop} title="Stop the agent" aria-label="Stop">
              <svg viewBox="0 0 24 24" width="18" height="18" fill="currentColor"><rect x="6" y="6" width="12" height="12" rx="2" /></svg>
            </button>
          ) : (
            <button className="circle send" onClick={() => send(text)} disabled={!text.trim()} title="Send" aria-label="Send">
              <svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="M7 11l5-5 5 5M12 6v12" /></svg>
            </button>
          )}
        </div>
        {/* Connection settings live on the top bar's gear alone now. Two entry points to one
            dialog, one of them under the composer where it competed with the notice, was one
            too many — and the notice is what belongs in the reading line under the box. */}
        <div className="footline">
          <span className="terms">I-GUIDE Platform Terms of Use apply. I-GUIDE AI Agent can make mistakes. Always double-check.</span>
        </div>
      </div>
    </section>
  );
}
