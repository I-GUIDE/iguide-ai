/* Run: npm run check:slots
 * The rules a page assembled from plugins depends on: an entry for a slot nobody declared fails
 * when the plugin is installed, a slot takes as many entries as it says, a plugin that fails to
 * install leaves nothing behind, and removing one removes what it added. */
import { ShellHost } from './host';
import { backendLeftOut, plan } from './plan';
import { SHELL_SLOTS, type FrontendPlugin } from './plugin';
import { SlotError, SlotRegistry } from './slots';

let failed = 0;
const eq = (name: string, got: unknown, want: unknown) => {
  const ok = JSON.stringify(got) === JSON.stringify(want);
  if (!ok) { failed++; console.error(`FAIL ${name}\n  got  ${JSON.stringify(got)}\n  want ${JSON.stringify(want)}`); }
  else console.log(`ok   ${name}`);
};
const throws = (name: string, fn: () => void, pattern: RegExp) => {
  try { fn(); failed++; console.error(`FAIL ${name}: did not throw`); }
  catch (e: any) {
    const ok = e instanceof SlotError || e instanceof Error;
    if (!ok || !pattern.test(String(e.message))) { failed++; console.error(`FAIL ${name}: ${e.message}`); }
    else console.log(`ok   ${name}`);
  }
};

// --- the registry
const r = new SlotRegistry();
r.declare('shell', 'one', { kind: 'single', about: '' });
r.declare('shell', 'many', { kind: 'list', about: '' });
r.declare('shell', 'named', { kind: 'keyed', about: '' });
throws('an undeclared slot fails, and the error names the declared ones',
       () => r.add('p', 'mnay', 1), /no slot named "mnay".*many, named, one/);
throws('a slot declared twice fails', () => r.declare('q', 'many', { kind: 'list', about: '' }), /already declared by shell/);
r.add('a', 'one', 'A');
throws('a single slot takes one entry', () => r.add('b', 'one', 'B'), /takes one entry and a already filled it/);
throws('a keyed entry needs a key', () => r.add('a', 'named', 'x'), /needs a key/);
r.add('a', 'named', 'x', { key: 'k' });
throws('a key is used once', () => r.add('b', 'named', 'y', { key: 'k' }), /already has "k", from a/);
r.add('a', 'many', 'late', { order: 200 });
r.add('b', 'many', 'early', { order: 10 });
r.add('c', 'many', 'default-1');
r.add('d', 'many', 'default-2');
eq('a list is in order, and equal orders keep the order added', r.list('many'), ['early', 'default-1', 'default-2', 'late']);
eq('keyed lookup', [r.keyed('named', 'k'), r.keyed('named', 'other'), r.keyed('named', null)], ['x', null, null]);
eq('single lookup', r.single('one'), 'A');
eq('removing a plugin removes what it added', [r.remove('a'), r.single('one'), r.list('many'), r.keyed('named', 'k')],
   [3, null, ['early', 'default-1', 'default-2'], null]);

// A slot a plugin declared goes with it, with whatever others had put in it.
r.declare('a', 'a.extra', { kind: 'list', about: '' });
r.add('b', 'a.extra', 'from b');
eq('a plugin\'s own slot goes with it', [r.remove('a'), r.describe().some((d) => d.name === 'a.extra')], [1, false]);
throws('reading a slot that is gone fails', () => r.list('a.extra'), /no slot named/);

// --- the host
const host = new ShellHost();
eq('the host declares every shell slot', host.slots.describe().map((d) => d.name), Object.keys(SHELL_SLOTS).sort());
const None = () => null;
const good: FrontendPlugin = {
  id: 'good',
  setup(h) {
    h.add('composer.buttons', { Component: None });
    h.add('answer.sections', { has: () => true, Component: None });
    h.add('turn', () => ({}));
  },
};
host.install(good);
eq('an installed plugin\'s entries are there', [host.list('composer.buttons').length, host.list('answer.sections').length, host.list('turn').length], [1, 1, 1]);
const half: FrontendPlugin = {
  id: 'half',
  setup(h) {
    h.add('composer.buttons', { Component: None });
    (h.add as any)('composer.buttns', { Component: None });
  },
};
throws('a plugin with a bad registration fails to install', () => host.install(half), /no slot named "composer.buttns"/);
eq('...and leaves nothing behind', [host.list('composer.buttons').length, host.installed], [1, ['good']]);
throws('a plugin installs once', () => host.install(good), /already installed/);
// A plugin's own slot, and a tab.
const owner: FrontendPlugin = {
  id: 'owner',
  setup(h) {
    (h.declare as any)('owner.extras', { kind: 'keyed', about: '' });
    h.add('tabs', { label: 'Notes', title: 'n', Sidebar: None, starters: false }, { key: 'notes', order: 30 });
    h.add('tabs', { label: 'First', title: 'f', Sidebar: None }, { key: 'first', order: 5 });
  },
};
host.install(owner);
eq('tabs come back in order, by key', [host.slots.entries('tabs').map((e) => e.key), host.keyed('tabs', 'notes')?.starters,
   host.keyed('tabs', 'chat')], [['first', 'notes'], false, null]);
const filler: FrontendPlugin = { id: 'filler', setup(h) { (h.add as any)('owner.extras', 1, { key: 'x' }); } };
host.install(filler);
host.remove('owner');
throws('a slot goes with the plugin that declared it', () => host.slots.entries('owner.extras'), /no slot named/);
eq('...and so do its tabs', host.slots.entries('tabs').length, 0);
host.remove('filler');

// The pane beside the chat shows one of several entries, each under its own key (the map, a
// plugin's view), in order.
const two: FrontendPlugin = { id: 'two', setup(h) { h.add('main', { Component: None }, { key: 'map', order: 10 }); } };
const three: FrontendPlugin = { id: 'three', setup(h) { h.add('main', { Component: None }, { key: 'map' }); } };
const four: FrontendPlugin = { id: 'four', setup(h) { h.add('main', { Component: None, greeting: 'hi' }, { key: 'view', order: 50 }); } };
host.install(two);
throws('one key of the main pane has one owner', () => host.install(three), /already has "map", from two/);
host.install(four);
eq('the pane\'s entries come in order, and the first is what the page opens with',
   host.slots.entries('main').map((e) => e.key), ['map', 'view']);
host.remove('two');
host.install(three);
eq('removing a plugin frees its key for another', [host.installed, host.slots.entries('main').map((e) => e.plugin)],
   [['good', 'four', 'three'], ['four', 'three']]);
throws('an entry of the main pane needs a key', () => host.install({ id: 'five', setup(h) { h.add('main', { Component: None }); } }),
       /is keyed, so an entry needs a key/);
throws('the shell is not there before it renders', () => host.shell(), /has not rendered/);

// --- which plugins load
const avail = [{ id: 'map' }, { id: 'tools' }, { id: 'notes' }, { id: 'rs-embed', needs: ['map', 'tools'] }];
eq('everything loads by default', plan(avail, new Set()), { load: ['map', 'tools', 'notes', 'rs-embed'], leftOut: [] });
eq('a plugin whose need is left out is left out too', plan(avail, new Set(['map'])), {
  load: ['tools', 'notes'],
  leftOut: [{ id: 'map', why: 'left out of this page' }, { id: 'rs-embed', why: 'needs map, which is not loaded' }],
});
eq('...whichever need it is', plan(avail, new Set(['tools'])).leftOut[1], { id: 'rs-embed', why: 'needs tools, which is not loaded' });
eq('leaving one out leaves the others', plan(avail, new Set(['rs-embed'])).load, ['map', 'tools', 'notes']);

// Stage 158: a page plugin goes when the agent leaves out the backend plugin it fronts.
{
  const avail = [{ id: 'map', backend: 'map' }, { id: 'tools' }, { id: 'rs-embed', backend: 'rs_embed' },
                 { id: 'create', backend: 'create_mode' }];
  const agent = { plugins: [{ id: 'map', state: 'disabled' }, { id: 'rs_embed', state: 'on' },
                            { id: 'create_mode', state: 'off' }] };
  eq('only a disabled backend leaves its page plugin out', Object.keys(backendLeftOut(avail, agent)), ['map']);
  eq('...and says why', backendLeftOut(avail, agent).map, 'the agent leaves out its map plugin');
  eq('no answer from the agent leaves nothing out', backendLeftOut(avail, null), {});
  const { load, leftOut } = plan([{ id: 'map' }, { id: 'tools' }, { id: 'rs-embed', needs: ['map', 'tools'] }],
                                 new Set(Object.keys(backendLeftOut(avail, agent))));
  eq('a plugin that needs a left-out one goes too', [load, leftOut.map((l) => l.id)], [['tools'], ['map', 'rs-embed']]);
}

if (failed) { console.error(`\n${failed} failed`); process.exit(1); }
console.log('\nall slot checks passed');
