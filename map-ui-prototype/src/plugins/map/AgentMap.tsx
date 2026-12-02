import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Map, Source, Layer, useControl } from 'react-map-gl/maplibre';
import type { MapRef } from 'react-map-gl/maplibre';
import type { MapLayerMouseEvent } from 'react-map-gl/maplibre';
// Not @deck.gl/mapbox: its MapboxOverlay reads `map.transform`, which MapLibre 6 removed, so
// every interleaved frame threw "Cannot read properties of undefined (reading 'height')" and
// no deck layer was drawn. @deck.gl/maplibre is deck.gl's own fork of it for MapLibre 4.5-6.
import { MapLibreOverlay } from '@deck.gl/maplibre';
import type { Feature, Polygon } from 'geojson';
import type { LayerArtifact } from '../../contracts';
import { toDeckLayer } from './toDeckLayer';
import 'maplibre-gl/dist/maplibre-gl.css';
// MapLibre 6 ships only ES modules and starts its worker from a URL that a bundler cannot
// work out for itself, so the map is handed one (MapLibre's own Vite recipe). `?worker&url`
// emits a self-contained worker chunk. Plain `?url` emits the worker file alone, and its import
// of `./maplibre-gl-shared.mjs` then 404s — only in a build, since dev serves the file in place.
import maplibreWorkerUrl from 'maplibre-gl/dist/maplibre-gl-worker.mjs?worker&url';

// Raster OSM basemap -- no API key required (fine for a prototype).
const OSM_STYLE: any = {
  version: 8,
  sources: {
    osm: {
      type: 'raster',
      tiles: ['https://a.tile.openstreetmap.org/{z}/{x}/{y}.png'],
      tileSize: 256,
      attribution: '© OpenStreetMap contributors',
    },
  },
  layers: [{ id: 'osm', type: 'raster', source: 'osm' }],
};

function getTooltip({ object }: any) {
  if (!object) return null;
  const p = object.properties ?? {};
  const name = p.name ?? p.id ?? object.id ?? 'feature';
  const extra = p.type ? ` (${p.type})` : p.amenity ? ` (${p.amenity})` : '';
  const score = p.score ? `  score ${p.score}` : '';
  return { text: `${name}${extra}${score}` };
}

function drawRank(a: LayerArtifact): number {
  if (a.kind !== 'geojson') return 1;
  // A layer the agent put beneath (a buffer framing the schools inside it) sits over the
  // road network but under every other result.
  return a.render === 'network' ? 0 : a.render === 'route' ? 2 : a.beneath ? 0.5 : 1;
}

function DeckOverlay({ layers, onFeatureClick }: { layers: any[]; onFeatureClick: (feature: any, layerId: string) => void }) {
  const onClick = (info: any) => { if (info && info.object) onFeatureClick(info.object, info.layer?.id ?? ''); };
  const overlay = useControl(() => new MapLibreOverlay({ interleaved: true, layers, getTooltip, onClick }));
  (overlay as MapLibreOverlay).setProps({ layers, getTooltip, onClick });
  return null;
}

/** A camera position, as MapLibre's view state names it. */
export interface MapView { longitude: number; latitude: number; zoom: number; bearing?: number; pitch?: number }

/** Where a map with nothing on it starts: the Midwest. */
export const DEFAULT_VIEW: MapView = { longitude: -89.0, latitude: 40.5, zoom: 5.2 };

interface Props {
  layers: LayerArtifact[];
  drawnRegion: Polygon | null;
  drawPreview: Feature | null;
  onMapClick: (lng: number, lat: number) => void;
  onHover: (info: any) => void;
  onFeatureClick: (feature: any, layerId: string) => void;
  onReady?: () => void;
  onResize?: () => void;
  /** Where the camera starts when the map mounts (the map is unmounted while its pane is shut). */
  initialView?: MapView;
  /** The camera after each move, so the next mount can start there. */
  onViewChange?: (view: MapView) => void;
  /** Live rectangle while the right button is held (null clears it). */
  onRegionPreview?: (poly: Polygon | null) => void;
  /** Final selection: a right-DRAG box, or a right-CLICK expanded to `clickBoxKm`. */
  onRegionDrawn?: (poly: Polygon, viaClick: boolean) => void;
}

/** Axis-aligned box from two lng/lat corners. */
function boxFrom(a: [number, number], b: [number, number]): Polygon {
  const [w, e] = [Math.min(a[0], b[0]), Math.max(a[0], b[0])];
  const [s, n] = [Math.min(a[1], b[1]), Math.max(a[1], b[1])];
  return { type: 'Polygon', coordinates: [[[w, s], [e, s], [e, n], [w, n], [w, s]]] };
}

// A right-click that barely moved is a click, not a drag — same 8px threshold the rs-embed
// demo uses — and becomes a box of this size so a single click still selects something.
const CLICK_PX = 8;
const CLICK_BOX_KM = 2;

export function AgentMap({ layers, drawnRegion, drawPreview, onMapClick, onHover, onFeatureClick, onReady, onResize, onRegionPreview, onRegionDrawn, initialView, onViewChange }: Props) {
  // Right-drag selects a region (matching the rs-embed demo). Wired straight onto the
  // MapLibre instance rather than through React handlers because it needs `mousedown`/
  // `mouseup` with the BUTTON number, and because dragRotate has to be turned off first:
  // MapLibre rotates the map on right-drag by default, so the map would spin while drawing.
  const dragRef = useRef<{ start: [number, number]; startPx: [number, number] } | null>(null);
  const cbRef = useRef({ onRegionPreview, onRegionDrawn });
  cbRef.current = { onRegionPreview, onRegionDrawn };
  // Bound from the `ref` callback below, the moment the instance is published — an effect
  // would either miss it (empty deps, instance not yet published) or re-bind on every
  // render. `unbindRef` holds the teardown so unmount can undo it exactly once.
  const boundRef = useRef<any>(null);
  const unbindRef = useRef<(() => void) | null>(null);
  const bindRegionDrag = useCallback((m: any) => {
    if (!m || boundRef.current === m) return;
    boundRef.current = m;
    const container = m.getContainer?.();
    const noMenu = (e: Event) => e.preventDefault();   // else the browser menu covers the box
    container?.addEventListener('contextmenu', noMenu);
    try { m.dragRotate?.disable(); m.touchZoomRotate?.disableRotation?.(); } catch { /* */ }

    const down = (e: any) => {
      if (e.originalEvent?.button !== 2) return;
      dragRef.current = { start: [e.lngLat.lng, e.lngLat.lat], startPx: [e.point.x, e.point.y] };
      cbRef.current.onRegionPreview?.(null);
    };
    const move = (e: any) => {
      const d = dragRef.current;
      if (!d) return;
      cbRef.current.onRegionPreview?.(boxFrom(d.start, [e.lngLat.lng, e.lngLat.lat]));
    };
    const up = (e: any) => {
      const d = dragRef.current;
      if (!d) return;
      dragRef.current = null;
      cbRef.current.onRegionPreview?.(null);
      const moved = Math.hypot(e.point.x - d.startPx[0], e.point.y - d.startPx[1]);
      if (moved < CLICK_PX) {
        // Right-click: a box of CLICK_BOX_KM centred on the point. Longitude degrees
        // shrink with latitude, so scale them by cos(lat) or the box is wide near the poles.
        const [lng, lat] = d.start;
        const dLat = CLICK_BOX_KM / 2 / 111.32;
        const dLng = dLat / Math.max(Math.cos((lat * Math.PI) / 180), 0.01);
        cbRef.current.onRegionDrawn?.(boxFrom([lng - dLng, lat - dLat], [lng + dLng, lat + dLat]), true);
      } else {
        cbRef.current.onRegionDrawn?.(boxFrom(d.start, [e.lngLat.lng, e.lngLat.lat]), false);
      }
    };
    m.on('mousedown', down); m.on('mousemove', move); m.on('mouseup', up);
    unbindRef.current = () => {
      container?.removeEventListener('contextmenu', noMenu);
      try { m.off('mousedown', down); m.off('mousemove', move); m.off('mouseup', up); } catch { /* */ }
      boundRef.current = null;
    };
  }, []);
  useEffect(() => () => {
    const bound = boundRef.current;
    unbindRef.current?.(); unbindRef.current = null;
    // The instance goes with this component — react-map-gl calls map.remove(). App clears the
    // handle when the map is HIDDEN, but the pane can also be taken away underneath us (a window
    // narrowed past the two-pane minimum), and a stale handle is worse than none: fitView sees a
    // truthy map, skips arming pendingFit, and the next delivered layer is never framed —
    // invisibly, because applyFit's catch reads the throw as a degenerate bbox.
    if (bound && (window as any).__map === bound) (window as any).__map = undefined;
  }, []);

  // The map is mounted while hidden (progressive reveal), so its canvas is sized for a
  // zero/40x30 box and stays that way: observed 400x300 inside an 820x646 container, painting
  // nothing. A one-shot resize on reveal races the layout, so track the container instead.
  const wrapRef = useRef<HTMLDivElement | null>(null);
  const mapRef = useRef<MapRef | null>(null);
  const roRaf = useRef(0);
  useEffect(() => {
    const el = wrapRef.current;
    if (!el || typeof ResizeObserver === 'undefined') return;
    const ro = new ResizeObserver(() => {
      // MapLibre already observes this same container on its own 50ms throttle, so what this
      // callback is really for is the onResize NOTIFICATION. Coalesce it to one frame: a
      // splitter drag fires the observer at pointer rate, and each resize() reallocates the
      // WebGL drawing buffer — costlier here because preserveDrawingBuffer is on.
      if (roRaf.current) return;
      roRaf.current = requestAnimationFrame(() => {
        roRaf.current = 0;
        const m = (window as any).__map;
        if (m && el.clientWidth > 0) {
          try { m.resize(); } catch { /* */ }
          // Resizing keeps the CENTER but not the framing: a fit computed against the
          // pre-reveal box stays over-zoomed after the canvas grows, so let the owner
          // re-apply it now that the container is its real size.
          onResize?.();
        }
      });
    });
    ro.observe(el);
    return () => {
      ro.disconnect();
      if (roRaf.current) cancelAnimationFrame(roRaf.current);
      roRaf.current = 0;
    };
  }, [onResize]);

  // Rebuilt when the map finishes loading as well as when `layers` changes, for the case where
  // the map mounts with layers already in props. deck layers are immutable descriptors, so new
  // instances are what make the overlay draw them again.
  const [mapReady, setMapReady] = useState(false);
  // A road network goes beneath everything and a route on top, whatever order they arrived in:
  // the route is what the user asked for, and a network drawn over it hides it. The sort is
  // stable, so every other layer keeps its place.
  const deckLayers = useMemo(
    () => [...layers]
      .sort((x, y) => drawRank(x) - drawRank(y))
      .flatMap((a) => toDeckLayer(a)),
    // eslint-disable-next-line react-hooks/exhaustive-deps -- mapReady is a redraw trigger
    [layers, mapReady],
  );

  // A raster's image loads ASYNCHRONOUSLY, and in interleaved mode nothing repaints when it
  // lands, so the layer is in deck's list with its image ready and simply never drawn.
  //
  // Live delivery hides this: the map is being panned or fitted while the image loads, so a
  // frame gets drawn anyway. RESTORING a conversation does not — the map settles before the
  // image arrives, and the conversation came back with its boundary over an empty basemap and
  // the DEM missing. Any stray resize made it appear, which is what gave the cause away:
  // `map.triggerRepaint()` on its own was enough to paint it.
  //
  // So repaint at the one moment that matters rather than polling for it: preload each raster
  // image and repaint when it loads. The browser serves deck the cached copy, so the two
  // resolve together. One repaint per image, nothing on a timer.
  useEffect(() => {
    const map = mapRef.current?.getMap?.();
    if (!map) return;
    map.triggerRepaint();
    const urls = layers
      .filter((l) => l.kind === 'raster' && (l as any).url)
      .map((l) => (l as any).url as string);
    if (!urls.length) return;
    let live = true;
    for (const url of urls) {
      const img = new Image();
      img.onload = () => { if (live) map.triggerRepaint(); };
      img.src = url;
    }
    return () => { live = false; };
  }, [deckLayers, layers]);

  const regionFeature: Feature | null = useMemo(() => {
    if (!drawnRegion) return null;
    return { type: 'Feature', geometry: drawnRegion, properties: {} };
  }, [drawnRegion]);

  return (
    <div ref={wrapRef} style={{ position: 'absolute', inset: 0 }}>
    <Map
      initialViewState={initialView ?? DEFAULT_VIEW}
      onMoveEnd={(e: any) => {
        const v = e?.viewState;
        if (v) onViewChange?.({ longitude: v.longitude, latitude: v.latitude, zoom: v.zoom,
                                bearing: v.bearing, pitch: v.pitch });
      }}
      mapStyle={OSM_STYLE}
      workerUrl={maplibreWorkerUrl}
      // Keep the WebGL buffer so the rendered view can be exported as an image;
      // without it canvas.toDataURL() returns a cleared, single-colour frame. MapLibre 5 moved
      // this from a top-level option into canvasContextAttributes.
      canvasContextAttributes={{ preserveDrawingBuffer: true }}
      cursor="grab"
      onClick={(e: MapLayerMouseEvent) => onMapClick(e.lngLat.lng, e.lngLat.lat)}
      ref={(r) => {
        // Publish the instance as soon as it EXISTS. Waiting for the `load` event is
        // unreliable: if the basemap's tile source fails (throttled/blocked), `load` never
        // fires, `__map` stays unset and everything keyed off it — auto-framing a delivered
        // layer, resize, export — silently never happens, even though deck.gl is drawing.
        mapRef.current = r;
        const m = r?.getMap?.();
        if (m && (window as any).__map !== m) {
          (window as any).__map = m;
          bindRegionDrag(m);          // right-drag region selection
          const announce = () => onReady?.();
          if (m.isStyleLoaded?.()) announce();
          else { m.once?.('idle', announce); setTimeout(announce, 3000); }
        }
      }}
      onLoad={(e: any) => {
        (window as any).__map = e.target; bindRegionDrag(e.target); setMapReady(true); onReady?.();
      }}
      interactiveLayerIds={[]}
      onMouseMove={() => {}}
      style={{ position: 'absolute', inset: 0 }}
    >
      <DeckOverlay layers={deckLayers} onFeatureClick={onFeatureClick} />

      {regionFeature && (
        <Source id="drawn-region" type="geojson" data={regionFeature}>
          <Layer id="drawn-fill" type="fill" paint={{ 'fill-color': '#ff7f0e', 'fill-opacity': 0.12 }} />
          <Layer id="drawn-line" type="line" paint={{ 'line-color': '#ff7f0e', 'line-width': 2, 'line-dasharray': [2, 1] }} />
        </Source>
      )}
      {drawPreview && (
        <Source id="draw-preview" type="geojson" data={drawPreview}>
          <Layer id="preview-fill" type="fill" paint={{ 'fill-color': '#ffcc00', 'fill-opacity': 0.12 }} />
          <Layer id="preview-line" type="line" paint={{ 'line-color': '#ff9d00', 'line-width': 2 }} />
        </Source>
      )}
    </Map>
    </div>
  );
}
