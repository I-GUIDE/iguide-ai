// The layers on the map, and every change to them, in one place (plugin-system-plan.md,
// "Frontend contributions", level 2; architecture stages 117 and 219).
//
// The layer list was a useState in App.tsx with its changes written inline in each handler. These
// are those changes as one pure function over the list, so the layer panel, the agent's
// `map_action` event and, later, a plugin's declared panel all change the map the same way, and
// a check script can hold the rules without a browser.
//
// The list is in drawing order: later entries are drawn on top (AgentMap keeps that order,
// except that a road network always goes beneath and a route above).

import type { LayerArtifact, RGBA } from '../../contracts';

export type LayerAction =
  | { action: 'put'; layer: LayerArtifact }
  | { action: 'show' | 'hide' | 'toggle' | 'remove' | 'show_only' | 'bring_to_front' | 'send_to_back' | 'zoom_to'; ids: string[] }
  | { action: 'rename'; ids: string[]; label: string }
  | { action: 'opacity'; ids: string[]; value: number }
  | { action: 'group'; ids: string[]; label: string }
  | { action: 'ungroup'; ids: string[] }
  | { action: 'color'; ids: string[]; color: RGBA }
  | { action: 'clear' };

const isShown = (l: LayerArtifact) => l.visible !== false;

/** The list after one change. A change naming no layer that is present leaves the list as it
 *  was, and `zoom_to` changes nothing here: moving the camera is the map's business. */
export function applyLayerAction(layers: LayerArtifact[], a: LayerAction): LayerArtifact[] {
  switch (a.action) {
    case 'put': {
      // Replace the layer with the same id in place (the agent restyling a layer it drew), or
      // add it on top.
      const i = layers.findIndex((l) => l.id === a.layer.id);
      if (i === -1) return [...layers, a.layer];
      const next = layers.slice();
      next[i] = a.layer;
      return next;
    }
    case 'clear':
      return [];
    case 'zoom_to':
      return layers;
    default:
      break;
  }
  const ids = new Set(a.ids);
  if (![...ids].some((id) => layers.some((l) => l.id === id))) return layers;
  switch (a.action) {
    case 'show':
      return layers.map((l) => (ids.has(l.id) ? { ...l, visible: true } : l));
    case 'hide':
      return layers.map((l) => (ids.has(l.id) ? { ...l, visible: false } : l));
    case 'toggle':
      return layers.map((l) => (ids.has(l.id) ? { ...l, visible: !isShown(l) } : l));
    case 'show_only':
      return layers.map((l) => ({ ...l, visible: ids.has(l.id) }));
    case 'remove':
      return layers.filter((l) => !ids.has(l.id));
    case 'rename': {
      const label = a.label.trim();
      return label ? layers.map((l) => (ids.has(l.id) ? { ...l, label } : l)) : layers;
    }
    case 'opacity': {
      // A raster's opacity is the whole image's; a vector layer's is its fill's, so its outline
      // stays crisp. The same field the agent sets for a layer that frames others.
      const v = Math.min(1, Math.max(0, a.value));
      return layers.map((l) => (!ids.has(l.id) ? l
        : l.kind === 'raster' ? { ...l, opacity: v } : { ...l, fillOpacity: v }));
    }
    case 'group': {
      // A group is a name its layers share; the list keeps its drawing order (stage 219).
      const label = a.label.trim();
      return label ? layers.map((l) => (ids.has(l.id) ? { ...l, group: label } : l)) : layers;
    }
    case 'ungroup':
      return layers.map((l) => {
        if (!ids.has(l.id) || l.group === undefined) return l;
        const { group: _drop, ...rest } = l;
        return rest as LayerArtifact;
      });
    case 'color': {
      // One colour for a vector layer, the field the agent sets for "the crimes in red". An image
      // keeps its own colours.
      const c = a.color.map((v) => Math.min(255, Math.max(0, Math.round(v)))) as RGBA;
      return layers.map((l) => (ids.has(l.id) && l.kind === 'geojson' ? { ...l, color: c } : l));
    }
    case 'bring_to_front':
      return [...layers.filter((l) => !ids.has(l.id)), ...layers.filter((l) => ids.has(l.id))];
    case 'send_to_back':
      return [...layers.filter((l) => ids.has(l.id)), ...layers.filter((l) => !ids.has(l.id))];
    default:
      return layers;
  }
}

const AGENT_ACTIONS = new Set(['show', 'hide', 'remove', 'show_only', 'rename', 'opacity',
  'zoom_to', 'bring_to_front', 'send_to_back', 'group', 'ungroup', 'color']);

/** A `map_action` event from the agent (agent_runtime/map_control.py), or null when it is not
 *  one this client can apply. The agent never sends `put`, `toggle` or `clear`: it draws through
 *  map_layer, and its changes say what the result should be, not "flip it". */
export function parseMapAction(p: any): LayerAction | null {
  const d = p && typeof p === 'object' && !p.action && p.detail ? p.detail : p;
  if (!d || typeof d !== 'object' || !AGENT_ACTIONS.has(d.action)) return null;
  const ids = Array.isArray(d.ids) ? d.ids.filter((x: unknown) => typeof x === 'string' && x) : [];
  if (!ids.length) return null;
  if (d.action === 'rename') {
    return typeof d.label === 'string' && d.label.trim() ? { action: 'rename', ids, label: d.label } : null;
  }
  if (d.action === 'opacity') {
    const v = Number(d.value);
    return Number.isFinite(v) ? { action: 'opacity', ids, value: v } : null;
  }
  if (d.action === 'group') {
    return typeof d.label === 'string' && d.label.trim() ? { action: 'group', ids, label: d.label } : null;
  }
  if (d.action === 'color') {
    const c = Array.isArray(d.color) ? d.color.map(Number) : [];
    if (c.length === 3) c.push(255);
    return c.length === 4 && c.every(Number.isFinite) ? { action: 'color', ids, color: c as RGBA } : null;
  }
  return { action: d.action, ids };
}

export interface MapStateLayer { id: string; label: string; kind: string; visible: boolean; group?: string }

/** What the agent is told is on the map with each request: ids, labels, kinds and visibility,
 *  in drawing order, and never geometry (AGENTS.md: geometry stays out of what the model reads). */
export function mapStateOf(layers: LayerArtifact[]): MapStateLayer[] {
  return layers.slice(-60).map((l) => ({ id: l.id, label: l.label, kind: l.kind, visible: isShown(l),
    ...(l.group ? { group: l.group } : {}) }));
}

/** One line for the trace, in words. */
export function describeMapAction(a: LayerAction, layers: LayerArtifact[]): string {
  if (a.action === 'put' || a.action === 'clear') return a.action === 'clear' ? 'Cleared the map' : `Added ${a.layer.label}`;
  const names = a.ids.map((id) => layers.find((l) => l.id === id)?.label || id);
  const list = names.length > 3 ? `${names.slice(0, 3).join(', ')} and ${names.length - 3} more` : names.join(', ');
  switch (a.action) {
    case 'show': return `Showed ${list}`;
    case 'hide': return `Hid ${list}`;
    case 'toggle': return `Toggled ${list}`;
    case 'show_only': return `Showing only ${list}`;
    case 'remove': return `Removed ${list} from the map`;
    case 'rename': return `Renamed ${list} to ${a.label}`;
    case 'opacity': return `Set ${list} to ${Math.round(a.value * 100)}% opacity`;
    case 'zoom_to': return `Zoomed to ${list}`;
    case 'bring_to_front': return `Moved ${list} to the top`;
    case 'send_to_back': return `Moved ${list} to the bottom`;
    case 'group': return `Grouped ${list} as ${a.label}`;
    case 'ungroup': return `Took ${list} out of their group`;
    case 'color': return `Coloured ${list}`;
    default: return '';
  }
}

export type LayerRow =
  | { row: 'group'; name: string; ids: string[]; visible: boolean }
  | { row: 'layer'; layer: LayerArtifact; grouped: boolean };

/** The layer panel's rows: each layer in list order, with a group's layers gathered under one
 *  header where its first layer stands (stage 219). A group's header shows as visible while any
 *  of its layers is, so one press hides them all, and the next shows them all. */
export function layerRows(layers: LayerArtifact[]): LayerRow[] {
  const rows: LayerRow[] = [];
  const done = new Set<string>();
  for (const l of layers) {
    if (!l.group) { rows.push({ row: 'layer', layer: l, grouped: false }); continue; }
    if (done.has(l.group)) continue;
    done.add(l.group);
    const members = layers.filter((m) => m.group === l.group);
    rows.push({ row: 'group', name: l.group, ids: members.map((m) => m.id), visible: members.some(isShown) });
    for (const m of members) rows.push({ row: 'layer', layer: m, grouped: true });
  }
  return rows;
}
