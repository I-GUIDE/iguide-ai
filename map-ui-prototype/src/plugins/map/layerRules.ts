// A user's layer management, as a plugin (plugin-system-plan.md, "Frontend contributions",
// level 2; architecture stage 220).
//
// A plugin the user installed may carry `layer_rules`: data the host checked and normalised
// (agent_runtime/sandboxed_plugins.py, `_check_layer_rules`). Nothing of a user's runs here. When a
// layer arrives, each rule that matches it becomes ordinary layer changes, applied through
// `changeLayers` like every other change (stage 117): put it in a group, colour it, set its
// opacity, or hide the earlier layers the same rule matched.

import type { LayerArtifact, RGBA } from '../../contracts';
import type { LayerAction } from './layerHost';

/** Which layers a rule, or a panel's map button (stage 221), applies to. Every condition given
 *  must hold. A button may name several tools, any of which counts, and a group. */
export interface LayerMatch { tool?: string | string[]; source?: string; label?: string; group?: string }

export interface LayerRule {
  when: LayerMatch;
  group?: string;
  color?: RGBA;
  opacity?: number;
  hide_older?: boolean;
}

/** The rules of one installed plugin, as the listing serves them (the installed version's). */
export interface RuleSet { plugin: string; rules: LayerRule[] }

export function matches(rule: LayerRule, l: LayerArtifact): boolean {
  return matchesLayer(rule.when || {}, l);
}

export function matchesLayer(w: LayerMatch, l: LayerArtifact): boolean {
  if (w.tool && !(Array.isArray(w.tool) ? w.tool : [w.tool]).includes(l.tool || '')) return false;
  if (w.source && l.source !== w.source) return false;
  if (w.label && !l.label.toLowerCase().includes(w.label.toLowerCase())) return false;
  if (w.group && (l.group || '').toLowerCase() !== w.group.toLowerCase()) return false;
  return true;
}

/** The changes the rules make to the layer `id` that just arrived, in rule order. A rule's
 *  `hide_older` hides the other layers on the map it matches that are still shown. */
export function ruleActions(layers: LayerArtifact[], id: string, sets: RuleSet[]): LayerAction[] {
  const layer = layers.find((l) => l.id === id);
  if (!layer) return [];
  const out: LayerAction[] = [];
  for (const set of sets) {
    for (const r of set.rules || []) {
      if (!matches(r, layer)) continue;
      if (r.group) out.push({ action: 'group', ids: [id], label: r.group });
      if (r.color && layer.kind === 'geojson') out.push({ action: 'color', ids: [id], color: r.color });
      if (typeof r.opacity === 'number') out.push({ action: 'opacity', ids: [id], value: r.opacity });
      if (r.hide_older) {
        const older = layers.filter((o) => o.id !== id && o.visible !== false && matches(r, o)).map((o) => o.id);
        if (older.length) out.push({ action: 'hide', ids: older });
      }
    }
  }
  return out;
}

/** The rule sets of the items a skill listing returns: only plugins this user installed and has
 *  switched on, with the rules the server read from the installed version. */
export function ruleSetsOf(items: { kind?: string; name?: string; installed?: boolean; on?: boolean; layerRules?: LayerRule[] }[]): RuleSet[] {
  return items
    .filter((i) => i.kind === 'plugin' && i.installed && i.on !== false && Array.isArray(i.layerRules) && i.layerRules.length)
    .map((i) => ({ plugin: i.name || '', rules: i.layerRules as LayerRule[] }));
}
