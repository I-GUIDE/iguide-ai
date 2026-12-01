/** A runnable check of the Chats section's list: search and grouping. `npm run check:chats`.
 *
 * The search is done in the page, over the titles already loaded (there is no search route), and
 * the groups are calendar days in the browser's zone. Both are easy to get subtly wrong and look
 * right on a list of three: an empty query that hides everything, "Yesterday" computed as the last
 * 24 hours, or a daylight-saving day putting yesterday's evening under "Earlier".
 */
import { countsLine, dayGroup, filterByTitle, groupByDay } from './chatList';

let bad = 0;
const eq = (label: string, got: unknown, want: unknown) => {
  const ok = JSON.stringify(got) === JSON.stringify(want);
  if (!ok) bad++;
  console.log(`${ok ? 'ok  ' : 'FAIL'} ${label}: got ${JSON.stringify(got)}`);
};

const rows = [
  { id: 'a', title: 'Census tracts of Champaign County', updatedAt: 0, messageCount: 4, layerCount: 2, fileCount: 0 },
  { id: 'b', title: 'Flood risk datasets near Houston', updatedAt: 0, messageCount: 2, layerCount: 1, fileCount: 1 },
  { id: 'c', title: 'Hospitals within 5 km of downtown Chicago', updatedAt: 0, messageCount: 1, layerCount: 0, fileCount: 0 },
];
const ids = (r: { id: string }[]) => r.map((x) => x.id);

eq('an empty query keeps every row', ids(filterByTitle(rows, '')), ['a', 'b', 'c']);
eq('a blank query keeps every row', ids(filterByTitle(rows, '   ')), ['a', 'b', 'c']);
eq('case does not matter', ids(filterByTitle(rows, 'CHAMPAIGN')), ['a']);
eq('every word must be in the title, in any order', ids(filterByTitle(rows, 'chicago hospitals')), ['c']);
eq('a part of a word matches', ids(filterByTitle(rows, 'hous')), ['b']);
eq('no match is an empty list', ids(filterByTitle(rows, 'tokyo')), []);
eq('a row without a title is not an error', ids(filterByTitle([{ id: 'x', title: undefined as unknown as string }], 'a')), []);

// 2026-03-08 is the day US clocks spring forward: 23 hours long in America/*.
const at = (s: string) => new Date(s).getTime();
const now = at('2026-03-09T09:30:00');           // local time, whatever zone this runs in
eq('earlier today is Today', dayGroup(at('2026-03-09T00:00:01'), now), 'Today');
eq('later today (a clock ahead elsewhere) is Today', dayGroup(at('2026-03-09T23:00:00'), now), 'Today');
eq('the evening before is Yesterday, not by 24 hours', dayGroup(at('2026-03-08T08:00:00'), now), 'Yesterday');
eq('just after midnight yesterday is Yesterday', dayGroup(at('2026-03-08T00:00:01'), now), 'Yesterday');
eq('the day before that is Earlier', dayGroup(at('2026-03-07T23:59:59'), now), 'Earlier');
eq('no time at all is Earlier', dayGroup(0, now), 'Earlier');

const dated = [
  { ...rows[0], updatedAt: at('2026-03-01T10:00:00') },
  { ...rows[1], updatedAt: at('2026-03-09T08:00:00') },
  { ...rows[2], updatedAt: at('2026-03-09T09:00:00') },
  { ...rows[0], id: 'd', updatedAt: at('2026-03-08T20:00:00') },
];
eq('groups in order, newest first, empty ones left out',
   groupByDay(dated, now).map((g) => [g.group, ids(g.rows)]),
   [['Today', ['c', 'b']], ['Yesterday', ['d']], ['Earlier', ['a']]]);
eq('no rows, no groups', groupByDay([], now), []);

eq('counts: one of each is singular', countsLine({ messageCount: 1, layerCount: 1, fileCount: 1, updatedAt: now }, 'Today'),
   '1 message · 1 layer · 1 file');
eq('counts: none of layers or files leaves them out', countsLine({ messageCount: 2, layerCount: 0, fileCount: 0, updatedAt: now }, 'Yesterday'),
   '2 messages');
eq('counts: an earlier row leads with its date', countsLine({ messageCount: 6, layerCount: 0, fileCount: 0, updatedAt: at('2026-03-01T10:00:00') }, 'Earlier', 'en-US'),
   'Mar 1 · 6 messages');

if (bad) { console.log(`${bad} check(s) FAILED`); process.exit(1); }
console.log('all chat list checks passed');
