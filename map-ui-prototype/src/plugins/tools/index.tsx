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
// map button (stage 221, filled by `../map-buttons`). `panel.places`: a part of the page that draws
// an open panel of a slot itself, such as a card on the map (stage 227, filled by `../map-buttons`).
// `panel.fields`: where a typed field's value comes from, such as an area from the region drawn on
// the map (stage 230, filled by `../map-buttons`).
import { useCallback, useEffect } from 'react';
import type { ComponentType } from 'react';
import { fetchPlugins, type PluginList, type PluginRow } from '../../agentClient';
import { DeclaredPanel } from '../../components/DeclaredPanel';
import { PluginPanel } from '../../components/PluginPanel';
import { ReviewPane } from '../../components/ReviewPane';
import { REVIEW, openRow, review } from '../../components/reviewQueue';
import { addAnswerResult, answerBlocksOf, panelPlace, type AnswerBlock, type PanelDecl, type PanelElement } from '../../panels';
import { host } from '../../shell/host';
import { useShell } from '../../shell/ShellContext';
import type { ComposerApi, FrontendPlugin, Shell } from '../../shell/plugin';
import { createStore, useStore } from '../../shell/store';
import { listSkills, skillTokenFrom, withoutSkillToken, type SkillView } from '../../skills';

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
    /** A part of the page that draws an open panel of a slot itself, keyed by the slot (`map`,
     *  stage 227). `open` brings that part into view when such a panel opens. With no entry, a
     *  panel of that slot is drawn above the composer. */
    'panel.places': {
      open?(shell: Shell): void;
    };
    /** Where a typed field's value comes from on this page, keyed by the field's kind (`area`,
     *  stage 230: the region drawn on the map). `read` returns the value, or null with nothing to
     *  read (and may bring into view where to make one); `empty` says what to do first. With no
     *  entry the user types the value. */
    'panel.fields': {
      read(shell: Shell): string | null;
      empty: string;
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
  openPanel: OpenPanelState | null;
  /** The panel drawn by a part of the page of its own, a card on the map (stage 227). Kept apart
   *  from `openPanel`, so it stays while the user opens another panel or leaves the tab. */
  placed: OpenPanelState | null;
  /** A skill's share link opens this tab, where the skill is shown to read and install. */
  skillToken: string | null;
}

interface OpenPanelState { id: string; panel: PanelDecl; user?: boolean }

const store = createStore<ToolsState>({ list: undefined, openPanel: null, placed: null,
                                        skillToken: skillTokenFrom() });

/** The slots some part of the page draws itself (`panel.places`). */
function places(): Set<string> {
  return new Set(host.slots.entries('panel.places').map((e) => e.key).filter((k): k is string => !!k));
}

/** Opens a panel where it goes: in its own place, or as the tab's open panel. Opening the one
 *  already open closes it. */
function openPanel(next: OpenPanelState, shell: Shell): boolean {
  const place = panelPlace(next.panel, places(), next.user);
  const key = place === 'composer' || place === 'sidebar' ? 'openPanel' : 'placed';
  const closing = store.get()[key]?.id === next.id;
  store.set((s) => ({ ...s, [key]: closing ? null : next }));
  if (!closing && key === 'placed') host.keyed('panel.places', place)?.open?.(shell);
  return !closing;
}

/** The panel a part of the page draws itself, for that part to put where it belongs. Exported for
 *  the plugin that fills `panel.places` (`../map-buttons`). */
export function PlacedPanel({ place }: { place: string }) {
  const shell = useShell();
  const open = useStore(store, (s) => s.placed);
  if (!open || !open.panel.elements || panelPlace(open.panel, places(), open.user) !== place) return null;
  return (
    <DeclaredPanel panel={open.panel}
                   onClose={() => store.set((s) => ({ ...s, placed: null }))}
                   onPrompt={(t) => shell.ask(t, false)}
                   onRunTool={(tool, args, label) => shell.runTool(open.id, tool, args, label)} />
  );
}

/** Which plugin owns each tool whose plugin draws a panel under an answer (stage 229): the
 *  built-ins from the plugin list, and the user's own installed plugins, asked once a page load. */
let userPanels: Promise<SkillView[]> | null = null;
async function answerOwners(shell: Shell): Promise<Map<string, { id: string; panel: PanelDecl }>> {
  const owners = new Map<string, { id: string; panel: PanelDecl }>();
  // The list is asked for when the Tools tab opens; a turn before that asks for it itself.
  if (store.get().list === undefined) {
    const list = await fetchPlugins(shell.agentConfig()).catch(() => null);
    if (store.get().list === undefined) store.set((s) => ({ ...s, list }));
  }
  for (const row of store.get().list?.plugins ?? []) {
    if (row.state === 'on' && row.panel?.slot === 'answer') for (const t of row.tools) owners.set(t, { id: row.id, panel: row.panel });
  }
  if (!userPanels) {
    userPanels = listSkills(shell.agentConfig()).then((l) => (l ? [...l.mine, ...l.installed] : [])).catch(() => []);
  }
  for (const item of await userPanels) {
    const panel = item.panel as PanelDecl | undefined;
    if (item.kind === 'plugin' && item.installed && item.on !== false && item.tool && panel?.slot === 'answer') {
      owners.set(item.tool, { id: item.id, panel });
    }
  }
  return owners;
}

/** Under an answer: the panel of each plugin whose tool returned a result in that turn. */
function AnswerBlocks({ m }: { m: unknown }) {
  const shell = useShell();
  return (
    <>
      {answerBlocksOf(m).map((b: AnswerBlock) => (
        <div key={b.id} className="answer-panel">
          <DeclaredPanel panel={b.panel} results={b.results}
                         onPrompt={(t) => shell.ask(t, false)}
                         onRunTool={(tool, args, label) => shell.runTool(b.id, tool, args, label)} />
        </div>
      ))}
    </>
  );
}

/** The widget of the open panel, while this tab is showing. */
function activeWidget(shell: Shell) {
  const open = store.get().openPanel;
  return shell.tab === TAB ? host.keyed('panel.widgets', open?.panel.widget) : null;
}

function ToolsSidebar() {
  const shell = useShell();
  const list = useStore(store, (s) => s.list);
  const openId = useStore(store, (s) => s.openPanel?.id ?? null);
  const placedId = useStore(store, (s) => s.placed?.id ?? null);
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
      openPanelIds={[openId, placedId].filter((x): x is string => !!x)}
      places={places()}
      onTogglePanel={(row: PluginRow) => {
        if (!row.panel) return;
        const opening = openPanel({ id: row.id, panel: row.panel }, shell);
        if (!opening || !row.panel.widget) return;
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
      {panelPlace(open.panel, places(), open.user) === 'composer' && open.panel.elements && (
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
    h.declare('panel.places', { kind: 'keyed', about: 'A part of the page that draws an open panel of a slot itself, keyed by the slot (`map`).' });
    h.declare('panel.fields', { kind: 'keyed', about: 'Where a typed field\'s value comes from on this page, keyed by its kind (`area`: the region drawn on the map).' });
    h.declare('tools.item.actions', { kind: 'list', about: 'A button on a row of the user\'s own skills and tools.' });
    h.add('tabs', {
      label: 'Tools',
      title: 'What this agent can do: your skills and tools, built-in tools, and tools people have shared',
      Sidebar: ToolsSidebar,
      opensAtLoad: () => !!skillTokenFrom(),
    }, { key: TAB, order: 10 });
    h.add('composer.above', { Component: OpenPanel });
    // What a moderator reads before everyone sees it (stage 367).
    h.add('main', { Component: ReviewPane, useLabel: () => useStore(review, (s) => openRow(s)?.name) || 'Review', alone: true },
      { key: REVIEW, order: 70 });
    // A user's own plugin may declare a panel (stage 222): opened from its row, drawn above the
    // composer like a built-in's. The listing carries the panel of the version installed.
    h.add('tools.item.actions', {
      // A panel under an answer is not opened: it comes with an answer that used the tool.
      label: (item) => (item.kind === 'plugin' && item.panel && item.installed && item.on !== false
        && (item.panel as PanelDecl).slot !== 'answer' ? 'Open its panel' : null),
      run(item, shell) {
        const next = { id: item.id, panel: item.panel as PanelDecl, user: true };
        // Asked again for the panel that is open, it stays open rather than closing.
        if (store.get().openPanel?.id === item.id || store.get().placed?.id === item.id) return;
        openPanel(next, shell);
        shell.foldSidebarIfNarrow();
      },
    });
    h.add('chat.starters', (shell) => activeWidget(shell)?.suggestions ?? null);
    // A panel under an answer (stage 229): the turn collects its plugin's tool results onto the
    // message, and the answer card draws them. Saved with the message.
    h.add('turn', (turn) => {
      let blocks: AnswerBlock[] = [];
      const owners = answerOwners(turn.shell);
      return {
        toolResult(name, parsed) {
          void owners.then((o) => {
            const next = addAnswerResult(blocks, o, name, parsed);
            if (next !== blocks) { blocks = next; turn.patch({ panelBlocks: blocks }); }
          });
        },
        async settle() { await owners; },
      };
    });
    h.add('answer.sections', { has: (m) => answerBlocksOf(m).length > 0, Component: AnswerBlocks });
  },
};
