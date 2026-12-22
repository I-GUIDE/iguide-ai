import { useState } from 'react';

import { REASON_MAX_CHARS } from '../catalogue';

/** A button that asks for a reason in a person's own words before it does what it says: a report, sending an
 *  item back, taking one down (architecture stage 367). */
export function ReasonButton({ label, title, danger, disabled, ask, hint, button, optional, onSend }: {
  label: string; title?: string; danger?: boolean; disabled?: boolean;
  /** The question, an example of an answer, and the button that sends it. */
  ask: string; hint?: string; button: string; optional?: boolean;
  /** What it throws is shown in the form, which stays open. */
  onSend: (reason: string) => Promise<void>;
}) {
  const [open, setOpen] = useState(false);
  const [reason, setReason] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  if (!open) {
    return <button type="button" className={`demoback${danger ? ' danger' : ''}`} title={title} disabled={disabled}
                   onClick={() => setOpen(true)}>{label}</button>;
  }
  const ready = !busy && (optional || !!reason.trim());
  const close = () => { setOpen(false); setReason(''); setError(''); };
  const send = async () => {
    setBusy(true); setError('');
    try { await onSend(reason.trim()); close(); } catch (e: any) { setError(String(e?.message || e)); }
    finally { setBusy(false); }
  };
  return (
    <form className="reasonform" onSubmit={(e) => { e.preventDefault(); if (ready) void send(); }}>
      <label>{ask}
        <textarea rows={3} maxLength={REASON_MAX_CHARS} value={reason} placeholder={hint} autoFocus
                  onChange={(e) => setReason(e.target.value)} />
      </label>
      {error && <p className="skill-error" role="alert">{error}</p>}
      <button type="submit" className={`demoback${danger ? ' danger' : ''}`} disabled={!ready}>{busy ? 'Sending…' : button}</button>
      <button type="button" className="demoback" onClick={close}>Cancel</button>
    </form>
  );
}
