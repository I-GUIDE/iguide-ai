"""Each zone is summarised from all of its own pixels, whatever lies over or beside it (stage 386).

``zonal_stats_for_raster`` drew all zones into one grid, where a pixel belongs to the last zone that covers it. So the
mean within a mile of each school came from part of each circle, a zone under later ones had no value at all, and
neighbours lost the pixels along their shared edge: at 500 m, 253 of Cook County's 1,332 tracts got nothing.
``embed_zones`` is swept by a service whose library is not published, so zones that overlap are sent to it in parts
that do not, and put together again.
"""
from __future__ import annotations

import csv
import json
import logging
import sys
import types

import geopandas as gpd
import numpy as np
import pytest
import shapely
from affine import Affine
from rasterio.features import geometry_mask, rasterize
from shapely import GeometryCollection, LineString, MultiPolygon, Point, Polygon, box

from agent_runtime import (file_store, plugins, reference_checks, rs_embed_tools, rs_embed_zonal_worker, session_memory,
                           terrain_tools, turn_control, zone_sweeps)

THREAD = "sess-own-pixels"


@pytest.fixture(autouse=True)
def folder(monkeypatch, tmp_path):
    monkeypatch.setenv("AGENT_FILE_STORAGE_ROOT", str(tmp_path / "store"))
    monkeypatch.setenv("AGENT_PUBLIC_BASE_URL", "")
    # Where these are set, rasterio makes an AWS session for every tile, which takes longer than the tile.
    monkeypatch.delenv("AWS_ACCESS_KEY_ID", raising=False)
    for name in (zone_sweeps.ASK_ENV, zone_sweeps.MOST_ENV):
        monkeypatch.delenv(name, raising=False)
    for name, known in (("_PACE", {}), ("_RAN_OUT", {}), ("_PIXEL_M", {}), ("_DIMS", {"gse": 64})):
        monkeypatch.setattr(zone_sweeps, name, known)       # what a sweep teaches is kept, by other tests too
    session_memory._ACTIONS.pop(THREAD, None)
    token = file_store.set_session(THREAD)
    (tmp_path / "made").mkdir()
    yield tmp_path / "made"
    file_store.reset_session(token)
    session_memory._ACTIONS.pop(THREAD, None)


#: A corner in Web Mercator near Urbana, on the grid of 10 m pixels. The shapes below are in metres from it.
EAST, NORTH = -9_818_000.0, 4_880_000.0


def placed(shapes):
    """The shapes as a layer in degrees."""
    moved = [None if s is None else shapely.transform(s, lambda c: c + [EAST, NORTH]) for s in shapes]
    return gpd.GeoDataFrame({"id": [f"z{i}" for i in range(len(moved))], "people": 7}, geometry=moved,
                            crs="EPSG:3857").to_crs("EPSG:4326")


def written(folder, layer, name="zones.gpkg"):
    layer.to_file(folder / name)
    return folder / name


def stored(path):
    return file_store.create_output_file_from_path(path)["file_id"]


_rng = np.random.default_rng(386)
_CIRCLES = [Point(*_rng.uniform(0, 1500, 2)).buffer(_rng.uniform(80, 420), quad_segs=12) for _ in range(14)]
_BLOCKS = [box(400 * i, 300 * j, 400 * i + 400, 300 * j + 300) for i in range(3) for j in range(3)]

#: Layers whose zones overlap. No edge runs through the centres of the pixels, where rounding would decide.
OVERLAPS = {
    "circles around points": _CIRCLES,
    "an area, its parts and one across them": [box(0, 0, 1200, 900), *_BLOCKS, Point(603, 457).buffer(350)],
    "one within another": [Point(500, 500).buffer(481), Point(521, 479).buffer(203)],
    "the same twice": [Point(500, 500).buffer(303), Point(500, 500).buffer(303)],
    "a small one in a large one": [box(1003, 1003, 1097, 1097), box(0, 0, 4000, 4000)],
    "a ring with a gap that one covers in part": [
        Polygon(box(0, 0, 900, 900).exterior.coords, [box(300, 300, 600, 600).exterior.coords]), box(253, 251, 448, 642)],
    "one of two parts": [MultiPolygon([box(0, 0, 303, 304), box(702, 0, 1000, 303)]), box(201, 99, 802, 203)],
    "one whose parts overlap": [MultiPolygon([box(0, 0, 503, 502), box(303, 302, 802, 803)]), box(401, 99, 902, 403)],
    "one that crosses itself": [Polygon([(0, 0), (800, 703), (800, 0), (0, 703)]), box(93, 198, 507, 502)],
    "a collection": [GeometryCollection([box(0, 0, 500, 500), box(602, 0, 900, 200)]), box(251, 109, 703, 402)],
    "beside zones that overlap nothing": [box(0, 0, 402, 403), None, box(201, 202, 607, 608), box(607, 0, 900, 403),
                                          Polygon(), Point(2003, 2003), LineString([(1500, 1500), (1800, 1700)])],
}


# ---- a raster ---------------------------------------------------------------------------------------------------

def raster(folder, values, pixel=30.0):
    import rasterio

    with rasterio.open(folder / "dem.tif", "w", driver="GTiff", height=values.shape[0], width=values.shape[1], count=1,
                       dtype="float32", crs="EPSG:3857", nodata=float("nan"),
                       transform=Affine(pixel, 0, EAST, 0, -pixel, NORTH + pixel * values.shape[0])) as out:
        out.write(values.astype("float32"), 1)
    return stored(folder / "dem.tif")


def summarised(raster_id, zones_id, **args):
    """What the tool says, and its layer."""
    tool = {t.name: t for t in terrain_tools.make_terrain_tools()}["zonal_stats_for_raster"]
    args = {"raster_file_id": raster_id, "polygons_file_id": zones_id, **args}
    said = json.loads(tool.func(**args))
    assert said["ok"] is True, said
    return args, said, gpd.read_file(file_store.require_stored_file(said["geojson"]["file_id"])[0])


def hills(rows=50, cols=60):
    y, x = np.mgrid[0:rows, 0:cols]
    values = 200 + 40 * np.sin(x / 5.0) * np.cos(y / 4.0) + 2.0 * x + y
    values[rows // 2, :] = np.nan
    return values


@pytest.mark.parametrize("order", [(0, 1, 2), (2, 0, 1), (1, 2, 0)])
def test_a_zone_under_others_has_the_mean_of_all_its_pixels(folder, order):
    values = np.zeros((20, 20))
    values[:, 10:] = 100.0
    whole, west, east = box(0, 0, 600, 600), box(0, 0, 300, 600), box(300, 0, 600, 600)
    zones = placed([[whole, west, east][i] for i in order])
    _, said, out = summarised(raster(folder, values), stored(written(folder, zones)), all_touched=False)
    assert said["zones_with_values"] == 3 and "warning" not in said
    got = {i: tuple(out.iloc[k][[f"value_{c}" for c in ("mean", "relief", "coverage", "pixels")]]) for k, i in enumerate(order)}
    assert got == {0: (50.0, 100.0, 1.0, 400), 1: (0.0, 0.0, 1.0, 200), 2: (100.0, 0.0, 1.0, 200)}


#: Neighbours whose edges run through pixels, zones that lie over them, small ones in one pixel, and some at the edge
#: of the raster or beside it.
_CROWD = [*(box(131 * i, 117 * j, 131 * i + 131, 117 * j + 117) for i in range(4) for j in range(4)), *_CIRCLES[:5],
          Polygon([(700, 100), (900, 700), (1100, 100), (600, 500), (1200, 500)]), box(905, 905, 910, 910),
          box(911, 911, 919, 919), box(-200, 600, 95, 800), box(1700, 1400, 1950, 1650), box(5000, 5000, 5100, 5100)]


@pytest.mark.parametrize("touched", [True, False], ids=["every pixel it touches", "pixels with their centre in it"])
def test_a_zone_is_summarised_as_if_it_were_alone(folder, touched):
    dem, zones = raster(folder, hills()), placed(_CROWD)
    args, said, together = summarised(dem, stored(written(folder, zones)), all_touched=touched, zone_id_field="id")
    columns = said["columns_added"]
    for i in range(len(zones) - 1):                      # the last one lies beside the raster
        if np.isnan(together.iloc[i]["value_pixels"]):
            assert not touched and i in (22, 23), i      # too small to hold the centre of a pixel
            continue
        alone = summarised(dem, stored(written(folder, zones.iloc[[i]], f"{i}.gpkg")), all_touched=touched)[2]
        np.testing.assert_array_equal(together.iloc[[i]][columns].to_numpy(float), alone[columns].to_numpy(float), str(i))
    assert np.isnan(together.iloc[-1]["value_pixels"])

    check = reference_checks.from_tool("zonal_stats_for_raster", args, said)
    assert len(check.figures) == said["zones_with_values"] and check.disagreeing() == []


def test_zones_without_a_shape_have_no_values_and_take_none(folder, recwarn):
    shapes = [box(0, 0, 300, 300), None, Polygon(), box(100, 100, 400, 400)]
    _, said, out = summarised(raster(folder, np.full((20, 20), 5.0)), stored(written(folder, placed(shapes))), all_touched=False)
    assert said["zones_overlapping_raster"] == 2
    np.testing.assert_array_equal(out["value_pixels"].to_numpy(float), [100, np.nan, np.nan, 100])
    assert not [w for w in recwarn if "will not be rasterized" in str(w.message)]


@pytest.fixture
def stopped(monkeypatch):
    """A turn that the user stops when some function is called for the third time."""
    handle = turn_control.begin(None)
    calls = []

    def at_third(module, name):
        real = getattr(module, name)

        def spy(*args, **kw):
            calls.append(name)
            if len(calls) == 3:
                turn_control.request_cancel(handle.id, None)
            return real(*args, **kw)

        monkeypatch.setattr(module, name, spy)
        return calls

    with turn_control.bound(handle):
        yield at_third
    turn_control.end(handle)


def test_stop_ends_the_zones_that_are_left(folder, stopped):
    dem, zones = raster(folder, hills()), stored(written(folder, placed(_CROWD)))
    drawn = stopped(terrain_tools, "_around")
    before = len(file_store.find_files(limit=100))
    drawn.clear()
    with pytest.raises(turn_control.TurnCancelled):
        summarised(dem, zones)
    assert len(drawn) <= 4 and len(file_store.find_files(limit=100)) == before


# ---- a sweep of embeddings --------------------------------------------------------------------------------------

DIMS = 3


def image(column, row):
    """The vectors of the 10 m pixels with these numbers, counted east and north from 0, 0 in Web Mercator. Some have none."""
    out = np.stack([np.sin(column / 7.0), np.cos(row / 5.0), (column % 11 + row % 13) / 24.0])
    out[:, (column + 3 * row) % 29 == 0] = np.nan
    return out


def grid(zones):
    """The pixels around some zones in Web Mercator: their vectors, and where they lie."""
    west, south, east, north = zones.total_bounds
    west, south, east, north = int(west // 10), int(south // 10), int(east // 10) + 1, int(north // 10) + 1
    row, column = np.mgrid[north - 1:south - 1:-1, west:east]
    return image(column, row), Affine(10, 0, west * 10, 0, -10, north * 10)


def own_pixels(zones):
    """For each zone in Web Mercator, how many pixels lie in it and have a vector, and the mean of those."""
    values, transform = grid(zones)
    out = []
    for zone in zones.geometry:
        if zone is None or zone.is_empty:
            out.append((0, None))
            continue
        mine = values[:, geometry_mask([zone], values.shape[1:], transform, invert=True)]
        mine = mine[:, np.isfinite(mine).all(axis=0)]
        out.append((mine.shape[1], mine.mean(axis=1) if mine.size else None))
    return out


class Service:
    """The embedding service as the agent sees it. Its library may give a pixel to every zone that it lies in, or to
    the last one only."""

    def __init__(self, monkeypatch, shares=False, **meta):
        self.shares, self.meta, self.asked = shares, meta, []
        monkeypatch.setattr(rs_embed_tools, "_svc", self)

    def __call__(self, path, body=None, **_):
        self.asked.append(body)
        zones = gpd.GeoDataFrame.from_features(body["zones_geojson"]["features"], crs="EPSG:4326").to_crs("EPSG:3857")
        if self.shares:
            found = own_pixels(zones)
        else:
            values, transform = grid(zones)
            some = [(shape, i + 1) for i, shape in enumerate(zones.geometry) if shape is not None and not shape.is_empty]
            drawn = rasterize(some, values.shape[1:], transform=transform, fill=0, dtype="int32")
            drawn[~np.isfinite(values).all(axis=0)] = 0
            found = [(int((drawn == i + 1).sum()), values[:, drawn == i + 1]) for i in range(len(zones))]
            found = [(n, mine.mean(axis=1) if n else None) for n, mine in found]
        names = zones[body["zone_id_field"]] if body["zone_id_field"] else range(len(zones))
        rows = [{"zone_id": str(name), "pixels": n, "area_km2": 0.0 if shape is None else shape.area / 1e6,
                 **({f"e{d:03d}": round(float(v), 6) for d, v in enumerate(mean)} if n else {})}
                for name, shape, (n, mean) in zip(names, zones.geometry, found)]
        return {"ok": True, "rows": rows, "meta": {"dims": DIMS, "scale_m": 10, "tiles_fetched": 1, "zones_total": len(rows),
                                                   "zones_with_pixels": sum(1 for r in rows if r["pixels"]), **self.meta}}

    def sent(self):
        return gpd.GeoDataFrame.from_features(self.asked[-1]["zones_geojson"]["features"], crs="EPSG:4326")


def swept(path, **args):
    return rs_embed_tools.run_zonal_worker({"polygons_path": str(path), "model": "m", "clusters": 2, "tile_px": 256, **args})


def assert_own_pixels(zones, layer):
    layer = layer.to_crs("EPSG:3857")
    assert [z["zone_id"] for z in zones] in ([f"z{i}" for i in range(len(layer))], [str(i) for i in range(len(layer))])
    for zone, shape, (n, mean) in zip(zones, layer.geometry, own_pixels(layer)):
        assert zone["pixels"] == n, zone["zone_id"]
        assert zone["mean"] == (None if mean is None else pytest.approx(mean, abs=2e-6)), zone["zone_id"]
        whole = shapely.make_valid(shape, method="structure", keep_collapsed=False)     # one may cross itself
        assert zone["area_km2"] == pytest.approx(np.nan_to_num(shapely.area(whole)) / 1e6), zone["zone_id"]


@pytest.mark.parametrize("which", OVERLAPS)
@pytest.mark.parametrize("shares", [True, False], ids=["a pixel to all its zones", "a pixel to the last one"])
def test_zones_that_overlap_have_all_their_pixels_whatever_the_library_does(monkeypatch, folder, which, shares):
    layer, service = placed(OVERLAPS[which]), Service(monkeypatch, shares)
    path = written(folder, layer, "zones.geojson")
    out = swept(path, zone_id_field="id")
    assert out["ok"] is True and out["zones_overlap"] is True
    assert_own_pixels(out["zones"], layer)
    assert out["zones_total"] == len(layer) and out["zones_with_pixels"] == sum(1 for z in out["zones"] if z["pixels"])
    assert swept(path)["zones"] == [{**z, "zone_id": z["zone_id"][1:]} for z in out["zones"]]

    sent = service.sent().to_crs("EPSG:3857").geometry
    i, j = sent.sindex.query(sent, predicate="intersects")
    shared = shapely.area(shapely.intersection(np.asarray(sent)[i[i < j]], np.asarray(sent)[j[i < j]]))
    assert not shared.size or shared.max() < 1e-3        # square metres
    whole = shapely.make_valid(np.asarray(layer.geometry.to_crs("EPSG:3857")), method="structure", keep_collapsed=False)
    assert shapely.area(sent).sum() == pytest.approx(shapely.union_all(whole).area)       # and nothing between the zones
    assert set(service.asked[-1]["zones_geojson"]["features"][0]["properties"]) == {"part"}


@pytest.mark.parametrize("field", ["id", None])
def test_zones_that_only_touch_are_sent_as_they_are(monkeypatch, folder, field):
    # The last one was drawn again by somebody else, and reaches ten centimetres into its neighbours.
    layer = placed([*_BLOCKS[:-1], box(799.9, 599.9, 1200, 900)])
    service = Service(monkeypatch)
    out = swept(written(folder, layer), zone_id_field=field)
    assert out["ok"] is True and out["zones_overlap"] is False
    assert service.asked[0]["zone_id_field"] == field and len(service.sent()) == 9
    assert set(service.sent().columns) - {"geometry"} == ({"id"} if field else set())
    assert shapely.equals(np.asarray(service.sent().geometry), np.asarray(layer.geometry)).all()


def test_every_part_of_the_answer_is_looked_up_by_its_name(monkeypatch, folder):
    """The service may answer in any order, and leave out what has no pixels."""
    layer, service = placed([*OVERLAPS["circles around points"], box(40, 40, 42, 42)]), Service(monkeypatch)
    plain = rs_embed_tools._svc

    def turned(path, body=None, **kw):
        said = plain(path, body, **kw)
        return {**said, "rows": [row for row in said["rows"][::-1] if row["pixels"]]}

    monkeypatch.setattr(rs_embed_tools, "_svc", turned)
    out = swept(written(folder, layer))
    assert len(service.asked) == 1 and [z["pixels"] for z in out["zones"]] == [n for n, _ in own_pixels(layer.to_crs(3857))]
    assert out["zones"][-1]["mean"] is None and out["zones_with_pixels"] == len(layer) - 1


def test_zones_that_overlap_where_the_model_sees_nothing(monkeypatch, folder):
    Service(monkeypatch)
    monkeypatch.setitem(globals(), "image", lambda column, row: np.full((DIMS, *column.shape), np.nan))
    out = swept(written(folder, placed(OVERLAPS["one within another"])))
    assert out["ok"] is False and out["error"] == "no zone received any pixels" and out["zones_total"] == 2


def test_more_rows_than_fit_are_refused_before_the_service_is_asked(monkeypatch, folder):
    service = Service(monkeypatch)
    many = written(folder, placed(_BLOCKS), "blocks.gpkg")
    circles = written(folder, placed(_CIRCLES), "circles.gpkg")
    parts = zone_sweeps.apart(placed(_CIRCLES), "m")[0]
    assert len(_CIRCLES) < 30 < len(parts)

    monkeypatch.setattr(zone_sweeps, "_MOST_NUMBERS", 8 * 1024)      # a model that was not seen yet has 1,024 numbers
    said = swept(many)
    assert said == {"ok": False, "error": "these 9 zones are more than the 8 that one sweep with m can return",
                    "hint": zone_sweeps._LESS}
    monkeypatch.setattr(zone_sweeps, "_MOST_NUMBERS", 9 * 1024)
    assert swept(many)["ok"] is True

    monkeypatch.setattr(zone_sweeps, "_MOST_NUMBERS", 30 * DIMS)     # and now it is known to have three
    said = swept(circles)
    assert said["ok"] is False and said["hint"] == zone_sweeps._LESS and len(service.asked) == 1
    assert said["error"] == "these 14 zones overlap so often that their parts are more than the 30 that one sweep with m can return"
    monkeypatch.setattr(zone_sweeps, "_MOST_NUMBERS", len(parts) * DIMS)
    assert swept(circles)["ok"] is True and len(service.asked) == 2


def test_very_many_overlaps_are_refused_before_they_are_cut(monkeypatch):
    monkeypatch.setattr(zone_sweeps, "_MOST_NUMBERS", 40 * 1024)
    monkeypatch.setattr(shapely, "polygonize", lambda *a, **k: pytest.fail("cut all the same"))
    with pytest.raises(ValueError, match="overlap so often"):
        zone_sweeps.apart(placed([Point(i, i).buffer(500) for i in range(12)]), "m")       # 66 pairs


def test_nobody_is_asked_about_a_sweep_that_would_be_refused(monkeypatch, folder):
    def guard(shapes):
        call = {"name": "embed_zones", "args": {"file_id": stored(written(folder, placed(shapes))), "tile_px": 20}, "id": "c"}
        said = plugins.registry().before_tool(call, plugins.TurnContext(peer="analyze", thread_id=THREAD))
        return said.verdict, said.reason

    monkeypatch.setenv(zone_sweeps.ASK_ENV, "10")
    assert guard(_CIRCLES)[0] == "ask"
    monkeypatch.setattr(zone_sweeps, "_MOST_NUMBERS", 30 * 64)
    verdict, why = guard(_CIRCLES)
    assert verdict == "deny" and "their parts are more than the 30" in why and why.endswith(zone_sweeps._LESS)
    assert guard(_BLOCKS)[0] == "ask"


def test_stop_ends_the_comparison_of_the_zones(monkeypatch, folder, stopped):
    service, path = Service(monkeypatch), written(folder, placed([Point(i, i).buffer(500, quad_segs=1) for i in range(100)]))
    monkeypatch.setattr(zone_sweeps, "_MOST_NUMBERS", 10 ** 9)
    compared = stopped(shapely, "intersection")          # a thousand pairs at a time, of 4,950
    with pytest.raises(turn_control.TurnCancelled):
        swept(path)
    assert len(compared) == 3 and not service.asked


def test_zones_that_cannot_be_compared_are_the_services_to_answer(monkeypatch, folder, caplog):
    service = Service(monkeypatch)
    monkeypatch.setattr(shapely, "polygonize", lambda *a, **k: 1 / 0)
    with caplog.at_level(logging.WARNING, zone_sweeps.__name__):
        out = swept(written(folder, placed(_CIRCLES)), zone_id_field="id")
    assert out["ok"] is True and len(service.sent()) == len(_CIRCLES) and "could not be compared" in caplog.text


def test_the_reference_sweep_shares_a_pixel_between_its_zones(monkeypatch, folder):
    """It is what the count of a sweep's tiles is held to, and what the library was modelled on."""
    def get_embedding(model, *, spatial, **_kw):
        tile = gpd.GeoSeries([box(spatial.minlon, spatial.minlat, spatial.maxlon, spatial.maxlat)], crs="EPSG:4326").to_crs(3857)
        west, south, east, north = np.round(tile.total_bounds / 10).astype(int)
        row, column = np.mgrid[north - 1:south - 1:-1, west:east]
        return types.SimpleNamespace(data=image(column, row), meta={"scale_m": 10.0})

    class Any_:
        def __init__(self, **kw):
            self.__dict__.update(kw)

        year = range = grid = staticmethod(lambda *a, **k: None)

    monkeypatch.setitem(sys.modules, "rs_embed", types.SimpleNamespace(
        BBox=Any_, OutputSpec=Any_, TemporalSpec=Any_, get_embedding=get_embedding))
    layer = placed(OVERLAPS["an area, its parts and one across them"])
    out = rs_embed_zonal_worker.run({"polygons_path": str(written(folder, layer)), "tile_px": 40, "clusters": 0,
                                     "out_png": str(folder / "zones.png")})
    assert out["ok"] is True, out
    for zone, (n, mean) in zip(out["zones"], own_pixels(layer.to_crs(3857))):
        assert zone["pixels"] == n and zone["mean"] == pytest.approx(mean, abs=2e-6), zone["zone_id"]
    assert out["image"]["pixels_shown"] == 120 * 90


# ---- what the agent is told of a sweep --------------------------------------------------------------------------

def embedded(file_id, **args):
    tool = {t.name: t for t in rs_embed_tools.make_rs_embed_zonal_tools()}["embed_zones"]
    said = json.loads(tool.invoke({"file_id": file_id, "zone_id_field": "id", **args}))
    assert said["ok"] is True, said
    return said


def test_the_vectors_and_the_note_of_zones_that_overlap(monkeypatch, folder):
    Service(monkeypatch)
    layer = placed(_CIRCLES)
    said = embedded(stored(written(folder, layer)))
    with open(file_store.require_stored_file(said["vectors_csv"]["file_id"])[0], encoding="utf-8") as table:
        rows = list(csv.DictReader(table))
    assert [(r["zone_id"], int(r["pixels"])) for r in rows] == [(f"z{i}", n) for i, (n, _) in enumerate(own_pixels(layer.to_crs(3857)))]
    assert said["zones_total"] == said["zones_with_pixels"] == len(layer)
    assert "do not add up to a larger area" in said["note"]
    assert "do not add up" not in embedded(stored(written(folder, placed(_BLOCKS))))["note"]


def test_the_result_names_the_dates_that_were_asked_for(monkeypatch, folder):
    """A sweep of March to May 2025 was reported as one of the year 2022, the default of an argument nobody gave."""
    from agent_runtime.supervisor import graph

    service, zones = Service(monkeypatch), stored(written(folder, placed(_BLOCKS)))
    said = embedded(zones, start="2025-03", end="2025-05")
    assert (said["start"], said["end"]) == ("2025-03-01", "2025-05-31") and "year" not in said
    assert (service.asked[-1]["start"], service.asked[-1]["end"]) == (said["start"], said["end"])
    lines = "\n".join(graph._ledger_lines(graph._ledger_rows({"tool_results": [
        {"name": "embed_zones", "tool_call_id": "c", "content": json.dumps(said)}]})))
    assert "embed_zones" in lines and "2022" not in lines, lines

    for args in ({}, {"start": "2025-03"}):             # half a range is none, and the service takes the year
        said = embedded(zones, year=2021, **args)
        assert said["year"] == 2021 and "start" not in said and "start" not in service.asked[-1]


def test_the_result_says_how_the_vectors_were_made_and_which_zones_are_missing(monkeypatch, folder):
    Service(monkeypatch, model_key="terramind_v1_small", sensor={"collection": "COPERNICUS/S2_SR_HARMONIZED", "cloudy_pct": 30})
    zones = stored(written(folder, placed(_BLOCKS)))
    said = embedded(zones, zone_ids=["z1", "z2", "ghost"])
    assert said["provenance"]["collection"] == "COPERNICUS/S2_SR_HARMONIZED" and said["provenance"]["cloudy_pct"] == 30
    assert said["zone_ids_not_found"] == ["ghost"] and said["zones_total"] == 2
    assert "zone_ids_not_found" not in embedded(zones, zone_ids=["z1", "z2"])
