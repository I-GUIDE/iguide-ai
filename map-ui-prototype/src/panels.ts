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
  | { type: 'input'; id: string; label: string; placeholder?: string; default?: string }
  | { type: 'choice'; id: string; label: string; options: { value: string; label: string }[]; default?: string }
  /** A block of text the user edits, such as a notebook cell's source (stage NB1). */
  | { type: 'source'; id: string; label: string; language?: 'python' | 'markdown' | 'text' }
  | { type: 'button'; label: string; action: 'prompt'; template: string }
  | { type: 'button'; label: string; action: 'tool'; tool: string; args: Record<string, string | number | boolean> }
  | MapButton
  | TableElement
  | LayerView;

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
  slot: 'composer' | 'sidebar';
  widget?: string;
  elements?: PanelElement[];
  /** A widget's declared controls (stage NB1): what its buttons may run or stage, in the shapes
   *  of `elements`. The widget draws them its own way; the server runs only what they declare. */
  controls?: PanelElement[];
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
    if (el.type === 'input') out[el.id] = el.default || '';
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
