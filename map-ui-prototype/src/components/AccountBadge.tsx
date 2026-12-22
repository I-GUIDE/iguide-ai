import { useEffect, useRef, useState } from 'react';

import { describeRole, roleLabel } from '../auth';
import type { AgentConfig, WhoAmI } from '../agentClient';
import { AskForm } from './AskAccess';

/**
 * Who you are, in the header — and, when you are nobody, a way to become somebody.
 *
 * This exists because of a shape the identity work kept producing: the page could only tell
 * you about your access AFTER you had typed something and been refused. In token mode a
 * signed-out visitor looked identical to a signed-in one — an empty history, an open composer —
 * and found out where they stood by losing a question to a 403. The refusal messages were
 * careful and specific, but they arrived at the worst possible moment.
 *
 * So the badge reports the state BEFORE it costs anything, and the three states are three
 * different things to do about it:
 *
 *   signed out          -> sign in; one click, and the link comes from the server
 *   signed in, refused  -> signing in again will not help; ask an administrator, here (stage 365)
 *   signed in, allowed  -> NOTHING. The badge is gone.
 *
 * That last state used to render the role name — a chip reading "Super admin" sat in the header
 * for the whole session. It was removed because it is the one state with nothing to do about
 * it: the person knows who they are, and the popover behind it held an account id and a tier
 * that nobody needs mid-task. What it did do was put the viewer's role on screen permanently,
 * in every screen share and screenshot. So the badge now appears only when the account state is
 * something the person must ACT on, and a working session carries no chrome at all.
 *
 * Rendered only in token mode. Dev and demo deployments identify nobody, so a badge there
 * would be an account control for an account that does not exist.
 */
/**
 * Whether the badge will render anything at all — i.e. whether the account state needs the
 * person's attention. Exported because TopNav.platform falls back to its decorative avatar
 * when it does not, and two copies of this rule would drift the moment one changed.
 */
export function accountNeedsAttention(me: WhoAmI | null | undefined): boolean {
  return !!me && (!me.signedIn || !me.permitted);
}

export function AccountBadge({ me, cfg, onLookAgain }: {
  me: WhoAmI | null; cfg: AgentConfig;
  /** Ask the server again who this is. */
  onLookAgain: () => void;
}) {
  const [open, setOpen] = useState(false);
  const wrap = useRef<HTMLDivElement>(null);
  // Someone who asked opens the card to see whether they were answered.
  useEffect(() => { if (open) onLookAgain(); }, [open, onLookAgain]);

  useEffect(() => {
    if (!open) return;
    const onDown = (e: MouseEvent) => {
      if (!wrap.current?.contains(e.target as Node)) setOpen(false);
    };
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') setOpen(false); };
    document.addEventListener('mousedown', onDown);
    document.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('mousedown', onDown);
      document.removeEventListener('keydown', onKey);
    };
  }, [open]);

  // Null means the whoami call has not landed (or failed). Rendering "signed out" for that
  // would accuse a signed-in visitor of being signed out for as long as the request takes,
  // and a flash of "Sign in" on every load is worse than a beat of nothing.
  if (!me) return null;

  if (!me.signedIn) {
    const href = me.signinUrl || '';
    return href
      ? <a className="navbtn acct acct-out" href={href} title="Sign in to the I-GUIDE platform">Sign in</a>
      // No sign-in URL means the deployment could not resolve one — a server-side problem the
      // visitor cannot act on, so it says so rather than offering a link to nowhere.
      : <span className="navbtn acct acct-out" title={me.reason || undefined}>Not signed in</span>;
  }

  // Signed in and allowed: say nothing. See the note above.
  if (me.permitted) return null;

  const label = roleLabel(me.user?.role, me.user?.roleName ?? undefined);

  return (
    <div className="acctwrap" ref={wrap}>
      <button type="button" aria-expanded={open} aria-haspopup="dialog"
        className="navbtn acct acct-blocked"
        title="Signed in, but without access to the agent"
        onClick={() => setOpen((v) => !v)}>
        No access
      </button>
      {open && (
        <div className="acctcard" role="dialog" aria-label="Account">
          <div className="acctrow">
            <span className="acctkey">Account</span>
            {/* The platform's user id, not an email: it is what the token carries and what
                every owned file and conversation on this deployment is stamped with, so it is
                the identifier worth being able to quote when asking about access. */}
            <code className="acctval">{me.user?.id}</code>
          </div>
          <div className="acctrow">
            <span className="acctkey">Role</span>
            <span className="acctval">{label}</span>
          </div>
          {me.platformTier && (
            <div className="acctrow">
              <span className="acctkey">Platform</span>
              <span className="acctval">{me.platformTier}</span>
            </div>
          )}
          <p className="acctnote">
            This account is signed in but cannot use the agent here
            {me.requiredRole != null
              ? `: it is open to ${describeRole(me.requiredRole, me.requiredRoleName ?? undefined)} and above, and to `
                + 'the people an administrator lets in.'
              : '.'}{' '}
            Signing in again will not change this{me.askedForAccess === undefined ? ' — ask an I-GUIDE administrator for access' : ''}.
          </p>
          {me.askedForAccess !== undefined && (
            <AskForm cfg={cfg} right="use" asked={me.askedForAccess} onAsked={onLookAgain} />
          )}
        </div>
      )}
    </div>
  );
}
