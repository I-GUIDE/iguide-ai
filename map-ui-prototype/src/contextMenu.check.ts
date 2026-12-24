/** A runnable check of the page's right-click menu (stage 327): `npm run check:contextmenu`.
 *
 * Where it opens, which item the keyboard lands on, and when the browser's own menu is left
 * alone. Each is easy to get wrong at an edge: a menu opened near the right edge drawn off
 * screen, an arrow key that stops on a disabled item or a separator, a right-click in a text
 * field that takes away the browser's spelling suggestions and paste.
 */
import { itemByLetter, nativeMenuWanted, nextItem, place, tidy, type MenuEntry } from './contextMenu';

let failed = 0;
const eq = (name: string, got: unknown, want: unknown) => {
  const ok = JSON.stringify(got) === JSON.stringify(want);
  if (!ok) { failed += 1; console.error(`✗ ${name}\n   got  ${JSON.stringify(got)}\n   want ${JSON.stringify(want)}`); }
  else console.log(`✓ ${name}`);
};

eq('room to spare: at the pointer', place(100, 100, 200, 150, 1000, 800), { left: 100, top: 100 });
eq('near the right edge: to the pointer\'s left', place(900, 100, 200, 150, 1000, 800), { left: 700, top: 100 });
eq('near the bottom: above the pointer', place(100, 750, 200, 150, 1000, 800), { left: 100, top: 600 });
eq('taller than the window: pinned to the top margin', place(100, 300, 200, 900, 1000, 800), { left: 100, top: 4 });

const items: MenuEntry[] = [{ label: 'Run' }, 'sep', { label: 'Edit', disabled: 'busy' }, { label: 'Copy' }, 'sep', { label: 'Delete' }];
eq('down from the top skips the separator and the disabled item', nextItem(items, 0, 1), 3);
eq('down from the last wraps to the first', nextItem(items, 5, 1), 0);
eq('up from the first wraps to the last', nextItem(items, 0, -1), 5);
eq('Home lands on the first item that can be chosen', nextItem(items, -1, 1), 0);
eq('nothing to choose: none', nextItem(['sep', { label: 'x', disabled: true }], -1, 1), -1);
eq('a letter finds the next item starting with it', itemByLetter(items, 0, 'd'), 5);
eq('a letter skips a disabled item', itemByLetter(items, 0, 'e'), -1);

eq('separators only between items',
   tidy(['sep', { label: 'a' }, 'sep', 'sep', { label: 'b' }, 'sep']), [{ label: 'a' }, 'sep', { label: 'b' }]);

const at = (selector: string | null) => ({ closest: (s: string) => (selector && s.split(', ').includes(selector) ? {} : null) }) as unknown as EventTarget;
eq('a text field keeps the browser\'s menu', nativeMenuWanted(at('textarea'), false), true);
eq('a link keeps the browser\'s menu', nativeMenuWanted(at('a[href]'), false), true);
eq('an image keeps the browser\'s menu', nativeMenuWanted(at('img'), false), true);
eq('Shift+right-click anywhere keeps the browser\'s menu', nativeMenuWanted(at(null), true), true);
eq('a cell gets ours', nativeMenuWanted(at(null), false), false);

if (failed) { console.error(`${failed} check(s) failed`); process.exit(1); }
console.log('all context menu checks pass');
