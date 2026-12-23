"""How large an ``embed_zones`` sweep is, how long one takes here, and when the user is asked before it starts.

The service lays a grid of tiles over the zones and asks the imagery provider for every tile that a zone touches: 44
for a city, 1,140 for the census tracts of one county, 65,000 for Illinois. ``embed_zones`` has no cap, because what
a cap leaves out is missing from the map and the picture does not show it. So the tiles are counted before the sweep,
in the way that the service plans them. Above one limit the user is asked, and above a second one the sweep is refused
(stage 381).

Zones that overlap are sent in parts that do not, and put together again, so that each gets all of its own pixels
(stage 386).
"""
from __future__ import annotations

import logging
import math
import os
import shutil
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

TOOL = "embed_zones"

#: The seconds that one sweep may take. The service answers once every tile is done, so one that is not finished by
#: then gives nothing, and the service, which nobody tells to stop, goes on with it all the same.
TIMEOUT_S = float(os.getenv("RS_EMBED_ZONAL_TIMEOUT_S", "900"))

#: A sweep of more tiles than the first number is the user's to approve, and one of more than the second is refused: no
#: single user's approval may keep the service that all of them share busy for hours. In 15 minutes, 300 tiles leave
#: three seconds for each, and 3,000 leave 0.3. A release may set both, and 0 takes a limit away.
ASK_ENV, ASK_ABOVE = "AGENT_EMBED_ASK_ABOVE_TILES", 300
MOST_ENV, MOST = "AGENT_EMBED_MAX_TILES", 3000

#: What a call that names no model and no tile size gets.
MODEL, TILE_PX = "gse", 200

#: Web Mercator metres to a pixel, for the models that are not at 10 (rs-embed 0.5.0). A finished sweep reports its own.
_PIXEL_M: Dict[str, float] = {"prithvi": 30.0, "prithvi_eo_v2_s2_6b": 30.0, "satvision": 1000.0, "satvision_toa": 1000.0}

#: For a model and tile size: the seconds a tile took in the last sweep that finished, and the tiles of the last one
#: that did not, with the time.
_PACE: Dict[Tuple[str, int], float] = {}
_RAN_OUT: Dict[Tuple[str, int], Tuple[int, float]] = {}

#: How long a sweep that was not finished in time speaks against another as large. The service is not told to stop, so
#: it may still be at work on the first.
_RAN_OUT_S = 1800.0

#: The way on, in whatever is not run.
_LESS = "Embed fewer zones at a time (zone_ids), or a smaller area"

#: The most squares that the count draws on. An area that would need more is counted on squares of several tiles.
_MOST_SQUARES = 16_000_000

#: The most numbers in one answer of the service, which the agent reads whole: 5 million took it 680 MB.
_MOST_NUMBERS = 4_000_000

#: The numbers that a model gives for a zone. A finished sweep reports its own, and until then a model has the most
#: that is usual.
_DIMS: Dict[str, int] = {"gse": 64}
_USUAL_MOST = 1024

#: Two zones overlap when they share more than this of the smaller one. Below it, two layers drew one border twice.
_SHARED = 1e-3


def ask_above() -> int:
    return _limit(ASK_ENV, ASK_ABOVE)


def most() -> int:
    return _limit(MOST_ENV, MOST)


def _limit(name: str, default: int) -> int:
    try:
        return max(0, int(os.getenv(name) or default))
    except ValueError:
        return default


# --- the zones and their tiles -----------------------------------------------------------------------------------

def read_zones(path: Any, id_field: Optional[str], zone_ids: Optional[List[str]]) -> Tuple[Any, Dict[str, Any]]:
    """The polygons of a sweep in degrees, with the identifiers that were asked for and are not among them; or None,
    and why they cannot be swept. The sweep and the count before it both read them here."""
    import geopandas as gpd

    try:
        gdf = gpd.read_file(path)
        if gdf.crs is None:
            gdf = gdf.set_crs("EPSG:4326")
        gdf = gdf.to_crs("EPSG:4326")
    except Exception as exc:  # noqa: BLE001
        return None, {"ok": False, "error": f"could not read the polygons: {exc}"}
    if id_field:
        if id_field not in gdf.columns:
            return None, {"ok": False,
                          "error": f"zone_id_field {id_field!r} is not in the layer",
                          "available_columns": [c for c in gdf.columns if c != "geometry"][:40],
                          "hint": "Name a column that identifies each polygon, or omit zone_id_field "
                                  "to key zones by row number — but then use the same setting when "
                                  "fitting, or the vectors and the labels will not meet."}
        # The id is the ONLY thing joining a returned vector back to a polygon — on the map,
        # in the CSV, and in fit_zone_model's merge. A column that cannot key uniquely does
        # not fail: it quietly paints one zone's vector onto every polygon that shares its
        # value, and puts the same feature row in both sides of a cross-validation split.
        blank = gdf[id_field].isna()
        if bool(blank.any()):
            return None, {"ok": False,
                          "error": f"{int(blank.sum())} of {len(gdf)} polygons have no value in "
                                   f"{id_field!r}, so their vectors could not be joined back",
                          "hint": "Fill the column, pick another, or omit zone_id_field to key zones "
                                  "by row number — but then use the same setting when fitting."}
        dup = gdf[id_field][gdf[id_field].duplicated(keep=False)]
        if len(dup):
            examples = sorted({str(v) for v in dup})[:4]
            return None, {"ok": False,
                          "error": f"{id_field!r} does not identify a polygon uniquely: {len(dup)} "
                                   f"polygons share {dup.nunique()} value(s), e.g. {examples}",
                          "hint": "Pick a unique column, or omit zone_id_field to key zones by row "
                                  "number — but then use the same setting when fitting.",
                          "available_columns": [c for c in gdf.columns if c != "geometry"][:40]}
    if not zone_ids:
        return gdf, {}
    if not id_field:
        return None, {"ok": False,
                      "error": "zone_ids needs zone_id_field, or there is nothing to match them "
                               "against",
                      "hint": "Pass zone_id_field=<the column holding the identifier>, or drop "
                              "zone_ids to embed every polygon in the layer."}
    wanted = {str(z) for z in zone_ids}
    gdf = gdf[gdf[id_field].astype(str).isin(wanted)].reset_index(drop=True)
    if gdf.empty:
        return None, {"ok": False,
                      "error": f"none of the {len(wanted)} requested zone_ids are in "
                               f"{id_field!r}",
                      "hint": "Check the identifiers against the layer, or drop zone_ids to "
                              "embed every polygon."}
    # Embedding the ones that exist beats refusing the lot, but a silently short answer
    # is how "I asked for five and got three" goes unnoticed.
    missing = wanted - {str(v) for v in gdf[id_field]}
    return gdf, {"zone_ids_not_found": sorted(missing)[:10]} if missing else {}


def count(zones: Any, model: str, tile_px: int, max_tiles: Optional[int] = None) -> Optional[int]:
    """How many tiles a sweep of these zones asks for, or None where that cannot be told."""
    try:
        tiles = _touched(zones.geometry, tile_px, _PIXEL_M.get(_name(model), 10.0))
    except Exception:  # noqa: BLE001 - the count must not cost the sweep
        logger.warning("the tiles of an %s sweep could not be counted", TOOL, exc_info=True)
        return None
    return tiles if max_tiles is None else min(tiles, max(0, max_tiles))


def _touched(shapes: Any, tile_px: int, pixel_m: float) -> int:
    """The tiles that a shape touches, on the service's grid: squares of ``tile_px`` pixels in Web Mercator, laid from
    the south-west corner of all the shapes. On squares of several tiles this is more than there are."""
    import numpy as np
    import shapely
    from affine import Affine
    from rasterio.features import rasterize

    shapes = shapely.transform(np.asarray(shapes), _mercator)
    shapes = shapes[~(shapely.is_missing(shapes) | shapely.is_empty(shapes))]
    west, south, east, north = shapely.total_bounds(shapes)
    west, south = math.floor(west / pixel_m) * pixel_m, math.floor(south / pixel_m) * pixel_m
    tile = tile_px * pixel_m
    across, up = max(1, math.ceil((east - west) / tile)), max(1, math.ceil((north - south) / tile))
    side = max(1, math.ceil(math.sqrt(across * up / _MOST_SQUARES)))
    square = side * tile
    drawn = rasterize(shapes, out_shape=(math.ceil(up / side), math.ceil(across / side)),
                      transform=Affine(square, 0, west, 0, square, south), all_touched=True, dtype="uint8")
    return int(np.count_nonzero(drawn)) * side * side


def _mercator(lonlat: Any) -> Any:
    """Degrees as Web Mercator metres. The projection does not reach the poles, so what lies beyond its edge is put
    on it."""
    import numpy as np

    lat = np.radians(np.clip(lonlat[:, 1], -85.0511, 85.0511))
    return 6378137.0 * np.column_stack([np.radians(lonlat[:, 0]), np.log(np.tan(np.pi / 4 + lat / 2))])


def _name(model: Any) -> str:
    return str(model or MODEL).strip().lower()


# --- zones that overlap ------------------------------------------------------------------------------------------

def apart(zones: Any, model: str) -> Optional[Tuple[Any, Any]]:
    """Zones that overlap, cut into shapes that do not: the shapes, and a matrix with a 1 where a shape (column) is a
    part of a zone (row). None where no two zones overlap.

    A pixel under two zones belongs to both. A sweep that draws all zones at once gives it to one of them, and how the
    service's library does it is not known here. It lies in one of the shapes only, so ``together`` is right either way.
    ``TooLarge`` where the answer would have more rows than fit."""
    from agent_runtime.feature_pairs import TooLarge

    most_rows = _MOST_NUMBERS // _DIMS.get(_name(model), _USUAL_MOST)
    more = f"more than the {most_rows:,} that one sweep with {model} can return"
    if len(zones) > most_rows:
        raise TooLarge(f"these {len(zones):,} zones are {more}", _LESS)
    try:
        return _cut(zones, most_rows, TooLarge(f"these {len(zones):,} zones overlap so often that their parts are {more}", _LESS))
    except TooLarge:
        raise
    except Exception:  # noqa: BLE001 - as they are, then: what is wrong with them is the service's to say
        logger.warning("the zones of an %s sweep could not be compared", TOOL, exc_info=True)
        return None


def _cut(zones: Any, most_rows: int, too_many: Exception) -> Optional[Tuple[Any, Any]]:
    import geopandas as gpd
    import numpy as np
    import pandas as pd
    import shapely
    from scipy.sparse import csr_matrix

    from agent_runtime import turn_control
    from agent_runtime.feature_pairs import pairs

    shapes = np.array(zones.geometry.to_crs("EPSG:3857"))
    # What crosses itself, or is not a polygon only. A line or a point has no area, so it overlaps nothing.
    odd = ~(shapely.is_valid(shapes) & np.isin(shapely.get_type_id(shapes), (3, 6)))
    shapes[odd] = shapely.buffer(shapely.make_valid(shapes[odd], method="structure", keep_collapsed=False), 0)
    area, layer = shapely.area(shapes), gpd.GeoSeries(shapes)
    overlaps, found = np.zeros(len(shapes), dtype=bool), 0
    for a, b in pairs(layer, layer, "intersects"):
        a, b = a[a < b], b[a < b]
        for at in range(0, len(a), 1000):
            turn_control.raise_if_cancelled()
            i, j = a[at:at + 1000], b[at:at + 1000]
            over = shapely.area(shapely.intersection(shapes[i], shapes[j])) > _SHARED * np.minimum(area[i], area[j])
            overlaps[i[over]] = overlaps[j[over]] = True
            found += int(over.sum())
            if found > most_rows:            # two outlines that cross make about two more pieces
                raise too_many
    if not found:
        return None
    alone, cut = np.flatnonzero(~overlaps), np.flatnonzero(overlaps)
    pieces = shapely.get_parts(shapely.polygonize([shapely.union_all(shapely.boundary(shapes[cut]))]))
    piece, of = shapely.STRtree(shapes[cut]).query(shapely.point_on_surface(pieces), predicate="within")
    used, piece = np.unique(piece, return_inverse=True)            # the others lie between zones
    if len(alone) + len(used) > most_rows:
        raise too_many
    zone, shape = np.concatenate([alone, cut[of]]), np.concatenate([np.arange(len(alone)), len(alone) + piece])
    parts = csr_matrix((np.ones(len(zone)), (zone, shape)), shape=(len(shapes), len(alone) + len(used)))
    return pd.concat([zones.geometry.iloc[alone], gpd.GeoSeries(pieces[used], crs="EPSG:3857").to_crs("EPSG:4326")],
                     ignore_index=True), parts


def together(rows: List[Dict[str, Any]], parts: Any, names: List[str]) -> List[Dict[str, Any]]:
    """The zones of a sweep that was sent ``apart``, from the rows of their parts, which are named by their position."""
    import numpy as np

    none: Dict[str, Any] = {"pixels": 0, "area_km2": 0.0, "mean": None}
    by_name = {row["zone_id"]: row for row in rows}
    rows = [by_name.get(str(i), none) for i in range(parts.shape[1])]
    dims = max((len(row["mean"] or ()) for row in rows), default=0)
    pixels = np.array([row["pixels"] for row in rows])
    sums = np.array([row["mean"] or [0.0] * dims for row in rows]) * pixels[:, None]
    pixels, area, sums = parts @ pixels, parts @ np.array([row["area_km2"] for row in rows]), parts @ sums
    return [{"zone_id": name, "pixels": int(pixels[i]), "area_km2": float(area[i]),
             "mean": (sums[i] / pixels[i]).tolist() if pixels[i] else None} for i, name in enumerate(names)]


# --- how long a sweep takes here ---------------------------------------------------------------------------------

def finished(model: str, tile_px: int, counted: Optional[int], seconds: float, meta: Dict[str, Any]) -> None:
    """Remember what a sweep that finished showed of the model: how fast it is here, and the size of its pixels.
    ``meta`` is the service's own account of the sweep."""
    kind = (_name(model), int(tile_px))
    tiles = meta.get("tiles_fetched") or counted
    if tiles:
        _PACE[kind] = seconds / tiles
        if tiles >= _RAN_OUT.get(kind, (math.inf,))[0]:
            _RAN_OUT.pop(kind, None)
    if meta.get("scale_m"):
        _PIXEL_M[kind[0]] = float(meta["scale_m"])
    if meta.get("dims"):
        _DIMS[kind[0]] = int(meta["dims"])
    logger.info("%s sweep: model=%s tile_px=%s tiles=%s counted=%s seconds=%.1f", TOOL, *kind, tiles, counted, seconds)


def ran_out(model: str, tile_px: int, tiles: Optional[int]) -> str:
    """Remember a sweep that was not finished in time, and say how to go on."""
    kind = (_name(model), int(tile_px))
    if tiles:
        _RAN_OUT[kind] = (tiles, time.monotonic())
    logger.warning("%s sweep: model=%s tile_px=%s tiles=%s not finished in %.0f s", TOOL, *kind, tiles, TIMEOUT_S)
    size = f"This sweep of {tiles:,} tiles" if tiles else "This sweep"
    return (f"{size} was not finished in the {_minutes(TIMEOUT_S)} that one may take, and the service may still be "
            f"working on it, so do not send the same one again. {_LESS}.")


def _minutes(seconds: float) -> str:
    whole = max(1, round(seconds / 60))
    return "1 minute" if whole == 1 else f"{whole:,} minutes"


# --- before a sweep ----------------------------------------------------------------------------------------------

def before_tool(call: Dict[str, Any]) -> Optional[Tuple[str, str]]:
    """``("ask" or "deny", why)`` for an ``embed_zones`` call that is not to simply start, else None.

    Nothing is said about zones that cannot be read. The tool reads them in the same way, and says what is wrong with
    them before it asks for a tile."""
    from agent_runtime.feature_pairs import TooLarge

    args = dict(call.get("args") or {})
    if _done_this_turn(args):
        return None                    # the tool answers it from the first run
    try:
        zones, name = _zones(args)
        if zones is None:
            return None
        model, tile_px = str(args.get("model") or MODEL), int(args.get("tile_px") or TILE_PX)
        cap = args.get("max_tiles")
        tiles = count(zones, model, tile_px, None if cap is None else int(cap))
    except Exception as exc:  # noqa: BLE001
        logger.info("%s: the zones could not be read before the call: %s", TOOL, exc)
        return None
    if tiles is None:
        return None
    if most() and tiles > most():
        return "deny", f"it needs about {tiles:,} tiles, and one sweep may have {most():,} here. {_LESS}"
    before, when = _RAN_OUT.get((_name(model), tile_px), (math.inf, 0.0))
    since = time.monotonic() - when
    if tiles >= before and since < _RAN_OUT_S:
        return "deny", (f"it needs {tiles:,} tiles, and a sweep of {before:,} with {model} was not finished in "
                        f"{_minutes(TIMEOUT_S)} here, {_minutes(since)} ago. The service may still be working on that "
                        f"one. {_LESS}")
    limit = ask_above()
    if not limit or tiles <= limit:
        return None
    try:
        apart(zones, model)
    except TooLarge as exc:            # nobody is asked about a sweep that the tool then refuses
        return "deny", f"{exc}. {exc.hint}"
    return "ask", _question(len(zones), name, model, tiles, _period(args), _PACE.get((_name(model), tile_px)))


def _done_this_turn(args: Dict[str, Any]) -> bool:
    from agent_runtime import turn_log

    log, key = turn_log.active(), turn_log.call_key(TOOL, args)
    return log is not None and any(r.get("key") == key and r.get("ok") for r in log.results())


def _zones(args: Dict[str, Any]) -> Tuple[Any, str]:
    """The zones that the call would sweep, or None, and the name of their file."""
    from agent_runtime.file_store import find_files, require_stored_file
    from agent_runtime.langchain_geo_tools import _SHAPE_PARTS, _index_attached, _stage_vector_source
    from agent_runtime.rs_embed_tools import _as_list

    file_id = str(args.get("file_id") or "")
    name = str(require_stored_file(file_id)[1]["filename"])
    beside = []
    if Path(name).suffix.lower() in _SHAPE_PARTS:
        # A shapefile that was uploaded in parts. The tool looks for the others among the files attached to the turn,
        # which a guard is not told; they are the conversation's files of the same name.
        beside = _index_attached([str(r["file_id"]) for r in find_files(Path(name).stem, limit=500)])
    path, staged = _stage_vector_source(file_id, _as_list(args.get("sibling_file_ids")), beside)
    try:
        return read_zones(path, args.get("zone_id_field"), _as_list(args.get("zone_ids")))[0], name
    finally:
        if staged:
            shutil.rmtree(staged, ignore_errors=True)


def _period(args: Dict[str, Any]) -> str:
    from agent_runtime.ask_user import code_span

    if args.get("start") and args.get("end"):
        return f"{code_span(args['start'])} to {code_span(args['end'])}"
    return code_span(args.get("year") or 2022)


def _question(zones: int, name: str, model: str, tiles: int, period: str, pace: Optional[float]) -> str:
    from agent_runtime.ask_user import code_span

    several = zones > 1
    what = f"the {zones:,} zones of" if several else "the area in"
    if pace is None:
        time_ = f"One that is not finished after {_minutes(TIMEOUT_S)} ends without a result."
    else:
        time_ = (f"At the pace of the last one with this model it takes about {_minutes(tiles * pace)}, and one that is "
                 f"not finished after {_minutes(TIMEOUT_S)} ends without a result.")
    return (f"Embed {what} {code_span(name)} with {code_span(model)} for {period}? This is a large job: about "
            f"{tiles:,} image tiles, each a request to the imagery provider. {time_}\n\n"
            f"You can also ask for {'some of the zones, or for ' if several else ''}a smaller area.")
