// npm run check:toolfilter — the Tools tab filter's rule (stage 193.13).
import { builtinTexts, matches, skillTexts, words } from './toolFilter';

let failed = 0;
const eq = (name: string, got: unknown, want: unknown) => {
  if (JSON.stringify(got) !== JSON.stringify(want)) { failed++; console.error(`FAIL ${name}: ${JSON.stringify(got)} != ${JSON.stringify(want)}`); }
};
const map = { id: 'map', about: "draws the layers tools produce on the user's map", tools: [], kind: 'delivery' };
const hub = { id: 'platform_jupyter', about: 'JupyterHub notebooks', tools: ['hub_files', 'hub_shell'], kind: 'tools' };
const mine = { name: 'station-fetch', description: 'Fetches readings for a weather station.', tool: 'fetch_station', author: 'dev', kind: 'plugin' };

eq('an empty query matches everything', matches('   ', builtinTexts(map)), true);
eq('words are lowercased and split', words('  Hub  SHELL '), ['hub', 'shell']);
eq('a name matches', matches('MAP', builtinTexts(map)), true);
eq('a tool name matches', matches('hub_shell', builtinTexts(hub)), true);
eq('every word must match', matches('hub weather', builtinTexts(hub)), false);
eq('words may come from different texts', matches('weather fetch_station', skillTexts(mine)), true);
eq('an author matches', matches('dev', skillTexts(mine)), true);
eq('no pattern characters: a dot is a dot', matches('.*', builtinTexts(map)), false);
eq('a missing text is skipped', matches('x', [undefined, null, 'x']), true);
if (failed) { console.error(`${failed} tool filter check(s) failed`); process.exit(1); }
console.log('all tool filter checks pass');
