import { useEffect, useState } from 'react';

import { type PanelDecl, fillTemplate, initialValues, missingArgFields, missingFields, toolArgs } from '../panels';

// A panel a plugin declared as elements (stage 118), drawn with the page's own controls. A
// prompt button puts its question in the composer; the user reads it and sends it, so nothing
// runs that the user did not see. A tool button (stage 187) runs the plugin's tool when pressed:
// the press is the user's own, and the call takes the agent's path, guards included.

export function DeclaredPanel({ panel, onPrompt, onRunTool, busy }: {
  panel: PanelDecl;
  onPrompt: (text: string) => void;
  /** Runs a tool button's call; a page without it draws tool buttons disabled. */
  onRunTool?: (tool: string, args: Record<string, unknown>, label: string) => void;
  busy?: boolean;
}) {
  const elements = panel.elements || [];
  const [values, setValues] = useState<Record<string, string>>(() => initialValues(elements));
  useEffect(() => { setValues(initialValues(panel.elements || [])); }, [panel]);
  const set = (id: string, v: string) => setValues((prev) => ({ ...prev, [id]: v }));
  const labelOf = (id: string) => {
    const el = elements.find((e) => (e.type === 'input' || e.type === 'choice' || e.type === 'source') && e.id === id);
    return el && 'label' in el ? el.label.toLowerCase() : id;
  };
  return (
    <div className="declpanel" aria-label={panel.title}>
      <div className="declpanel-title">{panel.title}</div>
      {elements.map((el, i) => {
        if (el.type === 'text') return <p key={i} className="declpanel-text">{el.text}</p>;
        if (el.type === 'input') {
          return (
            <label key={el.id} className="declpanel-field">{el.label}
              <input type="text" value={values[el.id] || ''} placeholder={el.placeholder}
                     onChange={(e) => set(el.id, e.target.value)} />
            </label>
          );
        }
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
        return null;
      })}
      <div className="declpanel-actions">
        {elements.map((el, i) => {
          if (el.type !== 'button') return null;
          if (el.action === 'tool') {
            const need = missingArgFields(el, values);
            return (
              <button key={i} type="button" className="rsbtn" disabled={busy || !onRunTool || need.length > 0}
                      title={need.length ? `Fill in ${need.map(labelOf).join(' and ')} first`
                                         : `Runs ${el.tool} now, without asking the agent`}
                      onClick={() => onRunTool?.(el.tool, toolArgs(el, values), el.label)}>{el.label}</button>
            );
          }
          const missing = missingFields(el.template, values);
          return (
            <button key={i} type="button" className="rsbtn" disabled={busy || missing.length > 0}
                    title={missing.length ? `Fill in ${missing.map(labelOf).join(' and ')} first`
                                          : fillTemplate(el.template, values)}
                    onClick={() => onPrompt(fillTemplate(el.template, values))}>{el.label}</button>
          );
        })}
      </div>
    </div>
  );
}
