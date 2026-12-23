import type { FeatureCollection } from 'geojson';

export type Box = [number, number, number, number];

/** What to show of several layers: the last one, and each other that would be wholly off the screen then. A state's
 *  outline that a city lies in does not move the view away from the city. */
export function frame(boxes: Box[]): Box | null {
  const last = boxes[boxes.length - 1];
  if (!last) return null;
  return boxes.filter((b) => b[2] < last[0] || b[0] > last[2] || b[3] < last[1] || b[1] > last[3])
    .reduce<Box>((f, b) => [Math.min(f[0], b[0]), Math.min(f[1], b[1]), Math.max(f[2], b[2]), Math.max(f[3], b[3])], last);
}

/** A [minLon, minLat, maxLon, maxLat] box as a FeatureCollection, so anything that frames
 *  features can frame a raster's footprint too. */
export function bboxToFC(b: Box): FeatureCollection {
  const [w, s, e, n] = b;
  return {
    type: 'FeatureCollection',
    features: [{
      type: 'Feature', properties: {},
      geometry: { type: 'Polygon', coordinates: [[[w, s], [e, s], [e, n], [w, n], [w, s]]] },
    }],
  };
}
