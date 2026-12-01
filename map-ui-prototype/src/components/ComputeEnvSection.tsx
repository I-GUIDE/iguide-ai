import { useCallback, useEffect, useState } from 'react';

import type { AgentConfig } from '../agentClient';
import { type ComputeEnv, type Level, fetchComputeEnv, saveComputeEnv } from '../computeEnv';

// The user's compute environment in the Plugins tab (stage 124): how much network their code runs
// get, up to the deployment's ceiling, and the hosts they added. The agent can ask to add a host,
// and only the user's approval on the card adds it; removing one needs no approval.

export function ComputeEnvSection({ cfg, live }: { cfg: AgentConfig; live: boolean }) {
  const [env, setEnv] = useState<ComputeEnv | null | undefined>(undefined);
  const [host, setHost] = useState('');
  const [note, setNote] = useState('');
  const [error, setError] = useState('');
  const refresh = useCallback(() => { if (live) fetchComputeEnv(cfg).then(setEnv); else setEnv(null); }, [cfg, live]);
  useEffect(() => { refresh(); }, [refresh]);

  const save = async (change: { level?: Level | null; hosts?: string[] }, done: string) => {
    setError(''); setNote('');
    try { setEnv(await saveComputeEnv(cfg, change)); setNote(done); setHost(''); }
    catch (e: any) { setError(String(e?.message || e)); }
  };
  if (!live) return <p className="pluginempty">Connect to a live agent to see your compute environment.</p>;
  if (env === undefined) return <p className="pluginempty">Loading your compute environment…</p>;
  if (env === null) return <p className="pluginempty">The compute environment could not be read from the agent.</p>;
  if (env.ceiling === 'off') {
    return <p className="plugin-when">Code runs offline on this deployment (packages still install), so there is nothing to choose.</p>;
  }
  const label = (lv: Level) => env.levels.find((l) => l.id === lv)?.label || lv;
  return (
    <>
      <p className="plugin-when">
        The network your code runs get. This deployment allows up to <b>{env.ceiling}</b> ({label(env.ceiling)}).
        Every address must be public, whatever you add.
      </p>
      {!env.enforced && (
        <p className="plugin-when skill-note" role="status">
          Saved, but not yet applied: this deployment's network proxy does not read per-user settings yet, so your
          runs get the deployment's level.
        </p>
      )}
      {note && <p className="plugin-when skill-note" role="status">{note}</p>}
      {error && <p className="skill-error" role="alert">{error}</p>}
      {env.canEdit ? (
        <>
          <div className="rule-row">
            <span>Level</span>
            <select value={env.level || ''} aria-label="Network level"
                    onChange={(e) => save({ level: (e.target.value || null) as Level | null }, 'Level saved.')}>
              <option value="">The deployment's ({env.ceiling})</option>
              {env.levels.map((l) => <option key={l.id} value={l.id}>{l.id}: {l.label}</option>)}
            </select>
          </div>
          <p className="plugin-when">In force: <b>{env.effective.level}</b>
            {env.effective.level === 'off' || env.effective.level === 'all' ? ' (added hosts do not apply at this level)' : ''}</p>
          <ul className="plugin-rows">
            {env.hosts.map((h) => (
              <li key={h} className="plugin-row rule-row-item">
                <div className="plugin-head"><code className="plugin-id">{h}</code><span className="plugin-kind">added</span></div>
                <div className="skill-actions">
                  <button type="button" className="demoback danger"
                          onClick={() => save({ hosts: env.hosts.filter((x) => x !== h) }, `Removed ${h}.`)}>Remove</button>
                </div>
              </li>
            ))}
          </ul>
          {env.hosts.length < env.maxHosts && (
            <div className="rule-row">
              <input type="text" placeholder="add a host, e.g. data.example.org (.example.org for subdomains)"
                     value={host} onChange={(e) => setHost(e.target.value)} aria-label="Host to add" />
              <button type="button" className="demoback" disabled={!host.trim()}
                      onClick={() => save({ hosts: [...env.hosts, host.trim()] }, `Added ${host.trim()}.`)}>Add</button>
            </div>
          )}
        </>
      ) : <p className="plugin-when">Sign in to choose your own level and hosts.</p>}
    </>
  );
}
