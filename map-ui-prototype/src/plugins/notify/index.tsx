// Browser notifications for a turn that ends while the user is looking elsewhere (architecture
// stage 330): the answer, a question, an approval the agent is waiting for, or a failure.
//
// Off until the user presses the bell in the composer; that press is what asks the browser for
// permission, since a browser asks only on a gesture. It notifies only while this tab is hidden
// or another window has focus, so nothing pops up over the page being read. While notices wait,
// the tab's title counts them (with a mark when one needs the user), which also works where the
// browser has no notifications or the user blocked them; looking at the page again clears it.
//
// The page's own code and nothing else: no agent plugin, no request field. A turn already ends
// on a question when the agent needs approval (agent_runtime/ask_user.py), so the turn's result
// is the one place to look.
import { useEffect } from 'react';
import { useShell } from '../../shell/ShellContext';
import type { FrontendPlugin, PluginHost, Shell } from '../../shell/plugin';
import { createStore, useStore } from '../../shell/store';
import { badgeTitle, bellTitle, noticeFor, shouldNotify, type Notice, type Permission } from './model';

export const PREF = 'notify';

interface NotifyState { count: number; waiting: boolean; permission: Permission }

const api = (): typeof Notification | null =>
  (typeof window !== 'undefined' && 'Notification' in window && window.isSecureContext) ? window.Notification : null;

const currentPermission = (): Permission => {
  const N = api();
  return N ? (N.permission as Permission) : 'unsupported';
};

export const store = createStore<NotifyState>({ count: 0, waiting: false, permission: currentPermission() });

/** The title the page had before any count, so clearing puts back exactly that. */
let baseTitle = '';
/** Whether the title now carries a count. */
let counted = false;

function away(): boolean {
  if (typeof document === 'undefined') return false;
  return document.hidden || (typeof document.hasFocus === 'function' && !document.hasFocus());
}

function show(n: Notice, shell: Shell): void {
  store.set((s) => ({ ...s, count: s.count + 1, waiting: s.waiting || n.kind === 'approval' || n.kind === 'question' }));
  const N = api();
  if (!N || N.permission !== 'granted') return;
  try {
    // One per conversation: a newer notice replaces the one before it rather than stacking.
    const note = new N(n.title, { body: n.body, tag: `iguide-agent-${shell.threadId()}`, requireInteraction: n.kind === 'approval' });
    note.onclick = () => { try { window.focus(); shell.showChat(); } catch { /* */ } note.close(); };
  } catch { /* a browser that allows only service-worker notifications: the title still counts */ }
}

/** Keeps the tab's title in step with the count, and clears it when the user looks again. */
function Effects() {
  const count = useStore(store, (s) => s.count);
  const waiting = useStore(store, (s) => s.waiting);
  useEffect(() => {
    // The page's title is read when the first notice arrives and put back when they are seen,
    // never read while it carries a count.
    if (count === 0) { if (counted) document.title = baseTitle; counted = false; return; }
    if (!counted) { baseTitle = document.title; counted = true; }
    document.title = badgeTitle(baseTitle, count, waiting);
  }, [count, waiting]);
  useEffect(() => {
    const back = () => { if (!away()) store.set((s) => (s.count ? { ...s, count: 0, waiting: false } : s)); };
    document.addEventListener('visibilitychange', back);
    window.addEventListener('focus', back);
    return () => { document.removeEventListener('visibilitychange', back); window.removeEventListener('focus', back); };
  }, []);
  return null;
}

function Bell() {
  const shell = useShell();
  const on = shell.pref<boolean>(PREF, false) === true;
  const permission = useStore(store, (s) => s.permission);
  if (!shell.live) return null;
  const toggle = () => {
    const next = !on;
    shell.setPref(PREF, next);
    const N = api();
    if (next && N && N.permission === 'default') {
      void N.requestPermission().then((p) => store.set((s) => ({ ...s, permission: p as Permission })),
                                       () => store.set((s) => ({ ...s, permission: currentPermission() })));
    } else {
      store.set((s) => ({ ...s, permission: currentPermission() }));
    }
  };
  return (
    <button type="button" className={`circle notifybell ${on ? 'on' : ''}`} aria-pressed={on}
            aria-label="Notify me when the agent answers or needs approval" title={bellTitle(on, permission)}
            onClick={toggle}>
      <svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" strokeWidth="1.8"
           strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
        <path d="M6 8a6 6 0 1 1 12 0c0 7 3 9 3 9H3s3-2 3-9" />
        <path d="M10.3 21a1.94 1.94 0 0 0 3.4 0" />
        {on && permission !== 'granted' && <path d="M4 4l16 16" />}
      </svg>
    </button>
  );
}

export const plugin: FrontendPlugin = {
  id: 'notify',
  setup(h: PluginHost) {
    h.add('app.effects', { Component: Effects });
    h.add('composer.buttons', { Component: Bell }, { order: 90 });
    h.add('turn', (turn) => {
      // `request` runs only for a turn the user sent, not for a panel button's run, so a
      // settle without a result is a sent turn whose stream broke.
      let sent = false;
      let ended = false;
      const decide = (n: Notice | null) => {
        const shell = h.shell();
        if (!n || !shouldNotify(shell.pref<boolean>(PREF, false) === true, document.hidden,
                                    typeof document.hasFocus !== 'function' || document.hasFocus(), !!shell.replay)) return;
        show(n, shell);
      };
      return {
        request() { sent = true; },
        result(res) { ended = true; decide(noticeFor(res)); },
        settle() {
          if (sent && !ended && !turn.signal.aborted) decide(noticeFor(null, 'The request failed before an answer came back.'));
        },
      };
    });
  },
};
