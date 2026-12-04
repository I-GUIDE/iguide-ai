// The notebook pane's helpers (nb.ts). Run: npm run check:notebook
import { cellsArg, htmlFrame, htmlHeight, markdownBlocks, shown, spans, stripAnsi } from './nb';

let failed = 0;
const eq = (name: string, got: unknown, want: unknown) => {
  const ok = JSON.stringify(got) === JSON.stringify(want);
  if (!ok) { failed += 1; console.error(`✗ ${name}\n   got  ${JSON.stringify(got)}\n   want ${JSON.stringify(want)}`); }
  else console.log(`✓ ${name}`);
};

eq('a stream is text, stderr marked', shown({ output_type: 'stream', name: 'stderr', text: ['a\n', 'b'] }),
   [{ kind: 'text', text: 'a\nb', stream: 'stderr' }]);
eq('an error drops the terminal colours', shown({ output_type: 'error', ename: 'ZeroDivisionError', evalue: 'division by zero',
                                                 traceback: ['\u001b[0;31mZeroDivisionError\u001b[0m'] }),
   [{ kind: 'error', title: 'ZeroDivisionError: division by zero', text: 'ZeroDivisionError' }]);
eq('an image wins over its text', shown({ output_type: 'display_data', data: { 'image/png': 'iVBOR\nw0', 'text/plain': '<Figure>' } }),
   [{ kind: 'image', src: 'data:image/png;base64,iVBORw0', alt: '<Figure>' }]);
const svg = shown({ output_type: 'display_data', data: { 'image/svg+xml': '<svg onload="x()"/>' } })[0];
eq('an SVG is an <img> from a data URL, never markup in the page',
   svg.kind === 'image' && svg.src.startsWith('data:image/svg+xml;charset=utf-8,%3Csvg'), true);
eq('HTML is kept for a frame, not drawn', shown({ output_type: 'execute_result', data: { 'text/html': '<table/>', 'text/plain': 'df' } }),
   [{ kind: 'html', html: '<table/>' }]);
const doc = htmlFrame('<script>alert(1)</script>');
eq("the frame's policy loads nothing", doc.includes("default-src 'none'") && !doc.includes('script-src'), true);
eq('plain text when that is all there is', shown({ output_type: 'execute_result', data: { 'text/plain': '42' } }),
   [{ kind: 'text', text: '42' }]);
eq('an output with nothing to show shows nothing', shown({ output_type: 'display_data', data: {} }), []);
eq('ANSI codes go', stripAnsi('\u001b[1;32mok\u001b[0m'), 'ok');
eq('markdown blocks', markdownBlocks('# Title\n\nSome *text* here\nand more.\n\n- one\n- two\n\n```\ncode\n```'), [
  { kind: 'h', level: 1, text: 'Title' }, { kind: 'p', text: 'Some *text* here and more.' },
  { kind: 'li', text: 'one', ordered: false }, { kind: 'li', text: 'two', ordered: false }, { kind: 'code', text: 'code' }]);
eq('a tag in markdown stays text', markdownBlocks('<img src=x onerror=alert(1)>'), [{ kind: 'p', text: '<img src=x onerror=alert(1)>' }]);
eq('inline spans', spans('a **b** `c` *d*'), [{ t: 'a ' }, { t: 'b', b: true }, { t: ' ' }, { t: 'c', code: true }, { t: ' ' }, { t: 'd', i: true }]);
eq('a six-row table gets about its own height, bounded', [htmlHeight('<table>' + '<tr><td>1</td></tr>'.repeat(6) + '</table>'), htmlHeight('<tr>'.repeat(999))], [152, 420]);
eq('"Run all" sends no cells; one cell its index', [cellsArg(), cellsArg(3)], ['', '3']);

if (failed) { console.error(`\n${failed} notebook check(s) failed`); process.exit(1); }
console.log('\nall notebook checks passed');
