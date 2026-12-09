// Syntax colours for a notebook's code cells. A small Python tokenizer, not a library: the pane
// shows Python notebooks, and a dependency would change the lock the deployment builds from. Pure
// functions only, so `nb.check.ts` holds them to their one rule: the tokens, joined, are exactly the
// source, character for character, so nothing the user wrote is lost or reordered on screen.

export type TokenKind =
  | 'kw' | 'builtin' | 'str' | 'num' | 'com' | 'deco' | 'def' | 'magic' | 'op' | 'plain';

export interface Token { t: string; k: TokenKind }

const KEYWORDS = new Set((
  'False None True and as assert async await break class continue def del elif else except finally '
  + 'for from global if import in is lambda nonlocal not or pass raise return try while with yield '
  + 'match case').split(' '));

const BUILTINS = new Set((
  'abs all any ascii bin bool breakpoint bytearray bytes callable chr classmethod compile complex '
  + 'delattr dict dir divmod enumerate eval exec filter float format frozenset getattr globals hasattr '
  + 'hash help hex id input int isinstance issubclass iter len list locals map max memoryview min next '
  + 'object oct open ord pow print property range repr reversed round set setattr slice sorted '
  + 'staticmethod str sum super tuple type vars zip self cls Exception ValueError TypeError KeyError '
  + 'IndexError RuntimeError NameError ImportError AttributeError FileNotFoundError').split(' '));

// One alternative per token class; the earliest match wins, and at one position the first
// alternative listed. Strings come before names so that a prefix such as r'…' or f"…" is read as
// one string, and a string or comment is consumed whole, so a '#' or a '%' inside one is not read
// again. A line IPython reads as a magic or a shell command (%time, %%bash, !pip) is not Python.
const TOKEN = new RegExp([
  '(^[ \\t]*(?:%%?|!)[^\\n]*)',                                                      // 1 magic
  '(#[^\\n]*)',                                                                      // 2 comment
  '((?:[rRbBuUfF]{1,2})?(?:"""[\\s\\S]*?(?:"""|(?![\\s\\S]))|\'\'\'[\\s\\S]*?(?:\'\'\'|(?![\\s\\S]))'
    + '|"(?:\\\\.|[^"\\\\\\n])*"?|\'(?:\\\\.|[^\'\\\\\\n])*\'?))',                   // 3 string
  '(\\b(?:0[xX][0-9a-fA-F_]+|0[oO][0-7_]+|0[bB][01_]+|\\d[\\d_]*\\.?[\\d_]*(?:[eE][+-]?\\d+)?[jJ]?)'
    + '|\\.\\d[\\d_]*(?:[eE][+-]?\\d+)?[jJ]?)',                                      // 4 number
  '([A-Za-z_][A-Za-z0-9_]*)',                                                        // 5 name
  '(@[A-Za-z_][\\w.]*)',                                                             // 6 decorator
  '([-+*/%=<>!&|^~:]+|[()[\\]{},.;])',                                               // 7 operator
].join('|'), 'gm');

function push(out: Token[], t: string, k: TokenKind) {
  if (!t) return;
  const last = out[out.length - 1];
  if (last && last.k === k) last.t += t; else out.push({ t, k });
}

/** Python source as coloured tokens. Joined, the tokens are the source unchanged. */
export function highlightPython(source: string): Token[] {
  const out: Token[] = [];
  let i = 0;
  let afterDef = false;
  TOKEN.lastIndex = 0;
  for (let m = TOKEN.exec(source); m; m = TOKEN.exec(source)) {
    const [text, magic, com, str, num, name, deco] = m;
    if (!text) { TOKEN.lastIndex += 1; continue; }      // an empty match must not stall the scan
    push(out, source.slice(i, m.index), 'plain');
    if (magic) push(out, text, 'magic');
    else if (com) push(out, text, 'com');
    else if (str) push(out, text, 'str');
    else if (num) push(out, text, 'num');
    else if (name) push(out, text, afterDef ? 'def' : KEYWORDS.has(text) ? 'kw' : BUILTINS.has(text) ? 'builtin' : 'plain');
    else if (deco) push(out, text, 'deco');
    else push(out, text, 'op');
    afterDef = !!name && (text === 'def' || text === 'class');
    i = m.index + text.length;
  }
  push(out, source.slice(i), 'plain');
  return out;
}

/** Whether a notebook's code is Python: its kernel's language, when the notebook says one. */
export function isPython(metadata: Record<string, unknown> | undefined): boolean {
  const md = (metadata || {}) as { kernelspec?: { language?: unknown }; language_info?: { name?: unknown } };
  const lang = md.language_info?.name ?? md.kernelspec?.language;
  return typeof lang !== 'string' || lang.toLowerCase() === 'python' || lang.toLowerCase() === 'ipython';
}
