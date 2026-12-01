// The Tools tab, plugin panels and create mode, as a frontend plugin (plugin-system-plan.md,
// "A small core, and everything else a plugin", step 1; architecture stage 136).
//
// What was in the shell: the tab and its sidebar (the agent's plugin list, skills, rules, the
// compute environment), the panel a backend plugin declares, drawn above the composer, and
// create mode's toggle, banner and request field. With this plugin left out the page has no
// Tools tab and cannot enter create mode.
//
// It declares one slot of its own, `panel.widgets`: a panel a backend plugin names as its
// `widget` is drawn by whichever frontend plugin registered that name (rs-embed's operations).
import { useCallback, useEffect } from 'react';
import type { ComponentType } from 'react';
import { fetchPlugins, type PluginList, type PluginRow } from '../../agentClient';
import { DeclaredPanel } from '../../components/DeclaredPanel';
import { PluginPanel } from '../../components/PluginPanel';
import type { PanelDecl } from '../../panels';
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
  /** The plugin whose panel is open, with the panel its manifest declares (stage 118). */
  openPanel: { id: string; panel: PanelDecl } | null;
  /** Create mode (stage 122): only the user's toggle turns it on; the agent cannot. */
  createMode: boolean;
  /** A skill's share link opens this tab, where the skill is shown to read and install. */
  skillToken: string | null;
}

const store = createStore<ToolsState>({ list: undefined, openPanel: null, createMode: false,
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
      onRefresh={refresh}
      onHide={shell.hideSidebar}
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
      {open.panel.slot === 'composer' && open.panel.elements && (
        <DeclaredPanel panel={open.panel} busy={composer.busy}
                       onPrompt={(t) => { composer.stage(t); composer.focus(); }} />
      )}
      {widget && <widget.Component composer={composer} />}
    </>
  );
}

function CreateButton() {
  const shell = useShell();
  const on = useStore(store, (s) => s.createMode);
  if (!shell.live) return null;
  return (
    <button type="button" className={`circle create ${on ? 'on' : ''}`}
            onClick={() => store.set((s) => ({ ...s, createMode: !s.createMode }))} aria-pressed={on}
            aria-label={on ? 'Leave create mode' : 'Create a tool'}
            title={on ? 'Leave create mode' : 'Create mode: have the agent write a tool for you'}>
      <svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" strokeWidth="1.8"
           strokeLinecap="round" strokeLinejoin="round">
        <path d="M10 3h4v3a2 2 0 1 0 4 0V3h3v7h-3a2 2 0 1 0 0 4h3v7h-7v-3a2 2 0 1 0-4 0v3H3v-7h3a2 2 0 1 0 0-4H3V3h7Z" />
      </svg>
    </button>
  );
}

function CreateBanner() {
  const on = useStore(store, (s) => s.createMode);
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
  id: 'tools',
  setup(h) {
    h.declare('panel.widgets', { kind: 'keyed', about: 'A panel a backend plugin names as its `widget`, drawn above the composer.' });
    h.declare('tools.item.actions', { kind: 'list', about: 'A button on a row of the user\'s own skills and tools.' });
    h.add('tabs', {
      label: 'Tools',
      title: 'What this agent can do: your skills and tools, built-in tools, and tools people have shared',
      Sidebar: ToolsSidebar,
      opensAtLoad: () => !!skillTokenFrom(),
    }, { key: TAB, order: 10 });
    h.add('composer.above', { Component: OpenPanel });
    h.add('composer.buttons', { Component: CreateButton }, { order: 20 });
    h.add('composer.top', { Component: CreateBanner });
    h.add('chat.starters', (shell) => activeWidget(shell)?.suggestions ?? null);
    // Sent only when the user switched it on: the agent cannot enter create mode itself.
    h.add('turn', () => ({ request(req) { if (store.get().createMode) req.extra.createMode = true; } }));
  },
};
