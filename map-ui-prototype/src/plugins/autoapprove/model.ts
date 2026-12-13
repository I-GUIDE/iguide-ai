// What the auto approval toggle decides from the agent's answers (stage 329), apart from React so
// a check can run it.
import type { ToolSwitches } from '../../toolSwitches';

export interface Ran { command: string; why: string; by: string }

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
           by: p.by === 'audit' ? 'audit' : 'rules' };
}
