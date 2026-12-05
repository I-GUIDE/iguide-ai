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
//
// Not named check:*: the admin gate runs every check:* script in a container with no browser
// (stage 214).
//
// Chromium: Playwright's own (PLAYWRIGHT_BROWSERS_PATH), or PANELS_CHROME=<path>.
import { spawnSync } from 'node:child_process';
import { existsSync, readFileSync, statSync } from 'node:fs';
import { createServer } from 'node:http';
import type { AddressInfo } from 'node:net';
import { dirname, extname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { chromium } from 'playwright-core';

const UI = resolve(dirname(fileURLToPath(import.meta.url)), '..', '..');
const ROOT = existsSync(join(UI, 'package.json')) ? UI : process.cwd();
const DIST = join(ROOT, 'dist-panels');
const PLUGINS = readFileSync(join(ROOT, 'scripts', 'fixtures', 'panel-plugins.json'), 'utf8');
const noBuild = process.argv.includes('--no-build');

if (!noBuild || !existsSync(join(DIST, 'index.html'))) {
  const t = Date.now();
  const b = spawnSync('npx', ['vite', 'build', '--outDir', 'dist-panels', '--emptyOutDir', '--logLevel', 'error'],
                      { cwd: ROOT, stdio: 'inherit' });
  if (b.status !== 0) process.exit(b.status ?? 1);
  console.log(`build ${((Date.now() - t) / 1000).toFixed(1)} s`);
}

const asked: string[] = [];
const STATIC: Record<string, string> = { '.html': 'text/html', '.js': 'text/javascript', '.css': 'text/css',
  '.png': 'image/png', '.svg': 'image/svg+xml', '.json': 'application/json', '.woff2': 'font/woff2' };
const server = createServer((req, res) => {
  const path = new URL(req.url || '/', 'http://x').pathname;
  if (path.startsWith('/agent/')) {
    asked.push(`${req.method} ${path}`);
    if (path === '/agent/plugins') { res.writeHead(200, { 'content-type': 'application/json' }); res.end(PLUGINS); return; }
    res.writeHead(404, { 'content-type': 'application/json' }); res.end('{"error":"not in this check"}'); return;
  }
  const f = join(DIST, path === '/' ? 'index.html' : path);
  if (!f.startsWith(DIST) || !existsSync(f) || statSync(f).isDirectory()) { res.writeHead(404); res.end(); return; }
  res.writeHead(200, { 'content-type': STATIC[extname(f)] || 'application/octet-stream' });
  res.end(readFileSync(f));
});
await new Promise<void>((r) => server.listen(0, '127.0.0.1', r));
const base = `http://127.0.0.1:${(server.address() as AddressInfo).port}`;

const browser = await chromium.launch({
  headless: true,
  ...(process.env.PANELS_CHROME ? { executablePath: process.env.PANELS_CHROME } : {}),
  args: ['--enable-unsafe-swiftshader', '--ignore-gpu-blocklist', '--no-sandbox'],
});
const page = await (await browser.newContext({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 1 })).newPage();
const errors: string[] = [];
page.on('pageerror', (e) => errors.push(String(e.message).slice(0, 300)));

let failed = 0;
const eq = (name: string, got: unknown, want: unknown) => {
  const ok = JSON.stringify(got) === JSON.stringify(want);
  if (!ok) { failed += 1; console.error(`✗ ${name}\n   got  ${JSON.stringify(got)}\n   want ${JSON.stringify(want)}`); }
  else console.log(`✓ ${name}`);
};
const composer = page.locator('textarea').first();
const opsState = () => page.$$eval('.rspanel .rsbtn', (bs) => bs.map((b) => `${b.textContent}:${(b as HTMLButtonElement).disabled ? 'off' : 'on'}`));
const openButton = (id: string) => page.locator('.plugin-row', { has: page.locator(`code.plugin-id:text-is("${id}")`) }).locator('.plugin-open');

const t0 = Date.now();
try {
  await page.goto(base, { waitUntil: 'domcontentloaded' });
  await composer.waitFor({ timeout: 30_000 });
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
} catch (e: any) {
  failed += 1;
  console.error(`✗ ${e.message.split('\n')[0]}`);
  await page.screenshot({ path: join(ROOT, 'node_modules', '.cache', 'panels-failure.png') }).catch(() => {});
  console.error('  screenshot: node_modules/.cache/panels-failure.png');
} finally {
  await browser.close();
  server.close();
}
eq('no page errors', errors, []);
console.log(`${((Date.now() - t0) / 1000).toFixed(1)} s in the browser`);
if (failed) { console.error(`${failed} check(s) failed`); process.exit(1); }
console.log('the rs-embed and terrain panels behave as stage 118 recorded');
