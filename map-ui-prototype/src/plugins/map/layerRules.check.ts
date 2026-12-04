// A user's layer rules (layerRules.ts, stage 220). Run: npm run check:layerrules
import type { LayerArtifact } from '../../contracts';
import { applyLayerAction } from './layerHost';
import { matches, ruleActions, ruleSetsOf, type RuleSet } from './layerRules';

let failed = 0;
const eq = (name: string, got: unknown, want: unknown) => {
  const ok = JSON.stringify(got) === JSON.stringify(want);
  if (!ok) { failed += 1; console.error(`✗ ${name}\n   got  ${JSON.stringify(got)}\n   want ${JSON.stringify(want)}`); }
  else console.log(`✓ ${name}`);
};
const fc = { type: 'FeatureCollection', features: [] } as any;
const osm = (id: string, label: string): LayerArtifact => ({ kind: 'geojson', id, source: 'overpass', label, data: fc, tool: 'overpass_search' });
const L: LayerArtifact[] = [
  osm('s1', 'Schools'),
  { kind: 'geojson', id: 'b1', source: 'analysis', label: 'School buffer 1 km', data: fc, tool: 'buffer_layer' },
  { kind: 'raster', id: 'd1', source: 'analysis', label: 'DEM buffer', url: 'u', bounds: [0, 0, 1, 1], tool: 'dem_for_region' },
  osm('p1', 'Parks'),
];
const SETS: RuleSet[] = [{ plugin: 'tidy-map', rules: [
  { when: { tool: 'overpass_search' }, group: 'OpenStreetMap', hide_older: true },
  { when: { label: 'BUFFER' }, color: [234, 88, 12, 255], opacity: 0.3 },
] }];

eq('a condition on the tool', [matches(SETS[0].rules[0], L[0]), matches(SETS[0].rules[0], L[1])], [true, false]);
eq('a part of the name, any case', [matches(SETS[0].rules[1], L[1]), matches(SETS[0].rules[1], L[0])], [true, false]);
eq('no condition matches every layer', matches({ when: {}, hide_older: true }, L[2]), true);
eq('every condition given must hold', matches({ when: { tool: 'overpass_search', label: 'park' }, group: 'g' }, L[0]), false);
eq('a new OSM layer is grouped and the earlier OSM layer hidden', ruleActions(L, 'p1', SETS), [
  { action: 'group', ids: ['p1'], label: 'OpenStreetMap' }, { action: 'hide', ids: ['s1'] }]);
eq('a vector buffer is coloured and made see-through', ruleActions(L, 'b1', SETS), [
  { action: 'color', ids: ['b1'], color: [234, 88, 12, 255] }, { action: 'opacity', ids: ['b1'], value: 0.3 }]);
eq('an image keeps its colours and takes the opacity', ruleActions(L, 'd1', SETS), [{ action: 'opacity', ids: ['d1'], value: 0.3 }]);
eq('a layer no rule matches is left alone', ruleActions([{ ...L[0], tool: 'other', source: 'kb', label: 'x' }], 's1', SETS), []);
eq('an id not on the map makes nothing', ruleActions(L, 'zz', SETS), []);
let after = L;
for (const a of ruleActions(L, 'p1', SETS)) after = applyLayerAction(after, a);
eq('applied, only the newest OSM layer shows, in its group', after.map((l) => `${l.id}:${l.visible !== false}:${l.group || ''}`), ['s1:false:', 'b1:true:', 'd1:true:', 'p1:true:OpenStreetMap']);
eq('an already hidden layer is not hidden again', ruleActions(after, 'p1', SETS).filter((a) => a.action === 'hide'), []);
eq('only installed, switched-on plugins with rules count', ruleSetsOf([
  { kind: 'plugin', name: 'a', installed: true, on: true, layerRules: SETS[0].rules },
  { kind: 'plugin', name: 'b', installed: true, on: false, layerRules: SETS[0].rules },
  { kind: 'plugin', name: 'c', installed: false, layerRules: SETS[0].rules },
  { kind: 'skill', name: 'd', installed: true, on: true, layerRules: SETS[0].rules as any },
  { kind: 'plugin', name: 'e', installed: true, on: true },
]).map((s) => s.plugin), ['a']);

if (failed) { console.error(`${failed} check(s) failed`); process.exit(1); }
console.log('all layer rule checks passed');
