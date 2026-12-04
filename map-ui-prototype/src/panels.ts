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
  | { type: 'button'; label: string; action: 'tool'; tool: string; args: Record<string, string | number | boolean> };

export type ToolButton = Extract<PanelElement, { action: 'tool' }>;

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
