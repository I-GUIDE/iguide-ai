// The layer list's changes (layerHost.ts). Run: npm run check:layers
import type { LayerArtifact } from '../../contracts';
import { applyLayerAction, describeMapAction, layerRows, mapStateOf, parseMapAction } from './layerHost';

let failed = 0;
const eq = (name: string, got: unknown, want: unknown) => {
  const ok = JSON.stringify(got) === JSON.stringify(want);
  if (!ok) { failed += 1; console.error(`✗ ${name}\n   got  ${JSON.stringify(got)}\n   want ${JSON.stringify(want)}`); }
  else console.log(`✓ ${name}`);
};
const fc = { type: 'FeatureCollection', features: [] } as any;
const L: LayerArtifact[] = [
  { kind: 'geojson', id: 'a', source: 'upload', label: 'Tracts', data: fc },
  { kind: 'raster', id: 'b', source: 'analysis', label: 'DEM', url: 'u', bounds: [0, 0, 1, 1] },
  { kind: 'geojson', id: 'c', source: 'analysis', label: 'Schools', data: fc, visible: false },
];
const ids = (ls: LayerArtifact[]) => ls.map((l) => l.id);
const vis = (ls: LayerArtifact[]) => ls.map((l) => l.visible !== false);

eq('put adds on top', ids(applyLayerAction(L, { action: 'put', layer: { ...L[0], id: 'd' } })), ['a', 'b', 'c', 'd']);
eq('put replaces in place', ids(applyLayerAction(L, { action: 'put', layer: { ...L[0], label: 'x' } })), ['a', 'b', 'c']);
eq('toggle flips', vis(applyLayerAction(L, { action: 'toggle', ids: ['a', 'c'] })), [false, true, true]);
eq('hide and show are absolute', vis(applyLayerAction(applyLayerAction(L, { action: 'hide', ids: ['c'] }), { action: 'show', ids: ['c'] })), [true, true, true]);
eq('show_only', vis(applyLayerAction(L, { action: 'show_only', ids: ['c'] })), [false, false, true]);
eq('remove', ids(applyLayerAction(L, { action: 'remove', ids: ['b'] })), ['a', 'c']);
eq('bring_to_front', ids(applyLayerAction(L, { action: 'bring_to_front', ids: ['a'] })), ['b', 'c', 'a']);
eq('send_to_back', ids(applyLayerAction(L, { action: 'send_to_back', ids: ['c'] })), ['c', 'a', 'b']);
const op = applyLayerAction(L, { action: 'opacity', ids: ['a', 'b'], value: 1.7 });
eq('opacity: a vector layer sets its fill, a raster the image, clamped', [(op[0] as any).fillOpacity, (op[1] as any).opacity], [1, 1]);
eq('rename', applyLayerAction(L, { action: 'rename', ids: ['b'], label: ' Ground height ' })[1].label, 'Ground height');
eq('an action naming no present layer leaves the same list', applyLayerAction(L, { action: 'remove', ids: ['zz'] }) === L, true);
eq('zoom_to changes nothing', applyLayerAction(L, { action: 'zoom_to', ids: ['a'] }) === L, true);
eq('the agent event is read', parseMapAction({ action: 'show_only', ids: ['a'] }), { action: 'show_only', ids: ['a'] });
eq('wrapped in detail', parseMapAction({ type: 'x', detail: { action: 'hide', ids: ['b'] } }), { action: 'hide', ids: ['b'] });
eq('the agent cannot clear or toggle', [parseMapAction({ action: 'clear', ids: ['a'] }), parseMapAction({ action: 'toggle', ids: ['a'] })], [null, null]);
eq('an event with no ids is ignored', parseMapAction({ action: 'hide', ids: [] }), null);
eq('opacity needs a number', parseMapAction({ action: 'opacity', ids: ['a'], value: 'x' }), null);
eq('map state carries no geometry', mapStateOf(L), [
  { id: 'a', label: 'Tracts', kind: 'geojson', visible: true },
  { id: 'b', label: 'DEM', kind: 'raster', visible: true },
  { id: 'c', label: 'Schools', kind: 'geojson', visible: false }]);
eq('the trace line names the layers', describeMapAction({ action: 'show_only', ids: ['b'] }, L), 'Showing only DEM');

// Stage 219: groups and one colour.
const G = applyLayerAction(L, { action: 'group', ids: ['b', 'c'], label: ' Terrain ' });
eq('group names its layers and keeps the order', [ids(G), G.map((l) => l.group ?? null)], [['a', 'b', 'c'], [null, 'Terrain', 'Terrain']]);
eq('a group needs a name', applyLayerAction(L, { action: 'group', ids: ['b'], label: ' ' }) === L, true);
eq('ungroup takes the name away', applyLayerAction(G, { action: 'ungroup', ids: ['b'] }).map((l) => l.group ?? null), [null, null, 'Terrain']);
eq('the panel gathers a group under one header where its first layer stands', layerRows(G).map((r) => r.row === 'group' ? `[${r.name} ${r.visible}]` : `${r.layer.id}${r.grouped ? '*' : ''}`), ['a', '[Terrain true]', 'b*', 'c*']);
const scattered = applyLayerAction(L, { action: 'group', ids: ['a', 'c'], label: 'T' });
eq('a scattered group is gathered once', layerRows(scattered).map((r) => r.row === 'group' ? `[${r.name}]` : r.layer.id), ['[T]', 'a', 'c', 'b']);
eq('a group shows hidden only when every layer is', layerRows(applyLayerAction(G, { action: 'hide', ids: ['b'] }))[1], { row: 'group', name: 'Terrain', ids: ['b', 'c'], visible: false });
const C = applyLayerAction(L, { action: 'color', ids: ['a', 'b'], color: [300, 0, 10.4, 255] });
eq('color sets a vector layer, clamped, and leaves an image alone', [(C[0] as any).color, (C[1] as any).color], [[255, 0, 10, 255], undefined]);
eq('the agent\'s group and color events are read', [parseMapAction({ action: 'group', ids: ['a'], label: 'T' }), parseMapAction({ action: 'color', ids: ['a'], color: [1, 2, 3] })],
  [{ action: 'group', ids: ['a'], label: 'T' }, { action: 'color', ids: ['a'], color: [1, 2, 3, 255] }]);
eq('a group with no name or a colour that is not one is ignored', [parseMapAction({ action: 'group', ids: ['a'] }), parseMapAction({ action: 'color', ids: ['a'], color: 'red' })], [null, null]);
eq('map state carries a group', mapStateOf(G)[1], { id: 'b', label: 'DEM', kind: 'raster', visible: true, group: 'Terrain' });
eq('describes a group', describeMapAction({ action: 'group', ids: ['b', 'c'], label: 'Terrain' }, L), 'Grouped DEM, Schools as Terrain');

if (failed) { console.error(`${failed} check(s) failed`); process.exit(1); }
console.log('all layer checks passed');
