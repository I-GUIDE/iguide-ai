// A panel's map button (panelAction.ts, panels.ts, stage 221). Run: npm run check:mapbuttons
import type { LayerArtifact } from '../../contracts';
import { fillMapButton, missingMapFields, type MapButton } from '../../panels';
import { applyLayerAction } from './layerHost';
import { buttonAction, buttonLayers, layerRows, legendBlocks } from './panelAction';
import { CATEGORY_PALETTE } from './palette';

let failed = 0;
const eq = (name: string, got: unknown, want: unknown) => {
  const ok = JSON.stringify(got) === JSON.stringify(want);
  if (!ok) { failed += 1; console.error(`✗ ${name}\n   got  ${JSON.stringify(got)}\n   want ${JSON.stringify(want)}`); }
  else console.log(`✓ ${name}`);
};
const fc = { type: 'FeatureCollection', features: [] } as any;
const L: LayerArtifact[] = [
  { kind: 'geojson', id: 'tr', source: 'analysis', label: 'Tracts', data: fc, tool: 'admin_boundary' },
  { kind: 'raster', id: 'dem', source: 'analysis', label: 'Elevation', url: 'u', bounds: [0, 0, 1, 1], tool: 'dem_for_region' },
  { kind: 'raster', id: 'sl', source: 'analysis', label: 'Slope', url: 'u', bounds: [0, 0, 1, 1], tool: 'terrain_derivative', group: 'Terrain' },
  { kind: 'geojson', id: 'fl', source: 'analysis', label: 'Flood at 3 m', data: fc, tool: 'inundation_at_level' },
  { kind: 'geojson', id: 'sc', source: 'overpass', label: 'Schools', data: fc, tool: 'overpass_search' },
];
const TERRAIN = ['dem_for_region', 'terrain_derivative', 'inundation_at_level'];
const btn = (map: MapButton['map']): MapButton => ({ type: 'button', label: 'b', action: 'map', map });

eq('several tools, any of which counts', buttonLayers(L, { action: 'hide', layers: { tool: TERRAIN } }).map((l) => l.id), ['dem', 'sl', 'fl']);
eq('one tool', buttonLayers(L, { action: 'hide', layers: { tool: 'overpass_search' } }).map((l) => l.id), ['sc']);
eq('a source', buttonLayers(L, { action: 'hide', layers: { source: 'overpass' } }).map((l) => l.id), ['sc']);
eq('a group, any case', buttonLayers(L, { action: 'hide', layers: { group: 'terrain' } }).map((l) => l.id), ['sl']);
eq('every condition must hold', buttonLayers(L, { action: 'hide', layers: { tool: TERRAIN, label: 'flood' } }).map((l) => l.id), ['fl']);
eq('only terrain: the others are hidden, terrain shown',
   applyLayerAction(L, buttonAction(L, { action: 'show_only', layers: { tool: TERRAIN } }) as any).map((l) => `${l.id}:${l.visible !== false}`),
   ['tr:false', 'dem:true', 'sl:true', 'fl:true', 'sc:false']);
eq('hide terrain', buttonAction(L, { action: 'hide', layers: { tool: TERRAIN } }), { action: 'hide', ids: ['dem', 'sl', 'fl'] });
eq('no layer matches: nothing changes, and it says so', buttonAction(L, { action: 'hide', layers: { tool: 'qgis_processing_run' } }),
   { none: 'No layer on the map is one this button acts on.' });
eq('a colour is #rrggbb, sent as RGBA', buttonAction(L, { action: 'color', layers: { tool: 'overpass_search' }, color: '#ea580c' }),
   { action: 'color', ids: ['sc'], color: [234, 88, 12, 255] });
eq('a group needs its name', buttonAction(L, { action: 'group', layers: { tool: TERRAIN }, label: ' ' }), { none: 'The group needs a name.' });
eq('opacity', buttonAction(L, { action: 'opacity', layers: { label: 'flood' }, value: 0.4 }), { action: 'opacity', ids: ['fl'], value: 0.4 });
const named = btn({ action: 'group', layers: { tool: TERRAIN, label: '{part}' }, label: '{name}' });
eq('a field the text names is missing until filled', missingMapFields(named, { name: 'T', part: '' }), ['part']);
eq('the fields fill the text; a tool list stays as it is',
   fillMapButton(named, { name: ' Relief ', part: 'slope' }), { action: 'group', layers: { tool: TERRAIN, label: 'slope' }, label: 'Relief' });

// A layer list and a legend (stage 226).
const hidden = L.map((l) => (l.id === 'sl' ? { ...l, visible: false } : l));
eq('a layer list names its layers in drawing order, with whether each is shown',
   layerRows(hidden, { tool: TERRAIN }), [{ id: 'dem', label: 'Elevation', visible: true }, { id: 'sl', label: 'Slope', visible: false, group: 'Terrain' }, { id: 'fl', label: 'Flood at 3 m', visible: true }]);
eq('a list that names nothing on the map is empty', layerRows(L, { tool: 'qgis_processing_run' }), []);
const red: [number, number, number, number] = [200, 0, 0, 255];
const keyed: LayerArtifact[] = [
  { kind: 'geojson', id: 'lisa', source: 'analysis', label: 'Clusters', data: fc, legend: [{ label: 'High-High', color: red }, { label: 'Low-Low' }] },
  { kind: 'geojson', id: 'buf', source: 'analysis', label: 'Buffer 500 m', data: fc, color: [234, 88, 12, 255] },
  { kind: 'raster', id: 'pic', source: 'analysis', label: 'Picture', url: 'u', bounds: [0, 0, 1, 1] },
];
eq('a legend takes the classes, coloured as the layer panel colours them',
   legendBlocks(keyed, { label: 'clusters' }), [{ id: 'lisa', label: 'Clusters', entries: [{ label: 'High-High', color: red }, { label: 'Low-Low', color: CATEGORY_PALETTE[0] }] }]);
eq('a layer of one colour is one entry', legendBlocks(keyed, { label: 'buffer' }).map((b) => b.entries),
   [[{ label: 'Buffer 500 m', color: [234, 88, 12, 255] }]]);
eq('a picture with no legend is left out', legendBlocks(keyed, { source: 'analysis' }).map((b) => b.id), ['lisa', 'buf']);

if (failed) { console.error(`${failed} check(s) failed`); process.exit(1); }
console.log('all map button checks passed');
