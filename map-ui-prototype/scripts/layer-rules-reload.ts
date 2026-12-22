// A user's layer rules in the real page, before and after a reload (architecture stage 282).
//   npm run browser:layerrules                (npm runs it from the package root)
//   npm run browser:layerrules -- --no-build  reuse dist-layerrules/ as it is
//
// Stage 220 made a user's layer management a plugin: an installed plugin's `layer_rules` group,
// colour, fade or hide layers as they arrive. The plan's criterion is that this "groups new
// layers as they arrive and survives a reload", and the reload had been checked once, by a
// script that was not kept. This one is kept. It builds the page, serves it beside a small fake
// of the agent API, and drives headless Chromium:
//
//   1. one turn delivers three layers (Schools, then Parks, both from overpass_search, then a
//      buffer from buffer_layer), and the installed plugin `tidy-map` carries two rules;
//   2. the layer panel must show Schools and Parks in the group OpenStreetMap with Schools
//      hidden, and the buffer in orange at 30% fill opacity;
//   3. the page is reloaded, comes back to the conversation by itself (stage 361), and the panel
//      must show the same.
import type { Page } from 'playwright-core';
import { drivePage, eq } from './servedPage';

const RULES = [
  { when: { tool: 'overpass_search' }, group: 'OpenStreetMap', hide_older: true },
  { when: { label: 'buffer' }, color: [234, 88, 12, 255], opacity: 0.3 },
];
const point = (lon: number, lat: number, name: string) =>
  ({ type: 'Feature', geometry: { type: 'Point', coordinates: [lon, lat] }, properties: { name } });
const square = (lon: number, lat: number, d: number) => ({ type: 'Feature', properties: { name: 'buffer' },
  geometry: { type: 'Polygon', coordinates: [[[lon - d, lat - d], [lon + d, lat - d], [lon + d, lat + d], [lon - d, lat + d], [lon - d, lat - d]]] } });
const FILES: Record<string, unknown> = {
  file_00000000aa01: { type: 'FeatureCollection', features: [point(-88.24, 40.11, 'Leal'), point(-88.21, 40.10, 'Yankee Ridge')] },
  file_00000000aa02: { type: 'FeatureCollection', features: [point(-88.22, 40.10, 'Meadowbrook'), point(-88.20, 40.12, 'Crystal Lake'), point(-88.23, 40.09, 'Blair')] },
  file_00000000aa03: { type: 'FeatureCollection', features: [square(-88.24, 40.11, 0.01), square(-88.21, 40.10, 0.01)] },
};
const layer = (n: number, label: string, tool: string, source: string, render: string) => ({
  kind: 'map_layer', id: `layer_${n}`, source, label, tool, render,
  url: `/agent/files/file_00000000aa0${n}/download`, count: (FILES[`file_00000000aa0${n}`] as any).features.length,
});
const ANSWER = 'Schools and parks in Urbana are on the map, with a 1 km buffer around each school.';
const sse = (event: string, data: unknown) => `event: ${event}\ndata: ${JSON.stringify(data)}\n\n`;
const TURN = [
  sse('status', { status: 'Started' }),
  sse('map_layer', layer(1, 'Schools', 'overpass_search', 'overpass', 'points')),
  sse('map_layer', layer(2, 'Parks', 'overpass_search', 'overpass', 'points')),
  sse('map_layer', layer(3, 'School buffer 1 km', 'buffer_layer', 'analysis', 'shapes')),
  sse('answer', { type: 'completed', final_answer: ANSWER }),
  sse('answer', { type: 'result', answer: ANSWER, detail: { answer: ANSWER } }),
  sse('result', { answer: ANSWER, memoryId: 'mem-layerrules', threadId: 'thread-layerrules' }),
];

const asked: string[] = [];

/** The layer panel as rows: a group header, or a layer with its visibility, group membership,
 *  dot colour, and fill opacity (read by opening the row, as a user would). */
async function panel(p: Page) {
  await p.waitForFunction(() => document.querySelectorAll('.lp-layers .lname').length >= 3, null, { timeout: 30_000 });
  const rows = await p.$$eval('.lp-layers > ul > li, .lp-layers ul > li', (lis) => lis
    .filter((li) => li.closest('.lp-legend') === null)
    .map((li) => li.classList.contains('lp-group')
      ? { group: li.querySelector('.gname')?.textContent, shown: !li.classList.contains('off'),
          n: Number(li.querySelector('.cnt')?.textContent) }
      : { layer: li.querySelector('.lname')?.textContent, shown: !li.classList.contains('off'),
          grouped: li.classList.contains('grouped'),
          dot: (li.querySelector('.dot') as HTMLElement | null)?.style.background || '' }));
  await p.click('.lp-layers .lname:text-is("School buffer 1 km")');
  const opacity = await p.inputValue('input[aria-label="School buffer 1 km opacity"]');
  await p.click('.lp-layers .lname:text-is("School buffer 1 km")');   // close it again
  return { rows, bufferOpacity: Number(opacity) };
}

const WANT = {
  rows: [
    { group: 'OpenStreetMap', shown: true, n: 2 },
    // An OSM layer keeps its source's dot (SOURCE_COLORS.overpass, #1aa37a); only the rule's colour changes one.
    { layer: 'Schools', shown: false, grouped: true, dot: 'rgb(26, 163, 122)' },
    { layer: 'Parks', shown: true, grouped: true, dot: 'rgb(26, 163, 122)' },
    { layer: 'School buffer 1 km', shown: true, grouped: false, dot: 'rgb(234, 88, 12)' },
  ],
  bufferOpacity: 0.3,
};

await drivePage('layerrules', ({ req, res, url, json }) => {
  const path = url.pathname;
  asked.push(`${req.method} ${path}`);
  if (path === '/agent/skills') {
    json({ mine: [], installed: [{ kind: 'plugin', id: 'skill_tidy', name: 'tidy-map', installed: true, on: true,
                                   version: 1, layerRules: RULES }] });
    return true;
  }
  const file = /^\/agent\/files\/(file_[0-9a-f]+)\/download$/.exec(path);
  if (file && FILES[file[1]]) { res.writeHead(200, { 'content-type': 'application/geo+json' }); res.end(JSON.stringify(FILES[file[1]])); return true; }
  if (path !== '/agent/chat/stream' || req.method !== 'POST') return false;
  req.resume();
  res.writeHead(200, { 'content-type': 'text/event-stream', 'cache-control': 'no-cache' });
  // The rules are fetched as the turn is sent, not awaited (turn.ts); a short pause before the
  // first layer is what a real turn has many times over.
  let i = 0;
  const next = () => { if (i < TURN.length) { res.write(TURN[i++]); setTimeout(next, 60); } else res.end(); };
  setTimeout(next, 300);
  return true;
}, async (page) => {
  const box = page.locator('textarea').first();
  await box.fill('Show schools and parks in Urbana, and a 1 km buffer around the schools');
  await box.press('Enter');
  await page.getByText(ANSWER).first().waitFor({ timeout: 30_000 });
  const live = await panel(page);
  eq('as the layers arrive: grouped, the older OSM layer hidden, the buffer orange', live.rows, WANT.rows);
  eq('as the layers arrive: the buffer at 30% fill opacity', live.bufferOpacity, WANT.bufferOpacity);
  const trace = await page.locator('text=/your layer rules:/').count();
  eq('the trace says what the rules did (group, hide, colour, opacity)', trace >= 4, true);

  // The conversation is saved when the turn ends; give the save a moment before leaving.
  await page.waitForTimeout(800);
  await page.reload({ waitUntil: 'domcontentloaded' });
  await page.getByText(ANSWER).first().waitFor({ timeout: 30_000 });
  const back = await panel(page);
  eq('after a reload: the same groups, visibility and colours', back.rows, WANT.rows);
  eq('after a reload: the buffer still at 30%', back.bufferOpacity, WANT.bufferOpacity);
  const restoredFetches = asked.filter((a) => a.startsWith('GET /agent/files/')).length;
  eq('each layer was fetched again from its url, not kept inline (3 live + 3 restored)', restoredFetches, 6);
}, 'the layer rules hold as layers arrive and after a reload');
