// Admin mode's page (architecture stage 169; plugin-system-plan.md, Phase 3, "the admin's entry
// point"): a section of the left panel where an admin describes a change, starts a run, and
// follows it to the gate's verdict and the draft pull request.
//
// Loaded only for a caller the agent accepts at /agent/admin/changes (`allowed` in
// src/plugins/index.ts), so nobody else downloads it or sees the section. The server checks
// every request again; this only keeps the section off pages it would refuse.
import { useCallback, useEffect, useMemo, useState } from 'react';
import { type Segment, SegmentedControl } from '../../components/SegmentedControl';
import { useShell } from '../../shell/ShellContext';
import type { FrontendPlugin } from '../../shell/plugin';
import { useStore } from '../../shell/store';
import { type AdminJob, type AdminScope, FINAL, listJobs, startJob } from './api';
import { GitHubAccountRow, takeReturn } from './github';
import { STATE_TEXT } from './preview';
import { KEY, RunPane, runStore } from './RunPane';

function JobRow({ job, onOpen, current }: { job: AdminJob; onOpen(): void; current: boolean }) {
  return (
    <li className={`plugin-row admin-job${current ? ' is-current' : ''}`}>
      <div className="plugin-head">
        <strong className="admin-task">{job.task.split('\n')[0]}</strong>
        {job.scope === 'core' && <span className="plugin-state">core</span>}
        <span className={`plugin-state${job.state === 'opened' || job.state === 'graded' ? ' is-on' : FINAL.has(job.state) ? ' is-off' : ''}`}>
          {STATE_TEXT[job.state] || job.state}
        </span>
      </div>
      {job.pr_url && <div className="plugin-when"><a href={job.pr_url} target="_blank" rel="noreferrer">{job.pr_url}</a></div>}
      {job.error && <div className="plugin-when">{job.error.slice(0, 300)}</div>}
      <div className="skill-actions">
        <button type="button" className="demoback" aria-pressed={current} onClick={onOpen}>
          {FINAL.has(job.state) ? 'Open' : 'Follow it live'}
        </button>
      </div>
    </li>
  );
}

// What a run may change (stage 189). The gate grades it in the scope it was started with.
const SCOPES: Segment<AdminScope>[] = [
  { id: 'plugin', label: 'One plugin', title: 'One plugin package and its tests' },
  { id: 'core', label: 'Core', title: "The agent's own code, outside the protected paths" },
];
const SCOPE_TEXT: Record<AdminScope, string> = {
  plugin: 'The change may add or change one plugin package and its tests.',
  core: "The change may touch the agent's own code, except the protected paths (the gate, identity, "
    + 'the sandbox, the answer checks, CI, the deployment, the lock, the plugin host, the gateway, '
    + 'AGENTS.md) and the frontend, which cannot be graded yet. The base commit\'s tests are the '
    + 'grade. The change brings tests of its own, and may rewrite an existing test when the task '
    + 'changes what it pins: a rewritten test is listed for a person to review before merging.',
};

function AdminSidebar() {
  const shell = useShell();
  // One object while the saved settings stay the same: agentConfig() builds a new one per call, and
  // as a dependency of `refresh` it re-ran the effect after every answer, a request loop (stage 207).
  // eslint-disable-next-line react-hooks/exhaustive-deps
  const cfg = useMemo(() => shell.agentConfig(), [shell.cfg]);
  const [task, setTask] = useState('');
  const [base, setBase] = useState('');
  const [dryRun, setDryRun] = useState(true);
  const [scope, setScope] = useState<AdminScope>('plugin');
  const [jobs, setJobs] = useState<AdminJob[]>([]);
  const [note, setNote] = useState('');
  const [busy, setBusy] = useState(false);
  const current = useStore(runStore, (st) => st.id);
  const openRun = useCallback((id: string) => {
    runStore.set({ id });
    shell.openMain(KEY);
    shell.foldSidebarIfNarrow();
  }, [shell]);

  const refresh = useCallback(async () => {
    try { setJobs((await listJobs(cfg)).jobs || []); } catch (e: any) { setNote(String(e?.message || e)); }
  }, [cfg]);

  useEffect(() => { void refresh(); }, [refresh]);
  // A run takes minutes; while one is moving, look again every few seconds.
  const moving = jobs.some((j) => !FINAL.has(j.state));
  useEffect(() => {
    if (!moving) return undefined;
    const t = setInterval(() => { void refresh(); }, 5000);
    return () => clearInterval(t);
  }, [moving, refresh]);

  const start = async () => {
    setBusy(true); setNote('');
    try {
      const job = await startJob(cfg, task.trim(), base.trim(), dryRun, scope);
      setTask('');
      await refresh();
      openRun(job.id);
    } catch (e: any) { setNote(String(e?.message || e)); } finally { setBusy(false); }
  };

  return (
    <div className="demopanel pluginpanel admin-panel" aria-label="Admin">
      <p className="plugin-about">
        Describe a change to this agent. A run clones the repository, an engine makes the change,
        and the host's gate grades it from outside: the paths it touches, an entry in the
        architecture record, its own tests, and the base commit's tests passing. Only a change that passes is
        opened, as a draft pull request a person reviews and merges. A dry run stops at the grade
        and shows the pull request it would open. A run opens beside the chat, where you follow
        each step as it happens.
      </p>
      <div className="skill-form">
        <label className="admin-field">Task
          <textarea rows={5} value={task}
                    placeholder={scope === 'core' ? 'Change … so that …, with a test that …' : 'Add a plugin package that …'}
                    onChange={(e) => setTask(e.target.value)} />
        </label>
        <SegmentedControl className="sub" label="What the change may touch" value={scope} onChange={setScope}
                          items={SCOPES} />
        <p className="plugin-when">{SCOPE_TEXT[scope]}</p>
        <label className="admin-field">Base <small>optional: a commit or branch; the default is the base branch's tip</small>
          <input value={base} onChange={(e) => setBase(e.target.value)} />
        </label>
        <label className="tool-switch">
          <input type="checkbox" role="switch" checked={dryRun} onChange={(e) => setDryRun(e.target.checked)} />
          <span>Dry run: grade the change, open nothing</span>
        </label>
        <div className="skill-actions">
          <button type="button" className="demoback" disabled={busy || !task.trim()} onClick={start}>
            {dryRun ? 'Start a dry run' : 'Start a run'}
          </button>
          <button type="button" className="demoback" onClick={() => void refresh()}>Refresh</button>
        </div>
      </div>
      {note && <div className="plugin-when" role="status">{note}</div>}
      <GitHubAccountRow cfg={cfg} />
      <h4 className="plugin-group">Your runs</h4>
      {jobs.length ? (
        <ul className="plugin-rows">{jobs.map((j) => (
          <JobRow key={j.id} job={j} current={current === j.id && shell.mainOpen && shell.mainKey === KEY}
                  onOpen={() => openRun(j.id)} />
        ))}</ul>
      ) : <div className="plugin-when">No runs yet.</div>}
    </div>
  );
}

export const plugin: FrontendPlugin = {
  id: 'admin',
  setup(h) {
    // A run, live, in the pane beside the chat (stage 174).
    h.add('main', { Component: RunPane, label: 'Admin run' }, { key: KEY, order: 60 });
    h.add('tabs', {
      label: 'Admin',
      title: 'Propose a change to this agent as a draft pull request',
      Sidebar: AdminSidebar,
      starters: false,
    }, { key: 'admin', order: 40 });
    // Back from connecting a GitHub account (stage 207): open this section, where the row finishes it.
    if (takeReturn()) {
      // The plugins are set up before the shell first renders; try until it has.
      let tries = 0;
      const open = () => {
        try { h.shell().setTab('admin'); } catch { if ((tries += 1) < 50) setTimeout(open, 100); }
      };
      setTimeout(open, 0);
    }
  },
};
