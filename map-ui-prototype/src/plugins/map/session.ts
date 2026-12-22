// The map's part of a saved conversation, and of an upload (architecture stage 134).
import type { FeatureCollection } from 'geojson';
import { layerBBox } from './analysis';
import { fetchAgentFile } from '../../agentClient';
import type { LayerArtifact } from '../../contracts';
import { toStoredLayer } from '../../sessionStore';
import type { SessionHooks, Shell, UploadHooks } from '../../shell/plugin';
import { fileKey, fitView, layersNow, mapStore, putLayer, refs, regionNow, setLayers } from './store';

export const mapSession: SessionHooks = {
  snapshot: () => ({
    layers: layersNow().map(toStoredLayer),
    region: regionNow() ?? undefined,
  }),

  async restore(rec, shell) {
    // Another conversation may be opened while this one's layers are fetched.
    const shown = ++refs.shown;
    const left = () => refs.shown !== shown;
    // What counts as drawn is what this conversation brings back, so a turn that is read again
    // (stage 361) draws what it drew before. As at upload time, that includes each upload: a later
    // turn that lists it does not bring back a second copy of it through the artifact fallback.
    refs.loadedArtifacts.clear();
    refs.layerSourceFiles.clear();
    for (const id of rec.fileIds || []) refs.layerSourceFiles.add(id);
    setLayers([]);
    refs.autoRevealed = false;
    refs.lastView = null;
    // Geometry was never stored — re-fetch each layer from the file store, which keeps its
    // files indefinitely. A layer with no sourceUrl (a local upload preview, a mock preview)
    // cannot come back; it is skipped rather than restored empty.
    const restored: LayerArtifact[] = [];
    for (const l of rec.layers || []) {
      if (l.kind === 'raster') { restored.push(l); continue; }
      const url = (l as any).sourceUrl;
      // A layer delivered inline (overpass_search, spatial_search) has no url behind it, so its
      // stored geometry IS the copy — use it directly instead of dropping the layer.
      const inline = (l as any).data;
      if (!url) {
        if (inline?.features?.length) restored.push(l as LayerArtifact);
        continue;
      }
      try {
        const res = await fetchAgentFile(shell.resolveUrl(url), shell.agentConfig());
        if (left()) return [];
        if (!res.ok) continue;
        const fc = await res.json();
        if (left()) return [];
        if (!fc || !Array.isArray(fc.features) || !fc.features.length) continue;
        restored.push({ ...(l as any), data: fc } as LayerArtifact);
        // Back on the map, so it counts as drawn, as a live layer does. The set starts empty in
        // a new tab, and the first turn whose results carried this file's download record
        // (list_conversation_files does) drew it again through the artifact fallback: a second
        // copy, filled, over the restored one.
        refs.layerSourceFiles.add(fileKey(url));
      } catch { /* the file is gone — leave the layer out rather than showing an empty one */ }
    }
    setLayers(restored);
    if (restored.length) {
      shell.openMain('map');
      const first = restored.find((l) => l.kind === 'geojson') as any;
      if (first?.data) fitView(first.data);
    }
    const missing = (rec.layers || []).length - restored.length;
    return missing > 0 ? [`${missing} map layer(s) no longer available`] : [];
  },

  // An earlier message is being edited (stage 183): the layers the dropped turns added come off,
  // except one a kept turn also added, or the upload of a file the edited message keeps.
  rewind(dropped, kept, keepFiles) {
    const ids = (ms: typeof dropped) => ms.flatMap((m) => ((m as any).mapLayerIds as string[] | undefined) ?? []);
    const stays = new Set(ids(kept));
    const keptFiles = new Set(keepFiles.map((a) => a.download_url).filter(Boolean).map((u) => fileKey(u!)));
    const gone = new Set(ids(dropped).filter((id) => !stays.has(id)));
    setLayers((prev) => prev.filter((l) => !gone.has(l.id)
      || (!!(l as any).sourceUrl && keptFiles.has(fileKey((l as any).sourceUrl)))));
  },

  // The shell closes the pane itself; this clears what was on it.
  reset() {
    refs.shown += 1;
    refs.uploadContext = '';
    mapStore.set((s) => ({ ...s, layers: [], drawnRegion: null }));
    refs.autoRevealed = false;
    refs.lastView = null;
  },
};

export async function mapUpload(files: File[], _shell: Shell): Promise<UploadHooks> {
  // Always try to show GeoJSON on the map locally for instant feedback.
  // previews[i] is the layer files[i] drew, if it drew one.
  const previews: (string | undefined)[] = [];
  for (const [i, f] of files.entries()) {
    if (/\.(geo)?json$/i.test(f.name)) {
      try { const j = JSON.parse(await f.text());
        const fc: FeatureCollection = j.type === 'FeatureCollection' ? j : j.type === 'Feature' ? { type: 'FeatureCollection', features: [j] } : { type: 'FeatureCollection', features: [{ type: 'Feature', geometry: j, properties: {} }] };
        const name = f.name.replace(/\.(geo)?json$/i, '');
        putLayer({ kind: 'geojson', id: `upload-${name}`, source: 'upload', label: `Upload: ${name}`, data: fc, style: { fill: [239, 68, 68, 90], line: [239, 68, 68, 255], pointRadius: 6 }, fitBounds: true });
        previews[i] = `upload-${name}`;
        fitView(fc);
        // Remember the upload's extent so the agent can bound Overpass by "the geojson I uploaded".
        try { const bb = layerBBox(fc); refs.uploadContext = `The uploaded file "${name}" covers bbox [${bb.map((x) => x.toFixed(4)).join(', ')}] (minLon,minLat,maxLon,maxLat, EPSG:4326).`; } catch { /* */ }
      } catch { /* not parseable geojson */ }
    }
  }
  return {
    offlineNote: `Loaded ${files.length} file(s) onto the map.`,
    uploaded(recs) {
      // The preview layer above was built from the local File, so it has no url and could
      // not survive a reload. Now that the same bytes live in the file store, record where
      // to re-fetch them so a restored session shows the upload too.
      //
      // Every upload is on the map already, as the preview above, so the artifact fallback must
      // not draw it again. It did, after any turn whose results carried the upload's download
      // record, and the agent's file listing carries it now that the upload names this
      // conversation. Registered by id, because the server's secure_filename rewrites names.
      for (const r of recs) {
        if (r.file_id) refs.layerSourceFiles.add(r.file_id);
      }
      // Paired by POSITION, not by name. The route answers one record per file, in the order
      // sent, but names it by werkzeug's secure_filename: "My Data.geojson" comes back as
      // "My_Data.geojson", "roads(1).geojson" as "roads1.geojson". Matched by name, such a
      // preview never got its url and was stored inline, which INLINE_KEEP_BYTES drops past
      // 2 MB: a 3.8 MB upload reopened as "0 layer(s) restored, 1 no longer available".
      // A count that disagrees pairs nothing: a wrong pairing would restore one file's
      // geometry under another's name.
      if (recs.length !== files.length) return;
      recs.forEach((r, i) => {
        const id = previews[i];
        if (!id || !r.download_url) return;
        // The preview also takes the id the agent's layer of this file will carry (one
        // layer per source file), so the agent drawing the same upload restyles the preview
        // instead of drawing the same polygons a second time.
        const nextId = r.layer_id || id;
        // A layer already holding that id (the same file uploaded again, or already drawn by
        // the agent) gives way, so ids stay unique.
        setLayers((prev) => prev
          .filter((l) => l.id === id || l.id !== nextId)
          .map((l) => (
            l.id === id && l.kind === 'geojson'
              ? { ...l, id: nextId, sourceUrl: r.download_url } : l)));
      });
    },
  };
}
