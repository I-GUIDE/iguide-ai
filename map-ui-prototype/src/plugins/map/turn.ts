// The map's part of a turn: what it adds to the request, the stream events it draws, and the
// layer downloads the turn waits for. Moved out of App.tsx's runLive unchanged in behaviour
// (architecture stage 134).
import type { FeatureCollection } from 'geojson';
import { fetchAgentFile, type FileRecord } from '../../agentClient';
import { describeMapAction, mapStateOf, parseMapAction } from './layerHost';
import { ruleActions } from './layerRules';
import { refreshRules, rulesNow } from './ruleStore';
import { inOrder, loadLayerData, settledWithin, undrawnLine, type LayerLoad } from './layerLoad';
import type { Box } from './mapFit';
import type { Shell, TurnCtx, TurnHooks } from '../../shell/plugin';
import { extractFeatures, parseMapLayer, type MapLayerEvent } from './events';
import {
  bboxPolygon, changeLayers, fileKey, fitLayer, fitLayers, fitView, layersNow, polygonBBox, putLayer, refs,
  regionNow, setRegion, spatialOn,
} from './store';

// Retrieval tools that do NOT touch geography — used when the "Spatial tools" toggle
// is off so a pure-chat turn stays fast and never opens the map.
const CHAT_ONLY_METHODS = ['keyword_search', 'semantic_search', 'neo4j_search', 'web_search', 'agent_kb_search', 'get_kb_block'];

// How long a turn whose answer has arrived waits for its layers to finish downloading before it
// ends and gives the composer back. Usually it waits for nothing: a map_layer download starts
// when the event arrives, and the rest of the turn ran another 45.6 s in the measured case. It
// waits when the download starts late. The artifact fallback starts at the end of the stream, and
// a server whose threads are all holding streams serves the download only when one of them ends.
// 20 s covers the largest point layer add_map_layer serves (150,000 points, about 18 MB without
// attributes) at 7.5 Mbps with no head start. Past it the turn ends without the layer, which is
// still drawn when it arrives. Unbounded, the fallback's wait held the composer through 60.8 s of
// a stalled download, and Stop could not end it.
const LAYER_WAIT_MS = 20_000;

// How long a layer, or a change to one, waits for what the agent sent before it.
const ORDER_WAIT_MS = 5_000;

// Vector artifacts (a .geojson the agent WROTE, e.g. from execute_code) belong on the
// interactive map, not just in a download list. Fetch and add each one once. Static
// images (PNG plots) stay as attachments — that is the other visualization route.
async function loadVectorArtifacts(files: FileRecord[], shell: Shell, signal?: AbortSignal): Promise<void> {
  if (!spatialOn()) return;
  const ids: string[] = [];
  for (const f of files) {
    const name = f.filename || f.download_url || '';
    if (!/\.(geo)?json$/i.test(name)) continue;
    const key = f.file_id || f.download_url;
    if (!key || refs.loadedArtifacts.has(key)) continue;
    // Already on the map because a map_layer event drew it — possibly several turns ago.
    if (refs.layerSourceFiles.has(f.file_id || '') ||
        refs.layerSourceFiles.has(fileKey(f.download_url))) continue;
    refs.loadedArtifacts.add(key);
    try {
      const res = await fetchAgentFile(shell.resolveUrl(f.download_url), shell.agentConfig(), { signal });
      if (!res.ok) continue;
      const j = await res.json();
      const fc: FeatureCollection =
        j?.type === 'FeatureCollection' ? j
        : j?.type === 'Feature' ? { type: 'FeatureCollection', features: [j] }
        : j?.type && j?.coordinates ? { type: 'FeatureCollection', features: [{ type: 'Feature', geometry: j, properties: {} }] }
        : { type: 'FeatureCollection', features: [] };
      if (!fc.features.length) continue;
      const label = (f.filename || 'result').replace(/\.(geo)?json$/i, '');
      // Key the LAYER by filename, not file_id: when the agent regenerates the same
      // output (a retry, or a second pass over the same step) it gets a new file_id but
      // the same name, and the user should see one updated layer rather than two
      // identical ones stacked on the map.
      const layerId = `artifact-${label.toLowerCase().replace(/[^a-z0-9]+/g, '_')}`;
      // Same rule add_map_layer applies for render:"auto" — a big pile of points is a
      // density surface, not 32,000 overlapping circles. Without this, a turn that wrote
      // its GeoJSON with execute_code (no map_layer event, so we land here) drew a solid
      // orange blob over Chicago and called it a heat map.
      const heat =
        fc.features.length > 2000 &&
        fc.features.every((ft) => /^(Multi)?Point$/.test(ft.geometry?.type || ''));
      putLayer({
        kind: 'geojson', id: layerId, source: 'analysis', label: `${label}`,
        data: fc, fitBounds: true, sourceUrl: f.download_url,
        render: heat ? 'heatmap' : 'geojson',
        style: heat
          ? { opacity: 0.85 }
          : { fill: [201, 138, 26, 110], line: [201, 138, 26, 255], lineWidth: 2, pointRadius: 5 },
      });
      ids.push(layerId);
      fitLayers(ids);
    } catch { /* not loadable as GeoJSON — leave it as a download */ }
  }
}

function drawFromToolArgs(name: string, args: any): void {
  if (!args || typeof args !== 'object') return;
  const bbox = args.bbox || args.bounding_box || args.extent;
  if (Array.isArray(bbox) && bbox.length === 4 && bbox.every((n: any) => typeof n === 'number')) {
    const region = bboxPolygon([bbox[0], bbox[1]], [bbox[2], bbox[3]]);
    setRegion(region); fitView({ type: 'FeatureCollection', features: [{ type: 'Feature', geometry: region, properties: {} }] });
  } else if (args.geometry && args.geometry.type) {
    putLayer({ kind: 'geojson', id: `live-region-${name}`, source: 'analysis', label: `${name} region`, data: { type: 'FeatureCollection', features: [{ type: 'Feature', geometry: args.geometry, properties: {} }] }, style: { fill: [255, 127, 14, 40], line: [255, 127, 14, 255], lineWidth: 2 } });
  }
}

export function mapTurn(turn: TurnCtx): TurnHooks {
  const { shell } = turn;
  refs.mapLayerDelivered = false;
  // streamChat does not wait for a handler, so a layer fetched from its url could still be
  // downloading when the stream ended, and the end-of-turn snapshot was taken without it.
  // Each download is kept here, and `settle` waits for them before the turn ends.
  const layerLoads: Promise<unknown>[] = [];
  // What the turn does to the map happens in the order the agent sent it, however long a layer
  // takes to download. A turn that is read again brings all of it in one moment (stage 361):
  // layers piled up in the order their downloads ended, and a change to one came before it. None
  // of it happens to the map of another conversation. First come the rules of the plugins
  // installed now (stage 220), which act on each layer.
  const { shown } = refs;
  const next = inOrder(ORDER_WAIT_MS);
  void next(refreshRules(shell.agentConfig()), () => {});
  const then = <T,>(ready: T | Promise<T>, put: (got: T) => void) => {
    layerLoads.push(next(ready, (got) => { if (refs.shown === shown) put(got); }));
  };
  // The agent's first layer of the turn brings the map's tab to the front (stage 212), the way a
  // notebook it edits does. Once a turn: switch to another tab and its next layer stays behind.
  let fronted = false;
  // Layers the agent sent that did not draw, one sentence each. Shown on the answer card, not
  // only in the trace: the trace is folded once the turn ends, and the answer above it may say
  // the layer is on the map.
  const undrawn: string[] = [];
  // The layers on the map when the turn began: what is there at its end and was not then is what
  // this turn added, kept on its message so an edit that drops the turn can take them off
  // (stage 183).
  const before = new Set(layersNow().map((l) => l.id));

  // All that this turn drew is in view (stage 402): two layers side by side, not only the later one.
  const drawn = new Map<string, Box>();
  const show = (id: string) => { drawn.delete(id); ids = [...ids.filter((x) => x !== id), id]; fitLayers(ids, drawn); };
  let ids: string[] = [];

  // The user's layer rules (stage 220) on a layer just put on the map: each change they make is
  // an ordinary layer change, and is said in the trace.
  const applyRules = (id: string) => {
    for (const a of ruleActions(layersNow(), id, rulesNow())) {
      turn.addTrace({ text: `your layer rules: ${describeMapAction(a, layersNow())}`, kind: 'tool' });
      changeLayers(a);
    }
  };

  const drawLayer = (layer: MapLayerEvent, loaded: LayerLoad | null) => {
    // A raster (embedding PCA image, segmentation mask) is an IMAGE draped over its
    // footprint. It must be handled before the GeoJSON path below, which would try to
    // parse the PNG as JSON, fail, and silently deliver nothing.
    if (layer.render === 'raster' && layer.url && layer.bounds) {
      const bounds = layer.bounds;
      putLayer({
        kind: 'raster', id: layer.id, source: (layer.source as any) || 'analysis',
        label: layer.label, url: shell.resolveUrl(layer.url), bounds,
        opacity: layer.opacity ?? 0.85, fitBounds: true,
        // Kept, not dropped: this branch names every field it copies, so a descriptor
        // field left out here never reaches the layer list or the session store.
        ...(layer.embedding ? { embedding: layer.embedding } : {}),
        ...(layer.tool ? { tool: layer.tool } : {}),
      });
      applyRules(layer.id);
      show(layer.id);
      turn.addTrace({ text: `map: raster — ${layer.label}`, kind: 'tool' });
      return;
    }
    // A layer may arrive inline or as a URL to fetch (large heatmaps/choropleths). Every
    // way it can fail to draw is SAID, in the trace and on the answer card: an empty
    // `catch {}` here once swallowed a JSON.parse error on a file holding NaN, and the
    // answer beside the empty map said the route was on it (r59, 2026-10-17).
    if (!loaded || 'aborted' in loaded) return;
    if ('problem' in loaded) {
      const line = undrawnLine(layer.label || 'a layer', loaded.problem);
      undrawn.push(line);
      turn.addTrace({ text: line, kind: 'warn' });
      return;
    }
    const fc = loaded.fc;
    const heat = layer.render === 'heatmap';
    const green = layer.source === 'overpass';
    // A categorical layer (LISA classes, Gi* bands, region ids) must keep that render:
    // collapsing it to 'geojson' sends a class-NAME style column down the numeric
    // choropleth ramp, which yields NaN for every feature and one flat fill.
    const categorical = layer.render === 'categories' && !!layer.legend?.length;
    // A road network and a route on it keep their render: toDeckLayer draws them the way a
    // navigation app does, and AgentMap stacks the network under everything, the route on top.
    const lineRole = layer.render === 'network' || layer.render === 'route' ? layer.render : null;
    putLayer({
      kind: 'geojson', id: layer.id, source: (layer.source as any) || 'analysis', label: layer.label,
      data: fc, fitBounds: true, sourceUrl: layer.url,
      render: heat ? 'heatmap' : categorical ? 'categories' : lineRole ?? 'geojson',
      styleBy: layer.styleBy,
      legend: categorical ? layer.legend : undefined,
      // The colour the user asked for, set by the agent; it wins over every default.
      color: layer.color,
      // Boundary-only, for a layer whose job is to frame what is drawn beneath it.
      // Dropped here once already: the flag reached the client and died in this call,
      // so the zone came back as a violet slab over its own pixel image.
      outline: layer.outline === true ? true : undefined,
      fillOpacity: layer.fillOpacity,
      beneath: layer.beneath === true ? true : undefined,
      partial: layer.sampled && layer.total
        ? { shown: layer.count ?? fc.features.length, total: layer.total }
        : undefined,
      style: heat
        ? { opacity: 0.85 }
        : green
          ? { fill: [16, 185, 129, 120], line: [16, 185, 129, 255], lineWidth: 3, pointRadius: 5 }
          : { fill: [124, 58, 237, 120], line: [124, 58, 237, 255], lineWidth: 2, pointRadius: 6 },
      ...(layer.tool ? { tool: layer.tool } : {}),
    });
    applyRules(layer.id);
    show(layer.id);
    turn.addTrace({ text: `map: ${layer.render || 'layer'} — ${layer.label} `
      + (layer.sampled && layer.total
          ? `(SAMPLE: ${layer.count ?? fc.features.length} of ${layer.total})`
          : (() => { const n = layer.count ?? fc.features.length;
                      return `(${n} feature${n === 1 ? '' : 's'})`; })()), kind: 'tool' });
  };

  return {
    request(req) {
      const spatial = spatialOn();
      const region = regionNow();
      // A drawn region becomes spatial context for the agent (the API has no geometry
      // field, so it rides along in the prompt). The user bubble keeps the original text.
      if (spatial && region) req.hints.push(`Focus on this drawn area — bbox [${polygonBBox(region).map((n) => n.toFixed(4)).join(', ')}] (minLon,minLat,maxLon,maxLat, EPSG:4326).`);
      if (spatial && refs.uploadContext) req.hints.push(refs.uploadContext);
      req.opts.includeMcpTools = spatial;
      req.opts.enabledSearchMethods = spatial ? null : CHAT_ONLY_METHODS;
      // This page can draw a layer, so the turn is not chat-only.
      delete req.extra.chatOnly;
      // What is on the map now, so the agent can show, hide or reorder it (stage 117).
      req.extra.mapState = mapStateOf(layersNow());
    },
    events: {
      map_layer: (p) => {
        const layer = parseMapLayer(p);
        if (!layer) return;
        if (!fronted) { fronted = true; turn.shell.openMain('map'); }
        refs.mapLayerDelivered = true;
        if (layer.url) refs.layerSourceFiles.add(fileKey(layer.url));
        then(layer.render === 'raster' && layer.url && layer.bounds ? null
          : loadLayerData(layer.geojson, layer.url,
              (u) => fetchAgentFile(shell.resolveUrl(u), shell.agentConfig(), { signal: turn.signal })),
          (loaded) => drawLayer(layer, loaded));
      },
      // The agent changed layers already on the map (agent_runtime/map_control.py).
      map_action: (p) => {
        const a = parseMapAction(p);
        if (!a) return;
        then(null, () => {
          turn.addTrace({ text: describeMapAction(a, layersNow()), kind: 'tool' });
          if (a.action === 'zoom_to') { if ('ids' in a && a.ids[0]) fitLayer(a.ids[0]); return; }
          changeLayers(a);
        });
      },
    },
    toolCall: (name, args) => then(null, () => drawFromToolArgs(name, args)),
    toolResult(name, parsed) {
      const fc = extractFeatures(parsed);
      if (fc.features.length) then(null, () => putLayer({ kind: 'geojson', id: `live-${name}`, source: 'kb', label: `${name} (preview)`, data: fc, style: { fill: [124, 58, 237, 180], line: [255, 255, 255, 255], pointRadius: 6, lineWidth: 2 } }));
    },
    result(res) {
      // Reconcile with authoritative terminal result.
      const authoritative = extractFeatures(res.response);
      if (authoritative.features.length) {
        then(null, () => {
          putLayer({ kind: 'geojson', id: 'agent-results', source: 'kb', label: 'Agent results', data: authoritative, style: { fill: [124, 58, 237, 220], line: [255, 255, 255, 255], pointRadius: 7, lineWidth: 2 }, fitBounds: true });
          fitView(authoritative);
        });
      }
      // Only when the agent did NOT place a layer itself. Its downloads join the map_layer ones
      // rather than being awaited here. The await put the fallback's layers before the turn
      // ended, which `settle` now does for both, but it waited with no bound, and Stop could
      // not end it.
      if (!refs.mapLayerDelivered) layerLoads.push(loadVectorArtifacts(res.downloads, shell, turn.signal));
    },
    // The turn ends when its layers are drawn, so the snapshot the shell takes includes them,
    // and `busy` keeps the composer from starting the next turn until then. A second save after
    // the layers landed would free the composer sooner, but it could fall inside the next turn
    // and store that turn mid-stream, which is what S9.9 stopped.
    async settle() {
      if (!(await settledWithin(layerLoads, LAYER_WAIT_MS))) {
        turn.addTrace({ text: `map: a layer was still downloading ${LAYER_WAIT_MS / 1000} s after the reply; `
          + 'the turn was saved without it', kind: 'warn' });
      }
      if (undrawn.length) turn.patch({ mapWarnings: [...undrawn] });
      const added = layersNow().map((l) => l.id).filter((id) => !before.has(id));
      if (added.length) turn.patch({ mapLayerIds: added });
    },
  };
}
