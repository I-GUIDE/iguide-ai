// The map's state and every change to it. It was `useState` in App.tsx with a ref beside each
// value so stream handlers could read it; here it is one store the plugin's components and its
// handlers share (architecture stage 134).
import type { Feature, FeatureCollection, Polygon } from 'geojson';
import { layerBBox } from './analysis';
import type { SelectedFeature } from './LeftPanel';
import type { LayerArtifact } from '../../contracts';
import type { MapView } from './AgentMap';
import { applyLayerAction, type LayerAction } from './layerHost';
import { bboxToFC, frame, type Box } from './mapFit';
import { host } from '../../shell/host';
import { createStore, useStore } from '../../shell/store';

export interface MapState {
  layers: LayerArtifact[];
  drawnRegion: Polygon | null;
  drawPreview: Feature | null;
  selected: SelectedFeature | null;
}

export const mapStore = createStore<MapState>({ layers: [], drawnRegion: null, drawPreview: null, selected: null });

export function useMap<T>(select: (s: MapState) => T): T { return useStore(mapStore, select); }

export const layersNow = () => mapStore.get().layers;
export const regionNow = () => mapStore.get().drawnRegion;
export const setRegion = (drawnRegion: Polygon | null) => mapStore.set((s) => ({ ...s, drawnRegion }));

/** What does not need to redraw anything when it changes. */
export const refs = {
  // A layer often arrives before MapLibre has finished loading (a heatmap can be delivered
  // within a second of the map mounting). fitBounds on a not-yet-loaded map is silently
  // dropped, which left the user looking at the whole US with their city as a single dot —
  // so remember the request and apply it the moment the map is ready.
  pendingFit: null as FeatureCollection | null,
  // The last fit we asked for, so it can be re-applied once the container settles (below).
  lastFit: null as { fc: FeatureCollection; at: number } | null,
  // Counts the conversations shown on it, so that what was fetched for one is not put on the map of
  // the next.
  shown: 0,
  // Vector artifacts already put on the map by the fallback, by file.
  loadedArtifacts: new Set<string>(),
  // Set when a turn delivers a layer through the map_layer event. The agent has then
  // said exactly what belongs on the map, so its other .geojson artifacts — the raw
  // conversion it made on the way, or the same file a second time — must NOT be
  // auto-loaded too: three stacked layers of 128,855 points buried the heatmap under
  // a solid mass of circles.
  mapLayerDelivered: false,
  // …and the files those layers were drawn FROM, for the whole conversation rather than one
  // turn. mapLayerDelivered resets each turn, so a later turn that places no layer of its own
  // (e.g. "what parameters were used?", answered from memory) ran the artifact fallback over a
  // downloads list that still carried EARLIER turns' files — re-adding the boundary the
  // map_layer event had already drawn, as a second filled layer over the top of it.
  layerSourceFiles: new Set<string>(),
  // e.g. 'Uploaded "chicago" covers bbox [...]' — spatial context for the agent
  uploadContext: '',
  // Progressive map: auto-reveal ONCE the first time a layer appears, then respect the
  // manual show/hide toggle (don't fight the user). Re-arm after layers are cleared.
  autoRevealed: false,
  // Where the camera was when the pane last showed the map. The map is unmounted while its pane
  // is shut, and it remounted at the default Midwest view, so turning it off and on again lost
  // the place the user was looking at (prototype server, 2026-12-02). Cleared with the layers.
  lastView: null as MapView | null,
};

/** The "Spatial tools" setting. Off, the page asks for a pure-chat turn. */
export const spatialOn = () => host.shell().pref<boolean>('spatial', true) !== false;

// Every change to the layer list goes through layerHost.applyLayerAction (stage 117), so the
// layer panel and the agent's map_action change the map the same way.
export function changeLayers(a: LayerAction): void {
  mapStore.set((s) => {
    const layers = applyLayerAction(s.layers, a);
    return layers === s.layers ? s : { ...s, layers };
  });
}
export const putLayer = (layer: LayerArtifact) => changeLayers({ action: 'put', layer });
export const setLayers = (next: LayerArtifact[] | ((prev: LayerArtifact[]) => LayerArtifact[])) =>
  mapStore.set((s) => ({ ...s, layers: typeof next === 'function' ? next(s.layers) : next }));

const mapHandle = () => (window as any).__map;

function applyFit(m: any, fc: FeatureCollection, duration: number) {
  try {
    const [w, s, e, n] = layerBBox(fc);
    m.fitBounds([[w, s], [e, n]], { padding: 80, duration, maxZoom: 14 });
  } catch { /* degenerate bbox — leave the view alone */ }
}

export function fitView(fc: FeatureCollection): void {
  const m = mapHandle();
  if (!fc.features.length) return;
  refs.lastFit = { fc, at: Date.now() };
  if (!m) { refs.pendingFit = fc; return; }
  applyFit(m, fc, 800);
}

/** The map exists: apply the fit that was waiting for it. */
export function onMapReady(): void {
  const fc = refs.pendingFit;
  refs.pendingFit = null;
  if (fc) fitView(fc);
}

// The map instance is published as soon as it EXISTS (deliberately: waiting for `load`
// strands everything when a basemap tile source fails). So on a first-turn reveal fitBounds
// can run while the pane is still expanding — it then sizes the view for a container a
// fraction of the final width and lands ~3 zoom levels too deep, which turned a 31,977-point
// density surface into one pane-filling blob with the basemap scrolled out of frame.
// Re-apply the fit when the container resizes, but only right after we asked for it, so a
// view the user has since panned or zoomed is never yanked back.
export function refitAfterResize(): void {
  // A splitter drag resizes the map on every frame. Re-framing per frame makes the map fight
  // the pointer for the 2.5s after any fit — which is exactly when a user reaches for the
  // seam, a layer having just landed. Hold off, and refit once on release instead.
  if (host.shell().isResizing()) return;
  const m = mapHandle();
  const last = refs.lastFit;
  if (!m || !last || Date.now() - last.at > 2500) return;
  applyFit(m, last.fc, 0);
}

/** The seam was released: one settle pass, once the browser has laid the new width out. The
 *  per-frame refit was suppressed above; and a fitBounds still easing when the drag began was
 *  framed for the pre-drag width — MapLibre skips its own stop() for the whole 800ms of an ease,
 *  so nothing else would ever correct it. */
export function onSeamReleased(): void {
  const m = mapHandle();
  if (m) { try { m.resize(); } catch { /* */ } }
  refitAfterResize();
}

/** Bring these layers into view, as `frame` says. A hidden one is not looked for. */
export function fitLayers(ids: string[], boxes = new Map<string, Box>()): void {
  const layers = layersNow();
  for (const id of ids) {
    const l = layers.find((x) => x.id === id);
    if (!l || l.visible === false) boxes.delete(id);
    else if (!boxes.has(id)) boxes.set(id, l.kind === 'raster' ? l.bounds : layerBBox(l.data));
  }
  const f = frame(ids.map((id) => boxes.get(id)).filter((b): b is Box => !!b && b.every(Number.isFinite)));
  if (f) fitView(bboxToFC(f));
}

export function fitLayer(id: string): void {
  const l = layersNow().find((x) => x.id === id);
  if (!l) return;
  fitView(l.kind === 'raster' ? bboxToFC(l.bounds) : l.data);
}

// Compare files by their file_id, not the URL string: the map_layer descriptor and the
// download record for the same file differ in absolute-vs-relative form.
export function fileKey(u?: string | null): string {
  if (!u) return '';
  const m = /\/agent\/files\/([^/]+)\/download/.exec(u);
  return m ? m[1] : u;
}

export function bboxPolygon(a: [number, number], b: [number, number]): Polygon {
  const minLon = Math.min(a[0], b[0]), maxLon = Math.max(a[0], b[0]);
  const minLat = Math.min(a[1], b[1]), maxLat = Math.max(a[1], b[1]);
  return { type: 'Polygon', coordinates: [[[minLon, minLat], [maxLon, minLat], [maxLon, maxLat], [minLon, maxLat], [minLon, minLat]]] };
}
export function viewportPolygon(): Polygon | null {
  const m = mapHandle(); if (!m) return null;
  // A handle can outlive its map — the pane is taken away by more than the Hide button now —
  // and unlike applyFit this result is spliced straight into the prompt we send.
  try {
    const b = m.getBounds();
    return bboxPolygon([b.getWest(), b.getSouth()], [b.getEast(), b.getNorth()]);
  } catch { return null; }
}
export function polygonBBox(poly: Polygon): [number, number, number, number] {
  const ring = poly.coordinates[0]; const lons = ring.map((c) => c[0]); const lats = ring.map((c) => c[1]);
  return [Math.min(...lons), Math.min(...lats), Math.max(...lons), Math.max(...lats)];
}
