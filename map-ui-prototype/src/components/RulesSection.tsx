import { useCallback, useEffect, useState } from 'react';

import type { AgentConfig } from '../agentClient';
import { type Rule, describeRule, fetchRules, ruleId, saveRules, type RuleListing } from '../rules';

// Rules in the Plugins tab (stage 119). The deployment's are shown and cannot be changed here; the
// user's own can be added, removed, or edited as JSON. Every rule only restricts.

const OPS: [string, string][] = [['eq', 'is'], ['ne', 'is not'], ['gt', '>'], ['lt', '<'], ['missing', 'is not given'],
  ['contains', 'contains'], ['host_not_in', 'host is not on']];

function AddRule({ taken, onAdd }: { taken: string[]; onAdd: (r: Rule) => void }) {
  const [kind, setKind] = useState<'tool' | 'answer'>('tool');
  const [tool, setTool] = useState('');
  const [then, setThen] = useState<'ask' | 'deny'>('ask');
  const [arg, setArg] = useState('');
  const [op, setOp] = useState('eq');
  const [value, setValue] = useState('');
  const [reason, setReason] = useState('');
  const [pattern, setPattern] = useState('');
  const build = (): Rule | null => {
    const tools = tool.split(/[,\s]+/).filter(Boolean);
    if (kind === 'tool') {
      if (!tools.length || !reason.trim()) return null;
      let cond: Record<string, unknown> | undefined;
      if (arg.trim()) {
        const v: unknown = op === 'missing' ? true
          : op === 'host_not_in' ? value.split(/[,\s]+/).filter(Boolean)
          : (op === 'gt' || op === 'lt') ? Number(value) : value;
        cond = { [arg.trim()]: { [op]: v } };
      }
      return { id: ruleId(`${then} ${tools[0]} ${arg}`, taken), kind: 'tool', tool: tools, ...(cond ? { if: cond as any } : {}), then, reason: reason.trim() };
    }
    if (!pattern.trim() || !reason.trim()) return null;
    return { id: ruleId(`mention ${pattern}`, taken), kind: 'answer', ...(tools.length ? { when_tool: tools } : {}),
             must_mention_any: [pattern.trim()], message: reason.trim() };
  };
  const rule = build();
  return (
    <div className="skill-form rule-form">
      <div className="subtabs" role="tablist" aria-label="Kind of rule">
        {(['tool', 'answer'] as const).map((k) => (
          <button key={k} type="button" role="tab" aria-selected={kind === k} className={`subtab${kind === k ? ' on' : ''}`}
                  onClick={() => setKind(k)}>{k === 'tool' ? 'Before a tool runs' : 'Check the answer'}</button>
        ))}
      </div>
      {kind === 'tool' ? (
        <>
          <div className="rule-row">
            <select value={then} onChange={(e) => setThen(e.target.value as 'ask' | 'deny')} aria-label="What to do">
              <option value="ask">Ask me before</option><option value="deny">Refuse</option>
            </select>
            <input type="text" placeholder="tool, e.g. admin_boundary" value={tool} onChange={(e) => setTool(e.target.value)} />
          </div>
          <div className="rule-row">
            <span>when</span>
            <input type="text" placeholder="argument (optional)" value={arg} onChange={(e) => setArg(e.target.value)} />
            <select value={op} onChange={(e) => setOp(e.target.value)} aria-label="Condition">
              {OPS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
            </select>
            {op !== 'missing' && <input type="text" placeholder="value" value={value} onChange={(e) => setValue(e.target.value)} />}
          </div>
          <input type="text" placeholder="What you will be asked, or why it is refused" value={reason} onChange={(e) => setReason(e.target.value)} />
        </>
      ) : (
        <>
          <input type="text" placeholder="after this tool ran (optional), e.g. embed_region" value={tool} onChange={(e) => setTool(e.target.value)} />
          <input type="text" placeholder="the answer must mention (a word or pattern)" value={pattern} onChange={(e) => setPattern(e.target.value)} />
          <input type="text" placeholder="What the agent is told if it does not" value={reason} onChange={(e) => setReason(e.target.value)} />
        </>
      )}
      {rule && <p className="plugin-when">{describeRule(rule)}</p>}
      <div className="skill-actions">
        <button type="button" className="demoback" disabled={!rule} onClick={() => rule && onAdd(rule)}>Add rule</button>
      </div>
    </div>
  );
}

export function RulesSection({ cfg, live }: { cfg: AgentConfig; live: boolean }) {
  const [listing, setListing] = useState<RuleListing | null | undefined>(undefined);
  const [adding, setAdding] = useState(false);
  const [json, setJson] = useState<string | null>(null);
  const [note, setNote] = useState('');
  const [error, setError] = useState('');
  const refresh = useCallback(() => { if (live) fetchRules(cfg).then(setListing); else setListing(null); }, [cfg, live]);
  useEffect(() => { refresh(); }, [refresh]);

  const save = async (next: Rule[], done: string) => {
    setError(''); setNote('');
    try {
      const mine = await saveRules(cfg, next);
      setListing((l) => (l ? { ...l, mine } : l)); setNote(done); setAdding(false); setJson(null);
    } catch (e: any) { setError(String(e?.message || e)); }
  };
  if (!live) return <p className="pluginempty">Rules are kept on the agent; connect to a live agent to see them.</p>;
  if (listing === undefined) return <p className="pluginempty">Loading rules…</p>;
  if (listing === null) return <p className="pluginempty">The rules could not be read from the agent.</p>;
  return (
    <>
      <p className="plugin-when">A rule asks before or refuses a tool call, or checks the answer. Rules only restrict.</p>
      {note && <p className="plugin-when skill-note" role="status">{note}</p>}
      {error && <p className="skill-error" role="alert">{error}</p>}
      {listing.deployment.length > 0 && (
        <ul className="plugin-rows">
          {listing.deployment.map((r) => (
            <li key={r.id} className="plugin-row rule-row-item">
              <div className="plugin-head"><code className="plugin-id">{r.id}</code><span className="plugin-kind">this deployment</span></div>
              <div className="plugin-about">{describeRule(r)}</div>
            </li>
          ))}
        </ul>
      )}
      {listing.canEdit ? (
        <>
          <ul className="plugin-rows">
            {listing.mine.map((r) => (
              <li key={r.id} className="plugin-row rule-row-item">
                <div className="plugin-head"><code className="plugin-id">{r.id}</code><span className="plugin-kind">yours</span></div>
                <div className="plugin-about">{describeRule(r)}</div>
                <div className="plugin-when">{r.kind === 'tool' ? r.reason : r.message}</div>
                <div className="skill-actions">
                  <button type="button" className="demoback danger"
                          onClick={() => save(listing.mine.filter((x) => x.id !== r.id), `Removed ${r.id}.`)}>Remove</button>
                </div>
              </li>
            ))}
          </ul>
          <div className="skill-actions">
            <button type="button" className="demoback" onClick={() => { setAdding(!adding); setJson(null); }}>{adding ? 'Cancel' : 'Add a rule'}</button>
            <button type="button" className="demoback" onClick={() => { setJson(json === null ? JSON.stringify(listing.mine, null, 2) : null); setAdding(false); }}>
              {json === null ? 'Edit as JSON' : 'Close JSON'}</button>
          </div>
          {adding && <AddRule taken={listing.mine.map((r) => r.id)} onAdd={(r) => save([...listing.mine, r], `Added ${r.id}.`)} />}
          {json !== null && (
            <div className="skill-form">
              <textarea rows={10} value={json} onChange={(e) => setJson(e.target.value)} aria-label="Your rules as JSON" />
              <div className="skill-actions">
                <button type="button" className="demoback" onClick={() => {
                  let parsed: unknown;
                  try { parsed = JSON.parse(json); } catch (e: any) { setError(`Not JSON: ${e.message}`); return; }
                  save(parsed as Rule[], 'Rules saved.');
                }}>Save</button>
              </div>
            </div>
          )}
        </>
      ) : <p className="plugin-when">Sign in to keep your own rules.</p>}
    </>
  );
}
