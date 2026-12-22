import { useEffect, useState } from 'react';
import { CREDENTIALS, absoluteUrl, authHeaders, type AgentConfig } from '../agentClient';

/** The line above a page that tries a change (stage 345): the page looks like the deployed one, so
 *  it has to say that what answers is not, and when that has ended. */
export function TryStrip({ run, cfg }: { run: string; cfg: AgentConfig }) {
  const [trial, setTrial] = useState<{ task?: string; state?: string; error?: string }>({ state: 'ready' });
  useEffect(() => {
    const ask = () => void fetch(absoluteUrl(`/agent/admin/changes/${run}/try`, cfg),
      { credentials: CREDENTIALS, headers: authHeaders(cfg, false) })
      .then((r) => (r.ok ? r.json() : null)).then((t) => { if (t) setTrial(t); }).catch(() => undefined);
    ask();
    const timer = setInterval(ask, 5_000);
    return () => clearInterval(timer);
  }, [run, cfg]);
  useEffect(() => { if (trial.task) document.title = `Trying: ${trial.task}`; }, [trial.task]);
  if (window.parent !== window) return null;        // in the run's pane, which says all of this around it
  const over = trial.state !== 'ready';
  return (
    <div className={`try-strip${over ? ' over' : ''}`} role="status">
      <strong>{over ? 'This change is not running' : 'Trying a change'}</strong>
      <span title={trial.task}>{trial.task}</span>
      <small>{over ? `${trial.error || 'It was stopped.'} Start it again from its run in Admin.`
        : 'Not merged. Nothing here is kept.'}</small>
    </div>
  );
}
