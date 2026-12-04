// The notebook pane's state: the conversation's notebooks as the agent last sent them, and which
// one is open (architecture stage 203). Outside React, because the stream handler that fills it
// runs outside any component.
import { createStore } from '../../shell/store';
import type { NotebookEvent } from './nb';

export interface NotebookState {
  /** By path, the latest `notebook` event for each notebook of this conversation. */
  books: Record<string, NotebookEvent>;
  /** The notebook the pane shows. */
  open: string | null;
  /** What the user started from the pane and is waiting on: a cell's index, or 'all'. */
  running: number | 'all' | null;
}

export const EMPTY: NotebookState = { books: {}, open: null, running: null };
export const nbStore = createStore<NotebookState>(EMPTY);

/** A notebook the agent sent. Returns true when it is one this conversation had not shown yet. */
export function receive(ev: NotebookEvent): boolean {
  if (!ev || typeof ev.path !== 'string' || !ev.notebook || !Array.isArray(ev.notebook.cells)) return false;
  const fresh = !(ev.path in nbStore.get().books);
  nbStore.set((s) => ({ ...s, books: { ...s.books, [ev.path]: ev },
                        open: fresh || !s.open ? ev.path : s.open }));
  return fresh;
}

export function openBook(path: string): void {
  nbStore.set((s) => ({ ...s, open: path }));
}
