"""What the spatial statistics hold in memory for a large layer (stage 383).

One process answers everybody. A regression held matrices of areas x areas, a regionalisation a number for every pair
of areas, a wide distance band every pair of neighbours, and a hot-spot map every simulated value.
"""

from __future__ import annotations

import json
import os
import re
import signal
import threading
import time
import warnings
from pathlib import Path
from types import SimpleNamespace

import pytest

gpd = pytest.importorskip("geopandas")
pytest.importorskip("libpysal")
pytest.importorskip("esda")
pytest.importorskip("spreg")
np = pytest.importorskip("numpy")
from shapely.geometry import box  # noqa: E402

from agent_runtime import analysis_spatial_stats_tools as stats  # noqa: E402
from agent_runtime import file_store, turn_control  # noqa: E402

RHO = 0.5


def _cells(side: int, extra=()):
    """``side`` x ``side`` cells of 1 km, with a variable that spills over to the neighbours (``lag``) and one with an
    unobserved factor that the neighbours share (``error``)."""
    import libpysal

    squares = [box(c * 1000, r * 1000, (c + 1) * 1000, (r + 1) * 1000) for r in range(side) for c in range(side)]
    frame = gpd.GeoDataFrame({"id": [f"c{i}" for i in range(len(squares))]}, geometry=squares, crs="EPSG:32616")
    w = libpysal.weights.lat2W(side, side, rook=False)
    w.transform = "r"
    rng = np.random.default_rng(7)
    n = len(frame)
    spread = np.linalg.inv(np.eye(n) - RHO * w.full()[0])
    x1, x2, noise = rng.normal(size=n), rng.normal(size=n), rng.normal(size=n)
    frame["x1"], frame["x2"] = x1, x2
    frame["lag"] = spread @ (1 + 2 * x1 - x2 + noise)
    frame["error"] = 1 + 2 * x1 - x2 + spread @ noise
    frame["pop"] = rng.integers(500, 6000, n).astype(float)
    return frame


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
    tool = next(t for t in stats.make_spatial_stats_tools() if t.name == name)
    return json.loads(tool.invoke(args))


def _written(result) -> "gpd.GeoDataFrame":
    return gpd.read_file(file_store.resolve_file_id(result["file_id"]))


# --- the regression ----------------------------------------------------------------------


@pytest.mark.parametrize("kind, theirs", [("lag", "ML_Lag"), ("error", "ML_Error")])
def test_the_sparse_fit_is_spregs_own(kind, theirs):
    import libpysal
    import spreg

    frame = _cells(20)
    w = libpysal.weights.lat2W(20, 20, rook=False)
    w.transform = "r"
    y, x = frame[[kind]].to_numpy(), frame[["x1", "x2"]].to_numpy()
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        full = getattr(spreg, theirs)(y, x, w=w)
    ours = stats._sparse_ml(kind, y, x, w, ["x1", "x2"])

    assert ours.name_x == ["CONSTANT", "x1", "x2"]
    assert np.allclose(ours.betas, np.ravel(full.betas), atol=1e-5)
    assert ours.betas[-1] == pytest.approx(full.rho if kind == "lag" else full.lam, abs=1e-5)
    assert [ours.logll, ours.aic, ours.schwarz] == pytest.approx([full.logll, full.aic, full.schwarz], abs=1e-4)
    assert ours.pr2 == pytest.approx(full.pr2, abs=1e-5)
    assert np.allclose(ours.u, np.ravel(full.u), atol=1e-4) and np.allclose(ours.predy, np.ravel(full.predy), atol=1e-4)
    # The one number that is computed another way: the spatial coefficient's own variance.
    assert np.allclose(ours.std_err, np.ravel(full.std_err), rtol=0.05)
    assert np.allclose([z for z, _p in ours.z_stat], [z for z, _p in full.z_stat], rtol=0.05)
    assert [p < 0.05 for _z, p in ours.z_stat] == [True] * 4


@pytest.mark.parametrize("kind, named, true", [("lag", "W_lag (rho, spatial lag)", 0.5),
                                               ("error", "lambda (spatial error)", 0.5)])
def test_a_large_layer_is_fitted_without_a_matrix_of_areas_by_areas(layer, monkeypatch, kind, named, true):
    import spreg

    def refuse(*_a, **_k):
        raise AssertionError("spreg's own fit holds several matrices of areas x areas")

    monkeypatch.setattr(spreg, "ML_Lag", refuse)
    monkeypatch.setattr(spreg, "ML_Error", refuse)
    got = _run("spatial_regression", file_id=layer(_cells(33)), y_column=kind, x_columns=["x1", "x2"])

    assert got["ok"] is True, got
    assert got["model"] == kind and got["fit"]["n"] == 1089, "the tests of the ordinary fit still choose the model"
    rows = {r["variable"]: r for r in got["coefficients"]}
    assert list(rows) == ["CONSTANT", "x1", "x2", named]
    assert rows["x1"]["coefficient"] == pytest.approx(2, abs=0.15)
    assert rows[named]["coefficient"] == pytest.approx(true, abs=0.12) and rows[named]["significant_at_05"]
    assert got["fit"]["rho_spatial_lag" if kind == "lag" else "lambda_spatial_error"] == rows[named]["coefficient"]
    assert any("sparse" in note and "standard error" in note for note in got["notes"])
    assert _written(got)["residual"].std() == pytest.approx(1, abs=0.3)


def test_a_layer_of_usual_size_is_fitted_by_spreg(layer, monkeypatch):
    monkeypatch.setattr(stats, "_sparse_ml", lambda *_a, **_k: pytest.fail("not for 64 areas"))
    got = _run("spatial_regression", file_id=layer(_cells(8)), y_column="lag", x_columns=["x1"], model="lag")
    assert got["ok"] is True and got["model"] == "lag" and not got["notes"]
    assert [r["variable"] for r in got["coefficients"]] == ["CONSTANT", "x1", "W_lag (rho, spatial lag)"]


# --- the local statistics ----------------------------------------------------------------


def test_the_hot_spot_maps_keep_no_simulated_values(layer, monkeypatch):
    import esda

    frame, kept = _cells(12), []
    for name in ("Moran_Local", "G_Local"):
        real = getattr(esda, name)

        def spy(*args, _real=real, **kwargs):
            kept.append(kwargs.get("keep_simulations", True))
            return _real(*args, **kwargs)

        monkeypatch.setattr(esda, name, spy)
    file_id = layer(frame)
    lisa, gi = (_run(tool, file_id=file_id, column="lag") for tool in ("local_moran_lisa", "local_getis_ord"))
    assert lisa["ok"] and gi["ok"] and kept == [False, False]


def test_the_z_score_of_a_local_moran_is_that_of_the_simulations(layer):
    """It comes from the exact mean and variance of what is simulated, so more simulations come closer to it."""
    import esda
    from libpysal import weights

    frame = _cells(5)
    got = _written(_run("local_moran_lisa", file_id=layer(frame), column="lag"))
    w = weights.Queen.from_dataframe(frame, use_index=True)
    w.transform = "r"
    same = esda.Moran_Local(frame["lag"].to_numpy(), w, permutations=999, seed=42)
    assert list(got["lisa_p"]) == [round(p, 7) for p in same.p_sim.tolist()], "0.05, not the 32-bit 0.0500000007"
    assert list(got["lisa_quadrant"]) == list(same.q)
    many = esda.Moran_Local(frame["lag"].to_numpy(), w, permutations=99_999, seed=1)
    assert np.abs(got["lisa_z"] - many.z_sim).max() < 0.03


def test_a_p_value_of_exactly_the_limit_is_not_below_it(layer, monkeypatch):
    """esda's 32-bit 0.01 is a little smaller than 0.01, and the map said "p < 0.01" beside a p-value of 0.01."""
    import esda

    def fixed(y, _w, **_kwargs):
        p = np.full(len(y), 0.5, dtype="float32")
        p[:4] = [0.009, 0.01, 0.049, 0.05]
        one = np.ones(len(y))
        return SimpleNamespace(Zs=2.5 * one, p_sim=p, q=one.astype(int), Is=one, EIc=0 * one, VIc=one)

    monkeypatch.setattr(esda, "G_Local", fixed)
    monkeypatch.setattr(esda, "Moran_Local", fixed)
    file_id = layer(_cells(4))
    lisa = _written(_run("local_moran_lisa", file_id=file_id, column="lag", significance=0.01))
    assert list(lisa["lisa_class"][:3]) == ["High-High", "Not significant", "Not significant"]
    got = _written(_run("local_getis_ord", file_id=file_id, column="lag"))
    assert list(got["hotspot_class"][:5]) == ["Hot spot (p < 0.01)", "Hot spot (p < 0.05)", "Hot spot (p < 0.05)",
                                              "Not significant", "Not significant"]
    assert list(got["gi_p"][:4]) == [0.009, 0.01, 0.049, 0.05]


def _graph(pairs: int, most: int):
    return SimpleNamespace(nonzero=pairs, max_neighbors=most)


@pytest.mark.parametrize("asked, graph, runs, lowered", [
    (999, _graph(24_000, 12), 999, False), (None, _graph(24_000, 12), 999, False),
    (99_999, _graph(24_000, 12), 99_999, False), (999, _graph(3_000_000, 200), 999, False),
    (5, _graph(24_000, 12), 99, False), (10 ** 9, _graph(24_000, 12), 99_999, False),
    (99_999, _graph(3_000_000, 200), 1_666, True),      # every one of them reads every pair
    (99_999, _graph(60_000, 20_000), 2_500, True),      # one area that touches 20,000 others
    (None, _graph(200_000_000, 200), 99, True), (5, _graph(200_000_000, 200), 99, False),
])
def test_how_many_reshufflings_a_call_may_run(asked, graph, runs, lowered):
    notes = []
    assert stats._permutations(asked, graph, notes) == runs
    assert bool(notes) == lowered
    if notes:
        assert f"{runs:,} permutations instead of {asked or 999:,}" in notes[0] and f"{1 / (runs + 1):.2g}" in notes[0]


@pytest.mark.parametrize("name", ["global_spatial_autocorrelation", "local_moran_lisa", "local_getis_ord"])
def test_a_lowered_number_of_reshufflings_is_what_the_result_says(layer, monkeypatch, name):
    file_id = layer(_cells(6))      # 220 pairs of neighbours
    monkeypatch.setattr(stats, "_RESHUFFLED_PAIRS", 220 * 150)
    got = _run(name, file_id=file_id, column="lag", permutations=5000)
    assert got["ok"] is True and got["permutations"] == 150
    assert any("150 permutations instead of 5,000" in note for note in got["notes"])


# --- pairs of neighbours -----------------------------------------------------------------


@pytest.fixture()
def few_pairs(monkeypatch):
    """A weights matrix may hold 1,000 pairs, and none that is refused is ever begun."""
    from libpysal import weights

    monkeypatch.setattr(stats, "_NEIGHBOUR_PAIRS", 1000)
    for kind in ("DistanceBand", "KNN", "Kernel"):
        real = getattr(weights, kind).from_dataframe

        def checked(frame, *args, _real=real, **kwargs):
            w = _real(frame, *args, **kwargs)
            assert w.nonzero <= 1000, "built although it holds too many pairs"
            return w

        monkeypatch.setattr(getattr(weights, kind), "from_dataframe", checked)


def test_a_distance_band_that_is_too_wide_names_one_that_fits(layer, few_pairs):
    file_id = layer(_cells(10))
    got = _run("local_moran_lisa", file_id=file_id, column="lag", weights="distance_band", threshold_km=20)
    assert got["ok"] is False
    assert "threshold_km=20 makes 9,900 pairs of neighbours for these 100 areas, about 99 for each" in got["error"]
    assert "weights='knn'" in got["hint"]
    fits = float(re.search(r"threshold_km=([\d.]+) or less", got["hint"]).group(1))
    assert 1.8 <= fits < 2, "each has the eight around it, and those two cells away would be too many"
    again = _run("spatial_weights", file_id=file_id, weights="distance_band", threshold_km=fits)
    assert again["ok"] is True and again["connectivity"]["mean_neighbors"] == pytest.approx(6.84)


def test_one_far_area_makes_the_automatic_distance_too_wide(layer, few_pairs):
    far = _cells(10)
    far.loc[0, "geometry"] = box(400_000, 0, 401_000, 1_000)
    got = _run("spatial_regression", file_id=layer(far), y_column="lag", x_columns=["x1"], weights="distance_band")
    assert got["ok"] is False
    assert re.search(r"the smallest distance that leaves no area without a neighbour is 39\d km", got["error"])
    assert "are then left without a neighbour" in got["hint"]


@pytest.mark.parametrize("kind", ["knn", "kernel"])
def test_too_many_neighbours_for_each_area_name_a_number_that_fits(layer, few_pairs, kind):
    file_id = layer(_cells(10))
    got = _run("spatial_weights", file_id=file_id, weights=kind, k=50)
    assert got["ok"] is False and "k=50 makes 5,000 pairs of neighbours for these 100 areas" in got["error"]
    assert "k=10 or less" in got["hint"]
    assert _run("spatial_weights", file_id=file_id, weights=kind, k=8)["ok"] is True


@pytest.mark.parametrize("together, spread, reach, least, most", [
    (0, 1_000, 1e30, 170, 190),         # a model may write any number
    (0, 1e7, 1e30, 1.7e6, 1.9e6),
    (100, 0, 500, 0, 0),                # all at one place
    (40, 1e6, 1e30, 0, 0),              # too many at one place, and others far away
    (30, 1e6, 1e30, 1e4, 1e6),
])
def test_the_search_for_a_distance_is_short_whatever_the_points_are(monkeypatch, together, spread, reach, least, most):
    """Every step of it counts all the pairs of the layer again."""
    from scipy import spatial

    monkeypatch.setattr(stats, "_NEIGHBOUR_PAIRS", 1000)
    tried = []

    class Tree(spatial.cKDTree):
        def count_neighbors(self, other, distance):
            tried.append(distance)
            return super().count_neighbors(other, distance)

    monkeypatch.setattr(spatial, "cKDTree", Tree)
    points = np.r_[np.zeros((together, 2)), np.random.default_rng(1).random((100 - together, 2)) * spread]
    pairs, fits = stats._pairs_within(points, reach)
    assert pairs == 9900 and least <= fits <= most and len(tried) <= 11
    if fits:
        held, wider = (spatial.cKDTree(points).count_neighbors(spatial.cKDTree(points), r) - 100
                       for r in (fits, 1.06 * fits))
        assert held <= 1000 < wider, "about the largest that fits"


# --- the regions -------------------------------------------------------------------------


def _geoda(frame, method):
    """GeoDa's own regions, with the neighbours that it finds itself."""
    pygeoda = pytest.importorskip("pygeoda")
    layer = pygeoda.open(frame[["x1", "x2", "pop", "geometry"]])
    w, data = pygeoda.queen_weights(layer), [layer.GetRealCol("x1"), layer.GetRealCol("x2")]
    got = {"skater": lambda: pygeoda.skater(4, w, data), "azp": lambda: pygeoda.azp_greedy(4, w, data),
           "redcap": lambda: pygeoda.redcap(4, w, data, "fullorder-completelinkage"),
           "schc": lambda: pygeoda.schc(4, w, data, "complete"), "ward": lambda: pygeoda.schc(4, w, data, "ward"),
           "maxp": lambda: pygeoda.maxp_greedy(w, data, layer.GetRealCol("pop"), 60_000.0)}[method]()
    return list(got["Clusters"]), next(v for k, v in got.items() if "ratio" in k.lower())


@pytest.mark.parametrize("method", ["skater", "redcap", "azp", "schc", "maxp", "ward"])
def test_the_regions_are_geodas_own(layer, monkeypatch, method):
    """Ward's too, although it comes from scikit-learn: it is GeoDa's schc with Ward's linkage."""
    monkeypatch.setattr(stats, "_REGIONS_S", 20)        # max-p with a wrong bound does not end by itself
    frame = _cells(10)
    regions, ratio = _geoda(frame, method)
    bound = {"bound_column": "pop", "min_bound": 60_000} if method == "maxp" else {}
    got = _run("regionalize", file_id=layer(frame), columns=["x1", "x2"], n_regions=4, method=method, **bound)
    assert got["ok"] is True, got
    assert list(_written(got)["region_id"]) == regions
    assert got["between_to_total_sum_of_squares"] == pytest.approx(ratio, abs=1e-4)
    assert got["method"] == method and ("scikit-learn" in got["engine"]) == (method == "ward")


def test_a_layer_that_is_too_large_for_every_pair_gets_wards_regions(layer, monkeypatch):
    file_id = layer(_cells(8))
    small = _run("regionalize", file_id=file_id, columns=["x1"], n_regions=3)
    assert small["method"] == "skater" and not small["notes"]
    monkeypatch.setattr(stats, "_PAIRWISE_AREAS", 63)
    large = _run("regionalize", file_id=file_id, columns=["x1"], n_regions=3)
    assert large["ok"] and large["method"] == "ward" and large["regions_found"] == 3
    assert any("Ward's clustering ran" in note for note in large["notes"])
    for method in ("skater", "redcap", "schc"):
        asked = _run("regionalize", file_id=file_id, columns=["x1"], n_regions=3, method=method)
        assert asked["ok"] is False and f"{method} compares every pair of areas" in asked["error"]
        assert "method='ward'" in asked["hint"]
    assert _run("regionalize", file_id=file_id, columns=["x1"], n_regions=3, method="azp")["ok"] is True


@pytest.fixture()
def worker(tmp_path, monkeypatch):
    """``worker(source)`` puts a program of ours in place of the one that makes the regions."""
    def put(source: str) -> Path:
        path = tmp_path / "worker.py"
        path.write_text("import json, os, signal, sys, time\nfrom pathlib import Path\n"
                        f"seen = Path({str(tmp_path / 'seen')!r})\n{source}", encoding="utf-8")
        monkeypatch.setattr(stats, "_REGIONS_WORKER", path)
        return tmp_path / "seen"

    return put


WAITS = "seen.write_text(f'{os.getpid()} {sys.argv[1]}'); time.sleep(60)"


def _seen(path: Path):
    """The process that waits, and the folder of its files."""
    end = time.monotonic() + 20
    while not (path.exists() and " " in path.read_text()):
        assert time.monotonic() < end, "the worker never began"
        time.sleep(0.02)
    pid, folder = path.read_text().split(" ", 1)
    return int(pid), Path(folder)


def _gone(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    return False


@pytest.mark.parametrize("how", ["stopped", "given up on"])
def test_the_regions_end_with_the_call_that_wants_them(layer, worker, how):
    path, file_id = worker(WAITS), layer(_cells(8))
    handle, ended, gone_on = turn_control.begin(None), [], threading.Event()

    def call():
        turn_control.GONE_ON.set((gone_on,))
        with turn_control.bound(handle):
            try:
                ended.append(_run("regionalize", file_id=file_id, columns=["x1"], n_regions=3))
            except turn_control.TurnCancelled:
                ended.append("stopped")

    thread = threading.Thread(target=call, daemon=True)
    thread.start()
    pid, folder = _seen(path)
    try:
        assert folder.is_dir() and not _gone(pid)
        if how == "stopped":
            turn_control.request_cancel(handle.id, None)
        else:
            gone_on.set()
        thread.join(10)
        assert not thread.is_alive() and _gone(pid) and not folder.exists()
        assert (ended == ["stopped"]) == (how == "stopped")
    finally:
        turn_control.end(handle)
        if not _gone(pid):
            os.kill(pid, signal.SIGKILL)


def test_regions_that_take_too_long_name_a_faster_way(layer, worker, monkeypatch):
    path = worker(WAITS)
    monkeypatch.setattr(stats, "_REGIONS_S", 1.5)
    got = _run("regionalize", file_id=layer(_cells(8)), columns=["x1"], n_regions=3, method="azp")
    assert got["ok"] is False and "azp had not finished with these 64 areas" in got["error"]
    assert "method='ward'" in got["hint"] and _gone(_seen(path)[0])


def test_a_crash_ends_only_the_regions(layer, worker):
    worker("print('no such graph', file=sys.stderr, flush=True); os.kill(os.getpid(), signal.SIGSEGV)")
    got = _run("regionalize", file_id=layer(_cells(8)), columns=["x1"], n_regions=3)
    assert got["ok"] is False and "skater broke off on these 64 areas (exit -11): no such graph" in got["error"]
    assert "method='ward'" in got["hint"]


def test_a_package_that_is_missing_is_named(layer, worker):
    worker("(Path(sys.argv[1]) / 'regions.json').write_text(json.dumps({'missing': \"No module named 'pygeoda'\"}))")
    got = _run("regionalize", file_id=layer(_cells(8)), columns=["x1"], n_regions=3)
    assert got["ok"] is False and "No module named 'pygeoda'" in got["error"] and "not installed" in got["hint"]


def test_the_regions_get_none_of_the_agents_environment(layer, worker, monkeypatch):
    monkeypatch.setenv("OPENAI_KEY", "a key of the agent's")
    path = worker("seen.write_text(json.dumps(dict(os.environ))); sys.exit(3)")
    assert _run("regionalize", file_id=layer(_cells(8)), columns=["x1"], n_regions=3)["ok"] is False
    assert set(json.loads(path.read_text())) <= {"PATH", "LANG", "TMPDIR", "LC_CTYPE", "__CF_USER_TEXT_ENCODING"}
