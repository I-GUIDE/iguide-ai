// The run's change, running (architecture stage 345). A second agent is made from the change and this
// same page is opened on it, in a frame, so an admin can ask it something, press its buttons and see
// what it draws before anyone merges it. The changed agent's code never runs in this page: what is
// in the frame is the deployed page, and only what answers it is the change.
import { useEffect, useRef, useState } from 'react';
import { useShell } from '../../shell/ShellContext';
import { type AdminJob, type TryState, getTry, startTry, stopTry } from './api';

const GOING = new Set(['preparing', 'starting']);

export function TryView({ job, shown }: { job: AdminJob; shown: boolean }) {
  const shell = useShell();
  const shellRef = useRef(shell); shellRef.current = shell;
  const [trial, setTrial] = useState<TryState | null>(null);
  const [problem, setProblem] = useState('');
  const act = async (ask: typeof getTry) => {
    try { setTrial(await ask(shellRef.current.agentConfig(), job.id)); setProblem(''); }
    catch (e: any) { setProblem(String(e?.message || e)); }
  };
  const going = GOING.has(trial?.state || '');
  // Often while it starts; now and then once it runs, to say when it has ended. `job.tree` too: a
  // follow-up moves the run on from the change that is running here.
  useEffect(() => {
    void act(getTry);
    const timer = setInterval(() => void act(getTry), going ? 1500 : 15_000);
    return () => clearInterval(timer);
  }, [going, job.tree, job.state]);

  const start = <button type="button" className="demoback" onClick={() => void act(startTry)}>
    {trial?.state === 'none' ? 'Start it' : 'Start it again'}</button>;
  const address = `${location.pathname}?try=${job.id}`;
  return (
    <div className="admin-try" hidden={!shown && trial?.state !== 'ready'} style={shown ? undefined : { visibility: 'hidden' }}>
      {problem && <div className="viewpane-errors" role="status">{problem}</div>}
      {trial?.state === 'ready' ? (<>
        <div className="admin-try-bar">
          {trial.current === false
            ? <><span><strong>The run has moved on.</strong> This is still the change as it was in round {trial.round}.</span>
                <button type="button" className="demoback" onClick={() => void act(startTry)}>Try the new one</button></>
            : <span>The agent below runs this change. Ask it something.</span>}
          <a href={address} target="_blank" rel="noreferrer">Open in its own tab</a>
          <button type="button" className="demoback" onClick={() => void act(stopTry)}>Stop</button>
        </div>
        {/* A new address for each start: the page in the frame belongs to one changed agent. */}
        <iframe key={trial.started} className="viewpane-frame" src={address} title="The changed agent" />
      </>) : (
        <div className="admin-try-start">
          {trial && going && <p role="status"><span className="tl-spinner" aria-hidden="true" />{trial.state === 'preparing'
            ? 'Building the changed agent…' : 'Starting the changed agent…'} Usually under a minute.</p>}
          {trial && !going && (<>
            <p>Use this change before anyone merges it: a second agent is started from it, beside the deployed
              one, and this page opens on it. It has no conversations and files but those you give it, and keeps
              nothing when it ends.</p>
            {trial.missing.length > 0 && <p>It does not have {trial.missing.join(', ')}.</p>}
            {trial.state === 'stopped' && <p>{trial.error || 'It was stopped.'}</p>}
            {trial.state === 'failed' && <p className="tl-error">{trial.error}</p>}
            {trial.why_not ? <p className="tl-error">{trial.why_not}</p> : <p>{start}</p>}
            {trial.log && <details><summary>Its log</summary><pre className="tl-code">{trial.log}</pre></details>}
          </>)}
        </div>
      )}
    </div>
  );
}
