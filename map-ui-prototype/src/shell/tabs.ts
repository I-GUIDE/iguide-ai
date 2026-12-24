// The tabs of the pane beside the chat (stage 209), as plain functions of its state, so the rules
// are checked without a page (`tabs.check.ts`). App.tsx holds the state and calls these.

export type Tabs = {
  /** The panels open as tabs, in the order they were opened. */
  keys: string[];
  /** The tab in front. */
  front: string | null;
  /** Whether the pane is shown. Hidden, it keeps its tabs. */
  shown: boolean;
};

/** Open `key` as a tab. In the background, a tab is added and the pane keeps what it shows,
 *  unless it showed nothing. */
export function openTab(t: Tabs, key: string, background = false): Tabs {
  const keys = t.keys.includes(key) ? t.keys : [...t.keys, key];
  const visible = t.shown && t.keys.length > 0;
  return { keys, front: background && visible ? t.front : key, shown: true };
}

/** Close one tab. The front moves to the tab before it (or after, for the first); the pane closes
 *  with its last tab. */
export function closeTab(t: Tabs, key: string): Tabs {
  if (!t.keys.includes(key)) return t;
  const keys = t.keys.filter((k) => k !== key);
  if (!keys.length) return { keys, front: t.front, shown: false };
  if (key !== t.front) return { ...t, keys };
  const at = t.keys.indexOf(key);
  return { keys, front: keys[Math.max(at - 1, 0)], shown: t.shown };
}

/** The chat is wanted, and the front tab may be one that takes its place (`alone`, stage 347): the
 *  last tab that leaves room for it comes to the front, and with none the pane is hidden. */
export function showChat(t: Tabs, alone: (key: string) => boolean): Tabs {
  if (!t.shown || !t.front || !alone(t.front)) return t;
  const beside = [...t.keys].reverse().find((k) => !alone(k));
  return beside ? { ...t, front: beside } : { ...t, shown: false };
}

// One entry of the `main` slot can be open in several tabs, one per thing it shows (the notebook,
// one tab per notebook): the tab's key is the entry's key, `#`, and what it shows (stage 212). The
// entry is found by the part before the first `#`; the rest is handed to its component.

/** The `main` entry a tab belongs to. */
export function baseKey(key: string): string {
  const at = key.indexOf('#');
  return at < 0 ? key : key.slice(0, at);
}

/** What the tab shows, or undefined for the entry's own tab. */
export function instanceOf(key: string): string | undefined {
  const at = key.indexOf('#');
  return at < 0 ? undefined : key.slice(at + 1);
}

/** The tab of `base` showing `instance`; the entry's own tab when there is none. */
export function tabKey(base: string, instance?: string | null): string {
  return instance ? `${base}#${instance}` : base;
}

/** The tabs a tab menu's "Close others" or "Close tabs to the right" closes (stage 327), in order. */
export function tabsToClose(keys: string[], key: string, which: 'others' | 'right'): string[] {
  const at = keys.indexOf(key);
  if (at < 0) return [];
  return which === 'others' ? keys.filter((k) => k !== key) : keys.slice(at + 1);
}
