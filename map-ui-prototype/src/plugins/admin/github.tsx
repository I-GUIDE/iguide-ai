// The admin's own GitHub account (architecture stage 207). Once connected, a run's pull request is
// pushed and opened as them, and its commit names them as author with the admin agent as co-author.
//
// GitHub sends the browser back to this page with `code` and `state`. The page takes them out of
// the address at load (`takeReturn`) and posts them with its own sign-in: the server keeps the
// account only for the admin who started, so a sign-in address one admin sends another is refused.
import { useCallback, useEffect, useState } from 'react';
import type { AgentConfig } from '../../agentClient';
import { type GitHubAccount, finishGitHub, getGitHub, startGitHub, unlinkGitHub } from './api';

const MARK = 'iguide.admin.github';
let pending: { code: string; state: string } | null = null;

/** Where GitHub sends the browser back: this page, without its query. */
export function returnAddress(loc: Location = window.location): string {
  return loc.origin + loc.pathname;
}

/** At load: GitHub's `code` and `state`, if this page is the return from a sign-in this browser
 *  started. Removes them from the address either way, so a reload does not post them twice. */
export function takeReturn(): boolean {
  try {
    const url = new URL(window.location.href);
    const code = url.searchParams.get('code');
    const state = url.searchParams.get('state');
    if (!code || !state || !window.sessionStorage.getItem(MARK)) return false;
    window.sessionStorage.removeItem(MARK);
    url.searchParams.delete('code');
    url.searchParams.delete('state');
    window.history.replaceState(null, '', url.toString());
    pending = { code, state };
    return true;
  } catch { return false; }
}

export function GitHubAccountRow({ cfg }: { cfg: AgentConfig }) {
  const [account, setAccount] = useState<GitHubAccount | null>(null);
  const [note, setNote] = useState('');
  const [busy, setBusy] = useState(false);
  const load = useCallback(async () => {
    try {
      if (pending) {
        const { code, state } = pending;
        pending = null;
        setAccount(await finishGitHub(cfg, code, state));
        return;
      }
      setAccount(await getGitHub(cfg));
    } catch (e: any) { setNote(String(e?.message || e)); }
  }, [cfg]);
  useEffect(() => { void load(); }, [load]);

  const connect = async () => {
    setBusy(true); setNote('');
    try {
      const { url } = await startGitHub(cfg, returnAddress());
      try { window.sessionStorage.setItem(MARK, '1'); } catch { /* the return is then ignored */ }
      window.location.assign(url);
    } catch (e: any) { setNote(String(e?.message || e)); setBusy(false); }
  };
  const disconnect = async () => {
    setBusy(true); setNote('');
    try { setAccount(await unlinkGitHub(cfg)); } catch (e: any) { setNote(String(e?.message || e)); }
    finally { setBusy(false); }
  };

  if (!account) return note ? <div className="plugin-when" role="status">{note}</div> : null;
  const fallback = account.sharedToken
    ? 'Until then, pull requests open with the deployment\'s shared account.'
    : 'Until then, a run can only be a dry run.';
  return (
    <div className="admin-github" aria-label="GitHub account">
      <h4 className="plugin-group">GitHub account</h4>
      {account.linked ? (
        <p className="plugin-when">
          Pull requests open as <strong>@{account.login}</strong>, with the admin agent as co-author.
        </p>
      ) : account.available ? (
        <p className="plugin-when">Connect your GitHub account to open pull requests as yourself. {fallback}</p>
      ) : (
        <p className="plugin-when">{account.reason} {fallback}</p>
      )}
      {account.available && (
        <div className="skill-actions">
          {account.linked
            ? <button type="button" className="demoback" disabled={busy} onClick={disconnect}>Disconnect</button>
            : <button type="button" className="demoback" disabled={busy} onClick={connect}>Connect GitHub</button>}
        </div>
      )}
      {note && <div className="plugin-when" role="status">{note}</div>}
    </div>
  );
}
