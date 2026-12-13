// What the notify plugin says, decided without the browser (architecture stage 330), so the
// check script can hold it.

export interface TurnEnd {
  answer?: string;
  question?: { kind: 'ask_user' | 'approval'; question: string; call?: { name: string } };
  error?: string;
}

export type NoticeKind = 'approval' | 'question' | 'failed' | 'answered';

export interface Notice { kind: NoticeKind; title: string; body: string }

/** How much of the text a notification shows. It can sit on a lock screen, so it is a line,
 *  not the answer. */
export const BODY_CHARS = 140;

/** Markdown reduced to one plain line: links keep their text, code and emphasis marks go. */
export function plainLine(md: string, limit = BODY_CHARS): string {
  const text = String(md || '')
    .replace(/```[\s\S]*?```/g, ' ')
    .replace(/!\[[^\]]*\]\([^)]*\)/g, ' ')
    .replace(/\[([^\]]*)\]\([^)]*\)/g, '$1')
    .replace(/^\s{0,3}(#{1,6}|>|[-*+]|\d+[.)])\s+/gm, '')
    // Only marks that are never part of a name: `~/proj` and `my_file.csv` keep theirs.
    .replace(/`|\*\*?|__|~~/g, '')
    .replace(/\s+/g, ' ')
    .trim();
  return text.length > limit ? `${text.slice(0, limit - 1).trimEnd()}…` : text;
}

/** The notice for a turn that ended, or null when there is nothing to say. `failedWithout`
 *  is a turn whose request failed before it gave a result (the stream broke). */
export function noticeFor(end: TurnEnd | null, failedWithout?: string): Notice | null {
  if (!end) {
    return failedWithout === undefined ? null
      : { kind: 'failed', title: 'The agent stopped with an error', body: plainLine(failedWithout) };
  }
  const q = end.question;
  if (q && q.question.trim()) {
    if (q.kind === 'approval') {
      return { kind: 'approval', title: 'The agent is waiting for your approval', body: plainLine(q.question) };
    }
    return { kind: 'question', title: 'The agent has a question', body: plainLine(q.question) };
  }
  if (end.error) return { kind: 'failed', title: 'The agent stopped with an error', body: plainLine(end.error) };
  return { kind: 'answered', title: 'The agent answered', body: plainLine(end.answer || '') || 'The answer is ready.' };
}

/** Whether to notify: the user turned it on, and is not looking at this page. */
export function shouldNotify(on: boolean, hidden: boolean, focused: boolean, replay: boolean): boolean {
  return on && !replay && (hidden || !focused);
}

/** The tab's title while notices wait: a count, and a mark when one of them needs the user. */
export function badgeTitle(base: string, count: number, waiting: boolean): string {
  if (count <= 0) return base;
  return `${waiting ? '● ' : ''}(${count}) ${base}`;
}

/** What the bell says about this browser. `unsupported`: no Notification API (an http page
 *  other than localhost has none); the tab's title still counts. */
export type Permission = 'granted' | 'denied' | 'default' | 'unsupported';

export function bellTitle(on: boolean, perm: Permission): string {
  if (!on) return 'Notify me when the agent answers, asks or needs approval while this tab is in the background';
  if (perm === 'granted') return 'Notifications are on: you get one when the agent answers, asks or needs approval while this tab is in the background. Press to turn them off.';
  if (perm === 'denied') return 'This browser blocks notifications from this site, so only the tab title counts what is waiting. Allow them in the site settings. Press to turn off.';
  if (perm === 'unsupported') return 'This page cannot show browser notifications (they need https), so only the tab title counts what is waiting. Press to turn off.';
  return 'Notifications are on, waiting for the browser\'s permission. Press to turn off.';
}
