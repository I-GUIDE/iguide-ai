// Auto approval, the composer toggle for the agent's `auto_approve` Market plugin (architecture
// stage 329). It shows only where the user installed that plugin (Tools > Market) and has it on,
// and only beside the JupyterHub, whose commands are what it approves.
//
// While the toggle is on for a conversation, each turn sends `autoApprove`, and the agent runs a
// hub command that only reads (ls, grep, git log ...) without the approval card. Anything else
// still asks, and the card says why auto approval left it to the user. Each command that ran
// without asking arrives as an `auto_approved` event and is listed in the banner, so nothing
// runs unseen. Only the user's toggle turns it on; the agent cannot.
import { useEffect } from 'react';
import { fetchPlugins } from '../../agentClient';
import { SWITCHES_EVENT, type ToolSwitches, fetchToolSwitches } from '../../toolSwitches';
import { useShell } from '../../shell/ShellContext';
import type { FrontendPlugin } from '../../shell/plugin';
import { createStore, useStore } from '../../shell/store';
import { loadPanel, nbStore } from '../notebook/store';
import { available, ranEntry, type Ran } from './model';

export const BACKEND_ID = 'auto_approve';

interface AutoState {
  byThread: Record<string, boolean>;
  ran: Record<string, Ran[]>;
  thread: string;
  /** Installed and on for this user: null until the agent answers. */
  available: boolean | null;
}

export const store = createStore<AutoState>({ byThread: {}, ran: {}, thread: '', available: null });

/** One empty list: a selector that returned a fresh `[]` each call re-rendered without end. */
const NONE: Ran[] = [];

const onHere = (s: AutoState): boolean => s.available === true && !!s.byThread[s.thread];

function Availability() {
  const shell = useShell();
  const { cfg, live } = shell;
  useEffect(() => {
    if (!live) return;
    let current = true;
    let list: Awaited<ReturnType<typeof fetchPlugins>> = null;
    const cfgNow = shell.agentConfig();
    void Promise.all([fetchPlugins(cfgNow), fetchToolSwitches(cfgNow)]).then(([l, switches]) => {
      if (!current) return;
      list = l;
      store.set((s) => ({ ...s, available: available(BACKEND_ID, l, switches) }));
    });
    const follow = (e: Event) => {
      if (current && list) {
        store.set((s) => ({ ...s, available: available(BACKEND_ID, list, (e as CustomEvent<ToolSwitches>).detail) }));
      }
    };
    globalThis.addEventListener?.(SWITCHES_EVENT, follow);
    return () => { current = false; globalThis.removeEventListener?.(SWITCHES_EVENT, follow); };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [live, cfg.endpoint, cfg.apiKey]);
  return null;
}

function AutoButton() {
  const shell = useShell();
  const hubPanel = useStore(nbStore, (s) => s.hubPanel);
  const ok = useStore(store, (s) => s.available === true);
  const on = useStore(store, onHere);
  const thread = shell.threadId();
  useEffect(() => { store.set((s) => ({ ...s, thread })); }, [thread]);
  useEffect(() => { void loadPanel(shell); }, [shell.live]); // eslint-disable-line react-hooks/exhaustive-deps
  if (!shell.live || !hubPanel || !ok) return null;
  return (
    <button type="button" className={`circle autoapprove ${on ? 'on' : ''}`} aria-pressed={on}
            aria-label="Auto approval for hub commands"
            title={on ? 'Auto approval is on here: hub commands that only read run without asking. Press to ask for every command again.'
                      : 'Auto approval: let hub commands that only read (ls, grep, git log …) run without asking, in this conversation'}
            onClick={() => store.set((s) => ({ ...s, byThread: { ...s.byThread, [s.thread]: !s.byThread[s.thread] } }))}>
      <svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" strokeWidth="1.8"
           strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
        <path d="M12 3 5 6v5c0 4.5 3 8.3 7 10 4-1.7 7-5.5 7-10V6l-7-3Z" />
        <path d="m9 12 2 2 4-4" />
      </svg>
    </button>
  );
}

function AutoBanner() {
  const on = useStore(store, onHere);
  const ran = useStore(store, (s) => s.ran[s.thread] || NONE);
  if (!on) return null;
  return (
    <div className="createbanner autoapprovebanner" role="status">
      <strong>Auto approval</strong>: hub commands that only read run without asking in this
      conversation. Anything that writes, deletes, installs, uses the network or runs code still
      asks you, and says why.
      {ran.length > 0 && (
        <details>
          <summary>{ran.length} ran without asking</summary>
          <ul>{ran.slice(-8).map((r, i) => <li key={i}><code>{r.command}</code> — {r.why}</li>)}</ul>
        </details>
      )}
    </div>
  );
}

export const plugin: FrontendPlugin = {
  id: 'autoapprove',
  setup(h) {
    h.add('app.effects', { Component: Availability });
    h.add('composer.buttons', { Component: AutoButton }, { order: 26 });
    h.add('composer.top', { Component: AutoBanner });
    h.add('turn', () => ({
      // Sent only while the user has it on for this conversation.
      request(req) { if (onHere(store.get())) req.extra.autoApprove = true; },
      events: {
        auto_approved(payload: unknown) {
          const entry = ranEntry(payload);
          if (!entry) return;
          store.set((s) => ({ ...s, ran: { ...s.ran, [s.thread]: [...(s.ran[s.thread] || []), entry] } }));
        },
      },
    }));
  },
};
