// The Tools tab, plugin panels and create mode, as a frontend plugin (plugin-system-plan.md,
// "A small core, and everything else a plugin", step 1; architecture stage 136).
//
// What was in the shell: the tab and its sidebar (the agent's plugin list, skills, rules, the
// compute environment) and the panel a backend plugin declares, drawn above the composer. With
// this plugin left out the page has no Tools tab. Create mode was here too until stage 152; it is
// its own plugin now (`../create`), which needs this one.
//
// It declares slots of its own. `panel.widgets`: a panel a backend plugin names as its `widget` is
// drawn by whichever frontend plugin registered that name (rs-embed's operations).
// `panel.actions`: what a declared button does for an action the page applies itself, such as a
// map button (stage 221, filled by `../map-buttons`).
import { useCallback, useEffect } from 'react';
import type { ComponentType } from 'react';
import { fetchPlugins, type PluginList, type PluginRow } from '../../agentClient';
import { DeclaredPanel } from '../../components/DeclaredPanel';
import { PluginPanel } from '../../components/PluginPanel';
import type { PanelDecl, PanelElement } from '../../panels';
import { host } from '../../shell/host';
import { useShell } from '../../shell/ShellContext';
import type { ComposerApi, FrontendPlugin, Shell } from '../../shell/plugin';
import { createStore, useStore } from '../../shell/store';
import { skillTokenFrom, withoutSkillToken, type SkillView } from '../../skills';

declare module '../../shell/plugin' {
  interface SlotTypes {
    'panel.widgets': {
      Component: ComponentType<{ composer: ComposerApi }>;
      /** Starter questions shown while this widget's panel is open. */
      suggestions?: string[];
      onOpen?(shell: Shell): void;
    };
    /** What a declared panel's button does for an action the page applies itself, keyed by
     *  the action (`map`, stage 221). `run` makes the change and returns one line saying what it
     *  did, or why it did nothing. With no entry for its action the button is drawn disabled. */
    'panel.actions': {
      run(button: PanelElement, values: Record<string, string>, shell: Shell): string;
    };
    /** How a declared panel draws an element the page fills from its own state, keyed by the
     *  element's type (`layers`, `legend`, stage 226). With no entry the panel says it cannot
     *  draw it here. */
    'panel.elements': {
      Component: ComponentType<{ el: PanelElement; values: Record<string, string>; shell: Shell }>;
    };
    /** A button on a row of the user's own skills and tools (Tools > Installed). `label` is
     *  null for a row the action does not apply to. */
    'tools.item.actions': {
      label(item: SkillView): string | null;
      run(item: SkillView, shell: Shell): Promise<void> | void;
    };
  }
}

export const TAB = 'plugins';       // the tab's id from when it was called Plugins; kept

interface ToolsState {
  /** The agent's plugins. `undefined` until the first answer; null when it could not be asked. */
  list: PluginList | null | undefined;
  /** The plugin whose panel is open, with the panel its manifest declares (stage 118). `user`
   *  for a user's own plugin (stage 222), whose panel is always drawn above the composer. */
  openPanel: { id: string; panel: PanelDecl; user?: boolean } | null;
  /** A skill's share link opens this tab, where the skill is shown to read and install. */
  skillToken: string | null;
}

const store = createStore<ToolsState>({ list: undefined, openPanel: null,
                                        skillToken: skillTokenFrom() });

/** The widget of the open panel, while this tab is showing. */
function activeWidget(shell: Shell) {
  const open = store.get().openPanel;
  return shell.tab === TAB ? host.keyed('panel.widgets', open?.panel.widget) : null;
}

function ToolsSidebar() {
  const shell = useShell();
  const list = useStore(store, (s) => s.list);
  const openPanel = useStore(store, (s) => s.openPanel);
  const skillToken = useStore(store, (s) => s.skillToken);
  const { cfg, live } = shell;
  // The plugin list is asked for when the tab opens, and again each time it does: the server
  // caches it, and a list read at page load would go stale across a redeploy.
  const refresh = useCallback(() => {
    store.set((s) => ({ ...s, list: s.list === null ? undefined : s.list }));
    void fetchPlugins(host.shell().agentConfig()).then((next) => store.set((s) => ({ ...s, list: next })));
  }, []);
  useEffect(() => { if (live) refresh(); }, [live, cfg.endpoint, cfg.apiKey, refresh]);
  return (
    <PluginPanel list={list ?? null} loading={list === undefined && live}
      openPanelId={openPanel?.id ?? null}
      onTogglePanel={(row: PluginRow) => {
        const opening = openPanel?.id !== row.id && !!row.panel;
        store.set((s) => ({ ...s, openPanel: opening ? { id: row.id, panel: row.panel! } : null }));
        if (!opening || !row.panel?.widget) return;
        // A widget says what opening it needs (rs-embed's operations open the map).
        host.keyed('panel.widgets', row.panel.widget)?.onOpen?.(shell);
        shell.foldSidebarIfNarrow();
      }}
      onPrompt={(t) => shell.ask(t, false)}
      onRunTool={(pluginId, tool, args, label) => shell.runTool(pluginId, tool, args, label)}
      onRefresh={refresh}
      cfg={cfg} live={live} skillToken={skillToken}
      onSkillTokenUsed={() => {
        store.set((s) => ({ ...s, skillToken: null }));
        try { history.replaceState(history.state, '', withoutSkillToken()); } catch { /* */ }
      }} />
  );
}

/** Above the composer, while the Tools tab is showing: the open panel, when it is one the page
 *  draws from elements, and the widget a frontend plugin ships for it. Directly above the
 *  composer, where the eye already is when you go to type. */
function OpenPanel({ composer }: { composer: ComposerApi }) {
  const shell = useShell();
  const open = useStore(store, (s) => s.openPanel);
  if (shell.tab !== TAB || !open) return null;
  const widget = host.keyed('panel.widgets', open.panel.widget);
  return (
    <>
      {(open.panel.slot === 'composer' || open.user) && open.panel.elements && (
        <DeclaredPanel panel={open.panel} busy={composer.busy}
                       onClose={() => store.set((s) => ({ ...s, openPanel: null }))}
                       onPrompt={(t) => { composer.stage(t); composer.focus(); }}
                       onRunTool={(tool, args, label) => shell.runTool(open.id, tool, args, label)} />
      )}
      {widget && <widget.Component composer={composer} />}
    </>
  );
}

export const plugin: FrontendPlugin = {
  id: 'tools',
  setup(h) {
    h.declare('panel.widgets', { kind: 'keyed', about: 'A panel a backend plugin names as its `widget`, drawn above the composer.' });
    h.declare('panel.actions', { kind: 'keyed', about: 'What a declared panel\'s button does for an action the page applies itself (`map`).' });
    h.declare('panel.elements', { kind: 'keyed', about: 'How a declared panel draws an element the page fills from its own state (`layers`, `legend`).' });
    h.declare('tools.item.actions', { kind: 'list', about: 'A button on a row of the user\'s own skills and tools.' });
    h.add('tabs', {
      label: 'Tools',
      title: 'What this agent can do: your skills and tools, built-in tools, and tools people have shared',
      Sidebar: ToolsSidebar,
      opensAtLoad: () => !!skillTokenFrom(),
    }, { key: TAB, order: 10 });
    h.add('composer.above', { Component: OpenPanel });
    // A user's own plugin may declare a panel (stage 222): opened from its row, drawn above the
    // composer like a built-in's. The listing carries the panel of the version installed.
    h.add('tools.item.actions', {
      label: (item) => (item.kind === 'plugin' && item.panel && item.installed && item.on !== false
        ? 'Open its panel' : null),
      run(item, shell) {
        store.set((s) => ({ ...s, openPanel: { id: item.id, panel: item.panel as PanelDecl, user: true } }));
        shell.foldSidebarIfNarrow();
      },
    });
    h.add('chat.starters', (shell) => activeWidget(shell)?.suggestions ?? null);
  },
};
