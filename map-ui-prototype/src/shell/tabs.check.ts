// node check for the pane's tab rules (stage 209): npm run check:tabs
import { closeTab, openTab, type Tabs } from './tabs';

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

console.log(failed ? `\n${failed} failed` : '\nall tab checks passed');
if (failed) process.exit(1);
