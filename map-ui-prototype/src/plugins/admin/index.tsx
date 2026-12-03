// Admin mode's page (architecture stage 169; plugin-system-plan.md, Phase 3, "the admin's entry
// point"): a section of the left panel where an admin describes a change, starts a run, and
// follows it to the gate's verdict and the draft pull request.
//
// Loaded only for a caller the agent accepts at /agent/admin/changes (`allowed` in
// src/plugins/index.ts), so nobody else downloads it or sees the section. The server checks
// every request again; this only keeps the section off pages it would refuse.
import { useCallback, useEffect, useState } from 'react';
import { useShell } from '../../shell/ShellContext';
import type { FrontendPlugin } from '../../shell/plugin';
import { renderMarkdown } from '../../markdown';
import { type AdminJob, FINAL, getJob, listJobs, startJob } from './api';

/** The pull request body as the page shows it. GitHub folds its <details> blocks; the page's
 *  renderer escapes every tag, so each becomes a heading instead of showing as literal text. */
function previewHtml(body: string): string {
  const md = body
    .replace(/<details><summary>([^<]*)<\/summary>/g, '**$1**')
    .replace(/<\/details>/g, '');
  return renderMarkdown(md, (u) => u);
}

const STATE_TEXT: Record<string, string> = {
  queued: 'Queued', cloning: 'Cloning the repository', working: 'The engine is making the change',
  grading: 'The gate is grading it', opening: 'Opening the draft pull request',
  opened: 'Opened as a draft pull request', graded: 'Passed the gate (dry run, nothing opened)',
  rejected: 'Rejected by the gate', failed: 'Failed',
};

function JobRow({ job, onOpen, open, detail }: { job: AdminJob; onOpen(): void; open: boolean; detail?: AdminJob }) {
  const labels = Object.keys(detail?.report?.protected || {});
  return (
    <li className="plugin-row admin-job">
      <div className="plugin-head">
        <strong className="admin-task">{job.task.split('\n')[0]}</strong>
        <span className={`plugin-state${job.state === 'opened' || job.state === 'graded' ? ' is-on' : FINAL.has(job.state) ? ' is-off' : ''}`}>
          {STATE_TEXT[job.state] || job.state}
        </span>
      </div>
      {job.pr_url && <div className="plugin-when"><a href={job.pr_url} target="_blank" rel="noreferrer">{job.pr_url}</a></div>}
      {job.error && <div className="plugin-when">{job.error}</div>}
      <div className="skill-actions">
        <button type="button" className="demoback" aria-expanded={open} onClick={onOpen}>{open ? 'Close' : 'Details'}</button>
      </div>
      {open && detail && (
        <div className="admin-detail">
          {detail.branch && <div className="plugin-when">branch <code>{detail.branch}</code> from <code>{(detail.base || '').slice(0, 12)}</code></div>}
          {detail.report?.reasons?.length ? (
            <ul>{detail.report.reasons.map((r) => <li key={r}>{r}</li>)}</ul>
          ) : null}
          {labels.length ? <div className="plugin-when">needs review from: {labels.join(', ')}</div> : null}
          {detail.pr_preview ? (
            <details><summary>The pull request it would open</summary>
              <div className="md admin-preview" dangerouslySetInnerHTML={{ __html: previewHtml(detail.pr_preview) }} />
            </details>
          ) : detail.diff ? (
            <details><summary>The change</summary><pre className="skill-md">{detail.diff}</pre></details>
          ) : null}
          {detail.transcript ? <pre className="skill-md">{detail.transcript.slice(-4000)}</pre> : null}
        </div>
      )}
    </li>
  );
}

function AdminSidebar() {
  const shell = useShell();
  const cfg = shell.agentConfig();
  const [task, setTask] = useState('');
  const [base, setBase] = useState('');
  const [dryRun, setDryRun] = useState(true);
  const [jobs, setJobs] = useState<AdminJob[]>([]);
  const [note, setNote] = useState('');
  const [busy, setBusy] = useState(false);
  const [open, setOpen] = useState<string | null>(null);
  const [detail, setDetail] = useState<AdminJob | undefined>();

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
      await startJob(cfg, task.trim(), base.trim(), dryRun);
      setTask('');
      await refresh();
    } catch (e: any) { setNote(String(e?.message || e)); } finally { setBusy(false); }
  };
  const toggle = async (id: string) => {
    if (open === id) { setOpen(null); return; }
    setOpen(id); setDetail(undefined);
    try { setDetail(await getJob(cfg, id)); } catch (e: any) { setNote(String(e?.message || e)); }
  };

  return (
    <div className="demopanel pluginpanel admin-panel" aria-label="Admin">
      <p className="plugin-about">
        Describe a change to this agent. A run clones the repository, an engine makes the change,
        and the host's gate grades it from outside: one plugin package, its tests, an entry in the
        architecture record, and the base commit's tests passing. Only a change that passes is
        opened, as a draft pull request a person reviews and merges. A dry run stops at the grade
        and shows the pull request it would open.
      </p>
      <div className="skill-form">
        <label className="admin-field">Task
          <textarea rows={5} value={task} placeholder="Add a plugin package that …"
                    onChange={(e) => setTask(e.target.value)} />
        </label>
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
      <h4 className="plugin-group">Your runs</h4>
      {jobs.length ? (
        <ul className="plugin-rows">{jobs.map((j) => (
          <JobRow key={j.id} job={j} open={open === j.id} detail={open === j.id ? detail : undefined}
                  onOpen={() => void toggle(j.id)} />
        ))}</ul>
      ) : <div className="plugin-when">No runs yet.</div>}
    </div>
  );
}

export const plugin: FrontendPlugin = {
  id: 'admin',
  setup(h) {
    h.add('tabs', {
      label: 'Admin',
      title: 'Propose a change to this agent as a draft pull request',
      Sidebar: AdminSidebar,
      starters: false,
    }, { key: 'admin', order: 40 });
  },
};
