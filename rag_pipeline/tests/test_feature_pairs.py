"""Joins, overlaps and clusters of large layers (stage 385).

One process answers everybody. A join held a row for every pair of features, an overlay every piece at once, and
scikit-learn's DBSCAN the neighbours of all points. What a tool holds now is a part of the pairs at a time, or it says
what to do instead. The results are the libraries' own, which these tests compute beside them.
"""

from __future__ import annotations

import json
import sys
import threading
import time
import tracemalloc

import pytest

gpd = pytest.importorskip("geopandas")
np = pytest.importorskip("numpy")
pytest.importorskip("scipy")
import pandas as pd  # noqa: E402
import shapely  # noqa: E402
from shapely.geometry import LineString, Point, Polygon, box  # noqa: E402

from agent_runtime import analysis_aggregate_tools, analysis_overlay_tools, analysis_temporal_tools  # noqa: E402
from agent_runtime import feature_pairs, file_store, langchain_geo_tools, turn_control  # noqa: E402

UTM = "EPSG:32616"
ORIGIN = np.array([400_000.0, 4_400_000.0])
PREDICATES = ["intersects", "within", "contains", "covers", "covered_by", "touches", "crosses", "overlaps"]


def _points(count: int, wide: float = 10_000, seed: int = 1):
    rng = np.random.default_rng(seed)
    days = np.datetime64("2023-01-01") + rng.integers(0, 730, count)
    return gpd.GeoDataFrame({"value": np.round(rng.normal(50, 20, count), 2), "date": days.astype(str)},
                            geometry=shapely.points(ORIGIN + rng.random((count, 2)) * wide), crs=UTM)


def _discs(count: int, radius: float, wide: float = 10_000, seed: int = 2):
    """Areas that overlap each other, and each other's points."""
    at = shapely.points(ORIGIN + np.random.default_rng(seed).random((count, 2)) * wide)
    return gpd.GeoDataFrame({"zone": [f"z{i}" for i in range(count)]}, geometry=shapely.buffer(at, radius, quad_segs=4), crs=UTM)


def _mixed():
    """Shapes of every kind that share corners and edges, one inside the other, and rows without a shape."""
    squares = [box(x, y, x + 2, y + 2) for x in range(0, 6) for y in range(0, 6, 2)]
    shapes = [*squares, box(0, 0, 6, 6), box(1, 1, 2, 2), LineString([(0, 0), (6, 6)]), LineString([(2, 0), (2, 6)]),
              *(Point(x, y) for x in range(7) for y in range(7)), Point(1.5, 1.5), None, Polygon()]
    return gpd.GeoDataFrame({"n": range(len(shapes))}, geometry=shapes, crs=UTM)


@pytest.fixture()
def layer(tmp_path, monkeypatch):
    """``layer(frame)`` is the file_id of a stored layer."""
    monkeypatch.setenv("AGENT_FILE_STORAGE_ROOT", str(tmp_path / "store"))

    def store(frame) -> str:
        path = tmp_path / f"layer{time.monotonic_ns()}.gpkg"
        frame.to_file(path, driver="GPKG")
        return file_store.create_output_file_from_path(path)["file_id"]

    return store


def _run(name: str, **args):
    made = [*analysis_aggregate_tools.make_aggregate_tools(), *analysis_temporal_tools.make_temporal_tools(),
            *analysis_overlay_tools.make_overlay_tools(), *langchain_geo_tools.make_langchain_geo_tools()]
    return json.loads(next(tool for tool in made if tool.name == name).invoke(args))


def _written(result):
    path = file_store.resolve_file_id(result["file_id"])
    return gpd.read_parquet(path) if str(path).endswith("parquet") else gpd.read_file(path)


# --- the pairs ------------------------------------------------------------------------------


@pytest.mark.parametrize("predicate", [*PREDICATES, "contains_properly"])
@pytest.mark.parametrize("at_once", [1, 40, 1_000_000])
def test_the_pairs_are_those_of_a_join(monkeypatch, predicate, at_once):
    monkeypatch.setattr(feature_pairs, "_AT_ONCE", at_once)
    everything = _mixed()
    features = everything[everything.geom_type == "Point"] if predicate == "contains_properly" else everything
    areas = everything.set_index(np.arange(100, 100 + len(everything)))       # positions are asked for, not labels
    joined = gpd.sjoin(features, areas, predicate=predicate)
    theirs = set(zip(joined["n_left"], joined["n_right"]))
    parts = list(feature_pairs.pairs(features, areas, predicate))
    mine = [(features["n"].iloc[i], areas["n"].iloc[j]) for part in parts for i, j in zip(*part)]
    assert len(mine) == len(set(mine)) and set(mine) == theirs and len(theirs) > (0 if predicate == "crosses" else 30)
    seen = [set(area) for _, area in parts]
    assert sum(map(len, seen)) == len(set().union(*seen)), "all pairs of an area are in one part"


def test_a_part_holds_no_more_than_it_may(monkeypatch):
    points, areas = _points(2000), _discs(300, 3000)
    monkeypatch.setattr(feature_pairs, "_AT_ONCE", 5000)
    sizes = [len(i) for i, _ in feature_pairs.pairs(points, areas, "within")]
    assert sum(sizes) == len(gpd.sjoin(points, areas, predicate="within")) > 100_000
    assert max(sizes) < 10_000 and len(sizes) < 60, "and is about as large as it may be"


@pytest.mark.parametrize("empty", ["features", "areas"])
def test_a_layer_without_features_has_no_pairs(empty):
    points, areas = _points(5), _discs(5, 3000)
    found = list(feature_pairs.pairs(points.iloc[:0] if empty == "features" else points,
                                     areas.iloc[:0] if empty == "areas" else areas, "within"))
    assert sum(len(i) for i, _ in found) == 0


@pytest.mark.parametrize("many", ["left", "right"])
@pytest.mark.parametrize("predicate", PREDICATES)
def test_the_room_is_asked_for_the_rows_of_the_join(monkeypatch, predicate, many):
    """The layer with fewer features asks, because each of its shapes is then prepared once: 0.2 s instead of 12.6 for
    260,000 points in 1,332 tracts of 1,200 corners. *numbers* gets the positions on the left first all the same."""
    monkeypatch.setattr(feature_pairs, "_AT_ONCE", 40)
    everything = _mixed()
    few = everything.iloc[10:30]
    left, right = (everything, few) if many == "left" else (few, everything)
    joined = gpd.sjoin(left, right, predicate=predicate)
    seen, asking, pairs = [], [], feature_pairs.pairs
    monkeypatch.setattr(feature_pairs, "pairs", lambda features, areas, p: asking.append(areas) or pairs(features, areas, p))
    feature_pairs.check_room(left, right, predicate, lambda i, j: seen.extend(zip(i, j)) or 0, "")
    assert {(left["n"].iloc[i], right["n"].iloc[j]) for i, j in seen} == set(zip(joined["n_left"], joined["n_right"]))
    assert len(seen) == len(joined) and len(asking) == 1 and asking[0] is few


def test_what_does_not_fit_is_refused_before_all_of_it_is_counted(monkeypatch):
    monkeypatch.setattr(feature_pairs, "_AT_ONCE", 5000)
    monkeypatch.setattr(feature_pairs, "_ROOM", 1_000_000)
    points, areas, asked = _points(2000), _discs(300, 3000), []
    with pytest.raises(feature_pairs.TooLarge, match="more than 1 million coordinates") as refused:
        feature_pairs.check_room(points, areas, "within", lambda i, j: asked.append(len(i)) or 100 * len(i), "merge them")
    assert refused.value.hint == "merge them" and 10_000 < sum(asked) < 20_000
    feature_pairs.check_room(points, areas, "within", lambda i, j: 5 * len(i), "merge them")


# --- how many neighbours points have ----------------------------------------------------------


@pytest.mark.parametrize("together, at", [(0, "all over"), (500, "one place"), (500, "one place, last"), (3000, "one place")])
def test_a_large_layer_is_counted_from_a_sample(monkeypatch, together, at):
    """A count of all takes seconds for a city's crimes, and a minute where half of them are at one place."""
    from scipy import spatial

    monkeypatch.setattr(feature_pairs, "_SAMPLE", 500)
    points = ORIGIN + np.random.default_rng(3).random((6000, 2)) * 20_000
    points[-together or len(points):] = ORIGIN
    if at != "one place, last":
        np.random.default_rng(4).shuffle(points)
    asked = []

    class Tree(spatial.cKDTree):
        def count_neighbors(self, other, distance):
            asked.append(other.n)
            return super().count_neighbors(other, distance)

    monkeypatch.setattr(spatial, "cKDTree", Tree)
    most = 1_000_000
    found, fits = feature_pairs.pairs_within(points, 20_000, most)
    counted = asked.count(6000)
    tree = spatial.cKDTree(points)
    true = tree.count_neighbors(tree, 20_000) - 6000
    assert abs(found / true - 1) < 0.1 and counted <= 1, "the first count needs no more than the sample"
    if together == 3000:
        assert fits == 0.0 and counted == 0, "one place alone has more than nine million"
    else:
        assert tree.count_neighbors(tree, fits) - 6000 <= most < tree.count_neighbors(tree, 1.25 * fits) - 6000
    near, whole = feature_pairs.pairs_within(points, 200, 30 * most)
    assert near == tree.count_neighbors(tree, 200) - 6000 and whole == 200, "exact where it fits"


def test_a_sample_that_misses_the_crowd_is_not_believed(monkeypatch):
    """The answer is counted again with all points, and searched for with them when it does not hold."""
    from scipy import spatial

    monkeypatch.setattr(feature_pairs, "_SAMPLE", 20)
    points = ORIGIN + np.random.default_rng(3).random((4000, 2)) * 20_000
    points[:60] = ORIGIN + np.random.default_rng(5).random((60, 2)) * 100       # 3540 pairs of them within 141 m
    sample = np.arange(100, 120)
    monkeypatch.setattr(np.random, "default_rng", lambda seed: type("R", (), {"choice": lambda self, a, n, replace: a[sample]})())
    found, fits = feature_pairs.pairs_within(points, 20_000, 3000)
    tree = spatial.cKDTree(points)
    assert 1 <= fits < 141 and tree.count_neighbors(tree, fits) - 4000 <= 3000


# --- clusters -------------------------------------------------------------------------------


def _layouts(count: int = 900):
    rng = np.random.default_rng(11)
    side = int(count ** .5)
    i, j = np.divmod(np.arange(side * side), side)
    around = rng.random((8, 2)) * 10_000
    return {
        "all over": rng.random((count, 2)) * 10_000,
        "groups": around[rng.integers(0, 8, count)] + rng.normal(0, 200, (count, 2)),
        "blocks": np.round(rng.random((count, 2)) * 20) * 100,
        "few addresses": (rng.random((60, 2)) * 3000)[rng.zipf(1.6, count) % 60],
        "a grid": np.column_stack([i, j]) * 100.0,
        "a grid with holes": (np.column_stack([i, j]) * 100.0)[rng.random(side * side) < .7],
        "a road": rng.random(count)[:, None] * [10_000, 0],
        "tiny groups in a country": (rng.random((90, 2)) * 4e6)[rng.integers(0, 90, count)] + rng.normal(0, .05, (count, 2)),
        "one place": np.zeros((count, 2)),
    }


@pytest.mark.parametrize("where", sorted(_layouts(9)))
@pytest.mark.parametrize("at_once", [700, 1_000_000])
def test_the_clusters_are_those_of_scikit_learn(monkeypatch, where, at_once):
    """The same number for each point: its cluster's place in the order of the points, and -1 for noise."""
    sklearn = pytest.importorskip("sklearn.cluster")
    monkeypatch.setattr(feature_pairs, "_AT_ONCE", at_once)
    points, found = _layouts()[where] + ORIGIN, set()
    for reach in (.1, 60, 100, 141.5, 300, 5000):
        for least in (1, 3, 5, 12):
            theirs = sklearn.DBSCAN(eps=reach, min_samples=least).fit(points).labels_
            np.testing.assert_array_equal(feature_pairs.dbscan(points, reach, least), theirs, f"{reach} m, {least}")
            found.add(min(theirs.max() + 1, 2))
    assert where not in ("all over", "a road") or found == {0, 1, 2}, "noise only, one cluster, and more of them"


def test_a_place_is_looked_at_once(monkeypatch):
    """A city's crimes are reported by block. Its 260,000 points have 98 million neighbours within 500 m, its places 3."""
    monkeypatch.setattr(feature_pairs, "_CLUSTERED", 10_000)
    points = np.repeat(ORIGIN + np.random.default_rng(6).random((90, 2)) * 1000, 40, axis=0)
    labels = feature_pairs.dbscan(points, 300, 100)
    assert len(points) ** 2 > 10_000 * 100 and (labels.reshape(90, 40) == labels[::40, None]).all()


def test_too_many_neighbours_name_a_distance_that_fits(monkeypatch):
    monkeypatch.setattr(feature_pairs, "_CLUSTERED", 100_000)
    points = ORIGIN + np.random.default_rng(6).random((2000, 2)) * 10_000
    with pytest.raises(feature_pairs.TooLarge) as refused:
        feature_pairs.dbscan(points, 5000, 5)
    said = refused.value.hint
    assert said.startswith("use eps_km=") and "aggregate_to_grid" in said and "within eps_km=5 the 2,000 places" in str(refused.value)
    shorter = float(said.split("=")[1].split()[0])
    assert .5 < shorter < 1.5 and len(feature_pairs.dbscan(points, 1000 * shorter, 5)) == 2000
    with pytest.raises(feature_pairs.TooLarge) as refused:
        feature_pairs.dbscan(ORIGIN + (points - ORIGIN) / 1e4, 5, 5)
    assert refused.value.hint.startswith("too many of them lie within a few metres. For a map")


# --- Stop --------------------------------------------------------------------------------------


@pytest.mark.parametrize("why", ["stopped", "given up on"])
@pytest.mark.parametrize("work", ["pairs", "room", "clusters"])
def test_the_work_ends_with_the_call_that_wants_it(monkeypatch, work, why):
    monkeypatch.setattr(feature_pairs, "_AT_ONCE", 500)
    points, areas, turn, gone_on = _points(600), _discs(200, 3000), turn_control.begin(None), threading.Event()
    looks, look = [], turn_control.raise_if_cancelled

    def third_time():
        looks.append(1)
        if len(looks) == 3:
            (turn.event if why == "stopped" else gone_on).set()
        look()

    token = turn_control.GONE_ON.set((gone_on,))
    monkeypatch.setattr(turn_control, "raise_if_cancelled", third_time)
    try:
        with turn_control.bound(turn), pytest.raises(turn_control.TurnCancelled):
            {"pairs": lambda: list(feature_pairs.pairs(points, areas, "within")),
             "room": lambda: feature_pairs.check_room(points, areas, "within", lambda i, j: 0, ""),
             "clusters": lambda: feature_pairs.dbscan(np.column_stack([points.geometry.x, points.geometry.y]), 3000, 5)}[work]()
    finally:
        turn_control.GONE_ON.reset(token)
        turn_control.end(turn)
    assert len(looks) == 3


# --- the tools ----------------------------------------------------------------------------------


@pytest.mark.parametrize("statistic", ["count", "sum", "mean", "median", "min", "max", "std"])
def test_points_in_areas_are_counted_as_a_join_counts_them(layer, monkeypatch, statistic):
    monkeypatch.setattr(feature_pairs, "_AT_ONCE", 3000)
    points, areas = _points(1200), _discs(60, 1500)
    points.loc[7, "value"] = None
    far = gpd.GeoDataFrame({"zone": ["far"]}, geometry=[box(0, 0, 1, 1)], crs=UTM)
    areas = pd.concat([areas, far], ignore_index=True)
    joined = gpd.sjoin(points, areas, predicate="within")
    got = _run("count_points_in_areas", points_file_id=layer(points), areas_file_id=layer(areas), statistic=statistic,
               value_column="value")
    out = _written(got).set_index("zone").loc[areas["zone"]]
    assert out["point_count"].tolist() == joined.groupby("index_right").size().reindex(areas.index, fill_value=0).tolist()
    assert got["points_matched"] == joined.index.nunique() < 1200 < len(joined)
    if statistic != "count":
        theirs = joined.groupby("index_right")["value"].agg(statistic).reindex(areas.index)
        np.testing.assert_allclose(out[f"{statistic}_value"].astype(float), theirs.fillna(0) if statistic == "sum" else theirs)


def test_no_point_in_any_area_leaves_the_statistic_empty(layer):
    points, areas = _points(20), _discs(3, 500)
    areas = areas.set_geometry(areas.translate(1e6))
    got = _run("count_points_in_areas", points_file_id=layer(points), areas_file_id=layer(areas), statistic="mean", value_column="value")
    out = _written(got)
    assert out["point_count"].tolist() == [0, 0, 0] and out["mean_value"].isna().all() and got["points_matched"] == 0


@pytest.mark.parametrize("predicate", ["within", "intersects"])
def test_two_periods_are_counted_as_a_join_counts_them(layer, monkeypatch, predicate):
    monkeypatch.setattr(feature_pairs, "_AT_ONCE", 500)
    points, areas = _points(1200), _discs(60, 1500)
    got = _run("compare_periods", file_id=layer(points), areas_file_id=layer(areas), period_a="2023", period_b="2024",
               predicate=predicate, areas_label_column="zone")
    out = _written(got).set_index("zone").loc[areas["zone"]]
    for column, year in (("count_a", "2023"), ("count_b", "2024")):
        joined = gpd.sjoin(points[points["date"].str.startswith(year)], areas, predicate=predicate)
        assert out[column].tolist() == joined.groupby("index_right").size().reindex(areas.index, fill_value=0).tolist()


def test_the_nearest_is_one_match_for_each_feature(layer):
    """Every point in an area is at distance 0 from it."""
    points, areas = _points(400), _discs(40, 700)
    areas = pd.concat([areas, areas.iloc[:2].set_geometry(areas.geometry.iloc[:2].translate(50_000))], ignore_index=True)
    points["name"] = [f"p{i}" for i in range(len(points))]
    got = _run("nearest_distance", from_file_id=layer(areas), to_file_id=layer(points), to_label_column="name", max_km=20)
    out = _written(got)
    apart = np.array([points.distance(area).to_numpy() for area in areas.geometry])
    assert len(out) == len(areas) and out["zone"].tolist() == areas["zone"].tolist()
    np.testing.assert_allclose(out["distance_m"][:40].astype(float), apart.min(axis=1)[:40], atol=1e-6)
    assert out["distance_m"][40:].isna().all() and out["nearest_label"][40:].isna().all(), "farther than max_km"
    assert (np.sort(apart[:40], axis=1)[:, 1] == 0).sum() > 20, "most areas hold several"
    assert all(apart[i, int(name[1:])] == apart[i].min() for i, name in enumerate(out["nearest_label"][:40]))


def test_points_are_clustered_without_scikit_learn(layer, monkeypatch):
    monkeypatch.setitem(sys.modules, "sklearn", None)       # an ImportError for whoever wants it
    monkeypatch.setitem(sys.modules, "sklearn.cluster", None)
    points = _points(500)
    got = _run("cluster_points", file_id=layer(points), eps_km=0.5, min_samples=4)
    mine = feature_pairs.dbscan(np.column_stack([points.geometry.x, points.geometry.y]), 500, 4)
    assert got["n_clusters"] == mine.max() + 1 > 1 and got["n_noise"] == (mine < 0).sum() > 0
    assert _written(got)["cluster"].tolist() == mine.tolist()


LARGE = {
    "count_points_in_areas": dict(points_file_id="points", areas_file_id="areas", statistic="mean", value_column="value"),
    "compare_periods": dict(file_id="points", areas_file_id="areas", period_a="2023", period_b="2024"),
    "nearest_distance": dict(from_file_id="areas", to_file_id="points"),
    "cluster_points": dict(file_id="points", eps_km=6),
}


@pytest.mark.parametrize("tool", sorted(LARGE))
def test_a_tool_does_not_hold_all_the_pairs(layer, monkeypatch, tool):
    """A joined table took 186 bytes for each."""
    monkeypatch.setattr(feature_pairs, "_AT_ONCE", 100_000)
    points, areas = _points(5000), _discs(1000, 5000)
    assert len(points.sindex.query(areas.geometry, predicate="contains")[0]) > 2e6
    ids = {"points": layer(points), "areas": layer(areas)}
    asked = {name: ids.get(value, value) for name, value in LARGE[tool].items()}
    _run(tool, **asked)                 # what the libraries load is not the call's
    tracemalloc.start()
    try:
        got = _run(tool, **asked)
        most = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert got["ok"] and most < 40e6, f"{most / 1e6:.0f} MB"


@pytest.mark.parametrize("how, predicate", [("inner", "intersects"), ("left", "within"), ("right", "within"), ("inner", "contains")])
def test_a_join_that_fits_is_geopandas_own(layer, how, predicate):
    points, areas = _points(200), _discs(20, 1500)
    left, right = (areas, points) if predicate == "contains" else (points, areas)
    got = _run("vector_spatial_join", left_file_id=layer(left), right_file_id=layer(right), how=how, predicate=predicate)
    theirs = gpd.sjoin(left, right, how=how, predicate=predicate)
    out = _written(got)
    assert got["ok"] and len(out) == len(theirs) > 100 and sorted(out["zone"].dropna()) == sorted(theirs["zone"].dropna())


@pytest.mark.parametrize("outlines", ["left", "right", "right, kept"])
def test_a_join_with_a_row_for_too_many_pairs_says_what_counts_them(layer, monkeypatch, outlines):
    """A row repeats the shape of the layer it keeps: 4,000 points in areas of 4,000 corners are 32 million numbers."""
    points, areas = _points(400), _discs(10, 20_000)
    areas = areas.set_geometry(shapely.segmentize(areas.geometry.values, 30))
    assert shapely.get_num_coordinates(areas.geometry.values).min() > 4000
    monkeypatch.setattr(feature_pairs, "_ROOM", 10_000_000)
    ids = {"left": (layer(areas), layer(points))}.get(outlines) or (layer(points), layer(areas))
    before = len(file_store.find_files())
    got = _run("vector_spatial_join", left_file_id=ids[0], right_file_id=ids[1], how="right" if outlines == "right, kept" else "inner")
    if outlines == "right":
        assert got["ok"] and len(_written(got)) == 4000, "a row is a point here"
        return
    assert not got["ok"] and got["error"].startswith("TooLarge: the result would have a row for each of")
    assert "count_points_in_areas" in got["hint"] and "put the points on the left" in got["hint"]
    assert len(file_store.find_files()) == before


def test_each_row_counts_with_the_outline_of_its_own_area(layer, monkeypatch):
    """One area here has 30,000 corners, and few points in it."""
    points, areas = _points(400), _discs(10, 20_000)
    areas.loc[0, "geometry"] = shapely.segmentize(points.geometry[0].buffer(100, quad_segs=4), .02)
    monkeypatch.setattr(feature_pairs, "_ROOM", 1_000_000)
    got = _run("vector_spatial_join", left_file_id=layer(points), right_file_id=layer(areas), how="right")
    assert got["ok"] and len(_written(got)) > 3600


@pytest.mark.parametrize("how", ["intersection", "union", "identity", "symmetric_difference", "difference"])
def test_layers_that_overlap_too_often_are_not_cut(layer, monkeypatch, how):
    squares, areas = _discs(80, 400, seed=5), _discs(60, 4000)
    ids = dict(left_file_id=layer(squares), right_file_id=layer(areas))
    got = _run("intersect_layers", how=how, **ids)
    assert got["ok"] and len(_written(got)) == len(gpd.overlay(squares, areas, how=how))
    monkeypatch.setattr(feature_pairs, "_ROOM", 100_000)
    got = _run("intersect_layers", how=how, **ids)
    assert not got["ok"] and "pairs of features" in got["error"]
    assert all(name in got["hint"] for name in ("clip_layer", "erase_layer", "count_points_in_areas", "dissolve_layer"))


def _shapes(kind: str):
    if kind == "roads":
        rng = np.random.default_rng(8)
        steps = np.cumsum(rng.random((12, 80, 2)) * [250, 200], axis=1)
        return gpd.GeoDataFrame(geometry=[LineString(ORIGIN + step) for step in steps], crs=UTM)
    if kind == "meridians":         # a box without a width
        return gpd.GeoDataFrame(geometry=[LineString(ORIGIN + [[x, y] for y in range(0, 10_000, 20)]) for x in range(0, 10_000, 1000)], crs=UTM)
    if kind == "points":
        return _points(300)[["geometry"]]
    return _discs(60, 1500, seed=9)[["geometry"]].assign(geometry=lambda f: shapely.segmentize(f.geometry.values, 50))


@pytest.mark.parametrize("left, right", [("areas", "areas"), ("areas", "roads"), ("roads", "areas"), ("points", "areas"),
                                         ("points", "points"), ("meridians", "areas")])
def test_the_size_of_an_overlap_is_told_beforehand(left, right):
    """From the boxes. Where a line crosses an area the outline of the area is not part of the result."""
    a, b = _shapes(left), _discs(60, 1500)[["geometry"]] if left == right == "areas" else _shapes(right)
    i, j = b.sindex.query(a.geometry, predicate="intersects")
    made = shapely.intersection(a.geometry.values[i], b.geometry.values[j])
    real = 92 * len(i) + 2 * shapely.get_num_coordinates(np.asarray(made)).sum()
    assert len(i) > (0 if left == "points" else 10) and .7 < analysis_overlay_tools._overlap_size(a, b)(i, j) / real < 1.5


def test_a_result_is_not_named_after_the_id_of_its_input(layer):
    got = _run("vector_spatial_join", left_file_id=layer(_points(20)), right_file_id=layer(_discs(5, 3000)))
    assert got["filename"].startswith("layer") and "file" not in got["map_layer"]["label"]
