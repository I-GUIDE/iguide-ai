"""A sweep's tiles are counted before it starts (stage 381).

``embed_zones`` has no cap, and one county's census tracts need 1,140 tiles, each a request to the imagery provider.
So above one number of tiles the user is asked, above a second one the sweep is refused, and one that has just run out
of time is not sent again. The count has to be the service's own, so it is held to the reference sweep, which plans
its tiles in the same way (``rs_embed_zonal_worker.run``).
"""
from __future__ import annotations

import json
import logging
import sys
import time
import types
import warnings

import geopandas as gpd
import numpy as np
import pytest
import requests
from shapely import affinity
from shapely.geometry import MultiPolygon, Point, Polygon, box

from agent_runtime import (ask_user, file_store, identity, plugin_prefs, plugins, rs_embed_tools, rs_embed_zonal_worker,
                           session_memory, turn_log, zone_sweeps)
from agent_runtime.executor_factory import run_tool_with_memo

THREAD = "sess-sweeps"
#: About the size of one tile in degrees near the equator, where Web Mercator metres are ground metres.
TILE = 2000 / 111_320


@pytest.fixture(autouse=True)
def fresh(monkeypatch, tmp_path):
    """A store, a conversation, and a process that has seen no sweep yet."""
    monkeypatch.setenv("AGENT_FILE_STORAGE_ROOT", str(tmp_path / "store"))
    for name in (zone_sweeps.ASK_ENV, zone_sweeps.MOST_ENV):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(zone_sweeps, "_PACE", {})
    monkeypatch.setattr(zone_sweeps, "_RAN_OUT", {})
    monkeypatch.setattr(zone_sweeps, "_PIXEL_M", dict(zone_sweeps._PIXEL_M))
    session_memory._ACTIONS.pop(THREAD, None)
    token = file_store.set_session(THREAD)
    yield
    file_store.reset_session(token)
    session_memory._ACTIONS.pop(THREAD, None)


def _layer(shapes, name="zones.geojson", **columns):
    """A stored polygon layer; its file_id."""
    import tempfile
    from pathlib import Path

    path = Path(tempfile.mkdtemp()) / name
    gpd.GeoDataFrame({"id": [f"z{i}" for i in range(len(shapes))], **columns}, geometry=list(shapes),
                     crs="EPSG:4326").to_file(path)
    return file_store.create_output_file_from_path(path, filename=name)["file_id"]


def _square(tiles, lon=0.001, lat=0.001):
    """A square of ``tiles`` by ``tiles`` tiles, a little smaller, so that it touches no more than those."""
    side = (tiles - 0.5) * TILE
    return box(lon, lat, lon + side, lat + side)


#: A place that is a whole number of tiles east of the first square, so that a square there lies on the same grid.
EAST = 0.001 + 50 * TILE


def _guard(**args):
    """What the registry says of the call: the verdict and the words."""
    said = plugins.registry().before_tool({"name": "embed_zones", "args": args, "id": "c"},
                                          plugins.TurnContext(peer="analyze", thread_id=THREAD))
    return said.verdict, said.reason


# --- the count ---------------------------------------------------------------------------------------------------

@pytest.fixture
def reference(monkeypatch, tmp_path):
    """The tiles that the reference sweep fetches for some shapes, with a stand-in for the library."""
    asked = []

    def get_embedding(model, *, spatial, **_kw):
        asked.append(spatial)
        return types.SimpleNamespace(data=np.zeros((2, 2, 2)), meta={"scale_m": reference.pixel_m})

    class Any_:
        def __init__(self, **kw):
            self.__dict__.update(kw)

        year = range = grid = staticmethod(lambda *a, **k: None)

    # Where this is set, rasterio makes an AWS session for every tile, which takes longer than the tile.
    monkeypatch.delenv("AWS_ACCESS_KEY_ID", raising=False)
    monkeypatch.setitem(sys.modules, "rs_embed", types.SimpleNamespace(
        BBox=Any_, OutputSpec=Any_, TemporalSpec=Any_, get_embedding=get_embedding))

    # Tiles of the usual size, 2 km, with few pixels, because the reference works on every one of those.
    def reference(shapes, *, tile_px=20, pixel_m=100.0, max_tiles=None):
        monkeypatch.setitem(zone_sweeps._PIXEL_M, "m", pixel_m)
        reference.pixel_m = pixel_m
        path = tmp_path / "reference.geojson"
        zones = gpd.GeoDataFrame(geometry=list(shapes), crs="EPSG:4326")
        zones.to_file(path, driver="GeoJSON")
        asked.clear()
        rs_embed_zonal_worker.run({"polygons_path": str(path), "tile_px": tile_px, "image": False, "max_tiles": max_tiles})
        return zones, len(asked) - 1          # the first request only asks for the size of a pixel

    return reference


_RING = Polygon(_square(9, 10, 50).exterior.coords, [_square(5, 10 + 2 * TILE, 50 + 2 * TILE).exterior.coords])
SHAPES = {
    "a square": [_square(6)],
    "two that are far apart": [_square(3, -88.3, 40.1), _square(2, -88.0, 40.4)],
    "south of the equator": [_square(4, 151.0, -33.9)],
    "one with a hole": [_RING],
    "one of several parts": [MultiPolygon([_square(2, 8.5, 47.3), _square(2, 8.8, 47.3)])],
    "a turned one": [affinity.rotate(_square(8, 36.8, -1.3), 30)],
    "a round one and a flat one": [Point(2.35, 48.85).buffer(5 * TILE), affinity.scale(_square(12, 2.0, 48.5), 1, 0.05)],
    "smaller than a tile": [_square(0.6, 139.7, 35.6)],
}


@pytest.mark.parametrize("which", SHAPES)
@pytest.mark.parametrize("tile_px,pixel_m", [(20, 100.0), (32, 120.0)])
def test_the_count_is_the_number_of_tiles_the_sweep_fetches(reference, which, tile_px, pixel_m):
    zones, fetched = reference(SHAPES[which], tile_px=tile_px, pixel_m=pixel_m)
    assert fetched >= 1 and zone_sweeps.count(zones, "m", tile_px) == fetched


def test_many_random_shapes_are_counted_as_the_sweep_fetches_them(reference):
    rng = np.random.default_rng(381)
    for _ in range(40):
        lon, lat = rng.uniform(-170, 170), rng.uniform(-60, 60)
        shapes = [Point(lon + rng.uniform(-9, 9) * TILE, lat + rng.uniform(-9, 9) * TILE).buffer(
            rng.uniform(0.1, 5) * TILE, quad_segs=int(rng.integers(1, 9))) for _ in range(int(rng.integers(1, 6)))]
        zones, fetched = reference(shapes)
        assert zone_sweeps.count(zones, "m", 20) == fetched


def test_a_call_that_names_nothing_is_counted_in_its_own_tiles(reference):
    zones, fetched = reference([_square(6)], tile_px=200, pixel_m=10.0)
    assert fetched == 36 == zone_sweeps.count(zones, zone_sweeps.MODEL, zone_sweeps.TILE_PX)


def test_a_cap_is_counted_as_the_sweep_applies_it(reference):
    zones, fetched = reference([_square(6)], max_tiles=5)
    assert fetched == 5 == zone_sweeps.count(zones, "m", 20, 5)
    assert zone_sweeps.count(zones, "m", 20, 500) == 36 and zone_sweeps.count(zones, "m", 20, 0) == 0


def test_an_enormous_area_is_counted_quickly_and_never_too_low():
    world = gpd.GeoDataFrame(geometry=[box(-180, -90, 180, 90)], crs="EPSG:4326")
    began = time.monotonic()
    tiles = zone_sweeps.count(world, "gse", 200)
    exact = (2 * 20037508.34 / 2000) ** 2                  # the projection is a square, and all of it is asked for
    assert exact <= tiles < 1.01 * exact and time.monotonic() - began < 20


def test_zones_without_a_shape_are_not_counted(caplog):
    empty = gpd.GeoDataFrame(geometry=[Polygon(), None], crs="EPSG:4326")
    assert zone_sweeps.count(empty, "gse", 200) is None and "could not be counted" in caplog.text
    half = gpd.GeoDataFrame(geometry=[Polygon(), None, _square(2)], crs="EPSG:4326")
    with warnings.catch_warnings():
        warnings.simplefilter("error")                    # rasterio has a line in the log for each of them
        assert zone_sweeps.count(half, "gse", 200) == 4


# --- what is asked, and what is refused --------------------------------------------------------------------------

def test_a_city_simply_starts_and_a_county_is_asked_about():
    assert _guard(file_id=_layer([_square(7)])) == ("allow", "")
    county = _layer([_square(20), _square(10, EAST)], name="tracts.geojson")
    verdict, question = _guard(file_id=county, zone_id_field="id", start="2025-03", end="2025-05", model="clay")
    assert verdict == "ask"
    for words in ("the 2 zones of `tracts.geojson`", "with `clay`", "for `2025-03` to `2025-05`", "about 500 image tiles",
                  "not finished after 15 minutes ends without a result", "some of the zones, or for a smaller area"):
        assert words in question, question
    one = _guard(file_id=_layer([_square(20)], name="area.geojson"), year=2024)[1]
    assert "the area in `area.geojson` with `gse` for `2024`" in one and "some of the zones" not in one


def test_the_limits_are_the_releases_to_set(monkeypatch):
    area = _layer([_square(20)])                                          # 400 tiles
    assert _guard(file_id=area)[0] == "ask"
    monkeypatch.setenv("AGENT_EMBED_ASK_ABOVE_TILES", "400")
    monkeypatch.setenv("AGENT_EMBED_MAX_TILES", "400")
    assert _guard(file_id=area)[0] == "allow"
    monkeypatch.setenv("AGENT_EMBED_MAX_TILES", "399")
    verdict, why = _guard(file_id=area)
    assert verdict == "deny" and "about 400 tiles" in why and "399 here" in why and "zone_ids" in why
    monkeypatch.setenv("AGENT_EMBED_MAX_TILES", "0")
    monkeypatch.setenv("AGENT_EMBED_ASK_ABOVE_TILES", "0")
    assert _guard(file_id=area) == ("allow", "")
    monkeypatch.setenv("AGENT_EMBED_ASK_ABOVE_TILES", "many")
    monkeypatch.setenv("AGENT_EMBED_MAX_TILES", "")
    assert _guard(file_id=area)[0] == "ask" and zone_sweeps.most() == 3000


def test_a_state_is_refused_whatever_the_user_would_say():
    verdict, why = _guard(file_id=_layer([_square(60)]))
    assert verdict == "deny" and "about 3,600 tiles" in why and "a smaller area" in why


@pytest.mark.parametrize("args,verdict", [
    ({"zone_ids": ["z1"], "zone_id_field": "id"}, "allow"),               # four tiles of 404
    ({"zone_ids": "z0", "zone_id_field": "id"}, "ask"),                   # one name, as models write it
    ({"max_tiles": 300}, "allow"), ({"max_tiles": "301"}, "ask"), ({"max_tiles": 0}, "allow"),
    ({"tile_px": 400}, "allow"), ({"tile_px": "200"}, "ask"),
    ({"model": "prithvi"}, "allow"),                                      # its pixels are three times as wide
    ({"model": None, "tile_px": None, "max_tiles": None, "zone_ids": None, "year": None, "start": None}, "ask"),
])
def test_what_the_call_names_is_what_is_counted(args, verdict):
    assert _guard(file_id=_layer([_square(20), _square(2, EAST)]), **args)[0] == verdict


@pytest.mark.parametrize("args,wrong", [({"file_id": "file_000000000000"}, "unknown file"),
                                        ({"zone_id_field": "GEOID"}, "is not in the layer"),
                                        ({"zone_ids": ["z0"]}, "zone_ids needs zone_id_field"),
                                        ({"zone_ids": ["nowhere"], "zone_id_field": "id"}, "none of the 1 requested")])
def test_zones_that_cannot_be_read_are_the_tools_to_answer(monkeypatch, args, wrong):
    """The guard says nothing, and the tool then says what is wrong and asks the service for no tile."""
    monkeypatch.setattr(rs_embed_tools, "_svc", lambda *a, **k: pytest.fail("a request to the service"))
    args = {"file_id": _layer([_square(20)]), **args}
    assert _guard(**args) == ("allow", "")
    [tool] = [t for t in rs_embed_tools.make_rs_embed_zonal_tools() if t.name == "embed_zones"]
    said = json.loads(tool.invoke(args))
    assert said["ok"] is False and wrong in said["error"]


def test_somebody_elses_file_is_not_read(monkeypatch):
    monkeypatch.setenv("AGENT_MODE", "token")
    token = identity.set_user(identity.User(id="alice", role=4))
    try:
        hers = _layer([_square(20)], name="private.geojson")
        assert _guard(file_id=hers)[0] == "ask"
    finally:
        identity.reset_user(token)
    token = identity.set_user(identity.User(id="bob", role=4))
    try:
        assert _guard(file_id=hers) == ("allow", "")
    finally:
        identity.reset_user(token)


def test_a_shapefile_uploaded_in_parts_is_counted(tmp_path):
    """The tool finds the parts among the turn's attached files, which a guard is not told."""
    gpd.GeoDataFrame({"id": ["a", "b"]}, geometry=[_square(20), _square(2, EAST)], crs="EPSG:4326").to_file(
        tmp_path / "parcels.shp")
    ids = {path.suffix: file_store.create_output_file_from_path(path, filename=path.name)["file_id"]
           for path in sorted(tmp_path.glob("parcels.*"))}
    assert len(ids) >= 4
    for part in (".shp", ".dbf"):
        verdict, question = _guard(file_id=ids[part], zone_id_field="id")
        assert verdict == "ask" and "about 404 image tiles" in question
    assert _guard(file_id=ids[".shp"], zone_id_field="id", zone_ids=["b"]) == ("allow", "")


def test_the_copy_of_a_shapefile_is_removed_again(tmp_path, monkeypatch):
    from agent_runtime import langchain_geo_tools

    gpd.GeoDataFrame({"id": ["a"]}, geometry=[_square(20)], crs="EPSG:4326").to_file(tmp_path / "parcels.shp")
    ids = [file_store.create_output_file_from_path(p, filename=p.name)["file_id"] for p in sorted(tmp_path.glob("parcels.*"))]
    copies, stage = [], langchain_geo_tools._stage_vector_source
    monkeypatch.setattr(langchain_geo_tools, "_stage_vector_source", lambda *a: copies.append(stage(*a)) or copies[-1])
    assert _guard(file_id=ids[0])[0] == "ask"
    assert _guard(file_id=ids[0], zone_id_field="nothing") == ("allow", "")
    assert [bool(tmp) for _path, tmp in copies] == [True, True]
    import os
    assert not any(os.path.exists(tmp) for _path, tmp in copies)


def test_other_tools_are_not_its_business(monkeypatch):
    monkeypatch.setattr(zone_sweeps, "before_tool", lambda call: pytest.fail("asked"))
    said = plugins.registry().before_tool({"name": "fit_zone_model", "args": {"file_id": "x"}, "id": "c"},
                                          plugins.TurnContext(peer="analyze", thread_id=THREAD))
    assert said.verdict == "allow"


def test_the_plugin_is_still_the_users_to_switch_off():
    assert plugin_prefs._is_switchable(plugins.registry().get("rs_embed_zonal"))


# --- in a turn ---------------------------------------------------------------------------------------------------

@pytest.fixture
def turn():
    """The record of a turn in progress; call it for the next turn."""
    tokens = []

    def begin():
        log = turn_log.new_log()
        log.thread_id = THREAD
        tokens.append(turn_log._ACTIVE.set(log))
        return log

    yield begin
    for token in reversed(tokens):
        turn_log._ACTIVE.reset(token)


def test_the_user_is_asked_once_and_the_approved_sweep_runs_once(turn):
    args = {"file_id": _layer([_square(20)]), "year": 2024}
    ran = []

    def call():
        said = run_tool_with_memo("embed_zones", args, "c1", lambda: ran.append(1) or json.dumps({"ok": True, "n": 1}))
        return getattr(said, "content", said)

    log = turn()
    assert "needs the user's approval" in call() and not ran
    question = ask_user.pending()
    assert "about 400 image tiles" in question["question"] and question["call"] == {"name": "embed_zones", "args": args}
    session_memory.append_session_actions(THREAD, [{"tool": "approval_reply", "call_key": question["call_key"],
                                                    "granted": True}])
    log = turn()
    assert json.loads(call()) == {"ok": True, "n": 1} and len(ran) == 1
    # The same call again in this turn is answered from the first run, so there is nothing to ask about.
    log.world += 1                                    # even when a file has been written since
    assert '"ok": true' in call() and log.question is None
    turn()
    assert "needs the user's approval" in call(), "an approval is for one run"


def test_a_sweep_that_failed_is_asked_about_again(turn):
    args = {"file_id": _layer([_square(20)])}
    key = turn_log.call_key("embed_zones", args)
    log = turn()
    session_memory.append_session_actions(THREAD, [{"tool": "approval_reply", "call_key": key, "granted": True}])
    run_tool_with_memo("embed_zones", args, "c1", lambda: json.dumps({"ok": False, "error": "HTTP 500"}))
    assert log.question is None
    run_tool_with_memo("embed_zones", args, "c2", lambda: pytest.fail("ran unasked"))
    assert log.question


# --- how long a sweep takes here ---------------------------------------------------------------------------------

def _reply(seconds=0.0, **meta):
    def svc(path, body=None, **_kw):
        time.sleep(seconds)
        return {"ok": True, "rows": [{"zone_id": "0", "pixels": 9, "area_km2": 1.0, "e000": 0.1, "e001": 0.2}],
                "meta": {"model": body["model"], "dims": 2, "scale_m": 10.0, "tiles_fetched": 4, **meta}}

    return svc


def _sweep(monkeypatch, tmp_path, svc, **payload):
    monkeypatch.setattr(rs_embed_tools, "_svc", svc)
    path = tmp_path / "swept.geojson"
    gpd.GeoDataFrame(geometry=[_square(2)], crs="EPSG:4326").to_file(path, driver="GeoJSON")
    return rs_embed_tools.run_zonal_worker({"polygons_path": str(path), "tile_px": 200, **payload})


def test_the_question_gives_the_time_at_the_pace_of_the_last_sweep(monkeypatch, tmp_path, caplog):
    area = _layer([_square(20)])
    assert "At the pace" not in _guard(file_id=area)[1]
    with caplog.at_level(logging.INFO, logger="agent_runtime.zone_sweeps"):
        assert _sweep(monkeypatch, tmp_path, _reply(seconds=0.4, tiles_fetched=2))["ok"]
    assert "model=gse tile_px=200 tiles=2 counted=4 seconds=0.4" in caplog.text
    assert 0.2 <= zone_sweeps._PACE["gse", 200] < 1
    assert "it takes about 1 minute," in _guard(file_id=area)[1]
    zone_sweeps._PACE["gse", 200] = 3.0
    assert "it takes about 20 minutes," in _guard(file_id=area, model="GSE")[1]
    assert "At the pace" not in _guard(file_id=area, model="clay")[1], "another model's pace is its own"


def test_the_size_of_a_pixel_is_learnt_from_the_service(monkeypatch, tmp_path):
    area = _layer([_square(20)])
    assert "about 400" in _guard(file_id=area, model="newer")[1]
    _sweep(monkeypatch, tmp_path, _reply(scale_m=30), model="newer")
    assert _guard(file_id=area, model="newer") == ("allow", "") and _guard(file_id=area)[0] == "ask"


def _times_out(monkeypatch):
    def post(url, json=None, timeout=None):
        assert timeout == zone_sweeps.TIMEOUT_S == 900
        raise requests.exceptions.ReadTimeout("too long")

    monkeypatch.setattr(requests, "post", post)


def test_a_sweep_that_ran_out_of_time_is_not_sent_again(monkeypatch, tmp_path):
    _times_out(monkeypatch)
    said = _sweep(monkeypatch, tmp_path, rs_embed_tools._svc)
    assert "did not answer within 900s" in said["error"] and "timed_out" not in said
    assert "sweep of 4 tiles was not finished in the 15 minutes" in said["hint"] and "zone_ids" in said["hint"]
    assert "Retry" not in said["hint"]

    again, smaller = _layer([_square(2)]), _layer([_square(1)])
    verdict, why = _guard(file_id=again)
    assert verdict == "deny" and "a sweep of 4 with gse was not finished in 15 minutes here, 1 minute ago" in why
    assert _guard(file_id=smaller)[0] == "allow" and _guard(file_id=again, model="clay")[0] == "allow"

    tiles, when = zone_sweeps._RAN_OUT["gse", 200]
    zone_sweeps._RAN_OUT["gse", 200] = (tiles, when - 1801)
    assert _guard(file_id=again)[0] == "allow", "half an hour later it may be tried again"


def test_a_sweep_as_large_that_finished_clears_the_one_that_did_not(monkeypatch, tmp_path):
    zone_sweeps.ran_out("gse", 200, 4)
    _sweep(monkeypatch, tmp_path, _reply(tiles_fetched=3))
    assert ("gse", 200) in zone_sweeps._RAN_OUT, "a smaller one says nothing about this size"
    _sweep(monkeypatch, tmp_path, _reply(tiles_fetched=4))
    assert not zone_sweeps._RAN_OUT


def test_an_approved_sweep_is_not_started_beside_one_that_ran_out(turn):
    """The approval is for the call. While the service may still be at work on as large a sweep, it does not run."""
    args = {"file_id": _layer([_square(20)])}
    turn()
    session_memory.append_session_actions(THREAD, [{"tool": "approval_reply", "granted": True,
                                                    "call_key": turn_log.call_key("embed_zones", args)}])
    zone_sweeps.ran_out("gse", 200, 380)
    said = run_tool_with_memo("embed_zones", args, "c1", lambda: pytest.fail("ran"))
    assert "NOT RUN: it needs 400 tiles, and a sweep of 380 with gse was not finished" in said.content


def test_other_failures_are_told_as_they_were(monkeypatch, tmp_path):
    down = {"error": "the rs-embed service is not reachable", "hint": "Start it"}
    said = _sweep(monkeypatch, tmp_path, lambda *a, **k: dict(down))
    assert said["hint"] == "Start it" and not zone_sweeps._RAN_OUT and not zone_sweeps._PACE
