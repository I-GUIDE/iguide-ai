// A user's plugin can carry a view: a page of its author's own, shown beside the chat in a frame
// that has no network and no reach into this app (plugin-system-plan.md, "Frontend
// contributions", level 3; architecture stage 139).
//
// This is how a user changes the interface without their code ever running in the page: the
// CSV editor someone asks create mode for is a `view.html` in their plugin, and this plugin is
// the frame around it and the door out of it (`bridge.ts`).
//
// It fills two slots: a tab of the pane beside the chat (stage 209), and a button on
// the row of an installed plugin that has a view, which the tools plugin offers.
import type { FrontendPlugin } from '../../shell/plugin';
import { getViewPage } from '../../skills';
import '../tools';        // for the type of `tools.item.actions`, the slot it declares
import { useStore } from '../../shell/store';
import { ViewPane, viewStore } from './ViewPane';

// The tab names the view it shows (stage 209).
const useViewLabel = () => useStore(viewStore, (s) => s.page?.title || 'View');

import { KEY } from './key';

export { KEY };

export const plugin: FrontendPlugin = {
  id: 'views',
  setup(h) {
    h.add('main', { Component: ViewPane, useLabel: useViewLabel }, { key: KEY, order: 50 });
    h.add('tools.item.actions', {
      label: (item) => (item.kind !== 'plugin' || !item.view ? null
        : item.installed ? 'Open its view' : item.mine ? 'Preview its view' : null),
      async run(item, shell) {
        // The server gives the page of the version this user installed, or its author's latest
        // as a preview before it is installed (stage 167).
        const page = await getViewPage(shell.agentConfig(), item.id);
        viewStore.set({ page });
        shell.openMain(KEY);
        shell.foldSidebarIfNarrow();
      },
    });
  },
};
