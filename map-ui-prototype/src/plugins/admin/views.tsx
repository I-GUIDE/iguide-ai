// What a change came to, beside its conversation (architecture stage 347): its files, its checks, and
// the pull request that proposes it, with what became of that on GitHub (stage 357).
import { useState } from 'react';
import { useStore } from '../../shell/store';
import type { AdminJob, Pull, Said } from './api';
import { AccountLine, useGitHub } from './github';
import { previewHtml } from './preview';
import { pulls } from './runs';
import { type Part, ago, checkTitle, checksOf, duration, handOver } from './standing';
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

const STATE = { draft: 'a draft', open: 'open for review', merged: 'merged', closed: 'closed without merging' };
const RESULT = { passed: 'ok', failed: 'no', running: 'now', skipped: 'off' } as const;

/** One thing said on GitHub. What others wrote reaches the engine only when the admin puts it in a message. */
function Comment({ said, onAsk }: { said: Said; onAsk?(text: string): void }) {
  return (
    <li>
      <p><strong>{said.who}</strong> {said.verdict || (said.where ? <>on <code>{said.where}</code></> : '')}{' '}
        <a href={said.url} target="_blank" rel="noreferrer">{ago(said.at, Date.now() / 1000)}</a></p>
      {said.text && <Markdown text={said.text} />}
      {onAsk && said.text && <button type="button" className="adm-link" onClick={() => onAsk(handOver([said]))}>Work on this</button>}
    </li>
  );
}

type OwnCheck = NonNullable<Pull['checks']>[number];
function GitHubCheck({ check, onAsk }: { check: OwnCheck; onAsk?(check: OwnCheck): Promise<void> }) {
  const [reading, setReading] = useState(false);
  return (
    <li><div><span className={`adm-mark ${RESULT[check.state]}`} role="img" aria-label={check.state} />
      <span><a href={check.url} target="_blank" rel="noreferrer">{check.name}</a>
        {onAsk && check.state === 'failed' && <button type="button" className="adm-link" disabled={reading} onClick={() => {
          setReading(true);
          void onAsk(check).finally(() => setReading(false));
        }}>{reading ? 'Reading what it printed…' : 'Work on this'}</button>}</span></div></li>
  );
}

/** What GitHub says of a change that was proposed. */
function OnGitHub({ job, pull, problem, onAsk, onCheck, onSay }: {
  job: AdminJob; pull?: Pull; problem?: string; onAsk(text: string): void; onCheck(check: OwnCheck): Promise<void>; onSay?(text: string): void;
}) {
  const link = <a href={job.pr_url} target="_blank" rel="noreferrer">{pull ? `Pull request ${pull.number}` : 'The pull request'}</a>;
  if (!pull) return <p className="adm-lead">{link} is on GitHub. {problem || 'Reading what is there…'}</p>;
  const { into, checks, said } = pull;
  const open = pull.state === 'draft' || pull.state === 'open';
  const fresh = (said || []).filter((s) => s.new);
  const asked = fresh.filter((s) => s.text);
  const earlier = (said || []).filter((s) => !s.new);
  const update = onSay && <button type="button" className="adm-link" onClick={() => onSay(`Bring it up to date with ${into}.`)}>Bring it up to date</button>;
  return (
    <div className="adm-checks">
      <p className="adm-lead">{link} into <code>{into}</code> is {STATE[pull.state]}. {problem}</p>
      {pull.conflicts && <p className="adm-lead">It cannot be merged: <code>{into}</code> has moved on, and both changed the same lines. {update}</p>}
      {pull.pushed && <p className="adm-lead">Somebody else pushed to it. {!pull.conflicts && update}</p>}
      {!!fresh.length && (<>
        <h4>New comments</h4>
        <ul className="adm-said">{fresh.map((s, i) => <Comment key={i} said={s} onAsk={open ? onAsk : undefined} />)}</ul>
        {open && asked.length > 1 && <button type="button" onClick={() => onAsk(handOver(asked))}>Work on all of them</button>}
      </>)}
      <h4>GitHub's own checks</h4>
      {checks?.length ? <ul>{checks.map((c) => <GitHubCheck key={c.id} check={c} onAsk={open ? onCheck : undefined} />)}</ul>
        : <p className="adm-lead">{checks ? 'None ran on this version.' : 'This account may not read them.'}</p>}
      {!!earlier.length && <details><summary>Earlier comments, {earlier.length}</summary>
        <ul className="adm-said">{earlier.map((s, i) => <Comment key={i} said={s} />)}</ul></details>}
    </div>
  );
}

/** `into`: where a change that was not proposed yet goes. `onSay`: tells the engine at once, while it can be told. */
export function PullRequest({ job, state, into, onOpen, onAsk, onCheck, onSay }: {
  job: AdminJob; state: string; into?: string; onOpen(): void; onAsk(text: string): void; onCheck(check: OwnCheck): Promise<void>; onSay?(text: string): void;
}) {
  const github = useGitHub();
  const able = github.account?.linked || github.account?.sharedToken;
  const seen = useStore(pulls, (s) => s[job.id]);
  const there = !!job.pr_url;
  const busy = state === 'opening';
  return (
    <div className="adm-propose">
      {(state === 'graded' || busy) && (
        <div className="adm-ask">
          <p>{there ? 'This puts the version that just passed on the pull request, as its next commit.'
            : `This proposes the change${into ? ` to ${into}` : ''} as a draft pull request, exactly as it passed. A person reviews and merges it.`}</p>
          <AccountLine github={github} />
          <button type="button" className="adm-go" disabled={!able || busy} onClick={onOpen}>{busy ? (there ? 'Updating it…' : 'Opening it…')
            : there ? 'Update the pull request' : 'Open the pull request'}</button>
        </div>)}
      {there && <OnGitHub job={job} pull={seen?.pull} problem={seen?.problem} onAsk={onAsk} onCheck={onCheck} onSay={onSay} />}
      {job.pr_preview && (
        <details>
          <summary>{there && state === 'opened' ? 'What it says' : 'What it will say'}</summary>
          <div className="md" dangerouslySetInnerHTML={{ __html: previewHtml(job.pr_preview) }} />
        </details>)}
    </div>
  );
}
