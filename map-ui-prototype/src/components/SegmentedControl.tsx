import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react';
import type { KeyboardEvent, MouseEvent, PointerEvent } from 'react';

// One of several views is a segmented control (docs/frontend-layout-redesign.md, "The
// controls"; architecture stage 145). This is the top bar's old switcher made into the one
// component every such choice on the page uses: the workspace's sections, Installed/Market, the
// kind of rule, and where a skill comes from. It used to be two styles: a track with a travelling
// lens in the top bar, and loose pills (`.subtab`) everywhere else, with no lens and no motion.
//
// The lens is measured, not laid out: the labels are very different widths ("Chat" against
// "Workflows"), so it resizes as it travels, which is where most of its liquid character comes
// from. Real pixel values, not custom properties: a transition on a width/transform whose value
// comes from an unregistered var() does not re-resolve when the var changes, and Chrome kept
// drawing the previous segment's width while the var already held the new one.
//
// Past what fits, the track scrolls sideways (the maintainer's decision for four or more
// sections): a segment keeps its label's width, the scrollbar is hidden, the clipped edge fades,
// the chosen segment is scrolled into view, and a wheel or a mouse drag scrolls it too.

export interface Segment<T extends string = string> {
  id: T;
  label: string;
  /** The tooltip. */
  title?: string;
  /** An accessible name other than the label. It must contain the visible label (WCAG 2.5.3);
   *  a longer form belongs in `title`, as "Conversations" does for "Chats". */
  ariaLabel?: string;
}

interface Props<T extends string> {
  items: Segment<T>[];
  value: T;
  onChange: (id: T) => void;
  /** The tablist's accessible name. */
  label: string;
  className?: string;
}

const TRAVEL_MS = 460;
const reducedMotion = () =>
  typeof window !== 'undefined' && !!window.matchMedia?.('(prefers-reduced-motion: reduce)').matches;

/** How far the segments go past the track. Not its scrollWidth: that counts the lens, which is still as wide as
 *  before for a moment after a label got shorter. */
const past = (t: HTMLElement): number => {
  const last = [...t.querySelectorAll<HTMLElement>('.seg-item')].pop();
  return last ? last.offsetLeft + last.offsetWidth + parseFloat(getComputedStyle(t).paddingRight) - t.clientWidth : 0;
};

export function SegmentedControl<T extends string>({ items, value, onChange, label, className }: Props<T>) {
  const trackRef = useRef<HTMLDivElement>(null);
  const [lens, setLens] = useState<{ x: number; w: number } | null>(null);
  const [travelling, setTravelling] = useState(false);
  const [fade, setFade] = useState({ l: false, r: false, scrolls: false });
  const mounted = useRef(false);
  // A mouse drag that scrolled the track must not also choose the segment it ended on.
  const drag = useRef<{ x: number; left: number; moved: boolean } | null>(null);

  const measureFade = useCallback(() => {
    const t = trackRef.current;
    if (!t) return;
    const max = past(t); const over = max > 1;
    const next = { l: over && t.scrollLeft > 1, r: over && t.scrollLeft < max - 1, scrolls: over };
    setFade((f) => (f.l === next.l && f.r === next.r && f.scrolls === next.scrolls ? f : next));
  }, []);

  // The chosen segment, scrolled fully into view inside the track (and only the track: a
  // scrollIntoView would also scroll whatever holds the control).
  const reveal = useCallback((smooth: boolean) => {
    const t = trackRef.current;
    const on = t?.querySelector<HTMLElement>('.seg-item.on');
    if (!t || !on || past(t) <= 1) return;
    const pad = 24;           // past the faded edge
    let left = t.scrollLeft;
    if (on.offsetLeft - pad < left) left = on.offsetLeft - pad;
    else if (on.offsetLeft + on.offsetWidth + pad > left + t.clientWidth) left = on.offsetLeft + on.offsetWidth + pad - t.clientWidth;
    if (left !== t.scrollLeft) t.scrollTo({ left, behavior: smooth && !reducedMotion() ? 'smooth' : 'auto' });
  }, []);

  useLayoutEffect(() => {
    const t = trackRef.current;
    if (!t) return;
    const measure = () => {
      const on = t.querySelector<HTMLElement>('.seg-item.on');
      setLens(on ? { x: on.offsetLeft, w: on.offsetWidth } : null);
      measureFade();
    };
    measure();
    // Webfonts land after first paint and the labels reflow with them, so a lens measured once
    // keeps whatever width the fallback face happened to give it. The observer also covers the
    // window being narrowed, which is when the chosen segment can go out of view.
    if (typeof ResizeObserver === 'undefined') return;
    const ro = new ResizeObserver(() => { measure(); reveal(false); });
    ro.observe(t);
    for (const b of t.querySelectorAll('.seg-item')) ro.observe(b);
    return () => ro.disconnect();
  }, [value, items.length, measureFade, reveal]);

  useEffect(() => {
    // Not on the first render: there is no travel to animate when the page opens, and a lens
    // that stretches on load reads as a glitch rather than as a material.
    if (!mounted.current) { mounted.current = true; reveal(false); return; }
    reveal(true);
    setTravelling(true);
    const id = setTimeout(() => setTravelling(false), TRAVEL_MS);
    return () => clearTimeout(id);
  }, [value, reveal]);

  // A vertical wheel moves a sideways track, but only while it has somewhere to go: otherwise
  // the page under it scrolls as usual. Not passive, so it is added by hand.
  useEffect(() => {
    const t = trackRef.current;
    if (!t) return;
    const onWheel = (e: WheelEvent) => {
      if (t.scrollWidth <= t.clientWidth || Math.abs(e.deltaX) >= Math.abs(e.deltaY)) return;
      const max = t.scrollWidth - t.clientWidth;
      const next = Math.max(0, Math.min(max, t.scrollLeft + e.deltaY));
      if (next === t.scrollLeft) return;
      e.preventDefault();
      t.scrollLeft = next;
    };
    t.addEventListener('wheel', onWheel, { passive: false });
    return () => t.removeEventListener('wheel', onWheel);
  }, []);

  const onPointerDown = (e: PointerEvent<HTMLDivElement>) => {
    const t = trackRef.current;
    if (e.pointerType !== 'mouse' || e.button !== 0 || !t || t.scrollWidth <= t.clientWidth) return;
    drag.current = { x: e.clientX, left: t.scrollLeft, moved: false };
  };
  const onPointerMove = (e: PointerEvent<HTMLDivElement>) => {
    const d = drag.current;
    const t = trackRef.current;
    if (!d || !t) return;
    if (!d.moved && Math.abs(e.clientX - d.x) < 5) return;
    d.moved = true;
    t.scrollLeft = d.left - (e.clientX - d.x);
  };
  const onPointerUp = () => {
    // Cleared after the click this release produces has been seen (and swallowed).
    setTimeout(() => { drag.current = null; }, 0);
  };
  const onClickCapture = (e: MouseEvent<HTMLDivElement>) => {
    if (drag.current?.moved) { e.preventDefault(); e.stopPropagation(); }
  };

  // Arrow keys move between segments, as a tablist does, and choose as they go: each section is
  // cheap to show, and only the chosen segment is a tab stop.
  const onKeyDown = (e: KeyboardEvent<HTMLDivElement>) => {
    const at = items.findIndex((i) => i.id === value);
    const to = e.key === 'ArrowRight' ? at + 1 : e.key === 'ArrowLeft' ? at - 1
      : e.key === 'Home' ? 0 : e.key === 'End' ? items.length - 1 : null;
    if (to === null || !items.length) return;
    e.preventDefault();
    const next = items[(to + items.length) % items.length];
    onChange(next.id);
    requestAnimationFrame(() => trackRef.current?.querySelector<HTMLElement>(`[data-seg="${CSS.escape(next.id)}"]`)?.focus());
  };

  return (
    <div className={`seg${fade.scrolls ? ' scrolls' : ''}${fade.l ? ' fade-l' : ''}${fade.r ? ' fade-r' : ''}${className ? ` ${className}` : ''}`}>
      <div className="seg-track" role="tablist" aria-label={label} ref={trackRef}
           onScroll={measureFade} onKeyDown={onKeyDown} onClickCapture={onClickCapture}
           onPointerDown={onPointerDown} onPointerMove={onPointerMove} onPointerUp={onPointerUp}
           onPointerCancel={onPointerUp}>
        {/* Rendered only once measured, so it never flashes at the wrong width. Decorative: the
            selected state is on the segments, where a screen reader reads it. Two elements,
            because the travel and the stretch run on different timings. */}
        {lens && (
          <span className={`seg-glass${travelling ? ' travelling' : ''}`} aria-hidden="true"
                style={{ transform: `translateX(${lens.x}px)`, width: `${lens.w}px` }}>
            {/* Keyed on the value so a second change restarts the stretch instead of finding the
                class already applied and doing nothing. */}
            <span key={value} className="seg-lens" />
          </span>
        )}
        {items.map((it) => (
          <button key={it.id} type="button" role="tab" data-seg={it.id}
                  aria-selected={value === it.id} tabIndex={value === it.id ? 0 : -1}
                  title={it.title} aria-label={it.ariaLabel}
                  className={`seg-item${value === it.id ? ' on' : ''}`}
                  onClick={() => onChange(it.id)}>{it.label}</button>
        ))}
      </div>
    </div>
  );
}
