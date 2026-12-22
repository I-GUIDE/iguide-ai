// What control a Tools-tab row gets (architecture stage 185). One rule for every plugin a user has:
// what only changes their own turns is theirs to switch, and the deployment's guards and checks
// stay on, with the reason shown. Kept apart from the component so a check can hold the rule.

import type { ToolSwitches } from './toolSwitches';

export type RowControl =
  | { kind: 'switch'; on: boolean }
  /** The deployment's policy: listed, never switched. */
  | { kind: 'always'; reason: string }
  /** Nothing the user can do here: not loaded, nobody signed in, an older agent, or not open to them (`why`). */
  | { kind: 'none'; offForMe: boolean; why?: string };

export function rowControl(row: { id: string; state: string }, switches: ToolSwitches | null): RowControl {
  const reason = switches?.alwaysOn?.[row.id];
  if (reason && row.state === 'on') return { kind: 'always', reason };
  const held = switches?.held?.[row.id];
  if (held && row.state === 'on') return { kind: 'none', offForMe: true, why: held };
  const offForMe = !!switches?.disabled.includes(row.id);
  if (switches?.canEdit && row.state === 'on' && switches.switchable.includes(row.id)) {
    return { kind: 'switch', on: !offForMe };
  }
  return { kind: 'none', offForMe };
}

/** Whether a section for backend plugin `id` belongs on the page: not where the deployment leaves it out (stage
 *  365), and not before its list has answered, or a section would show for a moment and go. */
export function shows(id: string, list: { plugins: { id: string; state: string }[] } | null, loading: boolean): boolean {
  return list ? !list.plugins.some((p) => p.id === id && p.state === 'disabled') : !loading;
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
