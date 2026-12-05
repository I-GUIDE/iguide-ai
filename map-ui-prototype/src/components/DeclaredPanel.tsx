import { useEffect, useState } from 'react';

import { type PanelDecl, fillMapButton, fillTemplate, initialValues, missingArgFields, missingFields, missingMapFields, toolArgs } from '../panels';
import { host } from '../shell/host';

// A panel a plugin declared as elements (stage 118), drawn with the page's own controls. A
// prompt button puts its question in the composer; the user reads it and sends it, so nothing
// runs that the user did not see. A tool button (stage 187) runs the plugin's tool when pressed:
// the press is the user's own, and the call takes the agent's path, guards included. A map button
// (stage 221) changes layers already on the map, through whichever page plugin fills the
// `panel.actions` slot for `map`; it says below the buttons what it did.

export function DeclaredPanel({ panel, onPrompt, onRunTool, onClose, busy }: {
  panel: PanelDecl;
  /** Closes the panel; drawn as a button beside its title when given. */
  onClose?: () => void;
  onPrompt: (text: string) => void;
  /** Runs a tool button's call; a page without it draws tool buttons disabled. */
  onRunTool?: (tool: string, args: Record<string, unknown>, label: string) => void;
  busy?: boolean;
}) {
  const elements = panel.elements || [];
  const [values, setValues] = useState<Record<string, string>>(() => initialValues(elements));
  useEffect(() => { setValues(initialValues(panel.elements || [])); }, [panel]);
  const set = (id: string, v: string) => setValues((prev) => ({ ...prev, [id]: v }));
  const [said, setSaid] = useState('');
  const labelOf = (id: string) => {
    const el = elements.find((e) => (e.type === 'input' || e.type === 'choice' || e.type === 'source') && e.id === id);
    return el && 'label' in el ? el.label.toLowerCase() : id;
  };
  return (
    <div className="declpanel" aria-label={panel.title}>
      <div className="declpanel-title">{panel.title}
        {onClose && <button type="button" className="declpanel-close" aria-label={`Close ${panel.title}`}
                            title="Close this panel" onClick={onClose}>×</button>}
      </div>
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
            <button key={i} type="button" className="rsbtn" disabled={busy || missing.length > 0}
                    title={missing.length ? `Fill in ${missing.map(labelOf).join(' and ')} first`
                                          : fillTemplate(el.template, values)}
                    onClick={() => onPrompt(fillTemplate(el.template, values))}>{el.label}</button>
          );
        })}
      </div>
      {said && <p className="declpanel-said" role="status">{said}</p>}
    </div>
  );
}
