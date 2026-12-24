// What the auto approval toggle decides from the agent's answers (stage 329), apart from React so
// a check can run it.
import type { ToolSwitches } from '../../toolSwitches';

/** One step that ran without asking: a hub command, or (bypass, stage 332) a run of the
 *  conversation's code, whose `command` is then its size and first line. */
export interface Ran {
  command: string; why: string; by: string; tool: 'hub_shell' | 'hub_run_code';
  /** The turn it ran in. */ turn?: string;
}

/** How much the user lets run without asking (stage 331): `reads` runs commands that only read,
 *  `bypass` almost every command. Sent as the request's `autoApprove`. */
export type Level = 'reads' | 'bypass';

/** The level a conversation's toggle sends: none while it is off. A conversation saved by the
 *  stage-329 page stored `true`, which is the reads level. */
export function levelOf(saved: unknown): Level | null {
  if (saved === true || saved === 'reads') return 'reads';
  return saved === 'bypass' ? 'bypass' : null;
}

/** What the user is asked before bypass goes on. */
export const BYPASS_CONFIRM =
  'Bypass lets the agent run almost every command on your JupyterHub without asking you, in this '
  + 'conversation: installs, deletes, scripts, downloads. With "Code on hub" on, the Python it '
  + 'writes runs without asking too.\n\nIt still asks before a command that deletes your home '
  + 'folder or everything in a folder, uses sudo, reads keys or prints the environment, reaches '
  + 'another machine (ssh, git push, an upload), runs a download, throws away git work, or changes '
  + 'a startup file; and before code that starts other programs, runs code it builds, sends data '
  + 'out, reads keys or the environment, or writes or deletes outside the conversation\'s folder. '
  + 'That check reads the words of the command or the code; it is not a sandbox.\n\nTurn bypass on?';

/** Whether a Market plugin is there for this user: loaded, installed by them and not paused.
 *  Null when the agent could not be asked. An agent too old to report installs has no such
 *  plugin, so its answer is no. */
export function available(pluginId: string, list: { plugins: { id: string; state: string }[] } | null,
                          switches: ToolSwitches | null): boolean | null {
  if (!list) return null;
  const row = list.plugins.find((p) => p.id === pluginId);
  if (!row || row.state !== 'on' || !switches) return false;
  return !!switches.installed?.includes(pluginId) && !switches.disabled.includes(pluginId);
}

/** One `auto_approved` event as the banner lists it, or null for a payload that is not one. */
export function ranEntry(payload: unknown): Ran | null {
  if (!payload || typeof payload !== 'object') return null;
  const p = payload as Record<string, unknown>;
  if (typeof p.command !== 'string' || !p.command) return null;
  return { command: p.command.slice(0, 300), why: typeof p.why === 'string' ? p.why : '',
           by: p.by === 'audit' || p.by === 'bypass' ? p.by : 'rules',
           tool: p.tool === 'hub_run_code' ? 'hub_run_code' : 'hub_shell' };
}
