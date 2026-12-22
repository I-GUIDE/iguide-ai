// What waits for a moderator, for the list in the Tools tab and the pane beside it (architecture stage 367).
import type { AgentConfig } from '../agentClient';
import { type ReviewQueue, type ReviewRow, reviewQueue } from '../catalogue';
import { createStore } from '../shell/store';

/** The pane's key in the `main` slot. */
export const REVIEW = 'review';

interface State {
  /** How many items wait, for a moderator; null for everyone else. */
  waiting: number | null;
  queue: ReviewQueue | null;
  /** The item the pane shows. */
  openId: string | null;
  /** What the last answer came to, or why something did not work. */
  note: string;
}
export const review = createStore<State>({ waiting: null, queue: null, openId: null, note: '' });

export const openRow = (s: State): ReviewRow | null =>
  [...(s.queue?.items ?? []), ...(s.queue?.takenDown ?? [])].find((r) => r.id === s.openId) ?? null;

export const show = (queue: ReviewQueue, note = '') => review.set((s) => ({ ...s, queue, waiting: queue.items.length, note }));

export async function readQueue(cfg: AgentConfig, note = ''): Promise<void> {
  try { show(await reviewQueue(cfg), note); }
  catch (e: any) { review.set((s) => ({ ...s, note: String(e?.message || e) })); }
}
