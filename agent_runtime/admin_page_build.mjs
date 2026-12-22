// The page as a change has it, built for a try (architecture stage 349, admin_frontend.build_page).
//
// This text is given to `node --input-type=module -e` in the changed tree's map-ui-prototype/, of
// which only node_modules/ may be writable. It leaves in $PAGE_OUT the files the page has beside it
// (public/), and page.json with the page itself:
//
//   html    index.html, less the two tags that would load the next two
//   script  the whole page in one module, its workers included
//   style   all of its styles
//   hosts   the outside hosts its own source names
//
// The frame the page is shown in has no origin (map-ui-prototype/src/tryFrame.ts). So nothing can be
// loaded from beside the script, and `location` is read from `__page_location`, which the frame sets.
import { readFileSync, readdirSync, rmSync, writeFileSync } from 'node:fs';
import { join, resolve } from 'node:path';
import { pathToFileURL } from 'node:url';
import { build as bundle } from 'esbuild';
import { build, mergeConfig } from 'vite';

const out = process.env.PAGE_OUT;
const AT = '__page_location';

// Vite's own words for what is wrong and where, which is all that is read of a build that failed.
process.on('uncaughtException', (e) => {
  console.error(e.message.replaceAll(`${process.cwd()}/`, ''));
  process.exit(1);
});

// Vite writes a settings file it compiled beside the original, which is read-only here.
const compiled = resolve('node_modules/.page-config.mjs');
await bundle({ entryPoints: ['vite.config.ts'], outfile: compiled, bundle: true, packages: 'external',
  platform: 'node', format: 'esm', logLevel: 'silent' });
const given = (await import(pathToFileURL(compiled))).default;
const settings = await (typeof given === 'function' ? given({ command: 'build', mode: 'production' }) : given);

await build(mergeConfig(settings, {
  configFile: false,
  logLevel: 'silent',
  cacheDir: 'node_modules/.vite',
  define: Object.fromEntries(['', 'window.', 'self.', 'globalThis.', 'document.'].map((of) => [`${of}location`, AT])),
  // Names are kept, so that an error the page reports says which function it was in.
  esbuild: { minifyIdentifiers: false, minifySyntax: true, minifyWhitespace: true, legalComments: 'none' },
  build: {
    outDir: out, emptyOutDir: false, cssCodeSplit: false, assetsInlineLimit: 1e9, sourcemap: false,
    reportCompressedSize: false, chunkSizeWarningLimit: 1e6,
    rollupOptions: { output: {
      inlineDynamicImports: true, entryFileNames: 'page.js',
      assetFileNames: ({ name }) => (/\.css$/.test(name || '') ? 'page.css' : 'assets/[name]-[hash][extname]'),
    } },
  },
}));

const read = (name) => readFileSync(join(out, name), 'utf8');
const files = readdirSync(out, { recursive: true }).map(String);
let script = read('page.js');
for (const name of files.filter((n) => /^assets\/.*\.js$/.test(n))) {
  const worker = JSON.stringify(`const ${AT}=self.location;${read(name)}`);
  script = script.replaceAll(JSON.stringify(`/${name}`),
    () => `URL.createObjectURL(new Blob([${worker}],{type:"text/javascript"}))`);
}

const hosts = new Set();
const sources = readdirSync('src', { recursive: true }).map((n) => join('src', String(n)));
for (const name of ['index.html', ...sources.filter((n) => /\.(tsx?|css|json)$/.test(n) && !/\.check\.ts$/.test(n))]) {
  for (const [, host] of readFileSync(name, 'utf8').matchAll(/https:\/\/((?:\{[^}]*\}|[\w.*-])+)/g)) {
    const plain = host.replace(/^\{[^}]*\}/, '*').toLowerCase();
    if (/^(\*\.)?([a-z0-9-]+\.)+[a-z]{2,}$/.test(plain)) hosts.add(plain);
  }
}

writeFileSync(join(out, 'page.json'), JSON.stringify({
  html: read('index.html').replace(/<(script|link)\b[^>]*"\/page\.(js|css)"[^>]*>(<\/script>)?/g, ''),
  script,
  style: files.includes('page.css') ? read('page.css') : '',
  hosts: [...hosts].sort(),
}));
for (const name of ['index.html', 'page.js', 'page.css']) rmSync(join(out, name), { force: true });
