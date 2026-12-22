// The run's change, running (architecture stage 345). A second agent is made from the change and this
// same page is opened on it, in a frame, so an admin can ask it something, press its buttons and see
// what it draws before anyone merges it. The changed code never runs in this page: what is in the
// frame is the deployed page, which holds a changed page in a frame of its own (stage 349).
import { useEffect, useRef, useState } from 'react';
import { useShell } from '../../shell/ShellContext';
import { type AdminJob, type TryState, getTry, startTry, stopTry } from './api';
import { problemOf } from './standing';

const GOING = new Set(['preparing', 'starting']);

export function TryView({ job, shown, onFix }: { job: AdminJob; shown: boolean; onFix(text: string): void }) {
  const shell = useShell();
  const shellRef = useRef(shell); shellRef.current = shell;
  const [trial, setTrial] = useState<TryState | null>(null);
  const [problem, setProblem] = useState('');
  const [phone, setPhone] = useState(false);
  const frame = useRef<HTMLIFrameElement>(null);
  const act = async (ask: typeof getTry) => {
    try { setTrial(await ask(shellRef.current.agentConfig(), job.id)); setProblem(''); }
    catch (e) { setProblem(problemOf(e)); }
  };
  const going = GOING.has(trial?.state || '');
  // Often while it starts; now and then once it runs, to say when it has ended. `job.tree` too: a
  // follow-up moves the run on from the change that is running here.
  useEffect(() => {
    void act(getTry);
    const timer = setInterval(() => void act(getTry), going ? 1500 : 15_000);
    return () => clearInterval(timer);
  }, [going, job.tree, job.state]);
  // The changed page's own error, put in the message box for the admin to send.
  useEffect(() => {
    const hear = (e: MessageEvent) => {
      if (e.origin === location.origin && e.source === frame.current?.contentWindow && e.data?.iguide === 'try' && e.data.fix) {
        onFix(String(e.data.fix));
      }
    };
    window.addEventListener('message', hear);
    return () => window.removeEventListener('message', hear);
  }, [onFix]);

  const address = `${location.pathname}?try=${job.id}`;
  const over = trial?.state === 'stopped' || trial?.state === 'failed';
  // Behind another view it stays, out of sight at full size: closing it would end the conversation in it.
  return (
    <div className={`adm-try${shown ? '' : ' behind'}`} hidden={!shown && trial?.state !== 'ready'}>
      {problem && <p className="adm-problem" role="status">{problem}</p>}
      {trial?.state === 'ready' ? (<>
        <div className="adm-try-bar">
          {trial.current === false
            ? <><span><strong>The change has moved on.</strong> The agent below is an earlier version of it.</span>
                <button type="button" className="adm-link" onClick={() => void act(startTry)}>Try the new one</button></>
            : <span>{trial.page === 'built' ? 'This is the changed page, with the changed agent.'
                : trial.page === 'failed' ? <><strong>The changed page could not be built.</strong> Below is the deployed page on the changed agent.</>
                : 'The agent below runs this change. Ask it something.'}</span>}
          {trial.page === 'failed' && <button type="button" className="adm-link" onClick={() => onFix(
            `The changed page does not build:\n${(trial.page_log || '').slice(0, 1500)}\nFind why and fix it.`)}>Ask for a fix</button>}
          {trial.page === 'built' && <button type="button" className="adm-link adm-wide" onClick={() => setPhone(!phone)}>{phone ? 'Full width' : 'Phone width'}</button>}
          <a href={address} target="_blank" rel="noreferrer">Open in its own tab</a>
          <button type="button" className="adm-link" onClick={() => void act(stopTry)}>Stop</button>
        </div>
        {trial.page === 'failed' && <details className="adm-try-log"><summary>What the build said</summary><pre className="tl-code">{trial.page_log}</pre></details>}
        {/* A new address for each start: the page in the frame belongs to one changed agent. */}
        <iframe key={trial.started} ref={frame} className={phone ? 'phone' : ''} src={address} title="The changed agent" />
      </>) : trial && (going ? (
        <div className="adm-ask"><p className="adm-now" role="status"><span className="tl-spinner" aria-hidden="true" />
          <span>{trial.state === 'preparing' ? 'Building the changed agent.' : 'Starting it.'} Usually under a minute.</span></p></div>
      ) : (
        <div className="adm-ask">
          {over && <p className={trial.state === 'failed' ? 'tl-error' : ''}>{trial.error || 'It was stopped.'}</p>}
          <p>Use the change before anyone merges it. A second agent starts with the change in it, and you use it here as a user
            would. It begins with no conversations or files, and keeps nothing when it ends.</p>
          {trial.missing.length > 0 && <p>It does not have {trial.missing.join(', ')}.</p>}
          {trial.why_not ? <p className="tl-error">{trial.why_not}</p>
            : <button type="button" className="adm-go" onClick={() => void act(startTry)}>{over ? 'Start it again' : 'Start it'}</button>}
          {trial.log && <details><summary>What it printed</summary><pre className="tl-code">{trial.log}</pre></details>}
        </div>
      ))}
    </div>
  );
}
