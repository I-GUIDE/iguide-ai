// The Workflows tab, as a frontend plugin (architecture stage 136): the step-by-step examples,
// the shipped ones and the ones users wrote. It was a column the shell drew.
import { useState } from 'react';
import { DemoPanel } from '../../components/DemoPanel';
import { loadDemoFiles, type DemoCase } from '../../demos';
import { useShell } from '../../shell/ShellContext';
import type { FrontendPlugin } from '../../shell/plugin';
import { type UserExample, isUserExample, loadUserExampleFiles, shareTokenFrom,
  withoutShareToken } from '../../userExamples';

export const TAB = 'demos';         // the tab's id from when it was called Demos; a share link
                                    // and the saved state still mean the same tab

// A share link (`?example=<token>`) opens the tab on the example it names. Kept outside the
// component, which is taken off the page when another tab opens: the token stays until the
// panel has opened it, then leaves the address bar too.
let pendingShare: string | null = shareTokenFrom();

function WorkflowsSidebar() {
  const shell = useShell();
  const [shareToken, setShareToken] = useState<string | null>(pendingShare);
  // A case runs in a NEW conversation, so an earlier question's files and layers cannot leak
  // into it, with its data attached through the same upload path as a file the visitor picked
  // by hand. The pane beside the chat opens because every case ends on it.
  //
  // A user's example runs the same way: its files come from the agent (with this page's
  // credentials) instead of the static catalogue, and are uploaded into the new conversation
  // like any other file, so they land in the runner's own file store.
  const start = async (c: DemoCase | UserExample) => {
    // Fetched BEFORE the reset, so a file that cannot be read leaves the current conversation
    // as it was instead of an empty one that says the example started.
    const files = !c.files.length ? []
      : isUserExample(c) ? await loadUserExampleFiles(c, shell.agentConfig()) : await loadDemoFiles(c);
    shell.newConversation();
    shell.openMain('map');
    shell.push({ role: 'agent', text: c.blurb ? `${c.title}. ${c.blurb}` : `${c.title}.` });
    if (files.length) await shell.upload(files);
  };
  return (
    <DemoPanel busy={shell.busy} live={shell.live} cfg={shell.agentConfig()} identity={shell.signIn}
      shareToken={shareToken}
      onShareHandled={() => {
        pendingShare = null;
        setShareToken(null);
        try { history.replaceState(history.state, '', withoutShareToken()); } catch { /* */ }
      }}
      onStart={async (c) => { await start(c); shell.foldSidebarIfNarrow(); }}
      onRun={(t) => { shell.ask(t, true); shell.foldSidebarIfNarrow(); }}
      onStage={(t) => { shell.ask(t, false); shell.foldSidebarIfNarrow(); }}
      onHide={shell.hideSidebar} />
  );
}

export const plugin: FrontendPlugin = {
  id: 'workflows',
  setup(h) {
    h.add('tabs', {
      label: 'Workflows',
      title: 'Step-by-step spatial analysis workflows: start one, then ask its steps',
      Sidebar: WorkflowsSidebar,
      opensAtLoad: () => !!shareTokenFrom(),
      // The steps are this tab's starters: the chat's own would sit beside them and compete.
      starters: false,
    }, { key: TAB, order: 20 });
  },
};
