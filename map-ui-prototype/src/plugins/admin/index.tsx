// Admin mode's page (architecture stages 169 and 347; plugin-system-plan.md, Phase 3, "the admin's
// entry point"): a section of the left panel where an admin describes a change, and a pane where they
// follow it, try it and propose it.
//
// Loaded only for a caller the agent accepts at /agent/admin/changes (`allowed` in
// src/plugins/index.ts), so nobody else downloads it or sees the section. The server checks
// every request again; this only keeps the section off pages it would refuse.
import type { FrontendPlugin } from '../../shell/plugin';
import { useStore } from '../../shell/store';
import { takeReturn } from './github';
import { RunPane } from './RunPane';
import { KEY, shownRun } from './runs';
import { Section } from './Section';

export const plugin: FrontendPlugin = {
  id: 'admin',
  setup(h) {
    // A change has a conversation of its own, so it takes the chat's place while it is in front.
    h.add('main', { Component: RunPane, useLabel: () => useStore(shownRun, (s) => s.title) || 'A change', alone: true },
      { key: KEY, order: 60 });
    h.add('tabs', {
      label: 'Admin',
      title: 'Change this agent, try the change, and propose it for review',
      Sidebar: Section,
      starters: false,
    }, { key: 'admin', order: 40 });
    // Back from connecting a GitHub account (stage 207): open this section, where the row finishes it.
    if (takeReturn()) {
      // The plugins are set up before the shell first renders; try until it has.
      let tries = 0;
      const open = () => {
        try { h.shell().setTab('admin'); } catch { if ((tries += 1) < 50) setTimeout(open, 100); }
      };
      setTimeout(open, 0);
    }
  },
};
