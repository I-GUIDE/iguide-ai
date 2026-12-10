// Draws the page's one right-click menu (contextMenu.ts, architecture stage 327): at the pointer,
// kept inside the window, keyboard-operable as a WAI-ARIA menu (arrows, Home, End, a letter,
// Enter or Space, Escape or Tab to leave, focus back where it was). It closes on a click
// elsewhere, a scroll, a resize, or the window losing focus.
import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { closeMenu, enabled, itemByLetter, menuStore, nextItem, place, type MenuItem } from '../contextMenu';
import { useStore } from '../shell/store';

export function ContextMenuHost() {
  const open = useStore(menuStore, (s) => s);
  const box = useRef<HTMLDivElement | null>(null);
  const [at, setAt] = useState<{ left: number; top: number } | null>(null);
  const [active, setActive] = useState(-1);

  // Placed once its size is known; the first item takes focus.
  useLayoutEffect(() => {
    if (!open || !box.current) { setAt(null); return; }
    const r = box.current.getBoundingClientRect();
    setAt(place(open.x, open.y, r.width, r.height, window.innerWidth, window.innerHeight));
    setActive(nextItem(open.items, -1, 1));
  }, [open]);

  useEffect(() => {
    if (active < 0 || !box.current) return;
    box.current.querySelector<HTMLElement>(`[data-i="${active}"]`)?.focus({ preventScroll: true });
  }, [active, at]);

  useEffect(() => {
    if (!open) return;
    const away = (e: Event) => { if (!box.current?.contains(e.target as Node)) closeMenu(); };
    const shut = () => closeMenu();
    document.addEventListener('mousedown', away, true);
    document.addEventListener('contextmenu', away, true);
    window.addEventListener('scroll', away, true);
    window.addEventListener('resize', shut);
    window.addEventListener('blur', shut);
    return () => {
      document.removeEventListener('mousedown', away, true);
      document.removeEventListener('contextmenu', away, true);
      window.removeEventListener('scroll', away, true);
      window.removeEventListener('resize', shut);
      window.removeEventListener('blur', shut);
    };
  }, [open]);

  if (!open) return null;
  const choose = (item: MenuItem) => {
    if (!enabled(item)) return;
    closeMenu();
    void item.run?.();
  };
  return (
    <div ref={box} className="ctxmenu" role="menu" aria-label={open.title}
         style={at ? { left: at.left, top: at.top } : { left: open.x, top: open.y, visibility: 'hidden' }}
         onContextMenu={(e) => e.preventDefault()}
         onKeyDown={(e) => {
           const { items } = open;
           if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); closeMenu(); }
           else if (e.key === 'Tab') { e.preventDefault(); closeMenu(); }
           else if (e.key === 'ArrowDown') { e.preventDefault(); setActive(nextItem(items, active, 1)); }
           else if (e.key === 'ArrowUp') { e.preventDefault(); setActive(nextItem(items, active, -1)); }
           else if (e.key === 'Home') { e.preventDefault(); setActive(nextItem(items, -1, 1)); }
           else if (e.key === 'End') { e.preventDefault(); setActive(nextItem(items, items.length, -1)); }
           else if (e.key.length === 1 && /\S/.test(e.key) && !e.metaKey && !e.ctrlKey && !e.altKey) {
             const i = itemByLetter(items, active, e.key);
             if (i >= 0) setActive(i);
           }
         }}>
      {open.items.map((it, i) => it === 'sep'
        ? <div key={i} className="ctxmenu-sep" role="separator" />
        : (
          <button key={i} type="button" role="menuitem" data-i={i} tabIndex={i === active ? 0 : -1}
                  className={`ctxmenu-item${it.danger ? ' danger' : ''}`}
                  aria-disabled={it.disabled ? true : undefined}
                  title={typeof it.disabled === 'string' ? it.disabled : undefined}
                  onMouseEnter={() => enabled(it) && setActive(i)}
                  onClick={() => choose(it)}>
            <span>{it.label}</span>
            {it.hint && <kbd className="ctxmenu-hint">{it.hint}</kbd>}
          </button>
        ))}
    </div>
  );
}
