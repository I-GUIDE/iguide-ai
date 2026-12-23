import { useCallback, useEffect, useState } from 'react';

import type { AgentConfig } from '../agentClient';
import {
  type ComputeEnv, type EnvChange, type Level, addKey, buildPending, buildWords, fetchComputeEnv, keyTarget,
  nothingToChoose, parsePackages, rebuildPackages, removeKey, saveComputeEnv,
} from '../computeEnv';

// The user's compute environment in the Tools tab (stage 124): how much network their code runs
// get, up to the deployment's ceiling, and the hosts they added. The agent can ask to add a host,
// and only the user's approval on the card adds it; removing one needs no approval.
// Keys (stage 294): a key the user saves for a host is sealed for the network proxy by the agent
// and never shown again; the proxy adds it to the run's HTTPS requests to that host.
// Packages (stage 295): the user's own pip packages and setup script, built once into a cache
// every one of their runs mounts, where the agent says it builds one.
// Where code has no network there is nothing here to set, and the section is not shown (stage 368).

export function ComputeEnvSection({ cfg, live }: { cfg: AgentConfig; live: boolean }) {
  const [env, setEnv] = useState<ComputeEnv | null | undefined>(undefined);
  const refresh = useCallback(() => { if (live) fetchComputeEnv(cfg).then(setEnv); else setEnv(null); }, [cfg, live]);
  useEffect(() => { refresh(); }, [refresh]);
  // Not before the answer: a section that turns out to have nothing to set would show for a moment and go.
  if (env === undefined || (env && nothingToChoose(env))) return null;
  return (
    <>
      <h3 className="plugin-section">Compute environment</h3>
      {!live ? <p className="pluginempty">Connect to a live agent to see your compute environment.</p>
        : env === null ? <p className="pluginempty">The compute environment could not be read from the agent.</p>
        : <Settings cfg={cfg} env={env} setEnv={setEnv} refresh={refresh} />}
    </>
  );
}

function Settings({ cfg, env, setEnv, refresh }: {
  cfg: AgentConfig; env: ComputeEnv; setEnv: (env: ComputeEnv) => void; refresh: () => void;
}) {
  const [host, setHost] = useState('');
  const [note, setNote] = useState('');
  const [error, setError] = useState('');

  const save = async (change: EnvChange, done: string) => {
    setError(''); setNote('');
    try { setEnv(await saveComputeEnv(cfg, change)); setNote(done); setHost(''); }
    catch (e: any) { setError(String(e?.message || e)); }
  };
  const [keyHost, setKeyHost] = useState('');
  const [keyValue, setKeyValue] = useState('');
  const [keyWhere, setKeyWhere] = useState('Authorization');
  const [keyPrefix, setKeyPrefix] = useState('Bearer');
  const [keyParam, setKeyParam] = useState('key');
  const saveKey = async () => {
    const value = keyValue;
    setKeyValue('');                 // the field never keeps the key, whatever the answer
    setError(''); setNote('');
    const h = keyHost.trim();
    try {
      setEnv(await addKey(cfg, keyWhere === '?' ? { host: h, value, param: keyParam.trim() }
        : { host: h, value, header: keyWhere, prefix: keyPrefix }));
      setNote(`Key saved for ${h}.`); setKeyHost('');
    } catch (e: any) { setError(String(e?.message || e)); }
  };
  const dropKey = async (h: string) => {
    setError(''); setNote('');
    try { setEnv(await removeKey(cfg, h)); setNote(`Removed the key for ${h}.`); }
    catch (e: any) { setError(String(e?.message || e)); }
  };
  const packages = env.canEdit && env.build?.state !== 'unsupported'
    ? <PackagesBlock env={env} save={save} rebuild={async () => {
        setError(''); setNote('');
        try { setEnv(await rebuildPackages(cfg)); setNote('Building again.'); }
        catch (e: any) { setError(String(e?.message || e)); }
      }} refresh={refresh} />
    : null;
  if (env.ceiling === 'off') {
    return (
      <>
        <p className="plugin-when">This deployment has no network levels to choose from.</p>
        {note && <p className="plugin-when skill-note" role="status">{note}</p>}
        {error && <p className="skill-error" role="alert">{error}</p>}
        {packages}
      </>
    );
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
          Saved, but not applied here: this deployment is not set up to apply per-user network settings, so your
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
          {env.keysOffered && (
            <>
              <p className="plugin-when"><b>Keys</b></p>
              <p className="plugin-when">
                A key you save for one host is added to your code's HTTPS requests to that host by the network
                proxy. Your code never sees it, and it cannot be shown again here once saved.
              </p>
              {!env.keysEnforced && (
                <p className="plugin-when skill-note" role="status">
                  Saved, but not applied here: this deployment does not apply per-user network settings, so no key
                  is added to your runs.
                </p>
              )}
              <ul className="plugin-rows">
                {(env.keys || []).map((k) => (
                  <li key={k.host} className="plugin-row rule-row-item">
                    <div className="plugin-head"><code className="plugin-id">{k.host}</code>
                      <span className="plugin-kind">{keyTarget(k)}</span></div>
                    <div className="skill-actions">
                      <button type="button" className="demoback danger" onClick={() => dropKey(k.host)}>Remove</button>
                    </div>
                  </li>
                ))}
              </ul>
              <div className="rule-row">
                <input type="text" placeholder="host, e.g. api.census.gov" value={keyHost}
                       onChange={(e) => setKeyHost(e.target.value)} aria-label="Host for the key" />
                <input type="password" placeholder="key" value={keyValue} autoComplete="off"
                       onChange={(e) => setKeyValue(e.target.value)} aria-label="Key" />
              </div>
              <div className="rule-row">
                <select value={keyWhere} onChange={(e) => setKeyWhere(e.target.value)} aria-label="Send the key as">
                  {(env.keyHeaders || ['Authorization']).map((h) => <option key={h} value={h}>{h} header</option>)}
                  <option value="?">query parameter</option>
                </select>
                {keyWhere === '?' ? (
                  <input type="text" value={keyParam} onChange={(e) => setKeyParam(e.target.value)}
                         aria-label="Query parameter name" placeholder="key" />
                ) : (
                  <select value={keyPrefix} onChange={(e) => setKeyPrefix(e.target.value)} aria-label="Prefix">
                    {(env.keyPrefixes || ['']).map((p) => <option key={p} value={p}>{p || '(no prefix)'}</option>)}
                  </select>
                )}
                <button type="button" className="demoback" disabled={!keyHost.trim() || !keyValue}
                        onClick={saveKey}>Save key</button>
              </div>
              <label className="tool-switch" title="Only GET, HEAD and OPTIONS requests leave your runs">
                <input type="checkbox" role="switch" checked={!!env.getOnly} aria-label="GET only"
                       onChange={(e) => save({ getOnly: e.target.checked }, e.target.checked
                         ? 'Your runs may now only read (GET, HEAD, OPTIONS).' : 'Your runs may send any method again.')} />
                <span>GET only: your code may read from the web but not send to it</span>
              </label>
            </>
          )}
          {packages}
        </>
      ) : <p className="plugin-when">Sign in to choose your own level and hosts.</p>}
    </>
  );
}

function PackagesBlock({ env, save, rebuild, refresh }: {
  env: ComputeEnv; save: (change: EnvChange, done: string) => Promise<void>;
  rebuild: () => Promise<void>; refresh: () => void;
}) {
  const savedPackages = (env.packages || []).join('\n');
  const savedSetup = env.setup || '';
  const [pk, setPk] = useState(savedPackages);
  const [setup, setSetup] = useState(savedSetup);
  useEffect(() => { setPk(savedPackages); }, [savedPackages]);
  useEffect(() => { setSetup(savedSetup); }, [savedSetup]);
  // While a build is under way the panel asks again, so "Building…" turns into the result.
  const pending = buildPending(env.build);
  useEffect(() => {
    if (!pending) return undefined;
    const t = window.setTimeout(refresh, 5000);
    return () => window.clearTimeout(t);
  }, [pending, env, refresh]);
  const changed = pk !== savedPackages || setup !== savedSetup;
  const b = env.build;
  return (
    <>
      <p className="plugin-when"><b>Packages</b></p>
      <p className="plugin-when">
        Packages you always need, installed once for every code run instead of again in each conversation, and a
        setup script for anything pip cannot install (it runs with <code>$USER_DEPS</code> naming the directory
        your runs mount).
      </p>
      <textarea rows={3} value={pk} onChange={(e) => setPk(e.target.value)} className="env-text" aria-label="Your packages"
                placeholder={'one per line, e.g.\nrasterstats\nxarray>=2024.1'} spellCheck={false} />
      <textarea rows={4} value={setup} onChange={(e) => setSetup(e.target.value)} className="env-text" aria-label="Setup script"
                placeholder="optional bash, e.g. curl -sSLo $USER_DEPS/data.csv https://…" spellCheck={false} />
      <div className="rule-row">
        <button type="button" className="demoback" disabled={!changed}
                onClick={() => save({ packages: parsePackages(pk), setup }, 'Saved.')}>
          Save and build</button>
        {b?.state === 'failed' && <button type="button" className="demoback" onClick={rebuild}>Build again</button>}
      </div>
      <p className="plugin-when" role="status" aria-label="Package build">{buildWords(b)}</p>
      {b?.log && (b.state === 'failed' || b.state === 'ready') && (
        <details className="plugin-when">
          <summary>Build log</summary>
          <pre className="build-log">{b.log}</pre>
        </details>
      )}
    </>
  );
}
