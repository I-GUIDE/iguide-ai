"""A raster of any size leaves the agent's process its memory (stage 375).

One process answers everybody. A whole state at 30 metres is about 240 million pixels, and the terrain tools took
up to 120 bytes for each. So a tool reads what it needs and refuses more than MAX_PIXELS, works on some rows at a time,
and gives the map a picture of at most 4,096 pixels on a side.
"""
from __future__ import annotations

import json
import tracemalloc

import numpy as np
import pytest

from agent_runtime import reference_checks, terrain_tools

DEGREES = ("EPSG:4326", (-88.30, 40.00, -88.18, 40.10))
METRES = ("EPSG:32616", (390000.0, 4434000.0, 393600.0, 4437000.0))
COLS, ROWS = 120, 100


@pytest.fixture(autouse=True)
def store(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENT_FILE_STORAGE_ROOT", str(tmp_path / "store"))
    monkeypatch.setenv("AGENT_PUBLIC_BASE_URL", "")
    (tmp_path / "made").mkdir()
    return tmp_path / "made"


def call(tool, **args):
    from agent_runtime.langchain_geo_tools import make_langchain_geo_tools

    tools = {t.name: t for t in (*terrain_tools.make_terrain_tools(), *make_langchain_geo_tools())}
    return json.loads(tools[tool].func(**args))


def stored(path):
    from agent_runtime.file_store import create_output_file_from_path
    return create_output_file_from_path(path)["file_id"]


def raster(folder, values, where=DEGREES, name="dem.tif", **options):
    import rasterio
    from rasterio.transform import from_bounds

    terrain_tools._ensure_proj()
    crs, box = where
    with rasterio.open(folder / name, "w", driver="GTiff", height=values.shape[0], width=values.shape[1], count=1, dtype="float32",
                       crs=crs, nodata=float("nan"), transform=from_bounds(*box, *values.shape[::-1]), **options) as out:
        out.write(values.astype("float32"), 1)
    return stored(folder / name)


def layer(folder, boxes, where=DEGREES, name="zones.gpkg"):
    """Boxes given in pixels of a COLS x ROWS raster that lies *where*: left, top, right, bottom."""
    import geopandas as gpd
    from shapely import box

    crs, (west, south, east, north) = where
    x, y = (east - west) / COLS, (north - south) / ROWS
    shapes = [box(west + a * x, north - d * y, west + c * x, north - b * y) for a, b, c, d in boxes]
    gpd.GeoDataFrame({"n": range(len(shapes))}, geometry=shapes, crs=crs).to_file(folder / name)
    return stored(folder / name)


def hills(rows=ROWS, cols=COLS, holes=False):
    y, x = np.mgrid[0:rows, 0:cols]
    values = 200 + 30 * np.sin(x / 9.0) * np.cos(y / 7.0) + x / 5.0
    if holes:
        values[(x - cols / 2) ** 2 + (y - rows / 2) ** 2 < (rows / 5) ** 2] = np.nan
        values[rows // 3, :] = np.nan
    return values


def opened(file_id):
    from agent_runtime.file_store import require_stored_file
    return require_stored_file(file_id)[0]


def picture(result):
    from PIL import Image
    with Image.open(opened(result["map_layer"]["url"].split("/")[-2])) as image:
        return np.asarray(image.convert("RGBA"))


# ---- what a tool reads -------------------------------------------------------------------------

@pytest.mark.parametrize("tool, args", [("terrain_derivative", {}), ("inundation_at_level", {"level_m": 200.0})])
def test_a_raster_that_is_too_large_is_refused_before_it_is_read(store, tool, args):
    import rasterio
    from rasterio.transform import from_origin

    # Sixty thousand pixels on a side, and a few kilobytes: none of its blocks was ever written.
    with rasterio.open(store / "state.tif", "w", driver="GTiff", height=60000, width=60000, count=1, dtype="float32", crs="EPSG:32616",
                       transform=from_origin(300000, 4500000, 10, 10), tiled=True, blockxsize=2048, blockysize=2048, SPARSE_OK="TRUE"):
        pass
    tracemalloc.start()
    said = call(tool, raster_file_id=stored(store / "state.tif"), **args)
    peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    assert said["ok"] is False and "3,600,000,000 pixels" in said["error"] and f"{terrain_tools.MAX_PIXELS:,}" in said["error"]
    assert "execute_code" in said["hint"] and peak < 50e6


@pytest.mark.parametrize("where", [DEGREES, METRES], ids=["degrees", "metres"])
def test_the_part_of_a_raster_around_the_polygons_is_enough(store, monkeypatch, where):
    values = hills(holes=True)
    dem = raster(store, values, where)
    corner = layer(store, [(3, 80, 15, 95), (10.4, 71.7, 28.6, 88.2), (12, 88, 13, 89)], where)
    whole = call("zonal_stats_for_raster", raster_file_id=dem, polygons_file_id=corner)
    assert whole["ok"] is True and whole["zones_with_values"] == 3
    monkeypatch.setattr(terrain_tools, "MAX_PIXELS", 28 * 28)
    part = call("zonal_stats_for_raster", raster_file_id=dem, polygons_file_id=corner)
    assert {**part, "geojson": 0, "map_layer": 0} == {**whole, "geojson": 0, "map_layer": 0}

    apart = layer(store, [(1, 1, 5, 5), (110, 90, 118, 98)], where, name="apart.gpkg")
    said = call("zonal_stats_for_raster", raster_file_id=dem, polygons_file_id=apart)
    assert said["ok"] is False and "around the polygons" in said["error"] and "execute_code" in said["hint"], said


@pytest.mark.parametrize("where", [DEGREES, METRES], ids=["degrees", "metres"])
@pytest.mark.parametrize("some", [range(8), (1, 4, 5), (3, 7)], ids=["the whole raster", "its middle", "its corner"])
def test_each_zone_is_summarised_from_exactly_its_own_pixels(store, where, some):
    """Against a mask of the whole grid for each polygon: on pixel edges, between them, over the raster's edge, one inside
    another, in two places at once, and beside the raster."""
    import geopandas as gpd
    import rasterio
    from rasterio.features import geometry_mask
    from shapely import union_all

    values = hills(holes=True)
    dem = raster(store, values, where)
    zones = layer(store, [(0, 0, 10, 10), (20.4, 11.2, 44.9, 47.3), (-15, 40, 12, 60), (100, 90, 140, 130), (60, 60, 90, 95),
                          (70, 70, 80, 80), (35, 65, 36, 66), (300, 300, 310, 310)], where)
    frame = gpd.read_file(opened(zones))
    frame.loc[4, "geometry"] = union_all([frame.geometry[4], frame.geometry[6]])
    frame = frame.iloc[list(some)].reset_index(drop=True)
    frame.to_file(store / "two.gpkg")
    for touched in (True, False):
        said = call("zonal_stats_for_raster", raster_file_id=dem, polygons_file_id=stored(store / "two.gpkg"), all_touched=touched)
        out = gpd.read_file(opened(said["geojson"]["file_id"]))
        drawn = np.zeros(values.shape, dtype=int)
        with rasterio.open(opened(dem)) as src:
            for n, shape in enumerate(frame.geometry):
                drawn[~geometry_mask([shape], values.shape, src.transform, all_touched=touched)] = n + 1
        for n in range(len(some)):
            own, got = values.astype("float32").astype("float64")[drawn == n + 1], out.iloc[n]
            if some[n] == 7:
                assert np.isnan(got["value_pixels"]) and not own.size
                continue
            seen = own[np.isfinite(own)]
            assert got["value_pixels"] == own.size and seen.size, n
            assert [got[f"value_{k}"] for k in ("mean", "min", "max", "std")] == pytest.approx(
                [seen.mean(), seen.min(), seen.max(), seen.std()], abs=6e-5), (n, touched)
        assert said["zones_overlapping_raster"] == len(set(some) - {7})


@pytest.mark.parametrize("where", [DEGREES, METRES], ids=["degrees", "metres"])
def test_polygons_beside_the_raster_and_a_layer_without_shapes_are_told_apart(store, where):
    import geopandas as gpd

    dem = raster(store, hills(), where)
    # Beside it, and around 3° east on the equator, where UTM zone 16 has no place for anything.
    beside, nowhere = layer(store, [(200, 200, 210, 210)], where), layer(store, [(0, 0, COLS, ROWS)], ("EPSG:4326", (2.9, -0.1, 3.1, 0.1)), "far.gpkg")
    for zones in (beside, nowhere):
        said = call("zonal_stats_for_raster", raster_file_id=dem, polygons_file_id=zones)
        assert said["ok"] is False and "no polygon overlaps" in said["error"] and said["polygons_bounds"], said
    gpd.GeoDataFrame({"n": [1, 2]}, geometry=[None, None], crs="EPSG:4326").to_file(store / "none.gpkg", layer="none", geometry_type="Polygon")
    none = call("zonal_stats_for_raster", raster_file_id=dem, polygons_file_id=stored(store / "none.gpkg"))
    assert none["ok"] is False and "no geometry" in none["error"], none


# ---- what is computed --------------------------------------------------------------------------

@pytest.mark.parametrize("tool, args, made", [
    *(("terrain_derivative", {"kind": kind}, "geotiff") for kind in ("slope", "aspect", "hillshade")),
    ("inundation_at_level", {"depth_above_min_m": 25.0}, "depth_geotiff")])
def test_some_rows_at_a_time_give_what_all_at_once_do(store, monkeypatch, tool, args, made):
    import rasterio

    def answer():
        said = call(tool, raster_file_id=dem, **args)
        with rasterio.open(opened(said[made]["file_id"])) as src:
            return src.read(1), {k: v for k, v in said.items() if k not in (made, "image", "map_layer")}, picture(said)

    dem = raster(store, hills(holes=True))
    at_once = answer()
    monkeypatch.setattr(terrain_tools, "_AT_ONCE", 7 * COLS)
    by_rows = answer()
    assert np.array_equal(by_rows[0], at_once[0], equal_nan=True) and by_rows[1] == at_once[1]
    assert np.array_equal(by_rows[2], at_once[2]) and np.isfinite(at_once[0]).sum() > 1000


#: Bytes for each pixel: the values themselves are 8, and what is made of them is 4.
@pytest.mark.parametrize("tool, args, most", [
    ("terrain_derivative", {"kind": "aspect"}, 20), ("inundation_at_level", {"level_m": 240.0}, 20),
    ("zonal_stats_for_raster", {}, 16), ("add_raster_layer", {}, 4)])
def test_a_tool_takes_little_more_memory_than_the_values(store, monkeypatch, tool, args, most):
    size = 2000
    dem = raster(store, hills(size, size, holes=True), METRES)
    given = {"file_id": dem} if tool == "add_raster_layer" else {"raster_file_id": dem, **args}
    if tool == "zonal_stats_for_raster":
        given["polygons_file_id"] = layer(store, [(a, b, a + 20, b + 20) for a in range(0, 120, 20) for b in range(0, 100, 20)], METRES)
    monkeypatch.setattr(terrain_tools, "_AT_ONCE", 50_000)
    monkeypatch.setattr(terrain_tools, "_PICTURE", 256)
    call(tool, **given)                                     # what is imported on the way is not the raster's
    tracemalloc.start()
    said = call(tool, **given)
    peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    assert said["ok"] is True and peak / size ** 2 < most, peak / size ** 2


def test_the_independent_slope_takes_little_memory(store, monkeypatch):
    size = 2000
    dem = raster(store, hills(size, size), METRES)
    monkeypatch.setattr(reference_checks, "AT_ONCE", 50_000)
    tracemalloc.start()
    checked = reference_checks.from_tool("terrain_derivative", {"raster_file_id": dem}, {"ok": True, "mean": 1.0}, resolve=opened)
    peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    assert checked.figures and peak / size ** 2 < 2, peak / size ** 2


@pytest.mark.parametrize("by", ["a value", "a mask", "both"])
def test_a_pixel_that_the_file_calls_missing_counts_nowhere(store, by):
    import rasterio
    from rasterio.transform import from_bounds

    values, missing = (hills() * 10).astype("int16"), np.zeros((ROWS, COLS), dtype=bool)
    missing[30:50, 40:70] = True
    values[missing] = 9000
    terrain_tools._ensure_proj()
    with rasterio.Env(GDAL_TIFF_INTERNAL_MASK=True), rasterio.open(
            store / "dem.tif", "w", driver="GTiff", height=ROWS, width=COLS, count=1, dtype="int16", crs=DEGREES[0],
            transform=from_bounds(*DEGREES[1], COLS, ROWS), nodata=None if by == "a mask" else 9000) as out:
        out.write(values, 1)
        if by != "a value":
            out.write_mask(~missing | ((by == "both") & (np.mgrid[0:ROWS, 0:COLS][1] < 55)))
    dem, zones = stored(store / "dem.tif"), layer(store, [(20, 20, 80, 60)])
    assert np.array_equal(picture(call("add_raster_layer", file_id=dem))[..., 3] == 0, missing)
    slope = call("terrain_derivative", raster_file_id=dem)
    with rasterio.open(opened(slope["geotiff"]["file_id"])) as src:
        assert np.array_equal(np.isnan(src.read(1)), missing) and slope["max"] < 45
    zonal = call("zonal_stats_for_raster", raster_file_id=dem, polygons_file_id=zones)
    assert zonal["preview"][0]["value_mean"] == pytest.approx(values[20:60, 20:80][~missing[20:60, 20:80]].mean(), abs=6e-5)
    for tool, args, said in (("terrain_derivative", {"raster_file_id": dem}, slope),
                             ("zonal_stats_for_raster", {"raster_file_id": dem, "polygons_file_id": zones}, zonal)):
        figures = reference_checks.from_tool(tool, args, said, resolve=opened).figures
        assert figures and not any(figure.differs for figure in figures), (tool, figures)


def test_the_independent_slope_is_computed_some_rows_at_a_time_too(store, monkeypatch):
    values = hills(400, 300, holes=True)
    dem = raster(store, values, METRES)
    said = call("terrain_derivative", raster_file_id=dem)
    size = [(METRES[1][2] - METRES[1][0]) / 300, (METRES[1][3] - METRES[1][1]) / 400]
    mean = np.nanmean(reference_checks.horn_slope_degrees(values.astype("float32"), *size))
    for at_once in (reference_checks.AT_ONCE, 300 * 7, 1):
        monkeypatch.setattr(reference_checks, "AT_ONCE", at_once)
        figure = reference_checks.from_tool("terrain_derivative", {"raster_file_id": dem}, said, resolve=opened).figures[0]
        assert figure.reference == pytest.approx(mean, rel=1e-6) and not figure.differs


# ---- what is drawn -----------------------------------------------------------------------------

@pytest.mark.parametrize("tool, args", [("add_raster_layer", {}), ("terrain_derivative", {}), ("inundation_at_level", {"level_m": 215.0})])
def test_the_picture_of_a_large_raster_is_smaller_and_shows_the_same(store, monkeypatch, tool, args):
    # A terrace of planes: the lowest and the highest, and the flattest and the steepest, are in a picture of any size, so
    # that a colour means the same in both.
    ground = np.tile(np.interp(np.arange(COLS), [0, 30, 60, 90, 120], [200, 200, 215, 240, 240]), (ROWS, 1))
    ground[np.isnan(hills(holes=True))] = np.nan
    dem = raster(store, ground)
    given = {"file_id": dem} if tool == "add_raster_layer" else {"raster_file_id": dem, **args}
    whole = call(tool, **given)
    assert "picture" not in whole
    monkeypatch.setattr(terrain_tools, "_PICTURE", 40)
    small = call(tool, **given)
    assert small["picture"].startswith("40 x 40 of the raster's 120 x 100 pixels"), small
    assert small["map_layer"]["bounds"] == whole["map_layer"]["bounds"]
    fine, coarse = picture(whole), picture(small)
    assert fine.shape[:2] == (ROWS, COLS) and coarse.shape[:2] == (40, 40)
    rows, cols = (((np.arange(40) + 0.5) * n / 40).astype(int) for n in (ROWS, COLS))      # the middle of each of its pixels
    assert np.array_equal(coarse, fine[rows][:, cols])


@pytest.mark.parametrize("where", [DEGREES, METRES], ids=["degrees", "metres"])
def test_a_smaller_picture_has_each_value_where_it_lies(store, monkeypatch, where):
    """Rasters whose values are the column of each pixel, and its row."""
    import rasterio
    from rasterio.warp import transform

    monkeypatch.setattr(terrain_tools, "_PICTURE", 40)
    for axis, (index, size) in enumerate(((np.mgrid[0:ROWS, 0:COLS][1], COLS), (np.mgrid[0:ROWS, 0:COLS][0], ROWS))):
        path = opened(raster(store, index, where, name=f"index{axis}.tif"))
        drawn = terrain_tools.drapable_geotiff(path)
        west, south, east, north = drawn["bounds"]
        rows, cols = drawn["values"].shape
        lon, lat = np.meshgrid(west + (np.arange(cols) + 0.5) * (east - west) / cols, north - (np.arange(rows) + 0.5) * (north - south) / rows)
        with rasterio.open(path) as src:
            x, y = transform("EPSG:4326", where[0], lon.ravel(), lat.ravel())
            there = (~src.transform @ (np.array(x), np.array(y)))[axis] - 0.5
        off = np.abs(drawn["values"].ravel() - there)
        # Half a pixel of the smaller picture, and half a pixel of the raster where the middle lies between two.
        assert max(rows, cols) == 40 and np.isfinite(off).mean() > 0.95 and np.nanmax(off) < size / 40 / 2 + 0.51, np.nanmax(off)


def test_the_picture_of_a_raster_near_the_pole_is_no_larger(store, monkeypatch):
    # Round the pole: every longitude, and 1.4 degrees of latitude.
    monkeypatch.setattr(terrain_tools, "_PICTURE", 40)
    said = call("add_raster_layer", file_id=raster(store, hills(), ("EPSG:3413", (-150000.0, -150000.0, 150000.0, 150000.0))))
    assert said["ok"] is True and max(picture(said).shape[:2]) == 40
