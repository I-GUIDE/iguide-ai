// Declared panels' helpers (panels.ts). Run: npm run check:panels
import { TABLE_ROWS, drawable, panelRows, fillTemplate, initialValues, missingArgFields, missingFields, tableOf, toolArgs, type PanelElement, type TableElement, type ToolButton } from './panels';

let failed = 0;
const eq = (name: string, got: unknown, want: unknown) => {
  const ok = JSON.stringify(got) === JSON.stringify(want);
  if (!ok) { failed += 1; console.error(`✗ ${name}\n   got  ${JSON.stringify(got)}\n   want ${JSON.stringify(want)}`); }
  else console.log(`✓ ${name}`);
};
const els: PanelElement[] = [
  { type: 'input', id: 'place', label: 'Place' },
  { type: 'choice', id: 'product', label: 'Show', options: [{ value: 'slope', label: 'Slope' }, { value: 'aspect', label: 'Aspect' }] },
  { type: 'choice', id: 'level', label: 'Level', options: [{ value: '1', label: '1 m' }, { value: '3', label: '3 m' }], default: '3' },
];
const v = initialValues(els);
eq('a choice starts at its default, else its first option; an input empty', v, { place: '', product: 'slope', level: '3' });
eq('an empty field is named as missing', missingFields('Show the {product} of {place}.', v), ['place']);
eq('a blank value counts as missing', missingFields('{place}', { place: '   ' }), ['place']);
eq('the template fills and trims values', fillTemplate('Show the {product} of {place}.', { ...v, place: ' Urbana, IL ' }), 'Show the slope of Urbana, IL.');
eq('a known widget is drawable', drawable({ title: 'S', slot: 'composer', widget: 'rs-embed-operations' }), true);
eq('an unknown widget is not', drawable({ title: 'S', slot: 'composer', widget: 'someone-elses' }), false);
eq('elements are drawable', drawable({ title: 'T', slot: 'sidebar', elements: els }), true);
eq('no panel is not', drawable(undefined), false);
// A button that runs a tool (stage 187).
const tb: ToolButton = { type: 'button', label: 'Elevation here', action: 'tool', tool: 'dem_for_region',
                         args: { lat: '{lat}', lon: '{lon}', size: 256, clip_to_shape: false, name: 'here {lat}' } };
eq('a tool button names the fields its arguments still need', missingArgFields(tb, { lat: '40.1' }), ['lon']);
eq('its arguments are filled; literals stay as they are',
   toolArgs(tb, { lat: ' 40.1 ', lon: '-88.2' }), { lat: '40.1', lon: '-88.2', size: 256, clip_to_shape: false, name: 'here 40.1' });
eq('an argument left empty is not sent', toolArgs({ ...tb, args: { lat: '{lat}', note: '{note}' } }, { lat: '1', note: '' }), { lat: '1' });
// A table of a tool button's result (stage 223).
const dem: TableElement = { type: 'table', tool: 'dem_for_region',
  columns: [{ key: 'min_m', label: 'Lowest (m)' }, { key: 'max_m', label: 'Highest (m)' }, { key: 'grid', label: 'Grid' }] };
eq('without rows, the result is one row; numbers grouped, two decimals at most; an object as JSON',
   tableOf(dem, JSON.stringify({ ok: true, min_m: 203.456, max_m: 1234, grid: [256, 256] })),
   { head: ['Lowest (m)', 'Highest (m)', 'Grid'], rows: [['203.46', '1,234', '[256,256]']], more: 0 });
const zones: TableElement = { type: 'table', tool: 'z', rows: 'result.zones',
  columns: [{ key: 'id', label: 'Zone' }, { key: 'stats.mean', label: 'Mean' }] };
eq('rows from a nested list, a nested column, a missing value as a dash',
   tableOf(zones, JSON.stringify({ result: { zones: [{ id: 'a', stats: { mean: 1.5 } }, { id: 'b' }] } })),
   { head: ['Zone', 'Mean'], rows: [['a', '1.5'], ['b', '—']], more: 0 });
eq('a markup string stays text', (tableOf(zones, JSON.stringify({ result: { zones: [{ id: '<img src=x onerror=alert(1)>' }] } })) as any).rows[0][0],
   '<img src=x onerror=alert(1)>');
eq('past the limit, the rest are counted',
   (tableOf(zones, JSON.stringify({ result: { zones: Array.from({ length: TABLE_ROWS + 7 }, (_, i) => ({ id: i })) } })) as any).more, 7);
eq('a result with no such list says so', tableOf(zones, JSON.stringify({ ok: false, error: 'x' })), { problem: 'The result has no result.zones.' });
eq('a result that is not JSON says so', tableOf(dem, 'NOT RUN: refused'), { problem: 'The result is not JSON, so there is no table to draw.' });
const terrainLike: PanelElement[] = [
  { type: 'text', text: 'Ask:' }, { type: 'button', label: 'A', action: 'prompt', template: 'a' },
  { type: 'button', label: 'B', action: 'prompt', template: 'b' },
  { type: 'text', text: 'On the map:' }, { type: 'button', label: 'C', action: 'map', map: { action: 'hide', layers: { tool: 'x' } } },
  dem,
];
eq('elements keep their order; consecutive buttons share a row', panelRows(terrainLike).map((r) => (r.row === 'buttons' ? r.items.map((x) => x.el.label).join('+') : r.el.type)),
   ['text', 'A+B', 'text', 'C', 'table']);
if (failed) { console.error(`${failed} check(s) failed`); process.exit(1); }
console.log('all panel checks passed');
