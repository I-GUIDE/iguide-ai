// Create mode, as a frontend plugin of its own (architecture stage 152; stage 122 for the mode).
//
// It was part of the Tools plugin (stage 136): its composer button, its banner and the request
// field. On its own it can be left out like any plugin (`?ui-without=create`, or
// `VITE_UI_WITHOUT=create`), and it shows its button only while the agent has create mode: with
// the backend's `create_mode` plugin switched off (`AGENT_PLUGINS_DISABLED=create_mode`) the
// button used to show and do nothing. If the agent cannot be asked, the button shows, as before.
//
// It needs the Tools plugin: what it makes is a draft the user reads and installs under Tools.
import { useEffect } from 'react';
import { fetchPlugins } from '../../agentClient';
import { useShell } from '../../shell/ShellContext';
import type { FrontendPlugin } from '../../shell/plugin';
import { createStore, useStore } from '../../shell/store';

/** The backend plugin this one fronts. */
export const BACKEND_ID = 'create_mode';

interface CreateState {
  /** Only the user's toggle turns it on; the agent cannot (stage 122). */
  on: boolean;
  /** Whether the agent has create mode: null until it answers, or when it cannot be asked. */
  available: boolean | null;
}

export const store = createStore<CreateState>({ on: false, available: null });

/** The agent's answer about its plugins, read as: is create mode there to enter? */
export function availableFrom(list: { plugins: { id: string; state: string }[] } | null): boolean | null {
  if (!list) return null;
  const row = list.plugins.find((p) => p.id === BACKEND_ID);
  return !!row && row.state === 'on';
}

/** Asks the agent once it is live, and again when the connection changes. Draws nothing. */
function CreateAvailability() {
  const shell = useShell();
  const { cfg, live } = shell;
  useEffect(() => {
    if (!live) return;
    let current = true;
    void fetchPlugins(shell.agentConfig()).then((list) => {
      if (!current) return;
      const available = availableFrom(list);
      // A mode the agent does not have cannot stay on.
      store.set((s) => ({ on: available === false ? false : s.on, available }));
    });
    return () => { current = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [live, cfg.endpoint, cfg.apiKey]);
  return null;
}

function CreateButton() {
  const shell = useShell();
  const on = useStore(store, (s) => s.on);
  const available = useStore(store, (s) => s.available);
  if (!shell.live || available === false) return null;
  return (
    <button type="button" className={`circle create ${on ? 'on' : ''}`}
            onClick={() => store.set((s) => ({ ...s, on: !s.on }))} aria-pressed={on}
            aria-label="Create mode"
            title={on ? 'Leave create mode' : 'Create mode: have the agent write a tool for you'}>
      <svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" strokeWidth="1.8"
           strokeLinecap="round" strokeLinejoin="round">
        <path d="M10 3h4v3a2 2 0 1 0 4 0V3h3v7h-3a2 2 0 1 0 0 4h3v7h-7v-3a2 2 0 1 0-4 0v3H3v-7h3a2 2 0 1 0 0-4H3V3h7Z" />
      </svg>
    </button>
  );
}

function CreateBanner() {
  const on = useStore(store, (s) => s.on);
  if (!on) return null;
  return (
    <div className="createbanner" role="status">
      <strong>Create mode</strong>: describe a tool and the agent writes it, tests it
      in the sandbox, and leaves it under Tools &gt; Installed as a draft for you to read and
      install. Nothing it writes is active until you install it.
    </div>
  );
}

export const plugin: FrontendPlugin = {
  id: 'create',
  setup(h) {
    h.add('app.effects', { Component: CreateAvailability });
    h.add('composer.buttons', { Component: CreateButton }, { order: 20 });
    h.add('composer.top', { Component: CreateBanner });
    // Sent only when the user switched it on: the agent cannot enter create mode itself.
    h.add('turn', () => ({ request(req) { if (store.get().on) req.extra.createMode = true; } }));
  },
};
