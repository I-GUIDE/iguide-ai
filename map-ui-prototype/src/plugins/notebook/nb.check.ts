// The notebook pane's helpers (nb.ts). Run: npm run check:notebook
import { highlightPython, isPython, type Token } from './highlight';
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

// Syntax colours (highlight.ts). The rule that matters: the tokens, joined, are the source.
const kinds = (src: string, k: Token['k']) => highlightPython(src).filter((t) => t.k === k).map((t) => t.t);
const samples = [
  'import math\nr = math.sqrt(16)  # four\nprint(f"r is {r}")\n',
  '%time y = 1\n!pip install shapely\n    %matplotlib inline\nx = 3 % 2\n',
  '@decorator.attr\ndef area(r: float = 1.5e-3) -> float:\n    """Docstring with # and %\n    across lines"""\n    return 3.14 * r ** 2\n',
  "s = 'it\\'s' + r'\\d+' + b'x' + 'unterminated\nclass A(object): pass\nn = 0x1F + 1_000 + .5j\n",
  'text = """never closed\n# not a comment\n',
  '', '\n\n', 'a != b and not c',
];
eq('the tokens, joined, are always the source', samples.map((s) => highlightPython(s).map((t) => t.t).join('') === s),
   samples.map(() => true));
eq('keywords and builtins', [kinds('import math\nfor i in range(3): pass', 'kw'), kinds('print(len(x))', 'builtin')],
   [['import', 'for', 'in', 'pass'], ['print', 'len']]);
eq('a comment, and a # inside a string is not one', [kinds('x = 1  # one', 'com'), kinds('s = "a # b"', 'com')], [['# one'], []]);
eq('strings, prefixes and docstrings', kinds("a = f'x{y}' + r\"\\d\" + '''t\nu'''", 'str'), ["f'x{y}'", 'r"\\d"', "'''t\nu'''"]);
eq('numbers', kinds('n = 42 + 1.5e-3 + 0xff + .5j + x1', 'num'), ['42', '1.5e-3', '0xff', '.5j']);
eq('a defined name and a decorator', [kinds('def area(r):\nclass Box:', 'def'), kinds('@lru_cache\ndef f(): pass', 'deco')],
   [['area', 'Box'], ['@lru_cache']]);
eq('magics and shell lines at a line start, not % as an operator',
   [kinds('%time y = 1\n  !ls\nx = 3 % 2', 'magic'), kinds('x = 3 % 2', 'magic')], [['%time y = 1', '  !ls'], []]);
eq('an unterminated string runs to the end of its line, or a triple to the end',
   [kinds("a = 'open\nb = 1", 'str'), kinds('a = """open\nb = 1', 'str')], [["'open"], ['"""open\nb = 1']]);
eq('a notebook whose kernel is not Python is not coloured as Python',
   [isPython(undefined), isPython({ kernelspec: { language: 'python' } }), isPython({ language_info: { name: 'R' } })],
   [true, true, false]);

if (failed) { console.error(`\n${failed} notebook check(s) failed`); process.exit(1); }
console.log('\nall notebook checks passed');
