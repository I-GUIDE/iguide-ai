import { useEffect, useRef, useState, type ComponentType } from 'react';
import type { Polygon } from 'geojson';
import { areaKm2 } from './analysis';
import { AgentMap, type MapView } from './AgentMap';
import { LeftPanel } from './LeftPanel';
import { REPLAY_KEY } from '../../components/ReplayStrip';
import { host } from '../../shell/host';
import { useShell } from '../../shell/ShellContext';
import {
  changeLayers, fitLayer, layersNow, mapStore, onMapReady, refitAfterResize, refs, setRegion,
  spatialOn, useMap,
} from './store';

// Stable identities: AgentMap keeps some of these in effect dependencies.
const toggleLayer = (id: string) => changeLayers({ action: 'toggle', ids: [id] });
const removeLayerById = (id: string) => changeLayers({ action: 'remove', ids: [id] });
const setLayerOpacity = (id: string, opacity: number) => changeLayers({ action: 'opacity', ids: [id], value: opacity });
const setLayersVisible = (ids: string[], visible: boolean) => changeLayers({ action: visible ? 'show' : 'hide', ids });
const ungroupLayers = (ids: string[]) => changeLayers({ action: 'ungroup', ids });
const clearSelection = () => mapStore.set((s) => ({ ...s, selected: null }));
const onMapClick = (_lng: number, _lat: number) => { /* left-click inspects features */ };
const onHover = () => {};
const rememberView = (v: MapView) => { refs.lastView = v; };

const onFeatureClick = (feature: any, layerId: string) => {
  const props = (feature && feature.properties) || {};
  const layer = layersNow().find((l) => l.id === layerId);
  const name = props.name || props.title || props.id || props.doc_id || '(feature)';
  mapStore.set((s) => ({ ...s, selected: { name: String(name), layerLabel: layer?.label || layerId, properties: props } }));
};

// Region selection is RIGHT-DRAG on the map (matching the rs-embed demo): press the right
// button, sweep a box, release. A right-click that barely moves becomes a small box, so a
// single click still selects somewhere. Left-click stays free for inspecting features.
const onRegionPreview = (poly: Polygon | null) => {
  mapStore.set((s) => ({ ...s, drawPreview: poly ? { type: 'Feature', geometry: poly, properties: {} } : null }));
};
const onRegionDrawn = (poly: Polygon, viaClick: boolean) => {
  setRegion(poly);
  const km2 = areaKm2(poly).toLocaleString(undefined, { maximumFractionDigits: 0 });
  host.shell().push({ role: 'agent', text: viaClick
    ? `Region set around that point (≈ ${km2} km²) — right-drag to sweep a bigger box.`
    : `Region set (≈ ${km2} km²).` });
};

/** The pane beside the chat. The shell mounts it only while the pane is open: hiding a map with
 *  display:none left it mounted at ~40x30 and MapLibre never fired `load`, so `window.__map`
 *  stayed unset and the canvas painted nothing (observed 400x300 inside an 820x646 container). */
export function MapPane() {
  const layers = useMap((s) => s.layers);
  const drawnRegion = useMap((s) => s.drawnRegion);
  const drawPreview = useMap((s) => s.drawPreview);
  const selected = useMap((s) => s.selected);
  // A map mounted into a zero-sized container (collapsed pane, hidden tab) never finishes
  // initialising — MapLibre does not fire `load`, so there is no instance to resize later and
  // the canvas stays blank. Mount only once the container actually has room.
  const boxRef = useRef<HTMLDivElement | null>(null);
  const [boxReady, setBoxReady] = useState(false);
  useEffect(() => {
    const el = boxRef.current;
    if (!el) { setBoxReady(false); return; }
    const measure = () => setBoxReady(el.clientWidth > 0 && el.clientHeight > 0);
    measure();
    if (typeof ResizeObserver === 'undefined') return;
    const ro = new ResizeObserver(measure);
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  return (
    <div className="mapwrap" id="mapwrap" ref={boxRef}>
      {/* The layer manager floats over the MAP, so it has to be positioned against the map
          pane. As a sibling of .mapwrap its containing block was .workspace — the full
          width of BOTH panes — so a narrow map pushed it across the seam and over the
          transcript, where its z-index 5 beats a static .chat. .mapwrap is already
          position:relative, so this costs no CSS. */}
      <LeftPanel
        layers={layers} selected={selected}
        onToggleLayer={toggleLayer} onRemoveLayer={removeLayerById}
        onFitLayer={fitLayer} onSetOpacity={setLayerOpacity} onClearSelection={clearSelection}
        onSetVisible={setLayersVisible} onUngroup={ungroupLayers}
      />
      {/* Cards a plugin puts over the map (stage 227): a panel declared for the map. */}
      <div className="map-controls">
        {host.slots.entries('map.controls').map((e, i) => {
          const Card = (e.item as { Component: ComponentType }).Component;
          return <Card key={`${e.plugin}:${i}`} />;
        })}
      </div>
      {boxReady && (
        <AgentMap
          layers={layers} drawnRegion={drawnRegion} drawPreview={drawPreview}
          onMapClick={onMapClick} onHover={onHover} onFeatureClick={onFeatureClick}
          onReady={onMapReady}
          onResize={refitAfterResize}
          initialView={refs.lastView ?? undefined}
          onViewChange={rememberView}
          onRegionPreview={onRegionPreview}
          onRegionDrawn={onRegionDrawn}
        />
      )}
    </div>
  );
}

/** Always mounted, draws nothing: what the map does whether or not its pane is open. */
export function MapEffects() {
  const shell = useShell();
  const layerCount = useMap((s) => s.layers.length);
  const layers = useMap((s) => s.layers);
  // Progressive map: auto-reveal ONCE the first time a layer appears, then respect the
  // manual show/hide toggle (don't fight the user). Re-arm after layers are cleared.
  // Never over something else in the pane (stage 155): a view that saved a GeoJSON
  // (files.save) had the map draw the upload and take the pane from it, though the user had not
  // switched. The layer is still added, and since stage 209 the map opens as a tab behind it.
  useEffect(() => {
    const otherInPane = shell.mainOpen && !!shell.mainKey && shell.mainKey !== 'map';
    if (layerCount && !refs.autoRevealed) { refs.autoRevealed = true; shell.openMain('map', { background: otherInPane }); }
    if (!layerCount) refs.autoRevealed = false;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [layerCount]);
  // The instance is destroyed when the map's tab is closed or the pane hidden, so drop the stale
  // handle. Behind another tab it lives on (stage 209).
  const shown = shell.mainOpen && shell.openMains.includes('map');
  useEffect(() => { if (!shown) (window as any).__map = undefined; }, [shown]);
  // Nothing can turn the spatial tools back on with the settings hidden, and a returning visitor
  // who once switched them off would otherwise be stuck with a crippled demo and no way out of
  // it. A replay draws its recording's layers whatever the saved setting says.
  useEffect(() => {
    if ((shell.demoMode || REPLAY_KEY) && !spatialOn()) shell.setPref('spatial', true);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [shell.demoMode]);
  // In a replay, the strip counts the stream's layers against the ones the page holds.
  const replaying = !!shell.replay;
  useEffect(() => {
    if (replaying) shell.reportDrawn(layers.map((l) => l.id));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [replaying, layers]);
  return null;
}
