// The offline demo: a deterministic mock of the agent that works with no server. Every answer it
// gives is a layer, so it belongs to the map (moved from App.tsx, architecture stage 134).
import type { Geometry } from 'geojson';
import { parseIntent } from '../../agentBrain';
import { areaKm2, bufferFC, clipToRegion, convexHull, layerBBox, selectRelated, stats } from '../../analysis';
import type { LayerArtifact } from '../../contracts';
import { kbHitsToFeatureCollections, searchKb, type KbHit } from '../../mockKb';
import { queryOverpass } from '../../overpass';
import type { Shell } from '../../shell/plugin';
import { fitView, layersNow, polygonBBox, putLayer, regionNow, setLayers, viewportPolygon } from './store';

type VectorLayer = Extract<LayerArtifact, { kind: 'geojson' }>;
// Buffer / hull / clip / relate all read `.data`, so only a vector layer can be their
// target. Narrowing here keeps every caller honest instead of guarding at each use.
function pickTarget(all: LayerArtifact[], hint: string): VectorLayer | null {
  const layers = all.filter((l): l is VectorLayer => l.kind === 'geojson');
  if (!layers.length) return null;
  const h = hint.toLowerCase();
  const pool = layers.filter((l) => l.source !== 'analysis');
  const base = pool.length ? pool : layers;
  if (/\b(upload|uploaded|geojson|my data|my layer)\b/.test(h)) { const up = [...base].reverse().find((l) => l.source === 'upload'); if (up) return up; }
  const byWord = base.find((l) => h.includes(l.source) || h.split(/\s+/).some((w) => w.length > 3 && l.label.toLowerCase().includes(w)));
  return byWord ?? base[base.length - 1];
}

export async function runOffline(text: string, shell: Shell): Promise<void> {
  const pushMsg = shell.push;
  const setBusy = shell.setBusy;
  const drawnRegion = regionNow();
  pushMsg({ role: 'user', text });
  const intent = parseIntent(text);
  if (intent.kind === 'clear') { setLayers([]); pushMsg({ role: 'agent', text: 'Cleared all layers.' }); return; }
  if (intent.kind === 'help') { pushMsg({ role: 'agent', text: 'Offline demo. Try: “find flood datasets”, “show hospitals here”, “features that intersect the upload”, “buffer 2 km”, “heatmap”. Switch to the live agent (⚙ Connection) for the full toolkit.' }); return; }
  if (intent.kind === 'kb') {
    const region = intent.useRegion ? (drawnRegion ?? viewportPolygon()) : drawnRegion;
    const filter = region ? { geometry: region as Geometry, relation: 'intersects' as const } : null;
    const hits: KbHit[] = searchKb(intent.query, filter);
    const { centroids, boxes } = kbHitsToFeatureCollections(hits);
    putLayer({ kind: 'geojson', id: 'kb-boxes', source: 'kb', label: 'KB footprints', data: boxes, style: { fill: [124, 58, 237, 40], line: [124, 58, 237, 220], lineWidth: 1.5 } });
    putLayer({ kind: 'geojson', id: 'kb-centroids', source: 'kb', label: 'KB results', data: centroids, style: { fill: [124, 58, 237, 235], line: [255, 255, 255, 255], pointRadius: 7 }, fitBounds: true });
    if (hits.length) fitView(centroids);
    pushMsg({ role: 'agent', text: hits.length ? `Found ${hits.length}:\n${hits.slice(0, 5).map((h) => `• ${h.title}`).join('\n')}` : `No matches for “${intent.query}”.` });
    return;
  }
  if (intent.kind === 'overpass') {
    const region = drawnRegion ?? viewportPolygon();
    if (!region) { pushMsg({ role: 'agent', text: 'Draw a region or zoom in and say “here”.' }); return; }
    setBusy(true);
    try { const fc = await queryOverpass(intent.preset, polygonBBox(region));
      putLayer({ kind: 'geojson', id: `overpass-${intent.preset.key}`, source: 'overpass', label: `OSM: ${intent.preset.label}`, data: fc, style: { fill: [16, 185, 129, 230], line: [16, 185, 129, 255], lineWidth: 2, pointRadius: 5 } });
      pushMsg({ role: 'agent', text: `Pulled ${fc.features.length} ${intent.preset.label}. ${stats(fc, areaKm2(region))}` });
    } catch (e: any) { pushMsg({ role: 'agent', text: `Overpass failed: ${e.message}` }); } finally { setBusy(false); }
    return;
  }
  if (intent.kind === 'relate') {
    const target = pickTarget(layersNow(), intent.targetHint);
    if (!target) { pushMsg({ role: 'agent', text: 'Upload a GeoJSON or pull a layer first.' }); return; }
    setBusy(true);
    try { const fc = await queryOverpass(intent.preset, layerBBox(target.data));
      const sel = selectRelated(fc, target.data, intent.relation); const id = `relate-${intent.preset.key}-${target.id}`;
      putLayer({ kind: 'geojson', id, source: 'analysis', label: `${intent.preset.label} ∩ ${target.label}`, data: sel.fc, style: { fill: [37, 99, 235, 90], line: [37, 99, 235, 255], lineWidth: 3, pointRadius: 5 }, fitBounds: true });
      fitView(sel.fc.features.length ? sel.fc : target.data);
      pushMsg({ role: 'agent', text: `${fc.features.length} ${intent.preset.label} found; ${sel.fc.features.length} intersect “${target.label}”.` });
    } catch (e: any) { pushMsg({ role: 'agent', text: `Failed: ${e.message}` }); } finally { setBusy(false); }
    return;
  }
  if (intent.kind === 'analysis') {
    const target = pickTarget(layersNow(), intent.targetHint);
    if (!target) { pushMsg({ role: 'agent', text: 'No layer to analyze yet.' }); return; }
    if (intent.op === 'heatmap') { putLayer({ ...target, id: `${target.id}-heat`, label: `heatmap(${target.label})`, render: 'heatmap' }); pushMsg({ role: 'agent', text: `Heatmap of ${target.label}.` }); return; }
    let out; let id;
    if (intent.op === 'buffer') { out = bufferFC(target.data, intent.km); id = `analysis-buffer-${target.id}`; }
    else if (intent.op === 'hull') { out = convexHull(target.data); id = `analysis-hull-${target.id}`; }
    else { const region = drawnRegion ?? viewportPolygon(); if (!region) { pushMsg({ role: 'agent', text: 'Draw a region to clip to.' }); return; } out = clipToRegion(target.data, region as Geometry); id = `analysis-clip-${target.id}`; }
    putLayer({ kind: 'geojson', id, source: 'analysis', label: `${intent.op}(${target.label})`, data: out.fc, style: { fill: [245, 158, 11, 70], line: [245, 158, 11, 255], lineWidth: 2, pointRadius: 5 } });
    pushMsg({ role: 'agent', text: out.summary });
    return;
  }
  pushMsg({ role: 'agent', text: `Not sure what to map for “${text}”. Try KB search, an OSM entity, a relation, or an analysis.` });
}
