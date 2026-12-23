// What the kept browser checks share (`npm run browser:*`): the built page, served beside a small fake of the agent
// API, in headless Chromium. They are not named check:*, because the admin gate runs every check:* script in a
// container with no browser (stage 214).
//
// `--no-build` uses the page as it was built before. Chromium is Playwright's own (PLAYWRIGHT_BROWSERS_PATH), or
// BROWSER_CHROME=<path>.
import { spawnSync } from 'node:child_process';
import { existsSync, readFileSync, statSync } from 'node:fs';
import { createServer, type IncomingMessage, type ServerResponse } from 'node:http';
import type { AddressInfo } from 'node:net';
import { dirname, extname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { chromium, type Page } from 'playwright-core';

const UI = resolve(dirname(fileURLToPath(import.meta.url)), '..', '..');
export const ROOT = existsSync(join(UI, 'package.json')) ? UI : process.cwd();
const STATIC: Record<string, string> = { '.html': 'text/html', '.js': 'text/javascript', '.css': 'text/css',
  '.png': 'image/png', '.svg': 'image/svg+xml', '.json': 'application/json', '.woff2': 'font/woff2' };

const WHITE = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR42mP4//8/AAX+Av4N70a4AAAAAElFTkSuQmCC', 'base64');

let failed = 0;
export const eq = (name: string, got: unknown, want: unknown) => {
  const ok = JSON.stringify(got) === JSON.stringify(want);
  if (!ok) { failed += 1; console.error(`✗ ${name}\n   got  ${JSON.stringify(got)}\n   want ${JSON.stringify(want)}`); }
  else console.log(`✓ ${name}`);
};

export type Ask = { req: IncomingMessage; res: ServerResponse; url: URL; json: (body: unknown) => void };

/** Build the page into dist-`name`, serve it with `agent` answering what is under /agent/ (true when it did; anything
 *  else there is a 404, which the page treats as "no such feature"), run `drive`, and end the process. */
export async function drivePage(name: string, agent: (a: Ask) => boolean, drive: (page: Page) => Promise<void>, well: string) {
  const dist = join(ROOT, `dist-${name}`);
  if (!process.argv.includes('--no-build') || !existsSync(join(dist, 'index.html'))) {
    const t = Date.now();
    const b = spawnSync('npx', ['vite', 'build', '--outDir', `dist-${name}`, '--emptyOutDir', '--logLevel', 'error'],
                        { cwd: ROOT, stdio: 'inherit' });
    if (b.status !== 0) process.exit(b.status ?? 1);
    console.log(`build ${((Date.now() - t) / 1000).toFixed(1)} s`);
  }
  const server = createServer((req, res) => {
    const url = new URL(req.url || '/', 'http://x');
    if (url.pathname.startsWith('/agent/')) {
      const json = (body: unknown) => { res.writeHead(200, { 'content-type': 'application/json' }); res.end(JSON.stringify(body)); };
      if (agent({ req, res, url, json })) return;
      res.writeHead(404, { 'content-type': 'application/json' }); res.end('{"error":"not in this check"}'); return;
    }
    const f = join(dist, url.pathname === '/' ? 'index.html' : url.pathname);
    if (!f.startsWith(dist) || !existsSync(f) || statSync(f).isDirectory()) { res.writeHead(404); res.end(); return; }
    res.writeHead(200, { 'content-type': STATIC[extname(f)] || 'application/octet-stream' });
    res.end(readFileSync(f));
  });
  await new Promise<void>((r) => server.listen(0, '127.0.0.1', r));

  const browser = await chromium.launch({
    headless: true,
    ...(process.env.BROWSER_CHROME ? { executablePath: process.env.BROWSER_CHROME } : {}),
    args: ['--enable-unsafe-swiftshader', '--ignore-gpu-blocklist', '--no-sandbox'],
  });
  const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 1 });
  // Nothing outside is asked. The basemap's tiles are white, so that what is drawn over them has a known colour.
  await ctx.route((url) => url.hostname !== '127.0.0.1', (route) => route.fulfill({ contentType: 'image/png', body: WHITE }));
  const page = await ctx.newPage();
  const errors: string[] = [];
  page.on('pageerror', (e) => errors.push(String(e.message).slice(0, 300)));
  const t0 = Date.now();
  try {
    await page.goto(`http://127.0.0.1:${(server.address() as AddressInfo).port}`, { waitUntil: 'domcontentloaded' });
    await page.locator('textarea').first().waitFor({ timeout: 30_000 });
    await drive(page);
  } catch (e: any) {
    failed += 1;
    console.error(`✗ ${e.message.split('\n')[0]}`);
    await page.screenshot({ path: join(ROOT, 'node_modules', '.cache', `${name}-failure.png`) }).catch(() => {});
    console.error(`  screenshot: node_modules/.cache/${name}-failure.png`);
  } finally {
    await browser.close();
    server.closeAllConnections();
    server.close();
  }
  eq('no page errors', errors, []);
  console.log(`${((Date.now() - t0) / 1000).toFixed(1)} s in the browser`);
  if (failed) { console.error(`${failed} check(s) failed`); process.exit(1); }
  console.log(well);
}
