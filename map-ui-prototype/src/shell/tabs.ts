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
