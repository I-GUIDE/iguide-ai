// One right-click menu for the whole page (architecture stage 327). Asked for on 2026-12-09:
// "Can we add 'add block' and right click menu to the notebook panel and other parts". The
// notebook's cells, the panel tabs, the conversation list, the hub file browser and the chat's
// messages each build their items when the menu opens; ContextMenuHost draws whichever is open.
//
// The browser's own menu stays where it is the useful one: in a text field, on a link or an
// image, and on Shift+right-click anywhere. The map keeps right-click for selecting an area.
import type { KeyboardEvent as ReactKeyboardEvent, MouseEvent as ReactMouseEvent } from 'react';
import { createStore } from './shell/store';

export interface MenuItem {
  label: string;
  run?: () => void | Promise<void>;
  /** True, or a reason shown as the item's title, when it cannot be chosen now. */
  disabled?: boolean | string;
  danger?: boolean;
  /** A key that does the same, shown at the right. */
  hint?: string;
}
export type MenuEntry = MenuItem | 'sep';

export interface OpenMenu {
  x: number;
  y: number;
  /** Says what the menu is for, to a screen reader. */
  title: string;
  items: MenuEntry[];
  /** Where focus goes back to when it closes. */
  from: HTMLElement | null;
}

export const menuStore = createStore<OpenMenu | null>(null);

export function closeMenu(): void {
  const open = menuStore.get();
  if (!open) return;
  menuStore.set(() => null);
  if (open.from && document.contains(open.from)) open.from.focus({ preventScroll: true });
}

/** Separators only between items: none first, last, or twice in a row. */
export function tidy<T>(entries: (T | 'sep')[]): (T | 'sep')[] {
  const out: (T | 'sep')[] = [];
  for (const e of entries) {
    if (e === 'sep' && (!out.length || out[out.length - 1] === 'sep')) continue;
    out.push(e);
  }
  while (out.length && out[out.length - 1] === 'sep') out.pop();
  return out;
}

/** The menu's top-left corner: at the pointer, moved left or up when it would leave the window,
 *  and never past the window's own top-left. */
export function place(x: number, y: number, w: number, h: number, vw: number, vh: number, margin = 4): { left: number; top: number } {
  const left = x + w + margin > vw ? Math.max(margin, Math.min(x, vw) - w) : x;
  const top = y + h + margin > vh ? Math.max(margin, Math.min(y, vh) - h) : y;
  return { left: Math.max(margin, left), top: Math.max(margin, top) };
}

export const enabled = (e: MenuEntry | undefined): e is MenuItem => !!e && e !== 'sep' && !e.disabled;

/** The next item that can be chosen from `from`, going `step` (+1 or -1), wrapping; -1 if none. */
export function nextItem(entries: MenuEntry[], from: number, step: 1 | -1): number {
  const n = entries.length;
  for (let k = 1; k <= n; k++) {
    const i = (((from + step * k) % n) + n) % n;
    if (enabled(entries[i])) return i;
  }
  return -1;
}

/** The first item, after `from`, whose label starts with `letter`, wrapping; -1 if none. */
export function itemByLetter(entries: MenuEntry[], from: number, letter: string): number {
  const n = entries.length;
  const l = letter.toLowerCase();
  for (let k = 1; k <= n; k++) {
    const i = (from + k) % n;
    const e = entries[i];
    if (enabled(e) && e.label.toLowerCase().startsWith(l)) return i;
  }
  return -1;
}

/** Whether a right-click there should get the browser's menu instead of ours. */
export function nativeMenuWanted(target: EventTarget | null, shift: boolean): boolean {
  if (shift) return true;
  const el = target as HTMLElement | null;
  if (!el || typeof el.closest !== 'function') return false;
  return !!el.closest('input, textarea, select, a[href], img, iframe, [contenteditable="true"]');
}

/** Opens the menu at the pointer for a right-click, or under the element for the keyboard's Menu
 *  key or Shift+F10. `build` runs then, so the items read the state at that moment. Returns
 *  whether it opened (false leaves the browser's menu alone). */
export function openMenu(e: ReactMouseEvent | MouseEvent | ReactKeyboardEvent | KeyboardEvent,
                         title: string, build: () => MenuEntry[]): boolean {
  const mouse = 'clientX' in e;
  if (mouse && nativeMenuWanted(e.target, e.shiftKey)) return false;
  const items = tidy(build());
  if (!items.some((i) => i !== 'sep')) return false;
  e.preventDefault();
  e.stopPropagation();
  const from = (e.currentTarget as HTMLElement | null) ?? null;
  let x: number, y: number;
  if (mouse && ((e as MouseEvent).clientX || (e as MouseEvent).clientY)) {
    x = (e as MouseEvent).clientX; y = (e as MouseEvent).clientY;
  } else {
    const r = (from ?? (e.target as HTMLElement)).getBoundingClientRect();
    x = r.left + 8; y = r.top + Math.min(r.height, 28);
  }
  const focusBack = (document.activeElement as HTMLElement | null) ?? from;
  menuStore.set(() => ({ x, y, title, items, from: focusBack }));
  return true;
}

/** True for the keyboard's way to open a context menu. */
export const isMenuKey = (e: ReactKeyboardEvent | KeyboardEvent): boolean =>
  e.key === 'ContextMenu' || (e.key === 'F10' && e.shiftKey);

/** The two handlers an element needs: right-click and the keyboard's menu key. */
export function menuHandlers(title: string, build: () => MenuEntry[]) {
  return {
    onContextMenu: (e: ReactMouseEvent) => { openMenu(e, title, build); },
    onKeyDown: (e: ReactKeyboardEvent) => { if (isMenuKey(e)) openMenu(e, title, build); },
  };
}

/** Copy text to the clipboard; false when the page may not. */
export async function copyText(text: string): Promise<boolean> {
  try { await navigator.clipboard.writeText(text); return true; } catch { return false; }
}
