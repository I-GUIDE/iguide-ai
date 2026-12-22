// The Admin section of the left panel (architecture stage 347): describe a change, and the changes so
// far, those that wait for the admin first. Following one is the pane's work (RunPane.tsx).
import { useEffect, useMemo, useRef, useState } from 'react';
import { SegmentedControl } from '../../components/SegmentedControl';
import { useGrow } from '../../components/useGrow';
import { useShell } from '../../shell/ShellContext';
import { useStore } from '../../shell/store';
import { type AdminJob, type AdminScope, deleteJob, startJob } from './api';
import { AccountLine, useGitHub } from './github';
import { KEY, refreshRuns, runs, shownRun } from './runs';
import { ago, groupJobs, isMoving, standing, titleOf } from './standing';

// What a change may touch (stage 189). It is checked in the scope it was started with.
const SCOPES: { id: AdminScope; label: string }[] = [{ id: 'plugin', label: 'One plugin' }, { id: 'core', label: 'The agent itself' }];
const scopeText = (scope: AdminScope, page: boolean) => (scope === 'plugin'
  ? 'It may add or change one plugin and its tests, and nothing else.'
  : `It may change the agent's own code${page ? ' and this page' : ', but not this page'}. What guards the deployment waits for its `
    + 'owner\'s review, and how changes are checked and who may sign in cannot be touched.');

function Row({ job, open, onOpen, onGone }: { job: AdminJob; open: boolean; onOpen(): void; onGone(): void }) {
  const shell = useShell();
  const [asking, setAsking] = useState(false);
  const [problem, setProblem] = useState('');
  const { words, tone } = standing(job.state);
  const title = titleOf(job);
  const remove = async () => {
    setAsking(false);
    try { await deleteJob(shell.agentConfig(), job.id); onGone(); } catch (e: any) { setProblem(String(e?.message || e)); }
  };
  return (
    <li className={`chats-row${open ? ' current' : ''}`}>
      <button type="button" className="chats-open" onClick={onOpen} aria-current={open ? 'true' : undefined} title={job.task}>
        <span className="chats-title">{title}</span>
        <span className="chats-meta"><span className={`adm-dot ${tone}`} aria-hidden="true" />{words}
          {!isMoving(job.state) && !!job.updated && ` · ${ago(job.updated, Date.now() / 1000)}`}</span>
      </button>
      {asking ? (
        <span className="chats-confirm" role="group" aria-label="Confirm delete">
          <span>Delete this change and what was written?</span>
          <button type="button" className="hbtn hdanger" onClick={() => void remove()}>Delete</button>
          <button type="button" className="hbtn" onClick={() => setAsking(false)}>Cancel</button>
        </span>
      ) : !isMoving(job.state) && job.state !== 'opened' && (
        <button type="button" className="chats-del" aria-label={`Delete "${title}"`} title="Delete this change" onClick={() => setAsking(true)}>×</button>
      )}
      {problem && <p className="chats-err" role="alert">{problem}</p>}
    </li>
  );
}

export function Section() {
  const shell = useShell();
  // One object while the saved settings stay the same: agentConfig() builds a new one per call, and
  // as a dependency of an effect that asks, it re-ran it after every answer, a request loop (stage 207).
  // eslint-disable-next-line react-hooks/exhaustive-deps
  const cfg = useMemo(() => shell.agentConfig(), [shell.cfg]);
  const { jobs, about, problem } = useStore(runs, (s) => s);
  const current = useStore(shownRun, (s) => s.id);
  const [task, setTask] = useState('');
  const [scope, setScope] = useState<AdminScope>('plugin');
  const [base, setBase] = useState('');
  const [options, setOptions] = useState(false);
  const [note, setNote] = useState('');
  const [busy, setBusy] = useState(false);
  const box = useRef<HTMLTextAreaElement>(null);
  useGrow(box, task, 12);
  const github = useGitHub();

  const moving = (jobs || []).some((j) => isMoving(j.state));
  useEffect(() => {
    void refreshRuns(cfg);
    if (!moving) return undefined;
    const timer = setInterval(() => void refreshRuns(cfg), 5000);
    return () => clearInterval(timer);
  }, [cfg, moving]);

  const open = (job: AdminJob) => {
    shownRun.set({ id: job.id, title: titleOf(job) });
    shell.openMain(KEY);
    shell.foldSidebarIfNarrow();
  };
  const start = async () => {
    if (!task.trim() || busy) return;
    setBusy(true); setNote('');
    try {
      const job = await startJob(cfg, task.trim(), scope, base.trim());
      setTask(''); setOptions(false);
      await refreshRuns(cfg);
      open(job);
    } catch (e: any) { setNote(String(e?.message || e)); } finally { setBusy(false); }
  };

  return (
    <div className="chats adm-section" aria-label="Admin">
      {about?.why_not ? <p className="chats-empty">No change can be made on this server: {about.why_not}.</p> : (
        <div className="adm-new">
          <textarea ref={box} rows={3} value={task} aria-label="What to change" placeholder="What should the agent do that it does not do now?"
                    onChange={(e) => setTask(e.target.value)}
                    onKeyDown={(e) => { if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) { e.preventDefault(); void start(); } }} />
          <details open={options} onToggle={(e) => setOptions((e.target as HTMLDetailsElement).open)}>
            <summary>Changes {scope === 'plugin' ? 'one plugin' : 'the agent itself'}, starting from {base.trim() || about?.base || 'the main branch'}</summary>
            <SegmentedControl className="sub" label="What the change may touch" value={scope} onChange={setScope} items={SCOPES} />
            <p>{scopeText(scope, !!about?.page)}</p>
            <label>Start from <input value={base} placeholder={about?.base} onChange={(e) => setBase(e.target.value)}
                                     title="A branch or a commit" /></label>
          </details>
          <button type="button" className="adm-go" disabled={busy || !task.trim()} onClick={() => void start()}>
            {busy ? 'Starting…' : 'Start'}</button>
        </div>
      )}
      {(note || problem) && <p className="chats-err" role="alert">{note || problem}</p>}
      {jobs && !jobs.length && (
        <p className="chats-empty">Describe a change to this agent and it is written for you. The server checks it, you try it here,
          and then you propose it on GitHub for a person to review. The agent in use does not change.</p>
      )}
      {groupJobs(jobs || []).map((g) => (
        <section key={g.group} className="chats-group" aria-label={g.group}>
          <h3 className="chats-grouphead">{g.group}</h3>
          <ul className="chats-list">{g.jobs.map((job) => (
            <Row key={job.id} job={job} open={current === job.id && shell.mainOpen && shell.mainKey === KEY} onOpen={() => open(job)}
                 onGone={() => {
                   if (current === job.id) { shell.closeMain(KEY); shownRun.set({ id: null, title: '' }); }
                   void refreshRuns(cfg);
                 }} />
          ))}</ul>
        </section>
      ))}
      <AccountLine github={github} />
    </div>
  );
}
