import { type RefObject, useEffect, useLayoutEffect, useState } from 'react';

/** A message box as tall as what is typed in it, to `maxRows` lines, and scrolling past that. The
 *  chat's composer and the box of a change's conversation (stage 347) are this one box. */
export function useGrow(ref: RefObject<HTMLTextAreaElement>, text: string, maxRows: number): void {
  // As wide as it is now: a plugin's button that comes later, a turned phone or a dragged seam changes
  // how the same text breaks (stage 364).
  const [width, setWidth] = useState(0);
  useEffect(() => {
    const el = ref.current;
    if (!el) return undefined;
    const resized = new ResizeObserver(() => setWidth(el.clientWidth));
    resized.observe(el);
    return () => resized.disconnect();
  }, [ref]);
  // Runs before paint, so a staged question that needs three lines is never shown at one and
  // then jumped. Measured from the element's own computed style rather than from hardcoded
  // pixels, so changing the composer's font or padding cannot silently move the ceiling.
  useLayoutEffect(() => {
    const el = ref.current;
    if (!el) return;
    const cs = getComputedStyle(el);
    const line = parseFloat(cs.lineHeight) || 22;
    const max = line * maxRows
      + parseFloat(cs.paddingTop) + parseFloat(cs.paddingBottom);
    const wasScrolledTo = el.scrollTop;
    // Collapse first. scrollHeight on an element already tall enough reports the ELEMENT, not
    // the content, so without this the box would only ever grow and never shrink back — most
    // visibly after sending, when the text is gone but the height would remain.
    el.style.height = 'auto';
    const needed = el.scrollHeight;
    el.style.height = `${Math.min(needed, max)}px`;
    // Only scroll once the ceiling is actually reached; below it there is nothing to scroll and
    // a permanent scrollbar steals a few pixels from the text on some platforms.
    el.style.overflowY = needed > max ? 'auto' : 'hidden';
    if (needed > max) {
      // Measuring costs the scroll position: collapsing to `auto` removes the overflow, which
      // zeroes scrollTop, and past the ceiling that leaves the caret off-screen BELOW. That is
      // the same "cannot see what you are typing" the fixed height caused, just at the other
      // end. Typing at the end is the common case and wants the bottom; an edit in the middle
      // wants the view it already had.
      const atEnd = el.selectionStart === el.value.length
        && el.selectionEnd === el.value.length;
      el.scrollTop = atEnd ? el.scrollHeight : wasScrolledTo;
    }
  }, [text, ref, maxRows, width]);
}
