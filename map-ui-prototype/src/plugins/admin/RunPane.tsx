// An admin run, live, in the pane beside the chat (architecture stage 174). The left panel's
// section starts runs and lists them; this is where one is followed: what the engine said, each
// tool call with what it asked and what came back, the change file by file, the gate's grade and
// the pull request it opens or would open. It reads the run's timeline from the server every
// second and a half until the run ends, and never changes the run.
import { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { SegmentedControl } from '../../components/SegmentedControl';
import { useShell } from '../../shell/ShellContext';
import { createStore, useStore } from '../../shell/store';
import { type AdminJob, CONTINUABLE, STOPPABLE, getEvents, getJob, openGraded, sendMessage, stopRun } from './api';
import { STATE_TEXT, markdownHtml, previewHtml } from './preview';
import { TryView } from './TryView';
import { type AdminEvent, type DiffFile, type Row, type ToolRow, buildRows, callSummary, parseDiff, resultSummary } from './timeline';

export const KEY = 'admin-run';
/** Which run the pane shows. Outside the component, so the section can open one. */
export const runStore = createStore<{ id: string | null }>({ id: null });

const POLL_MS = 1500;
type View = 'timeline' | 'changes' | 'try' | 'pr';

const clock = (t: number) => new Date(t * 1000).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' });
function elapsed(seconds: number): string {
  const s = Math.max(0, Math.round(seconds));
  return s < 60 ? `${s}s` : `${Math.floor(s / 60)}m ${String(s % 60).padStart(2, '0')}s`;
}
const json = (v: unknown) => (typeof v === 'string' ? v : JSON.stringify(v, null, 2));

/** What a call's row shows when opened: the content it wrote, the lines it read, the tests' output. */
function ToolBody({ row }: { row: ToolRow }) {
  const a = row.args as Record<string, any>;
  const r = (row.result?.value ?? null) as Record<string, any> | null;
  const asked = (() => {
    switch (row.name) {
      case 'write_package_file': return <pre className="tl-code add">{String(a.content ?? '')}</pre>;
      case 'edit_package_file': return (<>
        <pre className="tl-code del">{String(a.old ?? '')}</pre><pre className="tl-code add">{String(a.new ?? '')}</pre></>);
      case 'add_architecture_entry': return <div className="md tl-entry" dangerouslySetInnerHTML={{ __html: markdownHtml(String(a.text ?? '')) }} />;
      // The summary line already says all these asked for.
      case 'read_repo_file': case 'search_repo': case 'list_repo_files': case 'run_package_tests': return null;
      default: return Object.keys(a).length ? <pre className="tl-code">{json(a)}</pre> : null;
    }
  })();
  const answered = (() => {
    if (!r) return null;
    if (r.ok === false) return <pre className="tl-code del">{json(r)}</pre>;
    switch (row.name) {
      case 'read_repo_file': return <pre className="tl-code">{String(r.text ?? '')}{r.more ? `\n… ${r.more}` : ''}</pre>;
      case 'search_repo': return <pre className="tl-code">{(r.matches || []).join('\n') || '(nothing found)'}</pre>;
      case 'list_repo_files': return <pre className="tl-code">{(r.files || []).join('\n')}{r.truncated ? `\n… ${r.truncated}` : ''}</pre>;
      case 'run_package_tests': {
        // Stage 177: the base's tests that load every plugin run after the package's own pass.
        const reg = r.registry_tests;
        return <>
          <pre className={`tl-code${r.ok || (reg && reg.ok === false) ? '' : ' del'}`}>{String(r.output ?? json(r))}</pre>
          {reg && <pre className={`tl-code${reg.ok ? '' : ' del'}`}>{`The base's tests that load every plugin (${reg.files} files): ${reg.summary}${reg.repeat ? ` (${reg.repeat})` : ''}`}{reg.ok ? '' : `\n${(reg.failing || []).join('\n')}${reg.output ? `\n\n${reg.output}` : ''}`}</pre>}
        </>;
      }
      case 'write_package_file': case 'edit_package_file': case 'add_architecture_entry': return null;
      default: return <pre className="tl-code">{json(r)}</pre>;
    }
  })();
  return <div className="tl-body">{asked}{answered}</div>;
}

function TimelineRow({ row, job }: { row: Row; job?: AdminJob }) {
  switch (row.type) {
    case 'state': return (
      <div className={`tl-state s-${row.state}`}>
        <span className="tl-dot" aria-hidden="true" /><span>{STATE_TEXT[row.state] || row.state}</span>
        <time>{clock(row.t)}</time>
        {row.error && <div className="tl-error">{row.error}</div>}
        {row.pr_url && <div><a href={row.pr_url} target="_blank" rel="noreferrer">{row.pr_url}</a></div>}
      </div>);
    case 'user': return (
      <div className="tl-user"><div className="tl-label">You · round {row.round}</div>
        <div className="md" dangerouslySetInnerHTML={{ __html: markdownHtml(row.text) }} /></div>);
    case 'say': return <div className="tl-say md" dangerouslySetInnerHTML={{ __html: markdownHtml(row.text) }} />;
    case 'check': return <div className="tl-check"><strong>The loop's check:</strong> {row.text}</div>;
    case 'note': return <div className="tl-note">{row.text}</div>;
    case 'engine': return (
      <div className={`tl-note${row.ok ? '' : ' tl-error'}`}>
        The engine {row.ok ? 'finished' : 'stopped'} after {row.steps} model call{row.steps === 1 ? '' : 's'}
        {row.written.length ? `, having written ${row.written.length} file${row.written.length === 1 ? '' : 's'}` : ''}
        {row.error ? `: ${row.error}` : '.'}
      </div>);
    case 'graded': {
      const labels = Object.keys(job?.report?.protected || {});
      return (
        <div className={`tl-grade ${row.verdict === 'pass' ? 'pass' : 'fail'}`}>
          <strong>{row.verdict === 'pass' ? 'The gate passed the change' : 'The gate rejected the change'}</strong>
          {row.reasons.length ? <ul>{row.reasons.map((r) => <li key={r}>{r}</li>)}</ul> : null}
          {labels.length ? <div>Needs review from: {labels.join(', ')}</div> : null}
        </div>);
    }
    case 'tool': {
      const state = !row.result ? 'running' : row.result.ok ? 'ok' : 'err';
      return (
        <details className={`tl-tool ${state}`}>
          <summary>
            <span className="tl-mark" aria-label={state === 'running' ? 'running' : state === 'ok' ? 'done' : 'refused'} />
            <code className="tl-name">{row.name}</code>
            <span className="tl-arg">{callSummary(row.name, row.args)}</span>
            <span className="tl-res">{row.result ? resultSummary(row.name, row.result.value) : 'running…'}</span>
          </summary>
          <ToolBody row={row} />
        </details>);
    }
  }
}

function FileDiff({ file, open }: { file: DiffFile; open: boolean }) {
  return (
    <details className="df-file" open={open}>
      <summary>
        <code>{file.path}</code>
        {file.isNew && <span className="df-new">new</span>}
        <span className="df-add">+{file.added}</span><span className="df-del">−{file.removed}</span>
      </summary>
      <pre className="df-lines">{file.lines.map((l, i) => (
        <span key={i} className={`df-${l.kind}`}>{l.kind === 'add' ? '+' : l.kind === 'del' ? '−' : l.kind === 'ctx' ? ' ' : ''}{l.text}{'\n'}</span>
      ))}</pre>
    </details>
  );
}

export function RunPane() {
  const shell = useShell();
  const shellRef = useRef(shell); shellRef.current = shell;
  const id = useStore(runStore, (s) => s.id);
  const [events, setEvents] = useState<AdminEvent[]>([]);
  const [job, setJob] = useState<AdminJob | undefined>();
  const [done, setDone] = useState(false);
  const [problem, setProblem] = useState('');
  const [view, setView] = useState<View>('timeline');
  // Once opened it stays, behind the other views: closing it would end the conversation in it.
  const [tried, setTried] = useState(false);
  useEffect(() => { if (view === 'try') setTried(true); }, [view]);
  const [now, setNow] = useState(() => Date.now() / 1000);
  const scroller = useRef<HTMLDivElement | null>(null);
  const stick = useRef(true);

  // Each run starts from nothing; a follow-up keeps what is on screen and reads on from there.
  const after = useRef(0);
  const [poll, setPoll] = useState(0);
  const [draft, setDraft] = useState('');
  const [sending, setSending] = useState(false);
  useEffect(() => {
    setEvents([]); setJob(undefined); setDone(false); setProblem(''); setView('timeline'); setDraft('');
    setTried(false); stick.current = true; after.current = 0;
  }, [id]);

  useEffect(() => {
    if (!id) return undefined;
    let alive = true;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const cfg = () => shellRef.current.agentConfig();
    void getJob(cfg(), id).then((j) => { if (alive) setJob(j); }).catch(() => undefined);
    const tick = async () => {
      try {
        const r = await getEvents(cfg(), id, after.current);
        if (!alive) return;
        setProblem('');
        if (r.events.length) {
          after.current = r.events[r.events.length - 1].n;
          setEvents((prev) => [...prev, ...r.events]);
          // The change is kept before it is graded, so it can be read and tried while that runs.
          if (r.events.some((e) => e.kind === 'state')) setJob(await getJob(cfg(), id));
        }
        if (r.done) {
          setDone(true);
          setJob(await getJob(cfg(), id));
          return;
        }
      } catch (e: any) {
        if (!alive) return;
        setProblem(String(e?.message || e));
        if (e?.status === 404 || e?.status === 403) return;
      }
      timer = setTimeout(() => { void tick(); }, POLL_MS);
    };
    void tick();
    return () => { alive = false; if (timer) clearTimeout(timer); };
  }, [id, poll]);

  const send = async () => {
    const text = draft.trim();
    if (!id || !text) return;
    setSending(true); setProblem('');
    try {
      await sendMessage(shellRef.current.agentConfig(), id, text);
      setDraft(''); setDone(false); stick.current = true; setView('timeline');
      setPoll((p) => p + 1);
    } catch (e: any) { setProblem(String(e?.message || e)); } finally { setSending(false); }
  };
  const openIt = async () => {
    if (!id || !job) return;
    const ok = window.confirm(`Open this change as a draft pull request?\n\nThe server pushes the branch ${job.branch || ''} and opens a draft pull request against the base branch, with exactly the change the gate graded. Nothing runs again. A person still reviews and merges it.`);
    if (!ok) return;
    try { await openGraded(shellRef.current.agentConfig(), id); setDone(false); setPoll((p) => p + 1); }
    catch (e: any) { setProblem(String(e?.message || e)); }
  };
  const stopIt = async () => {
    if (!id) return;
    try { await stopRun(shellRef.current.agentConfig(), id); setPoll((p) => p + 1); }
    catch (e: any) { setProblem(String(e?.message || e)); }
  };

  useEffect(() => {
    if (done || !id) return undefined;
    const t = setInterval(() => setNow(Date.now() / 1000), 1000);
    return () => clearInterval(t);
  }, [done, id]);

  // Follow the newest row, as a terminal does, unless the reader has scrolled up to look.
  useLayoutEffect(() => {
    const el = scroller.current;
    if (el && stick.current && view === 'timeline') el.scrollTop = el.scrollHeight;
  }, [events, view]);
  const onScroll = () => {
    const el = scroller.current;
    if (el) stick.current = el.scrollHeight - el.scrollTop - el.clientHeight < 40;
  };

  const rows = useMemo(() => buildRows(events), [events]);
  const files = useMemo(() => parseDiff(job?.diff || ''), [job?.diff]);
  const tools = rows.filter((r) => r.type === 'tool').length;
  const state = [...events].reverse().find((e) => e.kind === 'state')?.state || job?.state || 'queued';
  const started = events[0]?.t ?? job?.created;
  const ended = done ? (events[events.length - 1]?.t ?? job?.updated) : now;

  if (!id) {
    return <div className="viewpane admin-run"><p className="viewpane-empty">No run is open. Open one from Admin &gt; Your runs.</p></div>;
  }
  const segments: { id: View; label: string }[] = [
    { id: 'timeline', label: `Timeline${tools ? ` · ${tools}` : ''}` },
    { id: 'changes', label: `Changes${files.length ? ` · ${files.length}` : ''}` },
    ...(files.length ? [{ id: 'try' as View, label: 'Try it' }] : []),
    ...(job?.pr_preview || job?.pr_url ? [{ id: 'pr' as View, label: 'Pull request' }] : []),
  ];
  const added = files.reduce((n, f) => n + f.added, 0);
  const removed = files.reduce((n, f) => n + f.removed, 0);

  return (
    <div className="viewpane admin-run">
      <div className="viewpane-head admin-run-head">
        <strong className="admin-run-task" title={job?.task}>{(job?.task || events[0]?.task || 'Admin run').split('\n')[0]}</strong>
        {(job?.dry_run ?? events[0]?.dry_run) && <span className="plugin-state">dry run</span>}
        <span className={`plugin-state admin-run-state s-${state}`}>{STATE_TEXT[state] || state}</span>
        {started ? <span className="viewpane-from">{elapsed((ended || now) - started)}</span> : null}
        {!done && STOPPABLE.has(state) && (
          <button type="button" className="demoback admin-stop" onClick={() => void stopIt()}
                  title="Stop the engine at its next step. What it wrote is kept, and a message continues from it.">Stop</button>
        )}
        <button type="button" className="demoback" onClick={() => shellRef.current.closeMain(KEY)}>Close</button>
      </div>
      <div className="admin-run-bar">
        <SegmentedControl items={segments} value={view} onChange={setView} label="What the run shows" />
        {files.length ? <span className="admin-run-sum"><span className="df-add">+{added}</span> <span className="df-del">−{removed}</span></span> : null}
      </div>
      {problem && <div className="viewpane-errors" role="status">{problem}</div>}
      {tried && job && <TryView key={job.id} job={job} shown={view === 'try'} />}
      <div className="admin-run-body" ref={scroller} onScroll={onScroll} hidden={view === 'try'}>
        {view === 'timeline' && (
          <div className="admin-tl">
            {job?.task && <div className="tl-task"><div className="tl-label">Task</div><div className="md" dangerouslySetInnerHTML={{ __html: markdownHtml(job.task) }} /></div>}
            {rows.map((row) => <TimelineRow key={row.key} row={row} job={job} />)}
            {!done && <div className="tl-working" aria-live="polite"><span className="tl-spinner" aria-hidden="true" />{STATE_TEXT[state] || 'Working'}…</div>}
          </div>
        )}
        {view === 'changes' && (
          files.length
            ? <div className="admin-diff">{files.map((f) => <FileDiff key={f.path} file={f} open={files.length <= 6} />)}</div>
            : <p className="viewpane-empty">{done ? 'This run committed no change.' : 'The change appears here once the host commits the engine\'s work.'}</p>
        )}
        {view === 'pr' && job && (
          <div className="admin-pr">
            {job.pr_url && <p><a href={job.pr_url} target="_blank" rel="noreferrer">{job.pr_url}</a></p>}
            {job.pr_preview && <div className="md admin-preview" dangerouslySetInnerHTML={{ __html: previewHtml(job.pr_preview) }} />}
          </div>
        )}
      </div>
      {done && CONTINUABLE.has(state) && (
        <form className="admin-compose" onSubmit={(e) => { e.preventDefault(); void send(); }}>
          <textarea rows={2} value={draft} disabled={sending} aria-label="Continue this change"
                    placeholder={state === 'graded' ? 'Ask for more on this change: it continues from here and is graded again'
                      : 'Say what to do about it: the engine continues from the change so far'}
                    onChange={(e) => setDraft(e.target.value)}
                    onKeyDown={(e) => { if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) { e.preventDefault(); void send(); } }} />
          <button type="submit" className="demoback" disabled={sending || !draft.trim()}>{sending ? 'Sending…' : 'Continue'}</button>
        </form>
      )}
      {done && state === 'graded' && job?.dry_run && (
        <div className="admin-compose-note admin-open">
          <span>Passed the gate. Opening it pushes this exact change as a draft pull request.</span>
          <button type="button" className="demoback" onClick={() => void openIt()}>Open as a draft pull request</button>
        </div>
      )}
      {done && state === 'opened' && <div className="admin-compose-note">The pull request is open for review; follow-ups go on GitHub.</div>}
    </div>
  );
}
