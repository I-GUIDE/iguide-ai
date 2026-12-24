// node check for the pane's tab rules (stage 209): npm run check:tabs
import { baseKey, closeTab, instanceOf, openTab, showChat, tabKey, type Tabs, tabsToClose } from './tabs';

let failed = 0;
const eq = (name: string, got: unknown, want: unknown) => {
  const ok = JSON.stringify(got) === JSON.stringify(want);
  if (!ok) failed++;
  console.log(`${ok ? '✓' : '✗'} ${name}${ok ? '' : `\n    got  ${JSON.stringify(got)}\n    want ${JSON.stringify(want)}`}`);
};
const none: Tabs = { keys: [], front: null, shown: false };

const map = openTab(none, 'map');
eq('the first panel opens the pane on it', map, { keys: ['map'], front: 'map', shown: true });
const both = openTab(map, 'notebook');
eq('a second panel is a second tab, in front', both, { keys: ['map', 'notebook'], front: 'notebook', shown: true });
eq('opening an open one brings it forward, no new tab', openTab(both, 'map'), { keys: ['map', 'notebook'], front: 'map', shown: true });
eq('in the background a tab is added behind', openTab(both, 'view', true), { keys: ['map', 'notebook', 'view'], front: 'notebook', shown: true });
eq('in the background on a hidden pane it opens in front', openTab({ ...both, shown: false }, 'view', true),
  { keys: ['map', 'notebook', 'view'], front: 'view', shown: true });
eq('in the background on an empty pane it opens in front', openTab(none, 'map', true), { keys: ['map'], front: 'map', shown: true });

const three: Tabs = { keys: ['map', 'notebook', 'view'], front: 'notebook', shown: true };
eq('closing the front tab brings the one before it', closeTab(three, 'notebook'), { keys: ['map', 'view'], front: 'map', shown: true });
eq('closing the first front tab brings the next', closeTab({ ...three, front: 'map' }, 'map'), { keys: ['notebook', 'view'], front: 'notebook', shown: true });
eq('closing a tab behind keeps the front', closeTab(three, 'view'), { keys: ['map', 'notebook'], front: 'notebook', shown: true });
eq('closing the last tab closes the pane', closeTab(map, 'map'), { keys: [], front: 'map', shown: false });
eq('closing one that is not open changes nothing', closeTab(three, 'admin-run'), three);
eq('closing behind a hidden pane keeps it hidden', closeTab({ ...three, shown: false }, 'notebook'), { keys: ['map', 'view'], front: 'map', shown: false });

// Stage 212: one entry in several tabs, one per thing it shows.
eq('a tab of what an entry shows names the entry and the thing', tabKey('notebook', 'a/b.ipynb'), 'notebook#a/b.ipynb');
eq('with nothing to show it is the entry\'s own tab', [tabKey('notebook', null), tabKey('notebook', '')], ['notebook', 'notebook']);
eq('the entry is read back from either', [baseKey('notebook#a/b.ipynb'), baseKey('map')], ['notebook', 'map']);
eq('what it shows is read back whole, # and all', [instanceOf('notebook#x#1.ipynb'), instanceOf('map')], ['x#1.ipynb', undefined]);
const two = openTab(openTab(map, tabKey('notebook', 'a.ipynb')), tabKey('notebook', 'b.ipynb'));
eq('two notebooks are two tabs', two.keys, ['map', 'notebook#a.ipynb', 'notebook#b.ipynb']);
eq('the same notebook again is the same tab', openTab(two, tabKey('notebook', 'a.ipynb')).keys, two.keys);

// Stage 347: a panel with a conversation of its own takes the chat's place while it is in front.
const alone = (k: string) => k === 'admin-run';
const admin = openTab(both, 'admin-run');
eq('the chat is asked for: the last panel that leaves room for it comes forward', showChat(admin, alone), { ...admin, front: 'notebook' });
eq('with no such panel the pane is hidden and keeps its tab', showChat(openTab(none, 'admin-run'), alone), { keys: ['admin-run'], front: 'admin-run', shown: false });
eq('a chat that can be seen changes nothing', [showChat(both, alone) === both, showChat(none, alone) === none], [true, true]);

// The tab menu (stage 327).
const row = ['map', 'notebook#a.ipynb', 'notebook#b.ipynb', 'views'];
eq('close others keeps only the tab', tabsToClose(row, 'notebook#a.ipynb', 'others'), ['map', 'notebook#b.ipynb', 'views']);
eq('close to the right closes what follows it', tabsToClose(row, 'notebook#a.ipynb', 'right'), ['notebook#b.ipynb', 'views']);
eq('the last tab has nothing to its right', tabsToClose(row, 'views', 'right'), []);
eq('a tab not open closes nothing', tabsToClose(row, 'nope', 'others'), []);

console.log(failed ? `\n${failed} failed` : '\nall tab checks passed');
if (failed) process.exit(1);
