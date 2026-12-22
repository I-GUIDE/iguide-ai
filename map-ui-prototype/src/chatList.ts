// The Chats section's list (docs/frontend-layout-redesign.md; architecture stage 146): what the
// search keeps and how the rows are grouped. Pure, so `npm run check:chats` holds it.
import type { SessionSummary } from './sessionStore';

export type DayGroup = 'Today' | 'Yesterday' | 'Earlier';
export const DAY_GROUPS: DayGroup[] = ['Today', 'Yesterday', 'Earlier'];

/** The loaded conversations whose title holds every word of the query, in any case. There is no
 *  route for searching on the server, so this is the list the page already has, by title only:
 *  a conversation's messages are not loaded until it is opened. */
export function filterByTitle<T extends Pick<SessionSummary, 'title'>>(rows: T[], query: string): T[] {
  const words = query.toLocaleLowerCase().split(/\s+/).filter(Boolean);
  if (!words.length) return rows;
  return rows.filter((r) => {
    const t = (r.title || '').toLocaleLowerCase();
    return words.every((w) => t.includes(w));
  });
}

/** Local midnight of the day `t` falls on, in the browser's zone. */
function dayStart(t: number): number {
  const d = new Date(t);
  d.setHours(0, 0, 0, 0);
  return d.getTime();
}

/** Which group a conversation goes under, by its last-updated time in the browser's zone.
 *  "Yesterday" is the calendar day before today, not the last 24 hours, and a time in the future
 *  (a clock set differently elsewhere) counts as today. */
export function dayGroup(updatedAt: number, now: number = Date.now()): DayGroup {
  const today = dayStart(now);
  if (updatedAt >= today) return 'Today';
  // The previous calendar day, found by stepping back from noon so a daylight-saving change
  // (a 23 or 25 hour day) cannot land it on the wrong date.
  const yesterday = dayStart(today - 12 * 3600e3);
  return updatedAt >= yesterday ? 'Yesterday' : 'Earlier';
}

/** The groups in order, each newest first; a group with no rows is left out. */
export function groupByDay<T extends Pick<SessionSummary, 'updatedAt'>>(rows: T[], now: number = Date.now()): { group: DayGroup; rows: T[] }[] {
  const by = new Map<DayGroup, T[]>();
  for (const r of rows) {
    const g = dayGroup(r.updatedAt || 0, now);
    by.set(g, [...(by.get(g) || []), r]);
  }
  return DAY_GROUPS.filter((g) => by.has(g))
    .map((g) => ({ group: g, rows: by.get(g)!.slice().sort((a, b) => (b.updatedAt || 0) - (a.updatedAt || 0)) }));
}

/** What a row says of the reply its conversation was left waiting for, by how the turn stands (`turnStates`). */
export const REPLY: Record<string, string> = { running: 'Answering…', ended: 'New answer', cut: 'Interrupted' };

const plural = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`;

/** The line under a row's title: "2 messages · 1 layer". An earlier conversation leads with its
 *  date, which its group no longer says. */
export function countsLine(s: Pick<SessionSummary, 'messageCount' | 'layerCount' | 'fileCount' | 'updatedAt'>,
                           group: DayGroup, locale?: string): string {
  const parts = [plural(s.messageCount || 0, 'message', 'messages')];
  if (s.layerCount) parts.push(plural(s.layerCount, 'layer', 'layers'));
  if (s.fileCount) parts.push(plural(s.fileCount, 'file', 'files'));
  if (group === 'Earlier' && s.updatedAt) {
    parts.unshift(new Date(s.updatedAt).toLocaleDateString(locale, { month: 'short', day: 'numeric' }));
  }
  return parts.join(' · ');
}
