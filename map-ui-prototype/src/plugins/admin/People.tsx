// The Admin section's people (architecture stage 365): the requests that wait for an admin, the people let in by
// name, and who gets in by their role. Only where the agent knows who is calling.
import { useCallback, useEffect, useMemo, useState } from 'react';
import type { AgentConfig } from '../../agentClient';
import { useShell } from '../../shell/ShellContext';
import { createStore, useStore } from '../../shell/store';
import { type PeopleList, type Person, type Right, type Spending, getPeople, getSpending, nameOne, setLimit } from './api';
import { type Named, asksFor, extras, limitFrom, mayOf, nameOf, named, no, rules, shortId, yes } from './access';
import { ago, problemOf } from './standing';

export const people = createStore<{ list: PeopleList | null; problem: string }>({ list: null, problem: '' });

export async function refreshPeople(cfg: AgentConfig): Promise<void> {
  try { people.set({ list: await getPeople(cfg), problem: '' }); }
  catch (e) { people.set((s) => ({ ...s, problem: problemOf(e) })); }
}

/** One person: who they are, what they may do, and what they may spend in a day. */
function PersonForm({ cfg, list, person, onDone }: { cfg: AgentConfig; list: PeopleList; person?: Person; onDone: () => void }) {
  const [id, setId] = useState(person?.id || '');
  const [note, setNote] = useState(person?.note || '');
  const [ticked, setTicked] = useState<Right[]>(person?.rights || []);
  const [spending, setSpending] = useState<Spending | null>(null);
  const [limit, setLimitText] = useState('');
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState('');
  const offered = extras(list.roles);
  const known = person?.id;
  useEffect(() => {
    if (!known) return;
    getSpending(cfg, known).then((s) => { setSpending(s); setLimitText(String(s.override.credits ?? '')); }).catch(() => setSpending(null));
  }, [cfg, known]);

  const act = async (what: () => Promise<unknown>) => {
    setBusy(true); setProblem('');
    try { await what(); await refreshPeople(cfg); onDone(); }
    catch (e) { setProblem(problemOf(e)); setBusy(false); }
  };
  const save = () => act(async () => {
    const one = named(id, note, ticked, person?.rights || [], offered.map((o) => o.right));
    const credits = limitFrom(limit);
    if (credits === undefined) throw new Error('Credits a day is a number, such as 1.5, or “unlimited”. Leave it empty for everyone’s limit.');
    await nameOne(cfg, one);
    if (limit.trim() !== String(spending?.override.credits ?? '')) await setLimit(cfg, one.id, credits);
  });
  const usual = spending?.defaultLimits.credits;
  return (
    <form className="adm-person" onSubmit={(e) => { e.preventDefault(); if (id.trim() && !busy) void save(); }}>
      {person ? <code>{person.id}</code> : (
        <label>Account <input value={id} onChange={(e) => setId(e.target.value)} placeholder="http://cilogon.org/serverE/users/…" /></label>
      )}
      {!person && <p>Its owner reads it under “No access” at the top of this page. Someone who asks there needs no adding: they show here.</p>}
      <label>Who this is <input value={note} maxLength={500} onChange={(e) => setNote(e.target.value)} placeholder="Only admins see this" /></label>
      {offered.map(({ right, label }) => (
        <label key={right} className="adm-tick">
          <input type="checkbox" checked={ticked.includes(right)}
                 onChange={(e) => setTicked(e.target.checked ? [...ticked, right] : ticked.filter((r) => r !== right))} /> {label}
        </label>
      ))}
      <label>Credits a day <input value={limit} inputMode="decimal" onChange={(e) => setLimitText(e.target.value)}
        placeholder={usual === null ? 'No limit, as for everyone' : usual === undefined ? 'As for everyone' : `${usual}, as for everyone`} /></label>
      {spending && <p>{Number(spending.today.credits.toFixed(2))} spent today.</p>}
      {problem && <p className="chats-err" role="alert">{problem}</p>}
      <div className="adm-offers">
        <button type="submit" className="hbtn" disabled={busy || !id.trim()}>{person ? 'Save' : 'Let them in'}</button>
        <button type="button" className="hbtn" onClick={onDone}>Cancel</button>
        {person && <button type="button" className="hbtn hdanger" disabled={busy}
                           onClick={() => void act(() => nameOne(cfg, { id: person.id, rights: [], note: '' }))}>Take off the list</button>}
      </div>
    </form>
  );
}

export function People() {
  const shell = useShell();
  // eslint-disable-next-line react-hooks/exhaustive-deps -- one object per saved settings, as in Section.tsx
  const cfg = useMemo(() => shell.agentConfig(), [shell.cfg]);
  const { list, problem } = useStore(people, (s) => s);
  const [open, setOpen] = useState<string | null>(null);        // a person's id, or '' for one to add
  const [busy, setBusy] = useState('');
  const [note, setNote] = useState('');
  const close = useCallback(() => setOpen(null), []);
  useEffect(() => { void refreshPeople(cfg); }, [cfg]);

  const answer = async (person: Person, with_: Named) => {
    setBusy(person.id); setNote('');
    try { await nameOne(cfg, with_); await refreshPeople(cfg); } catch (e) { setNote(problemOf(e)); } finally { setBusy(''); }
  };
  if (!list) return <p className="chats-empty">{problem || 'Loading…'}</p>;
  const waiting = list.people.filter((p) => p.asked);
  const others = list.people.filter((p) => p.rights.length);
  const now = Date.now() / 1000;
  return (
    <>
      {(note || problem) && <p className="chats-err" role="alert">{note || problem}</p>}
      {waiting.length > 0 && (
        <section className="chats-group" aria-label="For you">
          <h3 className="chats-grouphead">For you</h3>
          {waiting.map((p) => (
            <div key={p.id} className="adm-card ask adm-asks">
              <p>{p.asked!.note || 'No note.'}</p>
              <p className="adm-lead">{[p.note && `You know them as ${p.note}`, asksFor(p.asked!.right), p.asked!.roleName || `role ${p.asked!.role}`,
                ago(p.asked!.at, now)].filter(Boolean).join(' · ')}</p>
              <p className="adm-lead"><code>{shortId(p.id)}</code></p>
              <div className="adm-offers">
                <button type="button" className="hbtn" disabled={busy === p.id} onClick={() => void answer(p, yes(p))}>Allow</button>
                <button type="button" className="hbtn" disabled={busy === p.id} onClick={() => void answer(p, no(p))}>Decline</button>
              </div>
            </div>
          ))}
        </section>
      )}
      <section className="chats-group" aria-label="Let in by name">
        <h3 className="chats-grouphead">Let in by name</h3>
        {!others.length && <p className="chats-empty">Nobody yet. Who has no access asks for it under “No access” at the top of this page, and then shows here.</p>}
        <ul className="chats-list">{others.map((p) => (
          <li key={p.id} className={`chats-row${open === p.id ? ' current' : ''}`}>
            <button type="button" className="chats-open" aria-expanded={open === p.id} title={p.id} onClick={() => setOpen(open === p.id ? null : p.id)}>
              <span className="chats-title">{nameOf(p)}</span>
              <span className="chats-meta">{mayOf(p)}</span>
            </button>
            {open === p.id && <PersonForm cfg={cfg} list={list} person={p} onDone={close} />}
          </li>
        ))}</ul>
        {open === '' ? <PersonForm cfg={cfg} list={list} onDone={close} />
          : <button type="button" className="adm-link" onClick={() => setOpen('')}>Add someone by their account</button>}
      </section>
      <section className="chats-group" aria-label="By their I-GUIDE role">
        <h3 className="chats-grouphead">By their I-GUIDE role</h3>
        <dl className="adm-rules">{rules(list.roles).map(({ rule, who }) => <div key={rule}><dt>{rule}</dt><dd>{who}</dd></div>)}</dl>
        <p className="adm-line">The deployment's settings say this. It changes with the next deployment.</p>
      </section>
    </>
  );
}
