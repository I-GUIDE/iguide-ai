// The two built-in panels in the real page: rs-embed's widget and terrain's declared elements
// (architecture stage 283).
//   npm run browser:panels                (npm runs it from the package root)
//   npm run browser:panels -- --no-build  reuse dist-panels/ as it is
//
// Stage 118 moved rs-embed's operations panel behind a declaration in its plugin's manifest, and
// the plan's criterion is that its "behaviour [is] unchanged". That was checked once, by hand in a
// browser. This keeps the same walk, against the page's own build and a fake agent API whose
// plugin list is `fixtures/panel-plugins.json`: the two rows of GET /agent/plugins that carry a
// panel the page draws above the composer. `rag_pipeline/tests/test_panel_browser_fixture.py`
// holds each of those panels equal to its manifest, so the walk runs the panels that ship.
//
//   1. Tools lists rs_embed and terrain as the built-ins with a panel to open;
//   2. rs-embed's opens the map, shows its two steps and four operations, all disabled;
//   3. a region right-dragged on the map marks the first step done and enables them, and Embed
//      stages its question in the composer without sending it;
//   4. opening terrain's closes rs-embed's; its button waits for a place, and with
//      "Urbana, Illinois" and Slope it stages the manifest's template, filled in;
//   5. nothing was sent and the page raised no error.
import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { drivePage, eq, ROOT } from './servedPage';

const PLUGINS = readFileSync(join(ROOT, 'scripts', 'fixtures', 'panel-plugins.json'), 'utf8');
const asked: string[] = [];

await drivePage('panels', ({ req, url, json }) => {
  asked.push(`${req.method} ${url.pathname}`);
  if (url.pathname !== '/agent/plugins') return false;
  json(JSON.parse(PLUGINS));
  return true;
}, async (page) => {
  const composer = page.locator('textarea').first();
  const opsState = () => page.$$eval('.rspanel .rsbtn', (bs) => bs.map((b) => `${b.textContent}:${(b as HTMLButtonElement).disabled ? 'off' : 'on'}`));
  const openButton = (id: string) => page.locator('.plugin-row', { has: page.locator(`code.plugin-id:text-is("${id}")`) }).locator('.plugin-open');

  await page.getByRole('tab', { name: 'Tools', exact: true }).click();
  await page.locator('.plugin-row').first().waitFor({ timeout: 30_000 });
  const withPanel = await page.$$eval('.plugin-row', (rows) => rows
    .filter((r) => r.querySelector('.plugin-open')).map((r) => r.querySelector('.plugin-id')?.textContent));
  eq('Tools lists rs_embed and terrain as the built-ins with a panel', withPanel, ['rs_embed', 'terrain']);

  await openButton('rs_embed').click();
  await page.locator('.rspanel').waitFor({ timeout: 10_000 });
  await page.locator('.mapwrap canvas').first().waitFor({ timeout: 30_000 });
  eq('rs-embed opens the map', await page.locator('.mapwrap').count() > 0, true);
  eq('rs-embed: two steps, the first asking for a region', await page.$$eval('.rspanel .rssteps li',
    (ls) => ls.map((l) => `${l.className || '-'}:${(l.textContent || '').startsWith('Right-click') || l.textContent === 'Pick an operation'}`)),
    ['-:true', 'muted:true']);
  eq('rs-embed: four operations, disabled before a region', await opsState(),
    ['Embed:off', 'Segment:off', 'Change:off', 'Predict:off']);

  // Draw a region the way the step says: right-drag on the map.
  await page.waitForFunction(() => !!(window as any).__map, null, { timeout: 30_000 });
  const box = (await page.locator('.mapwrap canvas').first().boundingBox())!;
  const [x, y] = [box.x + box.width / 2 - 80, box.y + box.height / 2 - 60];
  await page.mouse.move(x, y);
  await page.mouse.down({ button: 'right' });
  for (let i = 1; i <= 10; i++) await page.mouse.move(x + 16 * i, y + 12 * i);
  await page.mouse.up({ button: 'right' });
  await page.locator('.rspanel .rssteps li.done').waitFor({ timeout: 10_000 });
  eq('a right-drag on the map marks the region step done and enables the operations', await opsState(),
    ['Embed:on', 'Segment:on', 'Change:on', 'Predict:on']);
  await page.locator('.rspanel .rsbtn', { hasText: 'Embed' }).click();
  eq('Embed stages its question in the composer, with the default model',
    /^Embed this drawn region with the gse model for .+ and put the embedding on the map\.$/.test(await composer.inputValue()), true);
  eq('Embed is pressed and its settings open', [await page.locator('.rspanel .rsbtn.on').textContent(),
    await page.locator('.rspanel .rsopts').count()], ['Embed', 1]);

  await page.getByRole('tab', { name: 'Tools', exact: true }).click().catch(() => {});
  await openButton('terrain').click();
  const put = page.getByRole('button', { name: 'Put it on the map', exact: true });
  await put.waitFor({ timeout: 10_000 });
  eq('opening terrain closes rs-embed', await page.locator('.rspanel').count(), 0);
  eq('terrain\'s button waits for a place', await put.isDisabled(), true);
  await page.getByLabel('Place', { exact: true }).fill('Urbana, Illinois');
  await page.getByLabel('Show', { exact: true }).selectOption('slope').catch(async () => {
    await page.getByRole('radio', { name: 'Slope' }).check();
  });
  await put.click();
  eq('terrain stages its template, filled in', await composer.inputValue(),
    'Show the slope of the terrain around Urbana, Illinois on the map.');
  eq('nothing was sent', asked.filter((a) => a.includes('/chat')), []);

  await composer.press('Enter');                  // there is no agent here, so the message only stays
  await page.getByText('Request failed').waitFor({ timeout: 10_000 });
  await page.getByRole('button', { name: 'Edit this message' }).click();
  await page.locator('.edit-banner').waitFor({ timeout: 10_000 });
  await put.click();
  eq('a question that a panel puts in the box is a new one, not the message being edited',
    [await page.locator('.edit-banner').count(), await composer.inputValue()],
    [0, 'Show the slope of the terrain around Urbana, Illinois on the map.']);
}, 'the rs-embed and terrain panels behave as stage 118 recorded');
