// The Tools tab's filter (architecture stage 193.13): one text box over whichever list is shown,
// Installed or Market. A plugin matches when every word typed is in one of its texts: its name,
// what it is about, its tools, its author. Upper and lower case are the same; nothing is a pattern.

/** The words of a query: trimmed, lowercased, empty ones dropped. */
export function words(query: string): string[] {
  return query.toLowerCase().split(/\s+/).filter(Boolean);
}

/** Whether a plugin with these texts matches the query. An empty query matches everything. */
export function matches(query: string, texts: Array<string | null | undefined | string[]>): boolean {
  const want = words(query);
  if (!want.length) return true;
  const hay = texts.flatMap((t) => (Array.isArray(t) ? t : [t])).filter(Boolean).join('\n').toLowerCase();
  return want.every((w) => hay.includes(w));
}

/** The texts of a built-in row and of a skill or user plugin, for `matches`. */
export const builtinTexts = (r: { id: string; about?: string; tools?: string[]; kind?: string }) =>
  [r.id, r.about, r.tools, r.kind];
export const skillTexts = (s: { name: string; description?: string; tool?: string; author?: string; kind?: string }) =>
  [s.name, s.description, s.tool, s.author, s.kind];
