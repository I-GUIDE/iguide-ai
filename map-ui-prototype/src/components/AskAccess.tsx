import { useState } from 'react';

import { type AgentConfig, askForAccess } from '../agentClient';

// What an account may not do in this deployment, and asking an administrator for it (architecture stage 365,
// agent_runtime/access.py). An administrator sees an account's id, its role and this note, so the note has to say
// who is asking.

export function AskForm({ cfg, right, asked, onAsked }: {
  cfg: AgentConfig; right: string;
  /** Whether this was asked for already, as the server says. */
  asked: boolean;
  onAsked: () => void;
}) {
  const [note, setNote] = useState('');
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState('');
  if (asked) {
    return <p className="askaccess-done" role="status">You asked for this. An administrator has your note and will answer.
      {right === 'use' && ' Open this card again later: the page opens for you once they have let you in.'}</p>;
  }
  const send = async () => {
    setBusy(true); setProblem('');
    try { await askForAccess(cfg, note.trim(), right); onAsked(); }
    catch (e: any) { setProblem(String(e?.message || e)); }
    finally { setBusy(false); }
  };
  return (
    <form className="askaccess" onSubmit={(e) => { e.preventDefault(); if (note.trim() && !busy) void send(); }}>
      <label>Who you are, and what you want it for
        <textarea rows={2} maxLength={500} value={note} onChange={(e) => setNote(e.target.value)} />
      </label>
      <button type="submit" className="demoback" disabled={busy || !note.trim()}>{busy ? 'Asking…' : 'Ask an administrator'}</button>
      {problem && <p className="skill-error" role="alert">{problem}</p>}
    </form>
  );
}

/** One thing that is not open to this account, in a line, with the way to ask for it where there is one. */
export function NotOpen({ cfg, right, refusal, asked, onAsked }: {
  cfg: AgentConfig; right: string; refusal: { why: string; ask: boolean }; asked?: string; onAsked: () => void;
}) {
  const [open, setOpen] = useState(false);
  const waiting = asked === right;
  return (
    <div className="plugin-when notopen">
      {refusal.why}
      {refusal.ask && !open && !waiting && <button type="button" className="demoback" onClick={() => setOpen(true)}>Ask for it</button>}
      {refusal.ask && (open || waiting) && <AskForm cfg={cfg} right={right} asked={waiting} onAsked={onAsked} />}
    </div>
  );
}
