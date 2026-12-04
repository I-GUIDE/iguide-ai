import { useState } from 'react';
import { resolveLegend } from './palette';
import { fillOpacityOf, hasFill } from './toDeckLayer';
import type { LayerArtifact } from '../../contracts';
import { layerRows } from './layerHost';

export interface SelectedFeature {
  name: string;
  layerLabel: string;
  properties: Record<string, any>;
}

interface Props {
  layers: LayerArtifact[];
  selected: SelectedFeature | null;
  onToggleLayer: (id: string) => void;
  onRemoveLayer: (id: string) => void;
  onFitLayer: (id: string) => void;
  onSetOpacity?: (id: string, opacity: number) => void;
  // A group's header (stage 219): one press shows or hides its layers, and Ungroup takes the name
  // away. Without these the panel lists the layers flat, as before.
  onSetVisible?: (ids: string[], visible: boolean) => void;
  onUngroup?: (ids: string[]) => void;
  onClearSelection: () => void;
}

const SOURCE_COLORS: Record<string, string> = {
  kb: '#7c3aed', overpass: '#1aa37a', upload: '#d1495b', analysis: '#c98a1a',
};

const HIDDEN_KEYS = new Set(['geometry', 'geojson', 'contents-embedding']);

function fmtValue(v: any): string {
  if (v == null) return '';
  if (typeof v === 'object') { try { return JSON.stringify(v); } catch { return String(v); } }
  return String(v);
}

export function LeftPanel(p: Props) {
  // The layer whose name was clicked last: it shows its fill slider. A polygon drawn over other
  // results (a buffer over the schools inside it) can hide them; the slider lets the viewer see
  // through it whatever the agent chose.
  const [open, setOpen] = useState<string | null>(null);
  return (
    <aside className="leftpanel">
      <section className="lp-layers">
        <h3>Map layers <span className="cnt">{p.layers.length}</span></h3>
        {p.layers.length === 0 && <p className="lp-hint">No layers yet. Ask the agent for features, or upload data.</p>}
        <ul>
          {(p.onSetVisible ? layerRows(p.layers) : p.layers.map((layer) => ({ row: 'layer' as const, layer, grouped: false }))).map((r) => {
            if (r.row === 'group') {
              return (
                <li key={`group:${r.name}`} className={`lp-group${r.visible ? '' : ' off'}`}>
                  <button className="eye" title={r.visible ? 'Hide the group' : 'Show the group'}
                    aria-label={`${r.visible ? 'Hide' : 'Show'} group ${r.name}`}
                    onClick={() => p.onSetVisible!(r.ids, !r.visible)}>{r.visible ? '👁' : '⦰'}</button>
                  <span className="lname gname" title={r.name}>{r.name}</span>
                  <span className="cnt">{r.ids.length}</span>
                  {p.onUngroup && (
                    <button className="ungroup" title="Take these layers out of the group" aria-label={`Ungroup ${r.name}`}
                      onClick={() => p.onUngroup!(r.ids)}>Ungroup</button>
                  )}
                </li>
              );
            }
            const l = r.layer;
            const visible = l.visible !== false;
            // A raster is one image: it has no feature count and cannot be a sample.
            const n = l.kind === 'geojson' ? (l.data?.features?.length ?? 0) : null;
            const partial = l.kind === 'geojson' ? l.partial : undefined;
            return (
              <li key={l.id} className={`${visible ? '' : 'off'}${r.grouped ? ' grouped' : ''}`.trim()}>
                <button className="eye" title={visible ? 'Hide' : 'Show'} onClick={() => p.onToggleLayer(l.id)}>{visible ? '👁' : '⦰'}</button>
                <span className="dot" style={{ background: l.kind === 'geojson' && l.color
                  ? `rgb(${l.color[0]},${l.color[1]},${l.color[2]})` : SOURCE_COLORS[l.source] ?? '#888' }} />
                {/* The name is clipped to the panel width, so the title carries it in full —
                    otherwise two layers whose names differ past the ellipsis are unreadable. */}
                <button className="lname" title={`${l.label}\nZoom to layer`}
                  onClick={() => { p.onFitLayer(l.id); setOpen((o) => (o === l.id ? null : l.id)); }}>{l.label}</button>
                <span className="cnt" title={partial ? `sample of ${partial.total}` : undefined}>
                  {partial ? `${partial.shown}/${partial.total}` : (n ?? "img")}
                </span>
                <button className="x" title="Remove" onClick={() => p.onRemoveLayer(l.id)}>×</button>
                {p.onSetOpacity && (l.kind === 'raster' || (open === l.id && hasFill(l))) && (
                  <label className="lp-opacity" title={l.kind === 'raster' ? 'Layer opacity' : 'Fill opacity'}>
                    <input type="range" min={0} max={1} step={0.05}
                      aria-label={`${l.label} opacity`}
                      value={fillOpacityOf(l)}
                      onChange={(e) => p.onSetOpacity!(l.id, Number(e.target.value))} />
                  </label>
                )}
                {/* A cluster map is unreadable without its key: "High-High" is a colour on the
                    map and nowhere else. Only categorical layers carry one. */}
                {/* A route's two markers mean nothing without a key either. */}
                {l.kind === 'geojson' && l.render === 'route' && !l.legend?.length && (
                  <ul className="lp-legend">
                    <li><span className="swatch" style={{ background: 'rgb(52,168,83)' }} /><span className="llabel">Start</span></li>
                    <li><span className="swatch" style={{ background: 'rgb(234,67,53)' }} /><span className="llabel">End</span></li>
                  </ul>
                )}
                {l.kind === 'geojson' && !!l.legend?.length && (
                  <ul className="lp-legend">
                    {resolveLegend(l.legend).map((e) => (
                      <li key={e.label}>
                        <span className="swatch" style={{ background: `rgba(${e.color[0]},${e.color[1]},${e.color[2]},${e.color[3] / 255})` }} />
                        <span className="llabel" title={e.label}>{e.label}</span>
                      </li>
                    ))}
                  </ul>
                )}
              </li>
            );
          })}
        </ul>
      </section>

      <section className="lp-feature">
        <h3>Selected feature{p.selected && <button className="x" title="Clear" onClick={p.onClearSelection}>×</button>}</h3>
        {!p.selected && <p className="lp-hint">Click a feature on the map to see its details.</p>}
        {p.selected && (
          <div className="fdetail">
            <div className="ftitle">{p.selected.name}</div>
            <div className="fsub">{p.selected.layerLabel}</div>
            <table className="ftable">
              <tbody>
                {Object.entries(p.selected.properties)
                  .filter(([k, v]) => !HIDDEN_KEYS.has(k) && v != null && v !== '')
                  .map(([k, v]) => (
                    <tr key={k}><th>{k}</th><td>{fmtValue(v)}</td></tr>
                  ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </aside>
  );
}
