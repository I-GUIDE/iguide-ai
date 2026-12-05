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
import { useStore } from '../../shell/store';
import type { FrontendPlugin } from '../../shell/plugin';
import { HubBrowser } from '../notebook/HubBrowser';
import { notes } from '../notebook/model';
import { loadPanel, nbStore } from '../notebook/store';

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

export const plugin: FrontendPlugin = {
  id: 'hubfiles',
  setup(h) {
    h.add('tabs', {
      label: 'Hub',
      title: 'Your JupyterHub files: browse, bring one into the conversation, open in JupyterLab',
      Sidebar: HubFilesSidebar,
    }, { key: 'hubfiles', order: 30 });
  },
};
