// What a change came to, beside its conversation (architecture stage 347): its files, its checks, and
// the pull request that proposes it.
import type { AdminJob } from './api';
import { AccountLine, useGitHub } from './github';
import { previewHtml } from './preview';
import { type Part, checkTitle, checksOf, duration } from './standing';
import { Markdown } from './steps';
import { type DiffFile, usedTools } from './timeline';

const LAST_ROUND = 'This is the version before. It is being changed now.';

export function Files({ files, stale }: { files: DiffFile[]; stale: boolean }) {
  const sum = (of: 'added' | 'removed') => files.reduce((n, f) => n + f[of], 0).toLocaleString('en-US');
  return (
    <div className="adm-files">
      <p className="adm-lead">{files.length} file{files.length === 1 ? '' : 's'}, <span className="df-add">+{sum('added')}</span>{' '}
        <span className="df-del">−{sum('removed')}</span>. {stale && LAST_ROUND}</p>
      {files.map((file) => (
        <details key={file.path} className="df-file" open={files.length <= 6}>
          <summary>
            <code>{file.path}</code>
            {file.isNew && <span className="df-new">new</span>}
            <span className="df-add">+{file.added}</span><span className="df-del">−{file.removed}</span>
          </summary>
          <pre className="df-lines">{file.lines.map((l, i) => (
            <span key={i} className={`df-${l.kind}`}>{l.kind === 'add' ? '+' : l.kind === 'del' ? '−' : l.kind === 'ctx' ? ' ' : ''}{l.text}{'\n'}</span>
          ))}</pre>
        </details>
      ))}
    </div>
  );
}

const MARK = { ok: 'passed', no: 'failed', now: 'running', off: 'not run' };

/** `running`: the checks so far, while they run. `usual`: how long they took the last time. */
export function Checks({ job, running, stale, usual }: { job?: AdminJob; running?: Part[]; stale: boolean; usual?: number | null }) {
  const report = job?.report;
  const rows = running
    ? running.map((p) => ({ key: p.name, title: checkTitle(p.name), ok: p.ok, says: p.ok === undefined ? 'Running' : p.ok ? 'Passed' : 'Failed', detail: undefined }))
    : report?.verdict ? checksOf(report) : [];
  return (
    <div className="adm-checks">
      <p className="adm-lead">{stale ? LAST_ROUND : running
        ? `The server is running these on the change.${usual ? ` They took ${duration(usual)} the last time.` : ''}`
        : 'The server ran these on the change, outside what the change can touch.'}</p>
      <ul>{rows.map((c) => {
        const mark = c.ok === undefined ? 'now' : c.ok === null ? 'off' : c.ok ? 'ok' : 'no';
        const line = <><span className={`adm-mark ${mark}`} role="img" aria-label={MARK[mark]} /><strong>{c.title}</strong><span>{c.says}</span></>;
        return <li key={c.key}>{c.detail
          ? <details open={c.ok === false}><summary>{line}</summary><pre className="tl-code">{c.detail}</pre></details>
          : <div>{line}</div>}</li>;
      })}</ul>
      {!stale && !!job?.tried?.length && (<>
        <h4>What the changed agent answered while it was being made</h4>
        <ul>{job.tried.map((t, i) => (
          <li key={i}><details className="adm-tried"><summary><strong>{t.message}</strong><span>It {usedTools(t.tools)}, in {duration(t.seconds)}</span></summary>
            <Markdown text={t.answer} /></details></li>))}</ul>
      </>)}
      {!running && !!report?.review?.length && (<>
        <h4>For the person who reviews it</h4>
        <ul className="adm-review">{report.review.map((r) => <li key={r}>{r}</li>)}</ul>
      </>)}
    </div>
  );
}

export function Propose({ job, state, into, onOpen }: { job: AdminJob; state: string; into?: string; onOpen(): void }) {
  const github = useGitHub();
  const able = github.account?.linked || github.account?.sharedToken;
  return (
    <div className="adm-propose">
      <div className="adm-ask">
        <p>This proposes the change{into && ` to ${into}`} as a draft pull request, exactly as it passed. A person reviews
          and merges it.</p>
        <AccountLine github={github} />
        <button type="button" className="adm-go" disabled={!able || state !== 'graded'} onClick={onOpen}>
          {state === 'opening' ? 'Opening it…' : 'Open the pull request'}</button>
      </div>
      {job.pr_preview && (
        <details>
          <summary>What it will say</summary>
          <div className="md" dangerouslySetInnerHTML={{ __html: previewHtml(job.pr_preview) }} />
        </details>)}
    </div>
  );
}
