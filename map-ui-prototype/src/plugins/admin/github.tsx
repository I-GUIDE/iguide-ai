// The admin's own GitHub account (architecture stage 207). Once connected, a run's pull request is
// pushed and opened as them, and its commit names them as author with the admin agent as co-author.
//
// GitHub sends the browser back to this page with `code` and `state`. The page takes them out of
// the address at load (`takeReturn`) and posts them with its own sign-in: the server keeps the
// account only for the admin who started, so a sign-in address one admin sends another is refused.
import { useEffect, useRef } from 'react';
import type { AgentConfig } from '../../agentClient';
import { useShell } from '../../shell/ShellContext';
import { createStore, useStore } from '../../shell/store';
import { type GitHubAccount, finishGitHub, getGitHub, startGitHub, unlinkGitHub } from './api';
import { runs } from './runs';
import { problemOf } from './standing';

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

/** The account, for whichever parts of the page show it: one copy, asked for once. */
const github = createStore<{ account: GitHubAccount | null; note: string; busy: boolean }>({ account: null, note: '', busy: false });
let asked = false;

/** `shared`: whether a pull request opens without an account too, from the server's own. Undefined until that is known. */
export interface GitHubLink { account: GitHubAccount | null; shared?: boolean; note: string; busy: boolean; connect(): void; disconnect(): void }

export function useGitHub(): GitHubLink {
  const shell = useShell();
  const shellRef = useRef(shell); shellRef.current = shell;
  const now = useStore(github, (s) => s);
  const shared = useStore(runs, (s) => s.about?.shared_token);
  const act = async (ask: (cfg: AgentConfig) => Promise<GitHubAccount | null>) => {
    github.set((s) => ({ ...s, busy: true, note: '' }));
    try {
      const account = await ask(shellRef.current.agentConfig());
      github.set((s) => ({ ...s, busy: false, account: account ?? s.account }));
    } catch (e) { github.set((s) => ({ ...s, busy: false, note: problemOf(e) })); }
  };
  useEffect(() => {
    if (asked) return;
    asked = true;
    const back = pending;
    pending = null;
    void act((cfg) => (back ? finishGitHub(cfg, back.code, back.state) : getGitHub(cfg)));
  }, []);
  return {
    ...now, shared,
    connect: () => void act(async (cfg) => {
      const { url } = await startGitHub(cfg, returnAddress());
      try { window.sessionStorage.setItem(MARK, '1'); } catch { /* the return is then ignored */ }
      window.location.assign(url);
      return null;
    }),
    disconnect: () => void act(unlinkGitHub),
  };
}

/** Whose name a pull request opens in, in one line. The server's own reason for having no accounts
 *  is for whoever runs it, so it is the tooltip. */
export function AccountLine({ github: { account, shared, note, busy, connect, disconnect } }: { github: GitHubLink }) {
  if (!account || shared === undefined) return note ? <p className="adm-line" role="status">{note}</p> : null;
  return (
    <p className="adm-line">
      {account.linked ? <>Pull requests open as <strong>@{account.login}</strong>.{' '}
        <button type="button" className="adm-link" disabled={busy} onClick={disconnect}>Disconnect</button></>
        : account.available ? <><button type="button" className="adm-link" disabled={busy} onClick={connect}>Connect your GitHub account</button>{' '}
          to open pull requests as yourself. {shared ? 'Until then they open from this server\'s shared account.'
            : 'Without an account, no pull request can be opened.'}</>
          : <span title={account.reason}>{shared ? 'Pull requests open from this server\'s shared account.'
            : 'This server has no GitHub account set up yet, so it cannot open pull requests.'}</span>}
      {note && <span role="status"> {note}</span>}
    </p>
  );
}
