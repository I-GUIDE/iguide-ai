"""Does each tool work on this server? (architecture stage 405)

    docker compose exec agent-api python -m agent_runtime.tool_check [TOOL ...] [--json FILE]

Calls every tool that a turn has here once, with a small example, as a turn calls it: through the
guards, under the tool's time limit, with the services that this server names. No model is asked. The
examples work on a made-up layer, table and raster whose right answers are known, so that a tool that
answers wrongly is found as well as one that does not answer. What it stores belongs to a user of its
own, and is deleted at the end. The exit code is 1 when a tool failed.

A tool that a person or the page has to be there for is not called; ``NOT_CALLED`` says why.
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import logging
import math
import random
import sys
import time
import uuid
from datetime import date, timedelta
from typing import Any, Callable, Dict, List, NamedTuple, Optional, Tuple

import agent_runtime  # noqa: F401 - before any library that opens geodata (stage 373)

USER = "tool-check"
SIDE = 8                    # the made-up layer has SIDE x SIDE square zones of KM kilometres
KM = 2.0
POINTS = 400
RISE = 0.1                  # the made-up raster rises 1 m in 10, eastward: 5.7 degrees everywhere
WEST, SOUTH = -88.30, 40.02
BBOX = [-88.24, 40.09, -88.21, 40.11]
PLACE = "Urbana, Illinois"

_HUB = "needs a person's JupyterHub; gis_harness/hub_live_check.py tries those"
#: Tools that this does not call, and why.
NOT_CALLED: Dict[str, str] = {
    **dict.fromkeys(("notebook_test_on_platform", "hub_files", "hub_fetch", "hub_save", "hub_sendable", "hub_manage",
                     "hub_read", "hub_write", "hub_edit", "hub_shell", "hub_kernels", "hub_run_code",
                     "hub_conda_kernel"), _HUB),
    "ask_user": "ends the turn with a question to a person",
    "request_network_host": "asks a person",
    "spawn_subagent": "asks a model",
    "look_at_image": "asks a model",
    "map_action": "changes layers of a page that is open",
}


class Missing(Exception):
    """An example needs what an earlier one was to make."""


class Files(dict):
    def __missing__(self, key: str) -> str:
        raise Missing(key)


class Example(NamedTuple):
    tool: str
    args: Callable[[Files], Dict[str, Any]]
    #: What a right answer has: called with the result, it says what is wrong, or nothing.
    right: Callable[[Any], Any] = lambda r: None
    #: ``{name: file ending, or a function of the result}`` that later examples use.
    keeps: Dict[str, Any] = {}


def _files_of(value: Any) -> List[Dict[str, Any]]:
    if isinstance(value, dict):
        here = [value] if value.get("file_id") and value.get("filename") else []
        return here + [f for v in value.values() for f in _files_of(v)]
    if isinstance(value, list):
        return [f for v in value for f in _files_of(v)]
    return []


def _file(value: Any, ending: str) -> Optional[str]:
    return next((f["file_id"] for f in _files_of(value) if str(f["filename"]).endswith(ending)), None)


def _makes(ending: str) -> Callable[[Any], Optional[str]]:
    return lambda r: None if _file(r, ending) else f"no {ending} file in the result"


def _finds(r: Any) -> Optional[str]:
    rows = r.get("documents", r.get("results", r.get("hits"))) if isinstance(r, dict) else None
    return None if rows else "nothing was found, although there is something"


def _near(key: str, wanted: float, part: float = 0.02) -> Callable[[Any], Optional[str]]:
    """The number under *key*, wherever it is in the result, is *wanted* to within *part* of it."""
    def seek(value: Any) -> List[Any]:
        if isinstance(value, dict):
            return [v for k, v in value.items() if k == key] + [x for v in value.values() for x in seek(v)]
        return [x for v in value for x in seek(v)] if isinstance(value, list) else []

    def check(r: Any) -> Optional[str]:
        got = [v for v in seek(r) if isinstance(v, (int, float))]
        if any(abs(v - wanted) <= abs(wanted) * part for v in got):
            return None
        return f"{key} should be about {wanted:g} and is {', '.join(f'{v:g}' for v in got[:4]) or 'not there'}"
    return check


# ---- the made-up data ---------------------------------------------------------------------------

def _zones() -> str:
    high, wide = KM / 111.0, KM / (111.32 * math.cos(math.radians(SOUTH + KM * SIDE / 222)))
    rows = []
    for n in range(SIDE * SIDE):
        i, j = n % SIDE, n // SIDE
        (w, e), (s, t) = ([round(WEST + k * wide, 6) for k in (i, i + 1)], [round(SOUTH + k * high, 6) for k in (j, j + 1)])
        ring = [[w, s], [e, s], [e, t], [w, t], [w, s]]
        rows.append({"type": "Feature", "geometry": {"type": "Polygon", "coordinates": [ring]},
                     "properties": {"GEOID": f"z{n:02d}", "side": "west" if i < SIDE / 2 else "east",
                                    "income": 30000 + 5000 * i + 137 * ((n * 7) % 5),
                                    "rent": 500 + 100 * i + 2.74 * ((n * 7) % 5), "people": 100 + n}})
    return json.dumps({"type": "FeatureCollection", "features": rows})


def _points() -> str:
    pick, out = random.Random(1), io.StringIO()
    rows = csv.writer(out)
    rows.writerow(["lon", "lat", "date", "kind", "size"])
    high, wide = SIDE * KM / 111.0, SIDE * KM / 85.2
    for n in range(POINTS):
        spread = (pick.random(), pick.random()) if n % 2 else (0.5 + pick.gauss(0, .02), 0.5 + pick.gauss(0, .02))
        rows.writerow([round(WEST + 0.001 + spread[0] * (wide - 0.002), 6), round(SOUTH + 0.001 + spread[1] * (high - 0.002), 6),
                       date(2025, 1, 1) + timedelta(days=n % 360), "ab"[n % 2], n % 10])
    return out.getvalue()


def _raster() -> bytes:
    import numpy as np
    from rasterio.io import MemoryFile
    from rasterio.transform import from_origin

    heights = np.tile(200 + RISE * 30 * np.arange(300, dtype="float32"), (300, 1))
    with MemoryFile() as f:
        with f.open(driver="GTiff", width=300, height=300, count=1, dtype="float32", crs="EPSG:32616",
                    transform=from_origin(389000, 4439000, 30, 30)) as raster:
            raster.write(heights, 1)
        return f.read()


def _vectors() -> str:
    pick, out = random.Random(2), io.StringIO()
    rows = csv.writer(out)
    rows.writerow(["zone_id", *(f"e{k:03d}" for k in range(8))])
    for n in range(SIDE * SIDE):
        rows.writerow([f"z{n:02d}", n % SIDE, *(round(pick.random(), 4) for _ in range(7))])
    return out.getvalue()


def _own_files() -> Files:
    from werkzeug.datastructures import FileStorage

    from agent_runtime.file_store import save_uploaded_file

    data = {"zones": ("zones.geojson", _zones().encode()), "points": ("points.csv", _points().encode()),
            "raster": ("rising.tif", _raster()), "vectors": ("vectors.csv", _vectors().encode()),
            "text": ("note.txt", b"one line of text\n")}
    return Files({name: save_uploaded_file(FileStorage(io.BytesIO(body), filename=filename))["file_id"]
                  for name, (filename, body) in data.items()})


# ---- one example for each tool ------------------------------------------------------------------

_E = Example


def _z(**more: Any) -> Callable[[Files], Dict[str, Any]]:
    return lambda f: {"file_id": f["zones"], **more}


def _p(**more: Any) -> Callable[[Files], Dict[str, Any]]:
    return lambda f: {"file_id": f["points"], **more}


EXAMPLES: Tuple[Example, ...] = (
    _E("list_conversation_files", lambda f: {}),
    _E("read_text_file", lambda f: {"path": f["text"]}),
    _E("inspect_file_for_analysis", lambda f: {"path": f["points"]}),
    _E("write_text_file", lambda f: {"path": "written.txt", "content": "x"}),
    _E("write_output_file", lambda f: {"filename": "written.csv", "content": "a,b\n1,2\n"}, _makes(".csv")),
    # layers
    _E("inspect_vector", _z()),
    _E("add_map_layer", _z(render="choropleth", column="income"), _makes(".geojson")),
    _E("add_raster_layer", lambda f: {"file_id": f["raster"]}),
    _E("render_map_image", _z(column="income"), _makes(".png")),
    _E("vector_to_geojson", _p(), _makes(".geojson")),
    _E("reproject_vector", _z(target_crs="EPSG:32616")),
    _E("vector_spatial_join", lambda f: {"left_file_id": f["points"], "right_file_id": f["zones"]}, _near("feature_count", POINTS)),
    _E("clip_layer", lambda f: {"target_file_id": f["points"], "clip_file_id": f["zones"]}, _near("feature_count", POINTS)),
    _E("dissolve_layer", _z(by="side"), _near("feature_count", 2), {"halves": ".geojson"}),
    _E("intersect_layers", lambda f: {"left_file_id": f["zones"], "right_file_id": f["halves"]}, _near("feature_count", SIDE * SIDE)),
    _E("erase_layer", lambda f: {"target_file_id": f["zones"], "erase_file_id": f["halves"]}, _near("feature_count", 0)),
    _E("buffer_layer", _p(distance=1, units="km"), _near("total_area_km2", POINTS * math.pi, 0.01)),
    _E("simplify_layer", _z(tolerance_m=10), _makes(".geojson")),
    _E("geometry_summary", _z(), _near("total_area_km2", (SIDE * KM) ** 2, 0.01)),
    _E("select_by_attribute", _z(column="side", op="==", value="west"), _near("feature_count", SIDE * SIDE / 2)),
    _E("count_points_in_areas", lambda f: {"points_file_id": f["points"], "areas_file_id": f["zones"]},
       _near("points_matched", POINTS)),
    _E("aggregate_to_grid", lambda f: {"points_file_id": f["points"], "cell_km": 2}, _near("points_binned", POINTS)),
    _E("nearest_distance", lambda f: {"from_file_id": f["points"], "to_file_id": f["zones"]}, _near("matched", POINTS)),
    _E("cluster_points", _p(eps_km=0.5, min_samples=10), _makes(".geojson")),
    _E("summary_statistics", _z(column="income", by="side")),
    # time
    _E("detect_time_column", _p()),
    _E("filter_by_time", _p(start="2025-02-01", end="2025-02-28"), _near("feature_count", 37)),
    _E("time_series", _p(freq="month"), _near("records_counted", POINTS)),
    _E("compare_periods", lambda f: {"file_id": f["points"], "areas_file_id": f["zones"],
                                     "period_a": "2025-01-01..2025-06-30", "period_b": "2025-07-01..2025-12-31"},
       _makes(".geojson")),
    _E("temporal_hotspots", _p(freq="month", cell_km=2)),
    # statistics
    _E("spatial_weights", _z(weights="queen"), _near("mean_neighbors", 6.56)),
    _E("global_spatial_autocorrelation", _z(column="income")),
    _E("local_moran_lisa", _z(column="income"), _makes(".geojson")),
    _E("local_getis_ord", _z(column="income"), _makes(".geojson")),
    _E("moran_scatterplot", _z(column="income"), _makes(".png")),
    _E("spatial_regression", _z(y_column="rent", x_columns=["income"])),
    _E("regionalize", _z(columns=["income", "rent"], n_regions=4), _makes(".geojson")),
    _E("heatmap_image", lambda f: {"points_file_id": f["points"]}, _makes(".png")),
    _E("choropleth_image", lambda f: {"gdf_file_id": f["zones"], "column": "income"}, _makes(".png")),
    # places
    _E("geocode_places", lambda f: {"places": PLACE}),
    _E("reverse_geocode", lambda f: {"points": "[[40.1106, -88.2073]]"}),
    _E("admin_boundary", lambda f: {"area": "Champaign", "state": "Illinois", "level": "county"}, _makes(".geojson")),
    _E("overpass_search", lambda f: {"feature": "library", "bbox": ",".join(map(str, BBOX))}),
    # rasters
    _E("dem_for_region", lambda f: {"bbox": BBOX}, _makes(".tif")),
    _E("terrain_derivative", lambda f: {"raster_file_id": f["raster"], "kind": "slope"},
       _near("mean", math.degrees(math.atan(RISE)))),
    _E("inundation_at_level", lambda f: {"raster_file_id": f["raster"], "level_m": 250}, _near("flooded_km2", 4.59)),
    _E("zonal_stats_for_raster", lambda f: {"raster_file_id": f["raster"], "polygons_file_id": f["zones"],
                                            "zone_id_field": "GEOID"}, _near("zones_with_values", 25)),
    # satellite embeddings
    _E("list_embedding_models", lambda f: {}),
    _E("embed_region", lambda f: {"bbox": BBOX}, _makes(".tif"), {"package": ".npz"}),
    _E("segment_region", lambda f: {"bbox": BBOX, "k": 4}),
    _E("embedding_change", lambda f: {"bbox": BBOX, "years": [2021, 2023]}),
    _E("compare_regions", lambda f: {"bbox_a": BBOX, "bbox_b": [-88.30, 40.09, -88.27, 40.11]}),
    _E("align_embedding_colors", lambda f: {"file_ids": [f["package"]]}),
    _E("list_prediction_heads", lambda f: {}),
    _E("list_embedding_packages", lambda f: {}),
    _E("predict_for_region", lambda f: {"bbox": BBOX}),
    _E("predict_from_package", lambda f: {"file_id": f["package"]}),
    _E("embed_zones", _z(zone_id_field="GEOID", zone_ids=["z00", "z01"]), _makes(".csv")),
    _E("fit_zone_model", lambda f: {"vectors_csv_file_id": f["vectors"], "polygons_file_id": f["zones"],
                                    "label_column": "income", "zone_id_field": "GEOID"}, _near("r2", 1, 0.1)),
    # code and notebooks
    _E("execute_code", lambda f: {"code": "import geopandas as gpd\nprint(len(gpd.read_file('zones.geojson')))\n"
                                          "open('made.txt', 'w').write('x')"}, _makes(".txt")),
    _E("write_workspace_file", lambda f: {"path": "a.py", "content": "print(1)\n"}),
    _E("read_workspace_file", lambda f: {"path": "a.py"}),
    _E("edit_workspace_file", lambda f: {"path": "a.py", "old_text": "print(1)", "new_text": "print(2)"}),
    _E("notebook_edit", lambda f: {"path": "a.ipynb", "action": "insert", "index": 0, "source": "print(40 + 2)"}),
    _E("notebook_read", lambda f: {"path": "a.ipynb"}),
    _E("notebook_run", lambda f: {"path": "a.ipynb"}, lambda r: None if "42" in json.dumps(r) else "42 was not printed"),
    _E("notebook_execute", lambda f: {"path": "a.ipynb"}, lambda r: None if "42" in json.dumps(r) else "42 was not printed"),
    _E("notebook_kernel", lambda f: {"path": "a.ipynb", "action": "shutdown"}),
    # QGIS
    _E("qgis_processing_help", lambda f: {"algorithm": "native:buffer"}),
    _E("qgis_processing_run", lambda f: {"algorithm": "native:centroids", "parameters_json": json.dumps(
        {"INPUT": f["zones"], "OUTPUT": "centres.geojson"})}, _makes(".geojson")),
    _E("qgis_metric_buffer", lambda f: {"input_layer": f["zones"], "distance_meters": 500}, _makes(".geojson")),
    _E("pyqgis_layer_summary", lambda f: {"layer_path": f["zones"]}),
    _E("qgis_map_image", lambda f: {"layers_json": json.dumps([{"path": f["zones"]}])}, _makes(".png")),
    # the platform's knowledge and the web
    _E("agent_kb_search", lambda f: {"query": "flood"}, keeps={"block": lambda r: _first(r, "doc_id", "id")}),
    _E("get_kb_block", lambda f: {"doc_id": f["block"]}),
    _E("kb_method_search", lambda f: {"query": "hot spot"}, keeps={"method": lambda r: _first(r, "method_id", "id", "name")}),
    _E("get_method_contract", lambda f: {"method_id": f["method"]}),
    _E("kb_select_rows", lambda f: {"df_file_id": f["points"], "column": "kind", "values_csv": "a"},
       lambda r: None if _first(r, "file_id") else "no file in the result"),
    _E("keyword_search", lambda f: {"query": "flood"}, _finds, {"element": lambda r: _first(r, "doc_id")}),
    _E("semantic_search", lambda f: {"query": "flood risk"}, _finds),
    _E("spatial_search", lambda f: {"query": "data about Illinois"}, _finds),
    _E("neo4j_search", lambda f: {"query": "flood"}, _finds),
    _E("neo4j_get_element_by_id", lambda f: {"element_id": f["element"]}, _finds),
    _E("neo4j_explore_related_nodes", lambda f: {"element_id": f["element"]}),
    _E("stage_element", lambda f: {"element_id": f["element"]}),
    _E("stage_url", lambda f: {"url": "https://raw.githubusercontent.com/python/cpython/main/LICENSE"}),
    _E("list_staged_inputs", lambda f: {}),
    _E("opengeodata_search", lambda f: {"query": "dataset of dams in the United States"}, _finds),
    _E("fetch_public_data", lambda f: {"url": "https://api.census.gov/data/2020/dec/pl.json"}),
    _E("web_search", lambda f: {"query": "USGS 3DEP elevation"}, _finds, {"page": lambda r: _first(r, "url")}),
    _E("web_fetch", lambda f: {"url": f["page"]}),
    _E("paper_search", lambda f: {"query": "spatial autocorrelation"}, _finds),
    _E("list_available_skills", lambda f: {}, keeps={"skill": lambda r: _first(r, "name")}),
    _E("load_skill", lambda f: {"skill_name": f["skill"]}),
)


def _first(value: Any, *keys: str) -> Optional[str]:
    """The first text under one of *keys*, wherever it is in the result."""
    if isinstance(value, dict):
        for key in keys:
            if isinstance(value.get(key), str) and value[key]:
                return value[key]
    for v in (value.values() if isinstance(value, dict) else value if isinstance(value, list) else ()):
        found = _first(v, *keys)
        if found:
            return found
    return None


# ---- the run ------------------------------------------------------------------------------------

def _call(tool: Any, args: Dict[str, Any]) -> Tuple[Any, str]:
    """``(result, what is wrong)`` of one call, made as a turn makes it."""
    from agent_runtime import turn_log
    from agent_runtime.executor_factory import run_tool_with_memo

    out = run_tool_with_memo(tool.name, args, f"check_{uuid.uuid4().hex[:8]}", lambda: tool.invoke(args))
    content = getattr(out, "content", out)
    text = content if isinstance(content, str) else json.dumps(content, default=str)
    try:
        value = json.loads(text)
    except ValueError:
        value = text
    said = turn_log.parse_result(text)
    if said["ok"] and getattr(out, "status", None) != "error":
        return value, ""
    words = (value.get("error") or value.get("message")) if isinstance(value, dict) else ""
    return value, str(words or text)


def run(only: Tuple[str, ...] = (), tell: Callable[[Dict[str, Any]], None] = lambda row: None) -> List[Dict[str, Any]]:
    """One row for each tool: ``{tool, state, seconds, words}``. *state* is ``ok``, ``wrong`` (it answered,
    and not with what is right), ``failed``, ``not here`` (no turn of this server has it), ``not tried``
    (it needs what an earlier one did not make) or ``not called`` (``NOT_CALLED``)."""
    from agent_runtime import file_store, identity, plugins, turn_log

    thread = f"tool-check-{uuid.uuid4().hex}"
    user, session = identity.set_user(identity.User(id=USER, role=1)), file_store.set_session(thread)
    rows: List[Dict[str, Any]] = []

    def row(tool: str, state: str, words: str = "", seconds: Optional[float] = None) -> None:
        rows.append({"tool": tool, "state": state, "seconds": seconds, "words": " ".join(words.split())[:300]})
        tell(rows[-1])

    try:
        files = _own_files()
        ctx = plugins.TurnContext(peer="analyze", thread_id=thread, unified=True, input_file_ids=list(files.values()),
                                  handles={"single_loop": True})
        bound = {t.name: t for t in plugins.registry().resolve_tools(ctx)}
        needed = _needed(only)
        with turn_log.bind(turn_log.new_log(), "analyze"):
            for example in EXAMPLES:
                if needed and example.tool not in needed:
                    continue
                if example.tool not in bound:
                    row(example.tool, "not here")
                    continue
                try:
                    args = example.args(files)
                except Missing as exc:
                    row(example.tool, "not tried", f"it needs what {_maker(str(exc.args[0]))} makes")
                    continue
                started = time.monotonic()
                try:
                    value, wrong = _call(bound[example.tool], args)
                except Exception as exc:  # noqa: BLE001 - what a turn's model would read
                    value, wrong = None, f"{type(exc).__name__}: {exc}"
                seconds = round(time.monotonic() - started, 2)
                if wrong:
                    row(example.tool, "failed", wrong, seconds)
                    continue
                for name, what in example.keeps.items():
                    found = what(value) if callable(what) else _file(value, what)
                    if found:
                        files[name] = found
                wrong = example.right(value) or ""
                row(example.tool, "wrong" if wrong else "ok", wrong, seconds)
        named = {e.tool for e in EXAMPLES}
        for name in sorted(set(bound) - named):
            if not only or name in only:
                row(name, "not called", NOT_CALLED.get(name, "it has no example"))
    finally:
        file_store.delete_conversation_files(thread)
        file_store.reset_session(session)
        identity.reset_user(user)
    return rows


def _maker(name: str) -> str:
    return next((e.tool for e in EXAMPLES if name in e.keeps), name)


def _needed(only: Tuple[str, ...]) -> set:
    """*only*, and the examples that make what those need."""
    out, todo = set(), list(only)
    while todo:
        tool = todo.pop()
        if tool in out:
            continue
        out.add(tool)
        for example in (e for e in EXAMPLES if e.tool == tool):
            names = {n: n for e in EXAMPLES for n in e.keeps}
            asked: List[str] = []

            class Asks(dict):
                def __missing__(self, key: str) -> str:
                    asked.append(key)
                    return "x"

            example.args(Asks())          # type: ignore[arg-type]
            todo += [_maker(n) for n in asked if n in names]
    return out


def main(argv: Optional[List[str]] = None) -> int:
    ask = argparse.ArgumentParser(prog="python -m agent_runtime.tool_check", description=__doc__.split("\n")[0])
    ask.add_argument("tools", nargs="*", metavar="TOOL", help="only these, and what they need")
    ask.add_argument("--json", metavar="FILE", help="write the rows there too")
    given = ask.parse_args(argv)
    unknown = sorted(set(given.tools) - {e.tool for e in EXAMPLES})
    if unknown:
        ask.error(f"no example for {', '.join(unknown)}")

    def tell(row: Dict[str, Any]) -> None:
        took = "" if row["seconds"] is None else f"{row['seconds']:.1f} s"
        print(f"{row['state']:<10} {took:>8}  {row['tool']:<32} {row['words']}".rstrip(), flush=True)

    rows = run(tuple(given.tools), tell)
    if given.json:
        with open(given.json, "w", encoding="utf-8") as f:
            json.dump(rows, f, indent=1)
    count = {s: sum(r["state"] == s for r in rows) for s in ("ok", "wrong", "failed", "not tried", "not here", "not called")}
    print("\n" + ", ".join(f"{n} {s}" for s, n in count.items() if n))
    return 1 if count["wrong"] or count["failed"] else 0


if __name__ == "__main__":
    logging.disable(logging.WARNING)
    sys.exit(main())
