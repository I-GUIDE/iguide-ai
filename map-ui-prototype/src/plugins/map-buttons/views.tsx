// A panel's layer list and legend (architecture stage 226), drawn from the map's layer state. A
// switch is a press in the layer panel: the change goes through the layer host like any other.
import type { RGBA } from '../../contracts';
import type { LayerView } from '../../panels';
import { layerRows, legendBlocks } from '../map/panelAction';
import { changeLayers, fitLayer, useMap } from '../map/store';

const rgba = (c: RGBA) => `rgba(${c[0]},${c[1]},${c[2]},${c[3] / 255})`;

export function LayerList({ el }: { el: LayerView }) {
  const layers = useMap((s) => s.layers);
  const rows = layerRows(layers, el.layers);
  if (!rows.length) return <p className="declpanel-text muted">None on the map yet.</p>;
  return (
    <ul className="declpanel-layers">
      {rows.map((r) => (
        <li key={r.id}>
          <label className="tool-switch">
            <input type="checkbox" role="switch" checked={r.visible} aria-label={`Show ${r.label}`}
                   onChange={() => changeLayers({ action: r.visible ? 'hide' : 'show', ids: [r.id] })} />
            <span title={r.group ? `${r.label} (group ${r.group})` : r.label}>{r.label}</span>
          </label>
          <button type="button" className="declpanel-zoom" title={`Zoom to ${r.label}`} aria-label={`Zoom to ${r.label}`}
                  onClick={() => fitLayer(r.id)}>⤢</button>
        </li>
      ))}
    </ul>
  );
}

export function LegendView({ el }: { el: LayerView }) {
  const layers = useMap((s) => s.layers);
  const blocks = legendBlocks(layers, el.layers);
  if (!blocks.length) return <p className="declpanel-text muted">No layer on the map has a key to show yet.</p>;
  return (
    <div className="declpanel-legend">
      {blocks.map((b) => (
        <div key={b.id}>
          {blocks.length > 1 && <div className="declpanel-legend-layer">{b.label}</div>}
          <ul className="lp-legend">
            {b.entries.map((e) => (
              <li key={e.label}><span className="swatch" style={{ background: rgba(e.color) }} />
                <span className="llabel" title={e.label}>{e.label}</span></li>
            ))}
          </ul>
        </div>
      ))}
    </div>
  );
}
