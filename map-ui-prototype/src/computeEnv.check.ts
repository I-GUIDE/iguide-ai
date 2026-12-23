// Keys (stage 294) and packages (stage 295) in the compute environment, as the client sends them and the panel names them.
// Run: npm run check:computeenv
import { addKey, buildPending, buildWords, keyTarget, nothingToChoose, parsePackages, rebuildPackages, removeKey, saveComputeEnv } from './computeEnv';

let failed = 0;
const eq = (name: string, got: unknown, want: unknown) => {
  const ok = JSON.stringify(got) === JSON.stringify(want);
  if (!ok) { failed += 1; console.error(`✗ ${name}\n   got  ${JSON.stringify(got)}\n   want ${JSON.stringify(want)}`); }
  else console.log(`✓ ${name}`);
};

eq('a header key is named by its header and prefix, never its value',
  keyTarget({ host: 'tok.example.org', header: 'Authorization', prefix: 'Bearer' }), 'Authorization: Bearer …');
eq('a header with no prefix', keyTarget({ host: 'pc.example.org', header: 'X-Api-Key', prefix: '' }), 'X-Api-Key: …');
eq('a query key is named by its parameter', keyTarget({ host: 'api.census.gov', param: 'key' }), 'query parameter ?key=…');

eq('packages: one per line, commas or spaces, duplicates dropped',
  parsePackages('rasterstats\n xarray>=2024.1, rasterstats\n\n  pysal'), ['rasterstats', 'xarray>=2024.1', 'pysal']);
eq('an empty box is no packages', parsePackages('  \n '), []);
eq('a ready cache says its size', buildWords({ state: 'ready', sizeMb: 12.5 }), 'Built (12.5 MB): every code run has these.');
eq('an unsupported backend says why', buildWords({ state: 'unsupported', reason: 'no docker' }), 'Not available here: no docker.');
eq('the panel asks again only while a build is pending',
  (['building', 'due', 'stale', 'ready', 'failed', 'none'] as const).map((state) => buildPending({ state })),
  [true, true, true, false, false, false]);

const no = { state: 'unsupported' as const }, none = { state: 'none' as const };
eq('nothing to set where code has no network, a level or packages of your own where it has one, or where packages are built',
  [nothingToChoose({ ceiling: 'off', canEdit: true, build: no }), nothingToChoose({ ceiling: 'off', canEdit: false, build: none }),
   nothingToChoose({ ceiling: 'off', canEdit: true, build: none }), nothingToChoose({ ceiling: 'packages', canEdit: true, build: no }),
   nothingToChoose({ ceiling: 'geodata', canEdit: false, build: none })],
  [true, true, false, false, false]);

const sent: { url: string; method?: string; body?: unknown }[] = [];
(globalThis as any).fetch = async (url: string, init: RequestInit = {}) => {
  sent.push({ url: String(url), method: init.method, body: init.body ? JSON.parse(String(init.body)) : undefined });
  return new Response(JSON.stringify({ keys: [] }), { status: 200, headers: { 'Content-Type': 'application/json' } });
};
const cfg = { endpoint: 'http://agent.example/agent/chat/stream', apiKey: '' } as any;

(async () => {
  await addKey(cfg, { host: 'api.census.gov', value: 'K-1', param: 'key', header: 'X-Api-Key' });
  eq('a query key is posted with its parameter only', [sent[0].method, sent[0].url.endsWith('/agent/compute-env/keys'), sent[0].body],
    ['POST', true, { host: 'api.census.gov', value: 'K-1', param: 'key' }]);
  await addKey(cfg, { host: 'tok.example.org', value: 'K-2' });
  eq('a header key defaults to Authorization with no prefix', sent[1].body,
    { host: 'tok.example.org', value: 'K-2', header: 'Authorization', prefix: '' });
  await removeKey(cfg, 'api.census.gov');
  eq('removing names the host in the path', [sent[2].method, sent[2].url.endsWith('/agent/compute-env/keys/api.census.gov'), sent[2].body],
    ['DELETE', true, undefined]);
  await saveComputeEnv(cfg, { getOnly: true });
  eq('GET only is a setting of the environment', [sent[3].method, sent[3].body], ['PUT', { getOnly: true }]);
  await saveComputeEnv(cfg, { packages: ['rasterstats'], setup: 'echo hi' });
  eq('packages and the script are saved with the environment', [sent[4].method, sent[4].body],
    ['PUT', { packages: ['rasterstats'], setup: 'echo hi' }]);
  await rebuildPackages(cfg);
  eq('rebuild posts to its own route', [sent[5].method, sent[5].url.endsWith('/agent/compute-env/build')], ['POST', true]);
  if (failed) { console.error(`${failed} check(s) failed`); process.exit(1); }
  console.log('all compute environment checks passed');
})();
