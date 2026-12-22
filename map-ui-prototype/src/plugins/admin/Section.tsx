// The Admin section of the left panel (architecture stage 347): describe a change, and the changes so
// far, those that wait for the admin first. Following one is the pane's work (RunPane.tsx). Beside it, where
// the agent knows who is calling, the people who may use it (stage 365, People.tsx).
import { useEffect, useMemo, useRef, useState } from 'react';
import { SegmentedControl } from '../../components/SegmentedControl';
import { useGrow } from '../../components/useGrow';
import { useShell } from '../../shell/ShellContext';
import { useStore } from '../../shell/store';
import { type AdminJob, deleteJob, startJob } from './api';
import { useAttached } from './attached';
import { AccountLine, useGitHub } from './github';
import { People, people, refreshPeople } from './People';
import { KEY, isOver, pulls, refreshPull, refreshRuns, runs, shownRun } from './runs';
import { ago, groupJobs, isMoving, limitOf, problemOf, standingOf, titleOf } from './standing';

function Row({ job, open, onOpen, onGone }: { job: AdminJob; open: boolean; onOpen(): void; onGone(): void }) {
  const shell = useShell();
  const [asking, setAsking] = useState(false);
  const [problem, setProblem] = useState('');
  const pull = useStore(pulls, (s) => s[job.id]?.pull);
  const { words, tone } = standingOf(job.state, !!job.pr_url, pull);
  const title = titleOf(job);
  const remove = async () => {
    setAsking(false);
    try { await deleteJob(shell.agentConfig(), job.id); onGone(); } catch (e) { setProblem(problemOf(e)); }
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
      ) : !isMoving(job.state) && !job.pr_url && (
        <button type="button" className="chats-del" aria-label={`Delete "${title}"`} title="Delete this change" onClick={() => setAsking(true)}>×</button>
      )}
      {problem && <p className="chats-err" role="alert">{problem}</p>}
    </li>
  );
}

export function Section() {
  const shell = useShell();
  const [view, setView] = useState<'changes' | 'people'>('changes');
  const waiting = useStore(people, (s) => (s.list?.people || []).filter((p) => p.asked).length);
  const known = shell.tokenMode;
  // Asked for once with the section, so that its name says how many wait.
  // eslint-disable-next-line react-hooks/exhaustive-deps
  useEffect(() => { if (known) void refreshPeople(shell.agentConfig()); }, [known]);
  if (!known) return <Changes />;
  return (
    <>
      <SegmentedControl className="sub adm-views" label="Admin" value={view} onChange={setView}
        items={[{ id: 'changes', label: 'Changes' }, { id: 'people', label: waiting ? `People (${waiting})` : 'People' }]} />
      {/* Kept while the people are shown: it holds what the admin is writing. */}
      <div hidden={view !== 'changes'}><Changes /></div>
      {view === 'people' && <div className="chats adm-section" aria-label="People"><People /></div>}
    </>
  );
}

function Changes() {
  const shell = useShell();
  // One object while the saved settings stay the same: agentConfig() builds a new one per call, and
  // as a dependency of an effect that asks, it re-ran it after every answer, a request loop (stage 207).
  // eslint-disable-next-line react-hooks/exhaustive-deps
  const cfg = useMemo(() => shell.agentConfig(), [shell.cfg]);
  const { jobs, about, problem } = useStore(runs, (s) => s);
  const current = useStore(shownRun, (s) => s.id);
  const [task, setTask] = useState('');
  const [base, setBase] = useState('');
  const [options, setOptions] = useState(false);
  const [note, setNote] = useState('');
  const [busy, setBusy] = useState(false);
  const box = useRef<HTMLTextAreaElement>(null);
  useGrow(box, task, 12);
  const attached = useAttached();
  const github = useGitHub();
  const limit = limitOf(about);

  const moving = (jobs || []).some((j) => isMoving(j.state));
  useEffect(() => {
    void refreshRuns(cfg);
    if (!moving) return undefined;
    const timer = setInterval(() => void refreshRuns(cfg), 5000);
    return () => clearInterval(timer);
  }, [cfg, moving]);

  // What came back on the proposed ones, so the list says which of them wait for the admin (stage 357).
  const seen = useStore(pulls, (s) => s);
  const proposed = (jobs || []).filter((j) => j.pr_url).map((j) => j.id).join(' ');
  useEffect(() => {
    if (!proposed) return undefined;
    const ask = async () => {
      for (const id of proposed.split(' ')) if (!document.hidden && !isOver(pulls.get()[id]?.pull)) await refreshPull(cfg, id);
    };
    void ask();
    const timer = setInterval(() => void ask(), 300_000);
    return () => clearInterval(timer);
  }, [cfg, proposed]);

  const open = (job: AdminJob) => {
    shownRun.set({ id: job.id, title: titleOf(job) });
    shell.openMain(KEY);
    shell.foldSidebarIfNarrow();
  };
  const start = async () => {
    if (!task.trim() || busy) return;
    setBusy(true); setNote('');
    try {
      const job = await startJob(cfg, task.trim(), base.trim(), attached.files);
      setTask(''); setOptions(false); attached.clear();
      await refreshRuns(cfg);
      open(job);
    } catch (e) { setNote(problemOf(e)); } finally { setBusy(false); }
  };

  return (
    <div className="chats adm-section" aria-label="Changes">
      {about?.why_not ? <p className="chats-empty">No change can be made on this server: {about.why_not}.</p> : (
        <div className="adm-new" {...attached.box}>
          <textarea ref={box} rows={3} value={task} aria-label="What to change" placeholder="What should the agent do that it does not do now?"
                    onChange={(e) => setTask(e.target.value)}
                    onKeyDown={(e) => { if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) { e.preventDefault(); void start(); } }} />
          {attached.list}
          {limit && <p>{limit}</p>}
          <details open={options} onToggle={(e) => setOptions((e.target as HTMLDetailsElement).open)}>
            <summary>Starts from {base.trim() || about?.base || 'the main branch'}</summary>
            <label>Branch or commit <input value={base} placeholder={about?.base} onChange={(e) => setBase(e.target.value)} /></label>
          </details>
          <div className="adm-start">
            <button type="button" className="adm-go" disabled={busy || !task.trim()} onClick={() => void start()}>
              {busy ? 'Starting…' : 'Start'}</button>
            {attached.button}
          </div>
        </div>
      )}
      {(note || problem) && <p className="chats-err" role="alert">{note || problem}</p>}
      {jobs && !jobs.length && (
        <p className="chats-empty">Describe a change to this agent and it is written for you. The server checks it, you try it here,
          and then you propose it on GitHub for a person to review. The agent in use does not change.</p>
      )}
      {groupJobs(jobs || [], seen).map((g) => (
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
