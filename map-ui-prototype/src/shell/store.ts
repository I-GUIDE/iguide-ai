// A plugin's own state, outside React, so its components and its stream handlers read and change
// the same thing. A handler runs outside any component, and before this the map's state was
// `useState` in App.tsx with a ref beside each value for exactly that reason.
import { useSyncExternalStore } from 'react';

export interface Store<S> {
  get(): S;
  set(next: S | ((s: S) => S)): void;
  subscribe(fn: () => void): () => void;
}

export function createStore<S>(initial: S): Store<S> {
  let state = initial;
  const subs = new Set<() => void>();
  return {
    get: () => state,
    set: (next) => {
      const value = typeof next === 'function' ? (next as (s: S) => S)(state) : next;
      if (Object.is(value, state)) return;
      state = value;
      for (const fn of [...subs]) fn();
    },
    subscribe: (fn) => { subs.add(fn); return () => { subs.delete(fn); }; },
  };
}

/** One field of a store. The selector must return what is stored, not a new object: a fresh
 *  object each call reads as a change every time. */
export function useStore<S, T>(store: Store<S>, select: (s: S) => T): T {
  return useSyncExternalStore(store.subscribe, () => select(store.get()));
}
