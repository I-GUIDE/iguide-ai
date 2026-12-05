// Declared panels' helpers (panels.ts). Run: npm run check:panels
import { areaText, buttonFields, fieldProblem, wrongFields, type InputElement, ANSWER_RESULT_CHARS, PLACE_WORDS, TABLE_ROWS, addAnswerResult, answerBlocksOf, drawable, panelPlace, type AnswerBlock, type PanelDecl, panelRows, fillTemplate, initialValues, missingArgFields, missingFields, tableOf, toolArgs, type PanelElement, type TableElement, type ToolButton } from './panels';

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
// Where a panel goes (stage 227).
const onMap = new Set(['map']); const noMap = new Set<string>();
eq('a map panel is a card on the map where the page has one', panelPlace({ slot: 'map' }, onMap), 'map');
eq('and above the composer where it has none', panelPlace({ slot: 'map' }, noMap), 'composer');
eq('a built-in sidebar panel stays in its row', panelPlace({ slot: 'sidebar' }, onMap), 'sidebar');
eq('a user\'s sidebar panel goes above the composer', panelPlace({ slot: 'sidebar' }, onMap, true), 'composer');
eq('a user\'s map panel still goes on the map', panelPlace({ slot: 'map' }, onMap, true), 'map');
eq('each place has words for the Open button', PLACE_WORDS[panelPlace({ slot: 'map' }, onMap)], 'shown on the map');
// A panel under an answer (stage 229).
eq('an answer panel goes under the answer, map or not', [panelPlace({ slot: 'answer' }, onMap), panelPlace({ slot: 'answer' }, noMap, true)], ['answer', 'answer']);
const zp: PanelDecl = { title: 'Zones', slot: 'answer', elements: [{ type: 'table', tool: 'zone_stats', columns: [{ key: 'name', label: 'Zone' }] } as any] };
const owners = new Map([['zone_stats', { id: 'sk_z', panel: zp }], ['other_tool', { id: 'p2', panel: { ...zp, slot: 'composer' as const } }]]);
let blocks: AnswerBlock[] = addAnswerResult([], owners, 'zone_stats', { rows: [{ name: 'A' }] });
eq('a result of an answer panel\'s tool makes its block', blocks, [{ id: 'sk_z', panel: zp, results: { zone_stats: '{"rows":[{"name":"A"}]}' } }]);
blocks = addAnswerResult(blocks, owners, 'zone_stats', '{"rows":[]}');
eq('a later result of the same tool replaces it, one block per plugin', [blocks.length, blocks[0].results.zone_stats], [1, '{"rows":[]}']);
eq('a tool no answer panel owns changes nothing', addAnswerResult(blocks, owners, 'web_search', 'x'), blocks);
eq('a tool whose panel goes elsewhere changes nothing', addAnswerResult(blocks, owners, 'other_tool', 'x'), blocks);
eq('a long result is cut', addAnswerResult([], owners, 'zone_stats', 'y'.repeat(ANSWER_RESULT_CHARS + 50))[0].results.zone_stats.length, ANSWER_RESULT_CHARS);
eq('a message\'s blocks are read back; anything else is none', [answerBlocksOf({ panelBlocks: blocks }).length, answerBlocksOf({}).length, answerBlocksOf({ panelBlocks: [{ id: 1 }] }).length], [1, 0, 0]);
// Typed fields (stage 230). The server says the same (manifest.field_value).
const radius: InputElement = { type: 'input', id: 'radius', label: 'Radius (km)', kind: 'number', min: 0.1, max: 50, default: 5 };
const day: InputElement = { type: 'input', id: 'day', label: 'Date', kind: 'date', min: '2015-01-01' };
const area: InputElement = { type: 'input', id: 'area', label: 'Area', kind: 'area' };
eq('a number default starts as its text', initialValues([radius, day, area]), { radius: '5', day: '', area: '' });
eq('a number in range passes', [fieldProblem(radius, '2.5'), fieldProblem(radius, ' 12 ')], [null, null]);
eq('a number out of range says so', [fieldProblem(radius, '51'), fieldProblem(radius, '0')], ['51 is above max 50', '0 is below min 0.1']);
eq('words in a number field are not a number', fieldProblem(radius, 'far'), '"far" is not a number');
eq('an empty typed field is missing, not wrong', fieldProblem(radius, '  '), null);
eq('a real date passes; a made-up one does not',
   [fieldProblem(day, '2020-06-01'), fieldProblem(day, '2020-02-30'), fieldProblem(day, '2014-12-31')],
   [null, '"2020-02-30" is not a date written YYYY-MM-DD', '2014-12-31 is before min 2015-01-01']);
eq('an area is four numbers, west before east and south before north',
   [fieldProblem(area, '-88.3,40.05,-88.15,40.16'), fieldProblem(area, '1,2,3'), fieldProblem(area, '-88,40,-89,41'), fieldProblem(area, '0,95,1,96')],
   [null, 'not an area written west,south,east,north in degrees', "an area's west is not less than east", "an area's latitude must be between -90 and 90"]);
eq('a text field takes anything', fieldProblem({ type: 'input', id: 'q', label: 'Q' }, '1,2,3'), null);
eq('a drawn box is written to five decimals', areaText([-88.300001234, 40.0512345678, -88.15, 40.16]), '-88.3,40.05123,-88.15,40.16');
const sumBtn: ToolButton = { type: 'button', label: 'Summarise', action: 'tool', tool: 'zone_summary',
                             args: { radius_km: '{radius}', bbox: '{area}', size: 3, note: 'near {radius}' } };
eq('a button reads the fields its arguments name, once each', buttonFields(sumBtn), ['radius', 'area']);
eq('a wrong field it reads is named with why',
   wrongFields([radius, day, area, sumBtn], { radius: '80', day: 'soon', area: '' }, buttonFields(sumBtn)),
   [{ id: 'radius', label: 'Radius (km)', problem: '80 is above max 50' }]);

if (failed) { console.error(`${failed} check(s) failed`); process.exit(1); }
console.log('all panel checks passed');
