// A panel's map button as a layer change (architecture stage 221; plugin-system-plan.md, level 1,
// "a button ... calls a level 2 action"). Pure, so `npm run check:mapbuttons` holds it.
//
// The button names its layers by what they are (the tool that drew them, a source, a part of the
// label, a group), never by id: a panel is declared once, in a manifest, and the ids are minted
// per turn. The change it makes is one of the layer host's own (layerHost.ts), so a button can do
// nothing a press in the layer panel or the agent's `map_action` cannot.

import type { LayerArtifact, RGBA } from '../../contracts';
import type { LayerView, MapButton } from '../../panels';
import type { LayerAction } from './layerHost';
import { matchesLayer } from './layerRules';
import { resolveLegend } from './palette';

/** The layers a button's `layers` names, in drawing order. */
export function buttonLayers(layers: LayerArtifact[], m: MapButton['map']): LayerArtifact[] {
  return layers.filter((l) => matchesLayer(m.layers || {}, l));
}

function hexColor(hex: string | undefined): RGBA | null {
  const m = /^#([0-9a-f]{2})([0-9a-f]{2})([0-9a-f]{2})$/i.exec(hex || '');
  return m ? [parseInt(m[1], 16), parseInt(m[2], 16), parseInt(m[3], 16), 255] : null;
}

/** The change a press makes, or why it makes none, in words for the user. */
export function buttonAction(layers: LayerArtifact[], m: MapButton['map']): LayerAction | { none: string } {
  const ids = buttonLayers(layers, m).map((l) => l.id);
  if (!ids.length) return { none: 'No layer on the map is one this button acts on.' };
  switch (m.action) {
    case 'group': {
      const label = (m.label || '').trim();
      return label ? { action: 'group', ids, label } : { none: 'The group needs a name.' };
    }
    case 'opacity':
      return typeof m.value === 'number' ? { action: 'opacity', ids, value: m.value } : { none: 'No opacity given.' };
    case 'color': {
      const color = hexColor(m.color);
      return color ? { action: 'color', ids, color } : { none: 'No colour given.' };
    }
    case 'show': case 'hide': case 'show_only': case 'remove': case 'bring_to_front':
    case 'send_to_back': case 'zoom_to': case 'ungroup':
      return { action: m.action, ids };
    default:
      return { none: 'This page cannot apply that change.' };
  }
}

// --- a layer list and a legend as panel elements (stage 226) ----------------------------------

export interface LayerRow { id: string; label: string; visible: boolean; group?: string }

/** The rows of a panel's layer list: the layers it names, in drawing order, and whether each is
 *  shown. */
export function layerRows(layers: LayerArtifact[], sel: LayerView['layers']): LayerRow[] {
  return layers.filter((l) => matchesLayer(sel || {}, l))
    .map((l) => ({ id: l.id, label: l.label, visible: l.visible !== false, ...(l.group ? { group: l.group } : {}) }));
}

export interface LegendBlock { id: string; label: string; entries: { label: string; color: RGBA }[] }

/** A panel legend's blocks, one per named layer that has something to show: its classes, coloured
 *  as the layer panel colours them, or else its one colour. A picture with no legend is left out:
 *  it has no key to give. */
export function legendBlocks(layers: LayerArtifact[], sel: LayerView['layers']): LegendBlock[] {
  const out: LegendBlock[] = [];
  for (const l of layers) {
    if (!matchesLayer(sel || {}, l)) continue;
    const classes = resolveLegend(l.legend);
    if (classes.length) {
      out.push({ id: l.id, label: l.label, entries: classes.map((e) => ({ label: e.label, color: e.color })) });
      continue;
    }
    const one = l.kind === 'geojson' ? (l.color || l.style?.fill) : undefined;
    if (one) out.push({ id: l.id, label: l.label, entries: [{ label: l.label, color: one }] });
  }
  return out;
}
