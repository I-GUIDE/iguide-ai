// Panels a plugin declares in its manifest (plugin-system-plan.md, "Frontend contributions",
// level 1; architecture stage 118). The server validates them (plugins/manifest.validate_panel);
// this draws them with the page's own components, so no plugin code runs in the browser.
//
// Two forms: a `widget` the page ships, named by the plugin (rs-embed's operations), or a list
// of `elements`. A button's prompt is built from the fields and put in the composer for the user
// to read and send. A `tool` button (stage 187) runs one of the plugin's own tools with arguments
// built from the fields, through the agent's own path (agent_runtime/panel_run.py). A widget's
// `controls` (stage NB1) are the same shapes, drawn by the widget.

export type PanelElement =
  | { type: 'text'; text: string }
  | InputElement
  | { type: 'choice'; id: string; label: string; options: { value: string; label: string }[]; default?: string }
  /** A block of text the user edits, such as a notebook cell's source (stage NB1). */
  | { type: 'source'; id: string; label: string; language?: 'python' | 'markdown' | 'text' }
  | { type: 'button'; label: string; action: 'prompt'; template: string }
  | { type: 'button'; label: string; action: 'tool'; tool: string; args: Record<string, string | number | boolean> }
  | MapButton
  | TableElement
  | LayerView;

/** One line the user fills in (stage 118). Since stage 230 it has a `kind`: text (the default), a
 *  number or a date (each with an optional `min` and `max`), or an area: the region drawn on the
 *  map, written `west,south,east,north` in degrees, with no default. The server checks a value of
 *  a typed field again when a button runs a tool (manifest.field_value), so `fieldProblem` is only
 *  how the page says it first. */
export interface InputElement {
  type: 'input'; id: string; label: string; placeholder?: string;
  kind?: 'text' | 'number' | 'date' | 'area';
  default?: string | number; min?: number | string; max?: number | string;
}

const DATE = /^\d{4}-\d{2}-\d{2}$/;
const numberOf = (v: string): number | null => {
  const t = v.trim();
  if (!t || !/^[+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?$/.test(t)) return null;
  const n = Number(t); return Number.isFinite(n) ? n : null;
};
const dateOf = (v: string): string | null => {
  const t = v.trim();
  if (!DATE.test(t)) return null;
  const d = new Date(`${t}T00:00:00Z`);
  return !Number.isNaN(d.getTime()) && d.toISOString().slice(0, 10) === t ? t : null;
};

/** Why *value* is not one a typed field holds, in the server's words, or null when it is (an
 *  empty value is a missing one, not a wrong one). A text field takes anything. */
export function fieldProblem(el: InputElement, value: string): string | null {
  const kind = el.kind || 'text';
  if (kind === 'text' || !value.trim()) return null;
  if (kind === 'number') {
    const n = numberOf(value);
    if (n === null) return `${JSON.stringify(value.trim())} is not a number`;
    if (el.min !== undefined && n < Number(el.min)) return `${n} is below min ${el.min}`;
    if (el.max !== undefined && n > Number(el.max)) return `${n} is above max ${el.max}`;
    return null;
  }
  if (kind === 'date') {
    const d = dateOf(value);
    if (d === null) return `${JSON.stringify(value.trim())} is not a date written YYYY-MM-DD`;
    if (el.min !== undefined && d < String(el.min)) return `${d} is before min ${el.min}`;
    if (el.max !== undefined && d > String(el.max)) return `${d} is after max ${el.max}`;
    return null;
  }
  const parts = value.split(',').map(numberOf);
  if (parts.length !== 4 || parts.some((p) => p === null)) return 'not an area written west,south,east,north in degrees';
  const [w, s, e, n] = parts as number[];
  if (Math.abs(w) > 180 || Math.abs(e) > 180) return "an area's longitude must be between -180 and 180";
  if (Math.abs(s) > 90 || Math.abs(n) > 90) return "an area's latitude must be between -90 and 90";
  if (w >= e) return "an area's west is not less than east";
  if (s >= n) return "an area's south is not less than north";
  return null;
}

/** A box `[west, south, east, north]` as an area field's value: degrees to 5 decimals (about a
 *  metre), the form the server reads. */
export function areaText(bbox: [number, number, number, number]): string {
  return bbox.map((v) => String(Number(v.toFixed(5)))).join(',');
}

/** The fields *ids* names whose value is wrong for its kind, with why: what keeps a button off. */
export function wrongFields(elements: PanelElement[], values: Record<string, string>, ids: string[]):
    { id: string; label: string; problem: string }[] {
  return elements.flatMap((el) => {
    if (el.type !== 'input' || !ids.includes(el.id)) return [];
    const problem = fieldProblem(el, values[el.id] || '');
    return problem ? [{ id: el.id, label: el.label, problem }] : [];
  });
}

/** The fields a button reads: its template's, or its arguments'. */
export function buttonFields(el: PanelElement): string[] {
  if (el.type !== 'button') return [];
  const texts = el.action === 'prompt' ? [el.template]
    : el.action === 'tool' ? Object.values(el.args).filter((v): v is string => typeof v === 'string') : [];
  return [...new Set(texts.flatMap((t) => [...t.matchAll(PLACEHOLDER)].map((m) => m[1])))];
}

/** The layers on the map that `layers` names, each with a switch to show or hide it (`layers`), or
 *  their legends (`legend`) (stage 226). A live view the page draws from its own layer state; it
 *  takes no placeholders. Drawn by whichever page plugin fills `panel.elements` for its type. */
export interface LayerView {
  type: 'layers' | 'legend'; label?: string;
  layers: { tool?: string | string[]; source?: string; label?: string; group?: string };
}

/** The latest result of one of the panel's tool buttons, as a table (stage 223). `rows` names
 *  the result's list of objects, dotted for a nested one; without it the result is one row. */
export interface TableElement {
  type: 'table'; tool: string; label?: string; rows?: string;
  columns: { key: string; label: string }[];
}

/** At most this many rows are drawn; the rest are counted. */
export const TABLE_ROWS = 50;

const at = (v: any, path: string) => path.split('.').reduce((o, k) => (o != null && typeof o === 'object' ? o[k] : undefined), v);

function cell(v: unknown): string {
  if (v === null || v === undefined || v === '') return '—';
  if (typeof v === 'number') return Number.isInteger(v) ? v.toLocaleString('en-US') : v.toLocaleString('en-US', { maximumFractionDigits: 2 });
  if (typeof v === 'object') { const t = JSON.stringify(v); return t.length > 80 ? `${t.slice(0, 79)}…` : t; }
  return String(v);
}

/** A table's cells from a tool's result text, as text (never markup), or why there are none. */
export function tableOf(el: TableElement, content: string):
    { head: string[]; rows: string[][]; more: number } | { problem: string } {
  let data: any;
  try { data = JSON.parse(content); } catch { return { problem: 'The result is not JSON, so there is no table to draw.' }; }
  const picked = el.rows ? at(data, el.rows) : data;
  const list = Array.isArray(picked) ? picked : picked && typeof picked === 'object' ? [picked] : null;
  if (!list) return { problem: el.rows ? `The result has no ${el.rows}.` : 'The result has no rows.' };
  const objs = list.filter((r) => r && typeof r === 'object');
  return { head: el.columns.map((c) => c.label),
           rows: objs.slice(0, TABLE_ROWS).map((r) => el.columns.map((c) => cell(at(r, c.key)))),
           more: Math.max(0, objs.length - TABLE_ROWS) };
}

export type ToolButton = Extract<PanelElement, { action: 'tool' }>;

/** A button that changes layers already on the map (stage 221). The page applies it as it
 *  applies a press in the layer panel; nothing reaches the server. Its `layers` match as a
 *  user's layer rules do: what drew a layer (`tool`, one name or several), its `source`, a part
 *  of its `label`, its `group`. Text may name a field ({name}). */
export interface MapButton {
  type: 'button'; label: string; action: 'map';
  map: {
    action: 'show' | 'hide' | 'show_only' | 'remove' | 'bring_to_front' | 'send_to_back' | 'zoom_to'
      | 'group' | 'ungroup' | 'opacity' | 'color';
    layers: { tool?: string | string[]; source?: string; label?: string; group?: string };
    label?: string; value?: number; color?: string;
  };
}

/** The fields a map button's text still needs. */
export function missingMapFields(button: MapButton, values: Record<string, string>): string[] {
  const texts = [button.map.label, ...Object.entries(button.map.layers)
    .filter(([k]) => k !== 'tool').map(([, v]) => v as string)];
  return [...new Set(texts.flatMap((t) => (typeof t === 'string' ? missingFields(t, values) : [])))];
}

/** A map button's change with each {field} filled. */
export function fillMapButton(button: MapButton, values: Record<string, string>): MapButton['map'] {
  const m = button.map;
  const layers = Object.fromEntries(Object.entries(m.layers).map(([k, v]) =>
    [k, typeof v === 'string' ? fillTemplate(v, values) : v]));
  return { ...m, layers, ...(m.label !== undefined ? { label: fillTemplate(m.label, values) } : {}) };
}

export interface PanelDecl {
  title: string;
  slot: 'composer' | 'sidebar' | 'map' | 'answer';
  widget?: string;
  elements?: PanelElement[];
  /** A widget's declared controls (stage NB1): what its buttons may run or stage, in the shapes
   *  of `elements`. The widget draws them its own way; the server runs only what they declare. */
  controls?: PanelElement[];
}

/** Where an open panel is drawn (stage 227). A `map` panel is a card over the map where the page
 *  has a map to put it on (`places`, the keys of the tools plugin's `panel.places` slot), and above
 *  the composer where it has not. A user's own plugin draws a `sidebar` panel above the composer
 *  too, as since stage 222: its row in Installed has no room for one. */
export type PanelPlace = 'composer' | 'sidebar' | 'map' | 'answer';
export function panelPlace(panel: Pick<PanelDecl, 'slot'>, places: ReadonlySet<string>,
                           user = false): PanelPlace {
  if (panel.slot === 'answer') return 'answer';
  if (panel.slot === 'map') return places.has('map') ? 'map' : 'composer';
  if (panel.slot === 'sidebar' && !user) return 'sidebar';
  return 'composer';
}

/** What an Open button's tooltip says about where the panel goes. */
export const PLACE_WORDS: Record<PanelPlace, string> = {
  composer: 'shown above the message box', sidebar: 'shown here', map: 'shown on the map',
  answer: 'shown under each answer that used it',
};

/** A panel under an answer (stage 229): one per plugin whose tool returned a result in the turn,
 *  with the latest result of each of its tools for the panel's tables. Saved with the message, so
 *  a reopened conversation draws it again. */
export interface AnswerBlock { id: string; panel: PanelDecl; results: Record<string, string> }

/** The most of one result kept on a message: a table draws at most TABLE_ROWS rows, and a saved
 *  conversation should not carry a tool's whole output twice. */
export const ANSWER_RESULT_CHARS = 20000;

/** The turn's blocks after a tool result: the owner of `tool` among the plugins with an answer
 *  panel, given as tool -> {id, panel}, gets the result; a tool no such plugin owns changes
 *  nothing. A result that is not a string is kept as JSON. */
export function addAnswerResult(blocks: AnswerBlock[], owners: ReadonlyMap<string, { id: string; panel: PanelDecl }>,
                                tool: string, result: unknown): AnswerBlock[] {
  const owner = owners.get(tool);
  if (!owner || owner.panel.slot !== 'answer') return blocks;
  let text = typeof result === 'string' ? result : JSON.stringify(result ?? null);
  if (text.length > ANSWER_RESULT_CHARS) text = text.slice(0, ANSWER_RESULT_CHARS);
  const i = blocks.findIndex((b) => b.id === owner.id);
  const block = i >= 0 ? blocks[i] : { id: owner.id, panel: owner.panel, results: {} };
  const next = { ...block, results: { ...block.results, [tool]: text } };
  return i >= 0 ? blocks.map((b, j) => (j === i ? next : b)) : [...blocks, next];
}

/** The answer blocks a message carries, or none (a message from before stage 229, or a field
 *  that is not a list of blocks). */
export function answerBlocksOf(m: unknown): AnswerBlock[] {
  const raw = (m as { panelBlocks?: unknown } | null)?.panelBlocks;
  return Array.isArray(raw) ? raw.filter((b): b is AnswerBlock =>
    !!b && typeof b === 'object' && typeof (b as AnswerBlock).id === 'string'
    && !!(b as AnswerBlock).panel && typeof (b as AnswerBlock).results === 'object') : [];
}

/** The widgets this repository ships as frontend plugins. A panel naming any other is not
 *  drawn. The page passes what it actually loaded (the `panel.widgets` slot), so a widget whose
 *  plugin was left out of the page is not offered either. */
export const KNOWN_WIDGETS = new Set(['rs-embed-operations', 'notebook']);

export function drawable(panel: PanelDecl | undefined | null,
                         widgets: { has(name: string): boolean } = KNOWN_WIDGETS): boolean {
  if (!panel) return false;
  if (panel.widget) return widgets.has(panel.widget);
  return Array.isArray(panel.elements) && panel.elements.length > 0;
}

const PLACEHOLDER = /\{([a-z][a-z0-9_]{0,31})\}/g;

/** The fields a template needs that are still empty. */
export function missingFields(template: string, values: Record<string, string>): string[] {
  return [...template.matchAll(PLACEHOLDER)].map((m) => m[1]).filter((id) => !(values[id] || '').trim());
}

/** The template with each {field} replaced by its value, trimmed. */
export function fillTemplate(template: string, values: Record<string, string>): string {
  return template.replace(PLACEHOLDER, (_m, id: string) => (values[id] || '').trim());
}

/** Every field's starting value: its default, else the first option, else empty. */
export function initialValues(elements: PanelElement[]): Record<string, string> {
  const out: Record<string, string> = {};
  for (const el of elements) {
    if (el.type === 'input') out[el.id] = el.default === undefined || el.default === null ? '' : String(el.default);
    if (el.type === 'source') out[el.id] = '';
    if (el.type === 'choice') out[el.id] = el.default || el.options[0]?.value || '';
  }
  return out;
}

/** The fields a tool button's arguments need that are still empty. */
export function missingArgFields(button: ToolButton, values: Record<string, string>): string[] {
  return Object.values(button.args).flatMap((v) => (typeof v === 'string' ? missingFields(v, values) : []));
}

/** A tool button's arguments with each {field} filled. A literal number or true/false is sent
 *  as it is; a value left empty is not sent, so the tool's own default applies. */
export function toolArgs(button: ToolButton, values: Record<string, string>): Record<string, string | number | boolean> {
  const out: Record<string, string | number | boolean> = {};
  for (const [k, v] of Object.entries(button.args)) {
    const filled = typeof v === 'string' ? fillTemplate(v, values) : v;
    if (filled !== '') out[k] = filled;
  }
  return out;
}

/** The panel's elements in their declared order, each run of consecutive buttons as one row
 *  (stage 223). Until then every button was gathered into one row at the end, so a line of text
 *  that introduces two buttons stood above all of them. */
export type PanelRow =
  | { row: 'buttons'; items: { el: Extract<PanelElement, { type: 'button' }>; i: number }[] }
  | { row: 'one'; el: Exclude<PanelElement, { type: 'button' }>; i: number };

export function panelRows(elements: PanelElement[]): PanelRow[] {
  const rows: PanelRow[] = [];
  elements.forEach((el, i) => {
    if (el.type !== 'button') { rows.push({ row: 'one', el, i }); return; }
    const last = rows[rows.length - 1];
    if (last && last.row === 'buttons') last.items.push({ el, i });
    else rows.push({ row: 'buttons', items: [{ el, i }] });
  });
  return rows;
}
