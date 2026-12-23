// What the map really draws, in the real page (architecture stage 402).
//   npm run browser:map                (npm runs it from the package root)
//   npm run browser:map -- --no-build  reuse dist-map/ as it is
//
// The layer list and the event stream have both said "delivered" while the map showed nothing: a map that was made in
// a hidden box kept a canvas of the wrong size, and a picture that arrived after the map had settled was never
// painted. So this looks at the pixels of the map's own canvas, at places whose colour is known:
//
//   1. a layer of areas is shaded by value, a picture lies where its bounds say, and nothing else is drawn;
//   2. what the agent hides goes and nothing else does; shown again, it is back;
//   3. the same after the map was closed and opened, after the window changed its size, and after a reload, where a
//      conversation with only a picture is brought into view as well;
//   4. each file is in Downloads once, under its own name.
import type { Page } from 'playwright-core';
import { drivePage, eq } from './servedPage';

type LonLat = [number, number];
const square = (lon: number, lat: number, n: number) => ({ type: 'Feature', properties: { n }, geometry: { type: 'Polygon',
  coordinates: [[[lon - 0.01, lat - 0.01], [lon + 0.01, lat - 0.01], [lon + 0.01, lat + 0.01], [lon - 0.01, lat + 0.01], [lon - 0.01, lat - 0.01]]] } });
const LOW: LonLat = [-88.26, 40.10], HIGH: LonLat = [-88.22, 40.10], PICTURE: LonLat = [-88.18, 40.10], NOTHING: LonLat = [-88.24, 40.10];
const AREAS = { type: 'FeatureCollection', features: [square(...LOW, 0), square(...HIGH, 100)] };
/** One pixel of pure green, drawn over its bounds. */
const GREEN = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M/wHwAEBgIApD5fRAAAAABJRU5ErkJggg==', 'base64');

const file = (id: string, filename: string) => ({ file_id: id, filename, download_url: `/agent/files/${id}/download` });
const AREAS_FILE = file('file_00000000bb01', 'income_by_tract.geojson');
const LAYERS = [
  { kind: 'map_layer', id: 'areas', source: 'analysis', label: 'Income by tract', tool: 'add_map_layer', render: 'choropleth',
    style_by: 'n', count: 2, url: AREAS_FILE.download_url },
  { kind: 'map_layer', id: 'picture', source: 'analysis', label: 'Elevation', tool: 'add_raster_layer', render: 'raster',
    opacity: 1, bounds: [PICTURE[0] - 0.01, PICTURE[1] - 0.01, PICTURE[0] + 0.01, PICTURE[1] + 0.01],
    url: '/agent/files/file_00000000bb02/download' },
];

const sse = (event: string, data: unknown) => `event: ${event}\ndata: ${JSON.stringify(data)}\n\n`;
const ends = (answer: string, more = {}) => [sse('answer', { type: 'completed', final_answer: answer }),
  sse('result', { answer, memoryId: 'mem-map', threadId: 'thread-map', ...more })];

/** The colour at a place, by what it can be here, from the canvas that the user sees. */
async function drawnAt(page: Page, places: LonLat[]) {
  const colours: number[][] = await page.evaluate((at) => {
    const map = (window as any).__map, canvas: HTMLCanvasElement = map.getCanvas();
    const copy = document.createElement('canvas');
    copy.width = canvas.width; copy.height = canvas.height;
    const g = copy.getContext('2d')!;
    g.drawImage(canvas, 0, 0);
    const box = canvas.getBoundingClientRect(), scale = canvas.width / box.width;
    return at.map((lonLat) => {
      const p = map.project(lonLat);
      const inside = p.x > 0 && p.y > 0 && p.x < box.width && p.y < box.height;
      return inside ? [...g.getImageData(Math.round(p.x * scale), Math.round(p.y * scale), 1, 1).data] : [];
    });
  }, places);
  return colours.map(([r, g, b, a]) => (r === undefined ? 'outside' : a === 0 || r > 240 && g > 240 && b > 240 ? 'nothing'
    : g > 200 && r < 90 && b < 90 ? 'picture' : r > g + 60 && g < 130 ? 'high' : r >= g && g > b ? 'low' : `${r},${g},${b}`));
}
/** Looked at while the map stands still, until it is as wanted, for at most six seconds. */
async function shows(page: Page, name: string, want: string[]) {
  let got: string[] = [];
  for (let i = 0; i < 60 && JSON.stringify(got) !== JSON.stringify(want); i += 1) {
    if (i) await page.waitForTimeout(100);
    got = await page.evaluate(() => (window as any).__map?.isMoving() === false) ? await drawnAt(page, [LOW, HIGH, PICTURE, NOTHING]) : [];
  }
  eq(name, got, want);
}
const listed = (page: Page) => page.$$eval('.lp-layers .lname', (names) => names.map((n) => `${n.textContent}${n.closest('li')!.classList.contains('off') ? ' (hidden)' : ''}`));
const ask = async (page: Page, text: string, answer: string) => {
  await page.locator('textarea').first().fill(text);
  await page.keyboard.press('Enter');
  await page.getByText(answer).first().waitFor();
  await page.getByRole('button', { name: 'Send', exact: true }).waitFor();
};
const ALL = ['low', 'high', 'picture', 'nothing'];

await drivePage('map', ({ req, res, url }) => {
  if (url.pathname === AREAS_FILE.download_url) { res.writeHead(200, { 'content-type': 'application/geo+json' }); res.end(JSON.stringify(AREAS)); return true; }
  // The picture comes late, when the map has settled, as a large one does.
  if (url.pathname === LAYERS[1].url) { setTimeout(() => { res.writeHead(200, { 'content-type': 'image/png' }); res.end(GREEN); }, 1800); return true; }
  if (url.pathname !== '/agent/chat/stream') return false;
  let body = '';
  req.on('data', (c) => { body += c; });
  req.on('end', () => {
    const { user_input, mapState } = JSON.parse(body);
    const asks = String(user_input);
    const id = (mapState?.layers ?? mapState ?? []).find((l: any) => l.label === 'Income by tract')?.id;
    const events = asks.startsWith('Only') ? [sse('map_layer', LAYERS[1]), ...ends('Here is the elevation.')] : asks.startsWith('Map')
      ? [...LAYERS.map((l) => sse('map_layer', l)), ...ends('Both are on the map.', { artifacts: { output: AREAS_FILE }, tool_results: [{ again: AREAS_FILE }] })]
      : [sse('map_action', { kind: 'map_action', action: asks.startsWith('Hide') ? 'hide' : 'show', ids: [id] }), ...ends(`${asks}: done.`)];
    res.writeHead(200, { 'content-type': 'text/event-stream', 'cache-control': 'no-cache' });
    res.end(events.join(''));
  });
  return true;
}, async (page) => {
  await ask(page, 'Map income and elevation', 'Both are on the map.');
  await shows(page, 'the areas are shaded by value, and the picture lies in its bounds', ALL);
  eq('two layers are listed', (await listed(page)).sort(), ['Elevation', 'Income by tract']);
  eq('the file is in Downloads once, under its name', await page.locator('.dl-name').allTextContents(), [AREAS_FILE.filename]);

  await ask(page, 'Hide the income', 'Hide the income: done.');
  await shows(page, 'what the agent hides goes, and nothing else does', ['nothing', 'nothing', 'picture', 'nothing']);
  eq('and the list says so', (await listed(page)).sort(), ['Elevation', 'Income by tract (hidden)']);
  await ask(page, 'Show the income', 'Show the income: done.');
  await shows(page, 'shown again, it is back', ALL);

  const button = page.getByRole('button', { name: 'Map', exact: true });
  await button.click();
  await page.locator('.maplibregl-canvas').waitFor({ state: 'hidden' });
  await button.click();
  await shows(page, 'after the map was closed and opened', ALL);
  await page.setViewportSize({ width: 1180, height: 760 });
  await shows(page, 'after the window changed its size', ALL);

  await page.waitForTimeout(800);       // the conversation is saved when the turn has ended
  await page.reload({ waitUntil: 'domcontentloaded' });
  await page.getByText('Show the income: done.').first().waitFor();
  await shows(page, 'after a reload, the late picture too', ALL);

  await page.getByRole('button', { name: 'New conversation' }).click();
  await ask(page, 'Only the elevation', 'Here is the elevation.');
  await page.waitForTimeout(800);
  await page.reload({ waitUntil: 'domcontentloaded' });
  await page.getByText('Here is the elevation.').first().waitFor();
  await shows(page, 'a conversation that has only a picture comes back to where it lies', ['outside', 'outside', 'picture', 'outside']);
}, 'the map draws what it was given');
