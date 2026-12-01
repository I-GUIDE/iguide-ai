"""A template tool plugin: summarise a GeoJSON file.

The host calls run(args, files) in the code sandbox, with no network.

  args   every parameter of plugin.json. A `file` parameter holds the file's local path.
  files  the `file` parameters again, name -> local path. Same path as in args.

Return a dict of JSON values. Write output files under out/; a GeoJSON there is drawn on the map.
"""
import json
import os
import re


def _positions(geometry):
    """Every [x, y] of a GeoJSON geometry, whatever its type."""
    if not isinstance(geometry, dict):
        return
    if geometry.get("type") == "GeometryCollection":
        for part in geometry.get("geometries") or []:
            yield from _positions(part)
        return
    stack = [geometry.get("coordinates")]
    while stack:
        item = stack.pop()
        if isinstance(item, (list, tuple)) and item:
            if isinstance(item[0], (int, float)):
                yield item[0], item[1]
            else:
                stack.extend(item)


def run(args, files):
    # A file parameter's path is in files[param] (and in args[param]). Open that path.
    path = files.get("layer")
    if not path or not os.path.exists(path):
        return {"error": "layer is required: pass a GeoJSON file"}
    try:
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
    except (ValueError, UnicodeDecodeError):
        return {"error": "layer is not a GeoJSON file: it could not be read as JSON"}
    if not isinstance(data, dict) or data.get("type") != "FeatureCollection":
        return {"error": "layer is not a GeoJSON FeatureCollection"}

    features = data.get("features") or []
    types = sorted({(f.get("geometry") or {}).get("type") for f in features
                    if isinstance(f, dict) and f.get("geometry")})
    xs, ys = [], []
    for feature in features:
        for x, y in _positions((feature or {}).get("geometry")):
            xs.append(x)
            ys.append(y)
    bbox = [min(xs), min(ys), max(xs), max(ys)] if xs else None

    result = {"feature_count": len(features), "geometry_types": types, "bbox": bbox}

    # An output file goes under out/. This one is a GeoJSON, so it reaches the user's map.
    if bbox:
        west, south, east, north = bbox
        ring = [[west, south], [east, south], [east, north], [west, north], [west, south]]
        label = re.sub(r"[^a-z0-9_-]+", "_", str(args.get("label") or "extent").lower()).strip("_") or "extent"
        out_path = os.path.join("out", f"{label}.geojson")
        with open(out_path, "w", encoding="utf-8") as handle:
            json.dump({"type": "FeatureCollection", "features": [{
                "type": "Feature", "properties": {"feature_count": len(features)},
                "geometry": {"type": "Polygon", "coordinates": [ring]}}]}, handle)
        result["output_file"] = out_path
    return result
