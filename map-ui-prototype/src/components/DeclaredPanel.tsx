import { useEffect, useState } from 'react';

import { type InputElement, type PanelDecl, type PanelElement, type TableElement, type ToolButton, buttonFields, fieldProblem, wrongFields, panelRows, fillMapButton, tableOf, fillTemplate, initialValues, missingArgFields, missingFields, missingMapFields, toolArgs } from '../panels';
import { host } from '../shell/host';

// A panel a plugin declared as elements (stage 118), drawn with the page's own controls. A
// prompt button puts its question in the composer; the user reads it and sends it, so nothing
// runs that the user did not see. A tool button (stage 187) runs the plugin's tool when pressed:
// the press is the user's own, and the call takes the agent's path, guards included. A map button
// (stage 221) changes layers already on the map, through whichever page plugin fills the
// `panel.actions` slot for `map`; it says below the buttons what it did.

export function DeclaredPanel({ panel, onPrompt, onRunTool, onClose, busy, results: given }: {
  panel: PanelDecl;
  /** Closes the panel; drawn as a button beside its title when given. */
  onClose?: () => void;
  onPrompt: (text: string) => void;
  /** Runs a tool button's call; a page without it draws tool buttons disabled. What it resolves
   *  to fills the panel's tables of that tool (stage 223). */
  onRunTool?: (tool: string, args: Record<string, unknown>, label: string) => Promise<{ status: string; content?: string } | null> | void;
  busy?: boolean;
  /** Results its tables start from: a turn's results of the plugin's tools, for a panel under an
   *  answer (stage 229). A tool button pressed in it replaces its tool's. */
  results?: Record<string, string>;
}) {
  const elements = panel.elements || [];
  const [values, setValues] = useState<Record<string, string>>(() => initialValues(elements));
  useEffect(() => { setValues(initialValues(panel.elements || [])); }, [panel]);
  const set = (id: string, v: string) => setValues((prev) => ({ ...prev, [id]: v }));
  const [said, setSaid] = useState('');
  // The latest result of each tool this panel ran, for its tables (stage 223).
  const [results, setResults] = useState<Record<string, string>>(() => given ?? {});
  useEffect(() => { setResults(given ?? {}); }, [panel, given]);
  const runTool = async (tool: string, args: Record<string, unknown>, label: string) => {
    const res = await onRunTool?.(tool, args, label);
    if (res && res.status === 'ran' && typeof res.content === 'string') {
      setResults((prev) => ({ ...prev, [tool]: res.content as string }));
    }
  };
  const labelOf = (id: string) => {
    const el = elements.find((e) => (e.type === 'input' || e.type === 'choice' || e.type === 'source') && e.id === id);
    return el && 'label' in el && el.label ? el.label.toLowerCase() : id;
  };
  const field = (el: PanelElement, i: number) => {
    if (el.type === 'text') return <p key={i} className="declpanel-text">{el.text}</p>;
    if (el.type === 'input') return <Field key={el.id} el={el} value={values[el.id] || ''} set={(v) => set(el.id, v)} />;
    if (el.type === 'source') {
      return (
        <label key={el.id} className="declpanel-field">{el.label}
          <textarea value={values[el.id] || ''} rows={5} spellCheck={false} className="declpanel-source"
                    onChange={(e) => set(el.id, e.target.value)} />
        </label>
      );
    }
    if (el.type === 'choice') {
      return (
        <div key={el.id} className="declpanel-field" role="radiogroup" aria-label={el.label}>
          <span>{el.label}</span>
          <div className="declpanel-chips">
            {el.options.map((o) => (
              <button key={o.value} type="button" role="radio" aria-checked={values[el.id] === o.value}
                      className={`rschip ${values[el.id] === o.value ? 'on' : ''}`}
                      onClick={() => set(el.id, o.value)}>{o.label}</button>
            ))}
          </div>
        </div>
      );
    }
    if (el.type === 'layers' || el.type === 'legend') {
      // Drawn from the page's own layer state by whichever plugin fills `panel.elements` (the
      // map-buttons plugin, stage 226). A page without a map has none.
      const entry = host.keyed('panel.elements', el.type);
      const title = el.label ? <div className="declpanel-tabletitle">{el.label}</div> : null;
      if (!entry) return <div key={`v${i}`} className="declpanel-table">{title}<p className="declpanel-text muted">This page has no map.</p></div>;
      const Component = entry.Component;
      return <div key={`v${i}`} className="declpanel-table">{title}<Component el={el} values={values} shell={host.shell()} /></div>;
    }
    if (el.type === 'table') {
      return <ResultTable key={`t${i}`} el={el} content={results[el.tool]}
                          button={(elements.find((b) => b.type === 'button' && b.action === 'tool' && b.tool === el.tool) as ToolButton | undefined)?.label} />;
    }
    return null;
  };
  const button = (el: Extract<PanelElement, { type: 'button' }>, i: number) => {
    // A typed field it reads holding a value of the wrong kind keeps it off, saying why (stage 230).
    const wrong = wrongFields(elements, values, buttonFields(el));
    const wrongSaid = wrong.map((w) => `${w.label}: ${w.problem}`).join('; ');
    if (el.action === 'tool') {
      const need = missingArgFields(el, values);
      return (
        <button key={i} type="button" className="rsbtn" disabled={busy || !onRunTool || need.length > 0 || wrong.length > 0}
                title={need.length ? `Fill in ${need.map(labelOf).join(' and ')} first`
                                   : wrong.length ? wrongSaid
                                   : `Runs ${el.tool} now, without asking the agent`}
                onClick={() => { void runTool(el.tool, toolArgs(el, values), el.label); }}>{el.label}</button>
      );
    }
    if (el.action === 'map') {
      const handler = host.keyed('panel.actions', 'map');
      const need = missingMapFields(el, values);
      return (
        <button key={i} type="button" className="rsbtn" disabled={!handler || need.length > 0}
                title={!handler ? 'This page has no map'
                  : need.length ? `Fill in ${need.map(labelOf).join(' and ')} first`
                  : 'Changes the layers on the map now, without asking the agent'}
                onClick={() => handler && setSaid(handler.run({ ...el, map: fillMapButton(el, values) }, values, host.shell()))}>
          {el.label}</button>
      );
    }
    const missing = missingFields(el.template, values);
    return (
      <button key={i} type="button" className="rsbtn" disabled={busy || missing.length > 0 || wrong.length > 0}
              title={missing.length ? `Fill in ${missing.map(labelOf).join(' and ')} first`
                                    : wrong.length ? wrongSaid
                                    : fillTemplate(el.template, values)}
              onClick={() => onPrompt(fillTemplate(el.template, values))}>{el.label}</button>
    );
  };
  return (
    <div className="declpanel" aria-label={panel.title}>
      <div className="declpanel-title">{panel.title}
        {onClose && <button type="button" className="declpanel-close" aria-label={`Close ${panel.title}`}
                            title="Close this panel" onClick={onClose}>×</button>}
      </div>
      {panelRows(elements).map((r) => (r.row === 'buttons'
        ? <div key={`b${r.items[0].i}`} className="declpanel-actions">{r.items.map(({ el, i }) => button(el, i))}</div>
        : field(r.el, r.i)))}
      {said && <p className="declpanel-said" role="status">{said}</p>}
    </div>
  );
}

/** One line the user fills in, drawn for its kind (stage 230). A number and a date use the
 *  browser's own controls; an area is typed or taken from where this page keeps one (the region
 *  drawn on the map, `panel.fields`). A value of the wrong kind is said under the field. */
function Field({ el, value, set }: { el: InputElement; value: string; set: (v: string) => void }) {
  const kind = el.kind || 'text';
  const problem = fieldProblem(el, value);
  const source = kind === 'area' ? host.keyed('panel.fields', 'area') : undefined;
  const [none, setNone] = useState('');
  const take = () => {
    const got = source?.read(host.shell());
    if (got) { set(got); setNone(''); } else setNone(source?.empty || '');
  };
  const bound = (b: number | string | undefined) => (b === undefined ? undefined : String(b));
  return (
    <label className="declpanel-field">{el.label}
      <span className={kind === 'area' ? 'declpanel-area' : undefined}>
        <input type={kind === 'number' ? 'number' : kind === 'date' ? 'date' : 'text'} value={value}
               min={bound(el.min)} max={bound(el.max)} step={kind === 'number' ? 'any' : undefined}
               placeholder={el.placeholder || (kind === 'area' ? 'west,south,east,north' : undefined)}
               aria-invalid={problem ? true : undefined}
               onChange={(e) => { set(e.target.value); setNone(''); }} />
        {kind === 'area' && source && (
          <button type="button" className="rsbtn" title="Fill this from the region drawn on the map"
                  onClick={(e) => { e.preventDefault(); take(); }}>Use drawn area</button>
        )}
      </span>
      {(problem || none) && <span className="declpanel-text muted" role="status">{problem || none}</span>}
    </label>
  );
}

/** A table of a tool button's latest result (stage 223). Cells are text: a value from a tool is
 *  never drawn as markup. */
function ResultTable({ el, content, button }: { el: TableElement; content?: string; button?: string }) {
  const title = el.label ? <div className="declpanel-tabletitle">{el.label}</div> : null;
  if (content === undefined) {
    return <div className="declpanel-table">{title}<p className="declpanel-text muted">Press {button || 'its button'} to fill this table.</p></div>;
  }
  const t = tableOf(el, content);
  if ('problem' in t) return <div className="declpanel-table">{title}<p className="declpanel-text muted">{t.problem}</p></div>;
  return (
    <div className="declpanel-table">
      {title}
      <table>
        <thead><tr>{t.head.map((h, i) => <th key={i}>{h}</th>)}</tr></thead>
        <tbody>{t.rows.map((r, i) => <tr key={i}>{r.map((c, j) => <td key={j}>{c}</td>)}</tr>)}</tbody>
      </table>
      {t.more > 0 && <p className="declpanel-text muted">and {t.more} more</p>}
    </div>
  );
}
