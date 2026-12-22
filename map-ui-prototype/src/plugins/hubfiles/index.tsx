// The JupyterHub files as a section of the left panel (architecture stage 193.5). It fronts the
// agent's platform_jupyter plugin, and is left out of the page where the agent leaves that out.
//
// What it can do is what the plugin's panel declares (List, Open, Copy again), through the same
// browser the notebook pane shows behind its cloud button: browse the hub home, copy a file into
// the conversation (a notebook opens beside the chat), download it, and open the folder in
// JupyterLab in a new tab. JupyterLab is not drawn in the page: the hub sends
// `frame-ancestors 'none'`, and the agent could not see what happens inside it.
import { useEffect } from 'react';
import { useShell } from '../../shell/ShellContext';
import { createStore, useStore } from '../../shell/store';
import type { FrontendPlugin } from '../../shell/plugin';
import { HubBrowser } from '../notebook/HubBrowser';
import { Icon } from '../notebook/icons';
import { notes } from '../notebook/model';
import { loadPanel, nbStore } from '../notebook/store';

declare module '../../sessionStore' {
  interface StoredSession {
    /** The conversation's code runs on the user's JupyterHub. */
    codeOnHub?: boolean;
  }
}

function HubFilesSidebar() {
  const shell = useShell();
  const hubPanel = useStore(nbStore, (s) => s.hubPanel);
  const loaded = useStore(nbStore, (s) => s.panel !== null || s.hubPanel !== null);
  useEffect(() => { void loadPanel(shell); }, [shell.live]); // eslint-disable-line react-hooks/exhaustive-deps
  return (
    <div className="hubfiles-side" aria-label="JupyterHub files">
      {notes(hubPanel).map((t) => <p key={t} className="hubfiles-note">{t}</p>)}
      {!shell.live ? <p className="hubfiles-note">The hub's files need the live agent.</p>
        : hubPanel ? <HubBrowser closable={false} compact />
        : <p className="hubfiles-note">{loaded
            ? 'The agent does not offer the hub\'s files here: they need the hub configured, in local or dev mode.'
            : 'Asking the agent…'}</p>}
    </div>
  );
}

// --- the conversation's code on the hub (stage 193.9) ------------------------------------------
//
// A toggle on the composer: while it is on for a conversation, each turn sends `codeOnHub`, and
// the agent runs that conversation's code on the user's JupyterHub (hub_run_code, each run asked)
// instead of the sandbox. Only the user's toggle chooses it; the agent cannot. It is saved with the
// conversation (stage 362). Before that a reload switched it off without a word: the code went to the
// sandbox again, and a run the user had just approved had no tool to make it.

interface CodeOnHub { byThread: Record<string, boolean>; thread: string }
export const codeOnHub = createStore<CodeOnHub>({ byThread: {}, thread: '' });

/** Whether this conversation's code runs on the hub. */
export const onHub = (s: CodeOnHub): boolean => !!s.byThread[s.thread];

function CodeOnHubButton() {
  const shell = useShell();
  const hubPanel = useStore(nbStore, (s) => s.hubPanel);
  const on = useStore(codeOnHub, onHub);
  const thread = shell.threadId();
  useEffect(() => { codeOnHub.set((s) => ({ ...s, thread })); }, [thread]);
  useEffect(() => { void loadPanel(shell); }, [shell.live]); // eslint-disable-line react-hooks/exhaustive-deps
  if (!shell.live || !hubPanel) return null;
  return (
    <button type="button" className={`circle hubcode ${on ? 'on' : ''}`} aria-pressed={on}
            aria-label="Run this conversation's code on your JupyterHub"
            title={on ? 'Code runs on your JupyterHub in this conversation (each run asks first). Press to use the sandbox again.'
                      : 'Run this conversation\'s code on your JupyterHub instead of the sandbox'}
            onClick={() => codeOnHub.set((s) => ({ ...s, byThread: { ...s.byThread, [s.thread]: !onHub(s) } }))}>
      <Icon name="cloud" />
    </button>
  );
}

function CodeOnHubBanner() {
  const on = useStore(codeOnHub, onHub);
  if (!on) return null;
  return (
    <div className="createbanner" role="status">
      <strong>Code on JupyterHub</strong>: in this conversation the agent runs code on your
      JupyterHub, as you, with your hub's packages, files and network. It asks before each run;
      what a run writes comes back here.
    </div>
  );
}

export const plugin: FrontendPlugin = {
  id: 'hubfiles',
  setup(h) {
    h.add('tabs', {
      label: 'Hub',
      title: 'Your JupyterHub files: browse, bring one into the conversation, open in JupyterLab',
      Sidebar: HubFilesSidebar,
    }, { key: 'hubfiles', order: 30 });
    h.add('composer.buttons', { Component: CodeOnHubButton }, { order: 25 });
    h.add('composer.top', { Component: CodeOnHubBanner });
    // Sent only while the user has it on for this conversation.
    h.add('turn', () => ({ request(req) { if (onHub(codeOnHub.get())) req.extra.codeOnHub = true; } }));
    h.add('session', {
      snapshot: () => (onHub(codeOnHub.get()) ? { codeOnHub: true } : {}),
      async restore(rec) {
        codeOnHub.set((s) => ({ ...s, byThread: { ...s.byThread, [rec.threadId]: rec.codeOnHub === true } }));
        return [];
      },
      reset() { /* a new conversation is a new thread, for which it is off */ },
    });
  },
};
