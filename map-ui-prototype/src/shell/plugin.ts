// What a frontend plugin is, and what the shell offers it (architecture stage 134).
//
// The shell is a chat page: a conversation, a composer, sources, downloads, history. Everything
// about a particular kind of result is a plugin that fills the shell's slots. The map is the
// first one: with it not loaded the page still chats, and none of the map's code is fetched.
//
// A plugin is trusted code this repository ships and reviews. A user's own plugin never runs in
// the page: its interface is a declared panel the page draws (src/panels.ts).
import type { ComponentType } from 'react';
import type { AgentConfig, FileRecord, StreamOpts, StreamResult, TraceLine } from '../agentClient';
import type { ChatMessage, Mode } from '../components/ChatPanel';
import type { ReplayMeta } from '../replay';
import type { StoredSession } from '../sessionStore';
import type { AppTab } from '../uiVariant';
import type { SlotDecl } from './slots';

/** The shell as a plugin sees it: what is true now, and what it may do. The same object reaches
 *  a component through `useShell()` and any other code through `host.shell()`. */
export interface Shell {
  busy: boolean;
  mode: Mode;
  live: boolean;
  demoMode: boolean;
  tokenMode: boolean;
  tab: AppTab;
  /** Whether the pane beside the chat (the `main` slot) is on screen. */
  mainOpen: boolean;
  /** The replayed recording, in a replay build; null otherwise. `turnsEnded` counts finished turns. */
  replay: { meta: ReplayMeta | null; turnsEnded: number } | null;

  openMain(): void;
  closeMain(): void;
  toggleMain(): void;
  /** True while the seam between the main pane and the chat is being dragged. */
  isResizing(): boolean;
  /** Add a message to the conversation. */
  push(m: ChatMessage): void;
  setBusy(b: boolean): void;
  agentConfig(): AgentConfig;
  resolveUrl(u: string): string;
  /** A setting kept with the page's own (one record in localStorage). */
  pref<T>(key: string, fallback: T): T;
  setPref(key: string, value: unknown): void;
  /** In a replay: the ids of the stream's layers this plugin has drawn, for the strip's count. */
  reportDrawn(ids: string[]): void;
}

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
  /** Aborted when the user stops the turn. */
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
  /** Bring back what `snapshot` saved. Returns phrases for the "Continuing …" line. */
  restore(rec: StoredSession, shell: Shell): Promise<string[]>;
  /** A new conversation starts. */
  reset(shell: Shell): void;
}

export interface UploadHooks {
  /** The files are now in the agent's store, one record per file, in the order sent. */
  uploaded?(recs: FileRecord[]): void;
  /** Offline mode: what to say was done with the files. */
  offlineNote?: string;
}

/** What each slot the shell declares takes. A plugin that declares a slot of its own adds to
 *  this interface by module augmentation. */
export interface SlotTypes {
  'main': { Component: ComponentType; onResizeEnd?(): void };
  'app.effects': { Component: ComponentType };
  'composer.buttons': { Component: ComponentType };
  'chat.toolbar': { Component: ComponentType };
  'settings.rows': { Component: ComponentType };
  'answer.sections': { has(m: ChatMessage): boolean; Component: ComponentType<{ m: ChatMessage }> };
  'panel.widgets': {
    Component: ComponentType<{ composer: ComposerApi }>;
    /** Starter questions shown while this widget's panel is open. */
    suggestions?: string[];
    onOpen?(shell: Shell): void;
  };
  'turn': (turn: TurnCtx) => TurnHooks | void;
  'session': SessionHooks;
  'upload': (files: File[], shell: Shell) => Promise<UploadHooks | void>;
  'chat.offline': (text: string, shell: Shell) => Promise<void>;
}

export const SHELL_SLOTS: Record<keyof SlotTypes, SlotDecl> = {
  'main': { kind: 'single', about: 'The pane beside the chat. The shell owns whether it is open, its width and the seam.' },
  'app.effects': { kind: 'list', about: 'Components that are always mounted and draw nothing: a plugin\'s effects.' },
  'composer.buttons': { kind: 'list', about: 'Round buttons in the composer, left of Attach.' },
  'chat.toolbar': { kind: 'list', about: 'Controls above the transcript.' },
  'settings.rows': { kind: 'list', about: 'Rows at the end of the connection settings.' },
  'answer.sections': { kind: 'list', about: 'Sections of an answer card, after the answer text.' },
  'panel.widgets': { kind: 'keyed', about: 'A panel a backend plugin names as its `widget`, drawn above the composer.' },
  'turn': { kind: 'list', about: 'Take part in a turn: add to the request, handle stream events, hold the turn open.' },
  'session': { kind: 'list', about: 'Save, restore and reset a plugin\'s part of a conversation.' },
  'upload': { kind: 'list', about: 'See files as they are attached.' },
  'chat.offline': { kind: 'single', about: 'Answers a question when the page is in its offline mode.' },
};

export interface PluginHost {
  readonly id: string;
  add<K extends keyof SlotTypes>(slot: K, item: SlotTypes[K], opts?: { order?: number; key?: string }): void;
  /** Declare a slot of this plugin's own, for other plugins to fill. */
  declare(slot: string, decl: SlotDecl): void;
  shell(): Shell;
}

export interface FrontendPlugin {
  id: string;
  /** Called once, before the page first renders. Every registration happens here. */
  setup(host: PluginHost): void;
}
