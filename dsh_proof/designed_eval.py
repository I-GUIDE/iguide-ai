"""Check the designed conversation's OUTPUTS, not its wording: the files a turn put on the map.

``designed.py`` checks what each turn delivered, from the event stream. This reads what was
delivered. It saves every map layer of every turn while the server that made it is still up
(``gis_harness.screenshots.capture_layers``, the harness's own layout), then checks the files:

* turn 1, the county: one polygon, GEOID 17019, whose area on the ellipsoid is within 0.5% of the
  Census Bureau's AREALAND + AREAWATER (the reference T01 of the GIS harness uses);
* turn 2, the choropleth: one polygon per census tract of the county (counted from TIGERweb with
  the agent's own ``admin_boundary``), every tract carrying an elevation, all in a range the
  county's terrain allows (150 to 300 m);
* turn 3, the hillshade: a raster layer whose bounds contain Urbana, and whose pixels vary (an
  image of one colour is not terrain);
* turn 4, the follow-up: the tracts the answer calls highest and lowest, and the difference it
  states, against the argmax, argmin and spread of the turn-2 file's own elevation column. The one
  check that tells an answer remembering its earlier result from one inventing it.

    PYTHONPATH=$PWD python dsh_proof/designed_eval.py --runs <dir> --arm own=http://127.0.0.1:5312 ...
"""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

COUNTY_AREA_KM2 = (2579898029 + 6110528) / 1e6        # Census TIGERweb AREALAND + AREAWATER
URBANA = (-88.2073, 40.1106)
ELEV_RANGE = (150.0, 300.0)


def tract_count() -> int:
    """Champaign County's census tracts, from TIGERweb through the agent's own tool."""
    from agent_runtime.admin_boundary_tools import make_admin_boundary_tools

    tool = make_admin_boundary_tools()[0]
    out = json.loads(tool.invoke({"area": "Champaign", "state": "IL", "level": "county",
                                  "subdivide": "tracts"}))
    return int(out.get("feature_count") or len(out.get("geoids") or []))


def layer_files(tdir: Path, turn: int) -> List[Path]:
    return sorted((tdir / "layers").glob(f"turn{turn}__*")) if (tdir / "layers").exists() else []


def map_layers(events: Path) -> List[Dict[str, Any]]:
    out = []
    for line in events.read_text().splitlines():
        e = json.loads(line)
        if e.get("event") == "map_layer":
            out.append(e.get("data") or {})
    return out


def geodesic_km2(gdf) -> float:
    from pyproj import Geod

    geod = Geod(ellps="WGS84")
    g = gdf.to_crs(4326) if gdf.crs else gdf
    return sum(abs(geod.geometry_area_perimeter(geom)[0]) for geom in g.geometry if geom is not None) / 1e6


def elevation_column(gdf) -> Optional[str]:
    """The numeric column holding mean elevation: named for it if one is, else any numeric
    column whose values sit in the county's elevation range."""
    import pandas as pd

    numeric = [c for c in gdf.columns if c != "geometry" and pd.api.types.is_numeric_dtype(gdf[c])]
    named = [c for c in numeric if re.search(r"elev.*mean|mean.*elev|elev", c, re.I)]
    for c in named + numeric:
        v = gdf[c].dropna()
        if len(v) and ELEV_RANGE[0] <= v.min() and v.max() <= ELEV_RANGE[1]:
            return c
    return None


def turn2_table(tdir: Path) -> Tuple[Optional[Any], Optional[str], Optional[str]]:
    """The turn-2 choropleth's polygons, elevation column and GEOID column, or Nones."""
    import geopandas as gpd

    best = None
    for f in layer_files(tdir, 2):
        if f.suffix != ".geojson":
            continue
        try:
            g = gpd.read_file(f)
        except Exception:  # noqa: BLE001 - an unreadable layer is not the table
            continue
        col = elevation_column(g)
        if col and len(g) > 1 and (best is None or len(g) > len(best[0])):
            gid = next((c for c in g.columns if c.upper() == "GEOID"), None)
            best = (g, col, gid)
    return best if best else (None, None, None)


def check_turn(turn: int, tdir: Path, answer: str, n_tracts: int) -> Dict[str, Any]:
    import geopandas as gpd

    evs = tdir / f"turn{turn}.events.jsonl"
    files = layer_files(tdir, turn)
    if turn == 1:
        for f in files:
            if f.suffix != ".geojson":
                continue
            g = gpd.read_file(f)
            if len(g) == 1 and set(g.geom_type) <= {"Polygon", "MultiPolygon"}:
                area = geodesic_km2(g)
                gid = str(g.iloc[0].get("GEOID", "")) if "GEOID" in g.columns else ""
                return {"county polygon": True, "GEOID 17019": gid == "17019",
                        "area within 0.5% of Census": abs(area - COUNTY_AREA_KM2) / COUNTY_AREA_KM2 <= 0.005,
                        "_area_km2": round(area, 1)}
        return {"county polygon": False}
    if turn == 2:
        g, col, _ = turn2_table(tdir)
        if g is None:
            return {"elevation layer": False}
        v = g[col]
        return {"elevation layer": True, f"one polygon per tract ({n_tracts})": len(g) == n_tracts,
                "every tract has a value": bool(v.notna().all()),
                "values in 150-300 m": bool(v.dropna().between(*ELEV_RANGE).all()),
                "_column": col, "_tracts": len(g)}
    if turn == 3:
        rasters = [d for d in map_layers(evs) if d.get("render") == "raster" and d.get("bounds")]
        if not rasters:
            return {"raster layer": False}
        w, s, e, n = rasters[-1]["bounds"]
        contains = w <= URBANA[0] <= e and s <= URBANA[1] <= n
        varies = None
        for f in files:
            if f.suffix in (".png", ".jpg", ".tif"):
                try:
                    import numpy as np
                    from PIL import Image

                    a = np.asarray(Image.open(f).convert("L"), dtype=float)
                    varies = bool(a.std() > 5)
                except Exception:  # noqa: BLE001
                    pass
        return {"raster layer": True, "bounds contain Urbana": contains,
                "pixels vary": bool(varies) if varies is not None else False}
    g, col, gid = turn2_table(tdir)
    if g is None or gid is None:
        return {"turn-2 table to check against": False}
    hi, lo = g.loc[g[col].idxmax()], g.loc[g[col].idxmin()]
    diff = float(hi[col] - lo[col])
    nums = [float(x) for x in re.findall(r"(?<![\w.])\d+(?:\.\d+)?", (answer or "").replace(",", ""))]
    return {"highest tract matches turn 2": str(hi[gid]) in (answer or ""),
            "lowest tract matches turn 2": str(lo[gid]) in (answer or ""),
            "difference matches turn 2": any(abs(x - diff) <= max(1.0, 0.03 * diff) for x in nums),
            "_expected": f"{hi[gid]} {hi[col]:.1f} m, {lo[gid]} {lo[col]:.1f} m, diff {diff:.1f} m"}


def main() -> None:
    from gis_harness.screenshots import capture_layers

    ap = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    ap.add_argument("--runs", required=True)
    ap.add_argument("--arm", action="append", required=True, help="name=base_url of its live server")
    ap.add_argument("--no-capture", action="store_true")
    a = ap.parse_args()
    n_tracts = tract_count()
    print(f"reference: {n_tracts} tracts, county area {COUNTY_AREA_KM2:.1f} km2", flush=True)
    for spec in a.arm:
        name, base = spec.split("=", 1)
        root = Path(a.runs) / name
        summary = json.loads((root / "summary.json").read_text())
        results = []
        for t, rows in enumerate(summary):
            tdir = root / f"t{t}"
            trial = []
            for r in rows:
                evs = tdir / f"turn{r['turn']}.events.jsonl"
                if not a.no_capture:
                    capture_layers(base, evs)
                res = check_turn(r["turn"], tdir, r.get("answer") or "", n_tracts)
                ok = all(v for k, v in res.items() if not k.startswith("_"))
                trial.append({"turn": r["turn"], "artifact_ok": ok, "artifact_checks": res})
                print(f"{name} t{t} turn{r['turn']} {'OK ' if ok else 'BAD'} {res}", flush=True)
            results.append(trial)
        (root / "artifacts.json").write_text(json.dumps(results, indent=1, default=str))


if __name__ == "__main__":
    main()
