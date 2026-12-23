import type { KeyboardEvent } from 'react';

/** Whether this key sends the message: Enter, where Shift+Enter begins a new line. The Enter that ends
 *  the composing of a character (Chinese, Japanese or Korean input) belongs to the input method. Safari
 *  reports that one after the composing has ended, with key code 229. */
export const enterSends = (e: KeyboardEvent): boolean =>
  e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing && e.keyCode !== 229;
