// npm run check:shell
// The shell must not load a plugin's code unless the plugin is on. Bundles the page the way a
// build does (plugins are dynamic imports, so each is its own chunk) and reads which source
// files are reachable from the entry by STATIC imports alone: that is what every visitor
// downloads, with or without the map. None of the map's libraries or files may be in it.
import { build } from 'esbuild';
import { mkdtempSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';

const FORBIDDEN = [
  /node_modules\/maplibre-gl\//, /node_modules\/@deck\.gl\//, /node_modules\/react-map-gl\//,
  /node_modules\/@turf\//, /node_modules\/@luma\.gl\//,
  /^src\/plugins\/[^/]+\//,                     // a plugin's own files
  /^src\/components\/(AgentMap|LeftPanel|DemoPanel|ExampleEditor|PluginPanel|SkillsSection|RulesSection|ComputeEnvSection|DeclaredPanel)\.tsx$/,
  /^src\/(demos|userExamples|skills|toolSwitches|computeEnv|panels)\.ts$/,
  /^src\/(toDeckLayer|analysis|overpass|mockKb|layerLoad|mapFit|layerHost|agentBrain|palette|routeGeometry)\.ts$/,
];

const out = mkdtempSync(join(tmpdir(), 'shell-imports-'));
try {
  const result = await build({
    entryPoints: ['src/main.tsx'], bundle: true, splitting: true, format: 'esm', outdir: out,
    metafile: true, write: false, logLevel: 'silent', jsx: 'automatic',
    loader: { '.css': 'empty', '.svg': 'dataurl', '.png': 'dataurl' },
    define: { 'import.meta.env': '{}' },
    plugins: [{
      name: 'vite-queries',
      setup(b) {
        // Vite's `?worker&url` and `?url` imports: a string, as far as the import graph goes.
        b.onResolve({ filter: /\?/ }, (a) => ({ path: a.path, namespace: 'vite-query' }));
        b.onLoad({ filter: /.*/, namespace: 'vite-query' }, () => ({ contents: 'export default ""', loader: 'js' }));
      },
    }],
  });
  const outputs = result.metafile.outputs;
  const entry = Object.keys(outputs).find((k) => outputs[k].entryPoint === 'src/main.tsx');
  if (!entry) throw new Error('no entry chunk for src/main.tsx');
  // Every chunk the entry reaches by static import. A dynamic import is a plugin being loaded.
  const seen = new Set();
  const walk = (k) => {
    if (seen.has(k)) return;
    seen.add(k);
    for (const imp of outputs[k].imports) if (imp.kind === 'import-statement' && outputs[imp.path]) walk(imp.path);
  };
  walk(entry);
  const dynamic = outputs[entry].imports.filter((i) => i.kind === 'dynamic-import').length;
  const inputs = new Set();
  for (const k of seen) for (const i of Object.keys(outputs[k].inputs)) inputs.add(i);
  // A shared chunk can hold files the entry never runs; what matters is that none is a plugin's.
  const bad = [...inputs].filter((i) => FORBIDDEN.some((re) => re.test(i)) && i !== 'src/plugins/index.ts');
  const bytes = [...seen].reduce((n, k) => n + outputs[k].bytes, 0);
  const all = Object.values(outputs).reduce((n, o) => n + o.bytes, 0);
  console.log(`shell: ${inputs.size} files, ${(bytes / 1e6).toFixed(2)} MB unminified of ${(all / 1e6).toFixed(2)} MB; `
    + `${dynamic} plugin chunk(s) loaded on demand`);
  if (dynamic < 1) { console.error('FAIL no plugin is loaded on demand: the plugins are in the shell'); process.exit(1); }
  if (bad.length) {
    console.error(`FAIL the shell statically imports ${bad.length} file(s) that belong to a plugin:`);
    for (const b of bad.slice(0, 25)) console.error(`  ${b}`);
    process.exit(1);
  }
  console.log('ok   the shell loads no plugin code by itself');
} finally {
  rmSync(out, { recursive: true, force: true });
}
