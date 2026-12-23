"""A raster is read right whichever of its rows and columns comes first (stage 376).

A GeoTIFF may have its bottom row first, and one that was written from a NetCDF file often has. Its transform says so, but
the raster tools took every raster as if its top row came first. A grid may also be turned against its coordinates.
"""
from __future__ import annotations

import json

import numpy as np
import pytest

from agent_runtime import terrain_tools

#: A CRS, the north-west corner, and the size of a pixel.
PLACES = {"degrees": ("EPSG:4326", (-88.30, 40.08), (0.001, 0.0008)), "metres": ("EPSG:32616", (390000.0, 4437000.0), (30.0, 40.0)),
          "without a CRS": (None, (-88.30, 40.08), (0.001, 0.0008))}
#: Which way the columns and the rows run.
WAYS = {"top": (1, -1), "bottom": (1, 1), "right": (-1, -1), "bottom right": (-1, 1)}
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


def opened(file_id):
    from agent_runtime.file_store import require_stored_file
    return require_stored_file(file_id)[0]


def raster(folder, where, way="top", turned=0.0, what=None):
    """The same ground, whichever corner the file begins in. *what* makes the values from the pixels' columns and rows
    of the ground, counted from its north-west corner."""
    import rasterio
    from rasterio import Affine

    terrain_tools._ensure_proj()
    crs, (west, north), (x, y) = PLACES[where]
    across, down = WAYS[way]
    here = (Affine.translation(west if across > 0 else west + COLS * x, north if down < 0 else north - ROWS * y)
            @ Affine.rotation(turned) @ Affine.scale(across * x, down * y))
    rows, cols = np.mgrid[0:ROWS, 0:COLS] + 0.5
    easting, northing = here @ (cols, rows)
    values = (what or ground)((easting - west) / x, (north - northing) / y)
    path = folder / f"{where}_{way}.tif"
    with rasterio.open(path, "w", driver="GTiff", height=ROWS, width=COLS, count=1, dtype="float32", crs=crs, nodata=float("nan"),
                       transform=here) as out:
        out.write(values.astype("float32"), 1)
    return stored(path)


def ground(col, row):
    """Falls to the north-east, with a few hills and a hole."""
    values = np.round(300 - 0.9 * col + 0.5 * row + 20 * np.sin(col / 9) * np.cos(row / 13), 2)
    return np.where((col - 30) ** 2 + (row - 70) ** 2 < 100, np.nan, values)


def zones(folder, where):
    import geopandas as gpd
    from shapely import box

    crs, (west, north), (x, y) = PLACES[where]
    shapes = [box(west + a * x, north - d * y, west + c * x, north - b * y) for a, b, c, d in ((5.3, 8.1, 40.2, 33.9), (90.4, 71.2, 111.8, 96.6))]
    gpd.GeoDataFrame({"n": [0, 1]}, geometry=shapes, crs=crs).to_file(folder / f"zones_{where}.gpkg")
    return stored(folder / f"zones_{where}.gpkg")


CALLS = {
    **{kind: ("terrain_derivative", {"kind": kind}) for kind in ("slope", "aspect", "hillshade")},
    "flood": ("inundation_at_level", {"level_m": 270.0}), "zones": ("zonal_stats_for_raster", {}), "drawn": ("add_raster_layer", {})}


def answers(folder, where, way):
    import geopandas as gpd
    import rasterio
    from PIL import Image

    dem, polygons, out = raster(folder, where, way), zones(folder, where), {}
    for key, (tool, args) in CALLS.items():
        said = call(tool, **{"file_id" if tool == "add_raster_layer" else "raster_file_id": dem}, **args,
                    **({"polygons_file_id": polygons} if key == "zones" else {}))
        assert said["ok"] is True, (key, way, said)
        made = said.get("geotiff") or said.get("depth_geotiff")
        if made:
            with rasterio.open(opened(made["file_id"])) as src:
                out[key, "values"], out[key, "place"] = src.read(1), tuple(src.transform)
        if key == "zones":
            out[key, "values"] = gpd.read_file(opened(said["geojson"]["file_id"])).drop(columns="geometry").to_numpy()
        else:
            with Image.open(opened(said["map_layer"]["url"].split("/")[-2])) as image:
                out[key, "picture"], out[key, "box"] = np.asarray(image.convert("RGBA")), said["map_layer"]["bounds"]
        out[key, "said"] = [said.get(k) for k in ("min", "max", "mean", "mean_depth_m", "flooded_fraction", "region_bbox", "native_bounds",
                                                  "raster_bounds", "bounds")]
    return out


@pytest.mark.parametrize("where", ["degrees", "metres"])
@pytest.mark.parametrize("way", [way for way in WAYS if way != "top"])
def test_every_tool_gives_the_same_whichever_row_and_column_come_first(store, where, way):
    usual, other = answers(store, where, "top"), answers(store, where, way)
    assert usual.keys() == other.keys()
    for key, expected in usual.items():
        if key[1] == "said":
            assert other[key] == expected, key
        else:
            assert np.shape(other[key]) == np.shape(expected), key
            # The size of a pixel is measured at the middle of the raster, which is a pixel further on from the other side.
            np.testing.assert_allclose(other[key], expected, rtol=1e-6, atol=1 if key[1] == "picture" else 1e-6, err_msg=str(key))


@pytest.mark.parametrize("where", PLACES)
def test_a_turned_grid_is_refused_where_its_rows_and_columns_count(store, where):
    dem, polygons = raster(store, where, turned=30), zones(store, where)
    for tool, args in (("terrain_derivative", {}), ("inundation_at_level", {"level_m": 270.0}), ("zonal_stats_for_raster", {"polygons_file_id": polygons})):
        said = call(tool, raster_file_id=dem, **args)
        assert said["ok"] is False and "turned by 30 degrees" in said["error"] and "execute_code" in said["hint"], (tool, said)
    # A file's transform may be off by a rounding error, and its rows are straight all the same.
    assert call("terrain_derivative", raster_file_id=raster(store, where, turned=1e-7))["ok"] is True


@pytest.mark.parametrize("where", ["degrees", "metres"])
def test_a_smaller_picture_is_the_same_too(store, monkeypatch, where):
    monkeypatch.setattr(terrain_tools, "_PICTURE", 50)
    usual, other = (terrain_tools.drapable_geotiff(opened(raster(store, where, way))) for way in ("top", "bottom right"))
    assert usual["picture"] == other["picture"] == "50 x 50 of the raster's 120 x 100 pixels are on the map; the file has them all"
    assert usual["bounds"] == other["bounds"] and usual["values"].shape == other["values"].shape
    # Each pixel of the smaller picture is one of the few that it stands for, and not the same one from either side.
    both = np.isfinite(usual["values"]) & np.isfinite(other["values"])
    assert both.mean() > 0.8 and np.abs(usual["values"] - other["values"])[both].max() < 8


@pytest.mark.parametrize("crs", [None, "EPSG:4326", "EPSG:32616"])
def test_a_raster_without_a_transform_lies_nowhere(store, crs):
    """rasterio gives it a pixel of 1 by 1 at 0, 0. The tools used to take that for a place, in the Gulf of Guinea."""
    import rasterio
    from PIL import Image

    values = np.add.outer(np.arange(40) * 5.0, np.arange(60) * 1.0).astype("float32")
    with rasterio.open(store / "plain.tif", "w", driver="GTiff", height=40, width=60, count=1, dtype="float32", crs=crs) as out:
        out.write(values, 1)
    dem, polygons = stored(store / "plain.tif"), zones(store, "degrees")
    for tool, args in (("terrain_derivative", {}), ("inundation_at_level", {"level_m": 50.0}), ("zonal_stats_for_raster", {"polygons_file_id": polygons})):
        said = call(tool, raster_file_id=dem, **args)
        assert said["ok"] is False and "it has no transform" in said["error"] and "execute_code" in said["hint"], (tool, said)
    said = call("add_raster_layer", file_id=dem)
    assert said["ok"] is False and "bounds needs 4 numbers" in said["error"] and "it has no transform" in said["hint"]
    # The box of who made it is all there is, and the file's first row is then its northern edge.
    box = [-88.3, 40.0, -88.1, 40.1]
    said = call("add_raster_layer", file_id=dem, bounds=box)
    assert said["ok"] is True and said["map_layer"]["bounds"] == box
    with Image.open(opened(said["map_layer"]["url"].split("/")[-2])) as image:
        shown = np.asarray(image.convert("RGBA"))
    terrain_tools._render_grid(values, store / "same.png")
    with Image.open(store / "same.png") as image:
        np.testing.assert_array_equal(shown, np.asarray(image.convert("RGBA")))


@pytest.mark.parametrize("where", PLACES)
@pytest.mark.parametrize("way", ["top", "bottom"])
def test_a_turned_grid_is_drawn_where_it_lies(store, where, way):
    """Rasters whose values are the column of each pixel on the ground, and its row."""
    import rasterio
    from rasterio.warp import transform

    crs, (west, north), (x, y) = PLACES[where]
    for what in (lambda col, row: col, lambda col, row: row):
        path = opened(raster(store, where, way, turned=30, what=what))
        drawn = terrain_tools.drapable_geotiff(path)
        w, s, e, n = drawn["bounds"]
        rows, cols = drawn["values"].shape
        lon, lat = np.meshgrid(w + (np.arange(cols) + 0.5) * (e - w) / cols, n - (np.arange(rows) + 0.5) * (n - s) / rows)
        easting, northing = (np.array(v) for v in transform("EPSG:4326", crs or "EPSG:4326", lon.ravel(), lat.ravel()))
        with rasterio.open(path) as src:
            col, row = ~src.transform @ (easting, northing)
        inside = (col > 0.1) & (col < COLS - 0.1) & (row > 0.1) & (row < ROWS - 0.1)
        there, shown = what((easting - west) / x, (north - northing) / y), drawn["values"].ravel()
        assert np.isfinite(shown[inside]).all() and 0.7 < inside.sum() / (ROWS * COLS) < 1.1      # about as fine as the raster
        assert np.isnan(shown[(col < -0.1) | (col > COLS + 0.1) | (row < -0.1) | (row > ROWS + 0.1)]).all()
        # A pixel of the raster is drawn whole, so a place in it is at most half its diagonal from the middle.
        assert np.abs(shown - there)[inside].max() < 0.5 * np.hypot(1, max(x, y) / min(x, y)) + 0.05
