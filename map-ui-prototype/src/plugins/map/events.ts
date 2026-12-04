// The map's two stream events and the geometry it can find in a result, as the map plugin reads
// them. They lived in agentClient.ts, the shell's stream client, which now only hands every
// event over by name (architecture stage 134).
import type { Feature, FeatureCollection, Geometry } from 'geojson';

export interface MapLayerEvent {
  id: string;
  source: string;
  label: string;
  count?: number;
  geojson?: import('geojson').FeatureCollection;
  url?: string;                 // fetch instead of inlining (large layers)
  render?: string;              // 'heatmap' | 'choropleth' | 'categories' | 'points' | 'shapes' | 'network' | 'route'
  outline?: boolean;            // boundary only, so anything drawn beneath stays visible
  fillOpacity?: number;         // 0..1, the model's choice for a layer that frames others
  beneath?: boolean;            // draw under the other analysis layers
  styleBy?: string;             // property to shade by (numeric, or a class name for 'categories')
  legend?: { label: string; color?: [number, number, number, number] }[];
  color?: [number, number, number, number]; // the whole layer's colour, set when the user asked
  style_by?: string;            // snake_case as the agent sends it
  sampled?: boolean;            // true when the layer is a subset of the data
  total?: number;               // full population size when sampled
  bounds?: [number, number, number, number];  // raster footprint [minLon,minLat,maxLon,maxLat]
  opacity?: number;             // raster draping opacity
  // The vectors this picture was made FROM. An embedding raster is a 3-colour projection and
  // answers nothing by itself; every later question about it ("predict from this layer",
  // "compare it with that one") needs the real package. Carried on the layer so it survives
  // into the session store and outlives the turn that produced it.
  embedding?: EmbeddingRef;
  tool?: string;                // the tool that made it, which a user's layer rule matches on (stage 220)
}

export interface EmbeddingRef {
  file_id: string;
  filename?: string;
  model?: string;               // which model inside the package this layer draws
  months?: string;
  models_in_package?: string[];
  recoloured_on_shared_basis?: boolean;
}


/** A `map_layer` event as the map draws it, or null when it carries neither a url nor geometry.
 *  The descriptor sits at the top of the event, or under `detail` in the wrapped form. */
export function parseMapLayer(p: any): MapLayerEvent | null {
  const layer = (p.geojson || p.url ? p : p.detail) || {};
  if (layer.url && !layer.geojson) {
    return {
      id: layer.id || 'agent-layer', source: layer.source || 'analysis',
      label: layer.label || 'Agent layer', count: layer.count,
      url: layer.url, render: layer.render, styleBy: layer.style_by ?? layer.styleBy,
      legend: _legend(layer), color: _rgba(layer.color), outline: layer.outline === true,
      fillOpacity: _share(layer.fill_opacity), beneath: layer.beneath === true,
      sampled: !!layer.sampled, total: layer.total,
      // A raster layer is an image + its footprint; without bounds it cannot be placed.
      bounds: Array.isArray(layer.bounds) && layer.bounds.length === 4
        ? (layer.bounds.map(Number) as [number, number, number, number]) : undefined,
      opacity: typeof layer.opacity === 'number' ? layer.opacity : undefined,
      // Second of two field-by-field rebuilds between the tool and the layer list (the
      // other is the server's build_map_layer). A field missing from EITHER is gone, so
      // the pointer to the layer's vectors has to be named in both.
      embedding: layer.embedding && layer.embedding.file_id ? layer.embedding : undefined,
      tool: typeof layer.tool === 'string' && layer.tool ? layer.tool : undefined,
    };
  }
  if (layer.geojson && Array.isArray(layer.geojson.features)) {
    return {
      id: layer.id || 'agent-layer',
      source: layer.source || 'analysis',
      label: layer.label || 'Agent layer',
      count: layer.count,
      geojson: layer.geojson,
      render: layer.render, styleBy: layer.style_by ?? layer.styleBy,
      legend: _legend(layer), color: _rgba(layer.color), outline: layer.outline === true,
      fillOpacity: _share(layer.fill_opacity), beneath: layer.beneath === true,
      sampled: !!layer.sampled, total: layer.total,
      tool: typeof layer.tool === 'string' && layer.tool ? layer.tool : undefined,
    };
  }
  return null;
}

// Best-effort geometry extraction: scan a payload for anything plottable so the map
// can show KB/spatial results if the backend surfaces coordinates (defensive: the
// current contract usually does NOT include element geometry -- see agent-api-contract).

/** A share from 0 to 1, or undefined: an out-of-range opacity is ignored, not clamped. */
function _share(v: any): number | undefined {
  const n = typeof v === 'number' ? v : typeof v === 'string' && v.trim() ? Number(v) : NaN;
  return Number.isFinite(n) && n >= 0 && n <= 1 ? n : undefined;
}

function _rgba(c: any): [number, number, number, number] | undefined {
  if (!Array.isArray(c) || c.length < 3 || !c.slice(0, 4).every((v: any) => Number.isFinite(Number(v)))) return undefined;
  return [Number(c[0]), Number(c[1]), Number(c[2]), c.length > 3 ? Number(c[3]) : 255];
}

/** A categorical layer's classes, each with its colour where the tool sent one. A class without
 *  a colour is coloured by the map's palette (palette.ts). An entry without a label is dropped.
 *  A categorical layer is only categorical if its legend survives the wire: App keys the
 *  'categories' render off `legend?.length`, so an omitted legend silently becomes a flat fill. */
function _legend(layer: any): { label: string; color?: [number, number, number, number] }[] | undefined {
  const raw = layer?.legend;
  if (!Array.isArray(raw)) return undefined;
  const out = raw
    .filter((e: any) => e && typeof e.label === 'string')
    .map((e: any) => {
      const color = _rgba(e.color);
      return color ? { label: String(e.label), color } : { label: String(e.label) };
    });
  return out.length ? out : undefined;
}

export function extractFeatures(payload: any): FeatureCollection {
  const feats: Feature[] = [];
  const seen = new Set<any>();
  const visit = (v: any) => {
    if (!v || typeof v !== 'object' || seen.has(v)) return;
    seen.add(v);
    if (Array.isArray(v)) { v.forEach(visit); return; }
    // Direct GeoJSON geometry container
    const geom = pickGeometry(v);
    if (geom) {
      feats.push({ type: 'Feature', geometry: geom, properties: { name: v.title || v.name || v.doc_id || v.id || '(item)', ...flatProps(v) } });
    }
    Object.values(v).forEach(visit);
  };
  visit(payload);
  return { type: 'FeatureCollection', features: feats };
}

function pickGeometry(v: any): Geometry | null {
  const g = v['spatial-geometry'] || v['spatial-bounding-box'] || v.geometry || v.geom;
  if (g && typeof g === 'object' && g.type && g.coordinates) return g as Geometry;
  const c = v['spatial-centroid'] || v.centroid;
  if (c && c.type === 'Point' && Array.isArray(c.coordinates)) return c as Geometry;
  const lat = v.lat ?? v.latitude, lon = v.lon ?? v.lng ?? v.longitude;
  if (typeof lat === 'number' && typeof lon === 'number') return { type: 'Point', coordinates: [lon, lat] };
  return null;
}

function flatProps(v: any): Record<string, any> {
  const out: Record<string, any> = {};
  for (const k of ['title', 'resource-type', 'source', 'doc_id', 'id', 'score']) if (v[k] != null) out[k] = v[k];
  return out;
}
