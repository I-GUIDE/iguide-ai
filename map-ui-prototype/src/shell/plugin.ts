// What a frontend plugin is, and what the shell offers it (architecture stage 134).
//
// The shell is a chat page: a conversation, a composer, sources, downloads, history. Everything
// about a particular kind of result is a plugin that fills the shell's slots. The map is the
// first one: with it not loaded the page still chats, and none of the map's code is fetched.
//
// A plugin is trusted code this repository ships and reviews. A user's own plugin never runs in
// the page: its interface is a declared panel the page draws (src/panels.ts).
import type { PanelRunResult } from '../panelRun';
import type { MenuEntry } from '../contextMenu';
import type { ComponentType } from 'react';
import type { AgentConfig, FileRecord, StreamOpts, StreamResult, TraceLine } from '../agentClient';
import type { AgentCfg, Attachment, ChatMessage, Mode } from '../components/ChatPanel';
import type { ReplayMeta } from '../replay';
import type { StoredSession } from '../sessionStore';
import type { SlotDecl } from './slots';

/** The shell as a plugin sees it: what is true now, and what it may do. The same object reaches
 *  a component through `useShell()` and any other code through `host.shell()`. */
export interface Shell {
  busy: boolean;
  mode: Mode;
  live: boolean;
  demoMode: boolean;
  tokenMode: boolean;
  /** The section of the left panel that is open: `chats` (the shell's own), or the key of an
   *  entry in the `tabs` slot. It stays the open section while the panel is hidden. */
  tab: string;
  /** Whether the server knows who this is. `none`: the deployment identifies nobody (dev,
   *  demo). `unknown` until it has answered. */
  signIn: 'unknown' | 'none' | 'signed-out' | 'signed-in';
  /** The connection settings as saved. The same object until one of them changes, so it is safe
   *  in an effect's dependencies; `agentConfig()` is what a request uses. */
  cfg: AgentCfg;
  /** Whether the pane beside the chat (the `main` slot) is on screen. */
  mainOpen: boolean;
  /** Which entry of the `main` slot is in the pane (the map, or a plugin's view): the tab in
   *  front. A tab of one thing an entry shows is keyed `entry#thing` (stage 212): compare
   *  `baseKey(mainKey)` with an entry's key. */
  mainKey: string | null;
  /** Every panel open in the pane, as tabs, in order (stage 209). One behind another stays
   *  mounted, hidden at full size. */
  openMains: string[];
  /** The replayed recording, in a replay build; null otherwise. `turnsEnded` counts finished turns. */
  replay: { meta: ReplayMeta | null; turnsEnded: number } | null;

  /** Open this section of the left panel, and show the panel. */
  setTab(id: string): void;
  /** Hide the left panel. It takes no width while hidden, and its open section keeps its state. */
  hideSidebar(): void;
  /** On a narrow window the left panel is a drawer over the chat: hide it so the answer shows. */
  foldSidebarIfNarrow(): void;
  /** Hand the composer a question: put there for the user to read, or sent as if typed. */
  ask(text: string, send: boolean): void;
  /** Start a new conversation: the transcript, the thread and every plugin's part of it. */
  newConversation(): void;
  /** Attach files as if the user had picked them. Resolves with the store's record of each. */
  upload(files: File[]): Promise<FileRecord[]>;
  /** This conversation's files, as the page knows them: what was attached and what turns made. */
  files(): ShellFile[];
  /** One of those files as text. Rejects for a file that is not this conversation's, is not
   *  text, or is over `maxBytes`. */
  readFile(id: string, maxBytes: number): Promise<{ name: string; text: string }>;
  /** Open the pane beside the chat on the entry with this key, as a tab in front, or on the one
   *  it last showed. `background` adds the tab without taking the front from another (stage 209).
   *  `entry#thing` opens the entry's tab for one thing it shows (`tabKey`, stage 212). */
  openMain(key?: string, opts?: { background?: boolean }): void;
  /** Close this entry's tab, or the one in front; the pane closes with its last tab. */
  closeMain(key?: string): void;
  /** Hide the pane, keeping its tabs. */
  hideMain(): void;
  /** Make sure the chat can be seen: a pane in front that takes its place (`alone`) gives way. */
  showChat(): void;
  /** Close this entry's tab if it is in front; otherwise open it in front. */
  toggleMain(key?: string): void;
  /** True while the seam between the main pane and the chat is being dragged. */
  isResizing(): boolean;
  /** Add a message to the conversation. */
  push(m: ChatMessage): void;
  /** Run one of a plugin's own tools from its panel's button (stage 187), for this conversation,
   *  through the agent's path. Its stream events go to the plugins' turn handlers, as a turn's
   *  would, and a line in the transcript says what ran. Resolves to the run's result (null when
   *  the request failed), so a pane can say a change did not take (stage 210.3). */
  runTool(pluginId: string, tool: string, args: Record<string, unknown>, label: string): Promise<PanelRunResult | null>;
  /** The conversation's thread id, for a plugin that calls a route of its own for this
   *  conversation (the notebook panel's quiet reads, stage NB1). */
  threadId(): string;
  setBusy(b: boolean): void;
  agentConfig(): AgentConfig;
  resolveUrl(u: string): string;
  /** A setting kept with the page's own (one record in localStorage). */
  pref<T>(key: string, fallback: T): T;
  setPref(key: string, value: unknown): void;
  /** In a replay: the ids of the stream's layers this plugin has drawn, for the strip's count. */
  reportDrawn(ids: string[]): void;
}

export interface ShellFile { id: string; name: string; kind: string }

/** What a plugin can do with the composer from a panel above it. */
export interface ComposerApi {
  busy: boolean;
  /** Put a question in the composer for the user to read and send. */
  stage(text: string): void;
  focus(): void;
  /** Goes up by one each time a message is sent, so a panel can forget what it had staged. */
  sent: number;
}

/** One turn, as the plugins taking part in it see it. */
export interface TurnCtx {
  text: string;
  /** The turn's name at the server. A turn that a page comes back to is read from its first event again, under the
   *  same name (stage 361), and its hooks are made anew. Missing for a panel button's run. */
  key?: string;
  /** Aborted when the user stops the turn, or opens another conversation. */
  signal: AbortSignal;
  addTrace(line: TraceLine): void;
  /** Change the turn's message. A plugin's own field is read back by its answer section. */
  patch(up: Partial<ChatMessage> & Record<string, unknown>): void;
  shell: Shell;
}

/** What a plugin adds to the request before it is sent. */
export interface TurnRequest {
  /** Sentences appended to the question, in brackets, as context for the agent. */
  hints: string[];
  opts: Partial<Pick<StreamOpts, 'includeMcpTools' | 'enabledSearchMethods'>>;
  /** Fields of the request body. `chatOnly` starts true: the shell alone cannot draw a layer,
   *  and a plugin that can removes it. */
  extra: Record<string, unknown>;
}

export interface TurnHooks {
  request?(req: TurnRequest): void;
  /** A handler per stream event, by the event's name. An event a plugin handles is its own:
   *  the shell does nothing else with it. */
  events?: Record<string, (payload: any) => void>;
  toolCall?(name: string, args: any): void;
  toolResult?(name: string, parsed: any): void;
  /** The stream ended with a result. */
  result?(res: StreamResult): void;
  /** Awaited before the turn ends (and is saved), whether it succeeded, failed or was stopped. */
  settle?(): Promise<void> | void;
}

export interface SessionHooks {
  /** Fields this plugin adds to the saved conversation. */
  snapshot(): Partial<StoredSession>;
  /** Bring back what `snapshot` saved. Returns a phrase for each thing that could NOT come back
   *  ("2 layer(s) no longer available"); nothing when all of it did (stage 183.1). */
  restore(rec: StoredSession, shell: Shell): Promise<string[]>;
  /** A new conversation starts. */
  reset(shell: Shell): void;
  /** An earlier message is being edited (stage 183): ``dropped`` are the messages from it on,
   *  which leave the conversation, ``kept`` those before it, and ``keepFiles`` the edited
   *  message's files the user kept. Undo what the dropped turns added. */
  rewind?(dropped: ChatMessage[], kept: ChatMessage[], keepFiles: Attachment[], shell: Shell): void;
}

export interface UploadHooks {
  /** The files are now in the agent's store, one record per file, in the order sent. */
  uploaded?(recs: FileRecord[]): void;
  /** Offline mode: what to say was done with the files. */
  offlineNote?: string;
}

/** What each slot the shell declares takes. */
export interface ShellSlotTypes {
  /** A section of the left panel (stage 146; a tab beside Chat before it). */
  'tabs': {
    /** The section's name on the panel's segmented control. */
    label: string;
    /** Its tooltip there. */
    title: string;
    /** What the section shows, mounted while it is the open section (kept while the panel is
     *  hidden). */
    Sidebar: ComponentType;
    /** True when the page's address asks for this section (a share link it handles): the page
     *  opens with the panel shown on it. */
    opensAtLoad?(): boolean;
    /** False hides the chat's starter questions while this section is open. */
    starters?: boolean;
  };
  'main': {
    /** `instance` is what this tab shows, when the entry opens one tab per thing (the notebook:
     *  one per notebook, keyed `notebook#<path>`, stage 212); undefined in the entry's own tab. */
    Component: ComponentType<{ instance?: string }>;
    /** The name on its tab (stage 209). A hook, read inside the tab, when the name follows the
     *  panel's state (a view's title); else `label`; else the key. */
    label?: string;
    useLabel?(instance?: string): string;
    /** The pane has a conversation of its own, or needs the width to be read, so it takes the chat's place
     *  while it is in front (stage 347). The chat stays mounted; opening a conversation or asking something shows it. */
    alone?: boolean;
    /** What its tab's right-click menu offers above Close (stage 327): the notebook's download
     *  and kernel buttons. Built when the menu opens. */
    tabMenu?(instance: string | undefined, shell: Shell): MenuEntry[];
    onResizeEnd?(): void;
    /** Called when its tab comes to the front, after layout: a panel laid out while hidden behind
     *  another tab (the map, when the seam moved) measures itself again. */
    onShown?(): void;
    /** The page's first message when this is the pane the page opens with. */
    greeting?: string;
    /** What "Stopped" adds about this pane (the map: what is already on it stays). */
    stoppedNote?: string;
  };
  'app.effects': { Component: ComponentType };
  'composer.buttons': { Component: ComponentType };
  'composer.top': { Component: ComponentType };
  'composer.above': { Component: ComponentType<{ composer: ComposerApi }> };
  /** The message box's placeholder, from a hook: the first plugin with one wins (stage 210.4). */
  'composer.placeholder': { usePlaceholder(): string | null };
  /** Starter questions in place of the chat's own, or null to leave them. First answer wins. */
  'chat.starters': (shell: Shell) => string[] | null;
  'chat.toolbar': { Component: ComponentType };
  'settings.rows': { Component: ComponentType };
  'answer.sections': { has(m: ChatMessage): boolean; Component: ComponentType<{ m: ChatMessage }> };
  'turn': (turn: TurnCtx) => TurnHooks | void;
  'session': SessionHooks;
  'upload': (files: File[], shell: Shell) => Promise<UploadHooks | void>;
  'chat.offline': (text: string, shell: Shell) => Promise<void>;
}

/** Every slot, the shell's and the plugins' own. A plugin that declares a slot adds what it takes
 *  here by module augmentation (the tools plugin's `panel.widgets`). */
export interface SlotTypes extends ShellSlotTypes {}

export const SHELL_SLOTS: Record<keyof ShellSlotTypes, SlotDecl> = {
  'tabs': { kind: 'keyed', about: 'A section of the left panel, after the shell\'s own Chats, with what it shows. The key is the section\'s id.' },
  'main': { kind: 'keyed', about: 'What the pane beside the chat can show (the map, a plugin\'s view), as tabs, several open at once (stage 209). The shell owns whether it is open, which tabs, which is in front, its width and the seam.' },
  'app.effects': { kind: 'list', about: 'Components that are always mounted and draw nothing: a plugin\'s effects.' },
  'composer.buttons': { kind: 'list', about: 'Round buttons in the composer, left of Attach.' },
  'composer.top': { kind: 'list', about: 'Notices inside the composer, above the box.' },
  'composer.above': { kind: 'list', about: 'Panels directly above the composer, which can put a question in it.' },
  'composer.placeholder': { kind: 'list', about: 'The message box\'s placeholder while a plugin has context for the next message (selected notebook cells). A hook; the first non-null wins.' },
  'chat.starters': { kind: 'list', about: 'Starter questions in place of the chat\'s own.' },
  'chat.toolbar': { kind: 'list', about: 'Controls above the transcript.' },
  'settings.rows': { kind: 'list', about: 'Rows at the end of the connection settings.' },
  'answer.sections': { kind: 'list', about: 'Sections of an answer card, after the answer text.' },
  'turn': { kind: 'list', about: 'Take part in a turn: add to the request, handle stream events, hold the turn open.' },
  'session': { kind: 'list', about: 'Save, restore and reset a plugin\'s part of a conversation.' },
  'upload': { kind: 'list', about: 'See files as they are attached.' },
  'chat.offline': { kind: 'single', about: 'Answers a question when the page is in its offline mode.' },
};

export interface PluginHost {
  readonly id: string;
  add<K extends keyof SlotTypes>(slot: K, item: SlotTypes[K], opts?: { order?: number; key?: string }): void;
  /** Declare a slot of this plugin's own, for other plugins to fill. */
  declare(slot: Exclude<keyof SlotTypes, keyof ShellSlotTypes>, decl: SlotDecl): void;
  shell(): Shell;
}

export interface FrontendPlugin {
  id: string;
  /** Called once, before the page first renders. Every registration happens here. */
  setup(host: PluginHost): void;
}
