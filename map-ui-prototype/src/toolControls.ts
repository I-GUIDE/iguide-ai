// What control a Tools-tab row gets (architecture stage 185). One rule for every plugin a user has:
// what only changes their own turns is theirs to switch, and the deployment's guards and checks
// stay on, with the reason shown. Kept apart from the component so a check can hold the rule.

import type { ToolSwitches } from './toolSwitches';

export type RowControl =
  | { kind: 'switch'; on: boolean }
  /** The deployment's policy: listed, never switched. */
  | { kind: 'always'; reason: string }
  /** Nothing the user can do here: not loaded, nobody signed in, or an older agent. */
  | { kind: 'none'; offForMe: boolean };

export function rowControl(row: { id: string; state: string }, switches: ToolSwitches | null): RowControl {
  const reason = switches?.alwaysOn?.[row.id];
  if (reason && row.state === 'on') return { kind: 'always', reason };
  const offForMe = !!switches?.disabled.includes(row.id);
  if (switches?.canEdit && row.state === 'on' && switches.switchable.includes(row.id)) {
    return { kind: 'switch', on: !offForMe };
  }
  return { kind: 'none', offForMe };
}

/** Whether a backend plugin is on for this user: loaded and not switched off by them. Null when
 *  the agent could not be asked. */
export function onForMe(pluginId: string, list: { plugins: { id: string; state: string }[] } | null,
                        switches: ToolSwitches | null): boolean | null {
  if (!list) return null;
  const row = list.plugins.find((p) => p.id === pluginId);
  if (!row || row.state !== 'on') return false;
  return !switches?.disabled.includes(pluginId);
}
