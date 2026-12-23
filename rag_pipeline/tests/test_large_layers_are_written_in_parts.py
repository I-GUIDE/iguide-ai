"""A large layer is written without keeping everybody else waiting (stage 384).

GDAL lets no other thread of the process run until a GeoJSON file is written. One process answers everybody, so for
that long nobody's answer went on. ``write_geojson`` writes the same bytes in parts.
"""

from __future__ import annotations

import json
import re
import threading
import time
from pathlib import Path

import pytest

gpd = pytest.importorskip("geopandas")
np = pytest.importorskip("numpy")
import pandas as pd  # noqa: E402
import shapely  # noqa: E402

from agent_runtime import langchain_geo_tools as geo  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
N = 60


def _shapes(kind: str):
    rng = np.random.default_rng(3)
    at = shapely.points(rng.random((N, 2)) * [300, 120] - [150, 60])
    if kind == "points":
        return at
    if kind == "polygons":
        return shapely.buffer(at, 0.1, quad_segs=5)
    if kind == "points with a height":
        return shapely.points(rng.random((N, 3)) * 100)
    mixed = np.array(at)
    mixed[1::6] = shapely.buffer(at[1::6], 0.2)
    mixed[2::6] = shapely.multipolygons([[shapely.box(i, 0, i + 1, 1), shapely.box(i, 5, i + 1, 6)] for i in range(10)])
    mixed[3::6] = None
    mixed[4::6] = shapely.from_wkt("POLYGON EMPTY")
    mixed[5::6] = shapely.from_wkt("GEOMETRYCOLLECTION (POINT (1 2), LINESTRING (3 4, 5.123456789012345 6))")
    return mixed


COLUMNS = {
    "none": {},
    "numbers": {"whole": range(N), "small": np.arange(N, dtype="int16"), "real": np.linspace(-1e-9, 1e20, N),
                "with gaps": [None if i % 3 else i / 7 for i in range(N)], "yes": [i % 2 == 0 for i in range(N)],
                "whole with gaps": pd.array([None if i % 4 else i for i in range(N)], dtype="Int64"),
                "none at all": [None] * N, "infinite": [float("inf"), float("nan")] * (N // 2)},
    "texts": {"plain": [f"no. {i}" for i in range(N)], "quoted": ['a "b"\n],\n}\n\\' + "\u00e9\u4e2d\U0001f600"] * N,
              "empty": [""] * N, "like json": ['{"type": "FeatureCollection", "features": [\n']  * N,
              "a list": ["[1, 2, NaN]"] * N, "mixed": [i if i % 2 else f"t{i}" for i in range(N)],
              "group": pd.Categorical(["a", "b", None] * (N // 3))},
    "times": {"day": pd.date_range("2024-01-01", periods=N).date, "moment": pd.date_range("2024-03-30", periods=N, freq="h"),
              "with a gap": [pd.NaT if i % 5 else pd.Timestamp("2024-05-01 10:00") for i in range(N)],
              "in a zone": pd.date_range("2024-03-30", periods=N, freq="h", tz="America/Chicago"),
              "late": [None] * (N - 1) + [pd.Timestamp("2024-05-01 10:00", tz="UTC")],
              "of two zones": pd.Series([pd.Timestamp("2024-05-01 10:00", tz=("UTC", "America/Chicago")[i % 2])
                                         for i in range(N)], dtype=object)},
    "objects": {"lists": pd.Series([[i, i + 1] for i in range(N)]), "dicts": pd.Series([{"a": [i]} for i in range(N)]),
                "lists at the end": pd.Series([None] * (N - 5) + [["a", "b"]] * 5, dtype=object),
                "yes, no or nothing": pd.Series([None, True, False] * (N // 3), dtype=object),
                "whole or nothing": pd.Series([None] * 30 + list(range(N - 30)), dtype=object),
                "a number, then text": pd.Series([*range(N - 5), *"abcde"], dtype=object)},
}


@pytest.mark.parametrize("crs", ["EPSG:4326", "EPSG:32616", None])
@pytest.mark.parametrize("columns", COLUMNS)
@pytest.mark.parametrize("kind", ["points", "polygons", "points with a height", "a mixture"])
def test_the_parts_make_the_file_that_one_write_makes(tmp_path, monkeypatch, kind, columns, crs):
    frame = gpd.GeoDataFrame(COLUMNS[columns], geometry=gpd.GeoSeries(_shapes(kind), crs=crs), crs=crs)
    whole, parts = tmp_path / "whole" / "Areas v1.2.geojson", tmp_path / "parts" / "Areas v1.2.geojson"
    whole.parent.mkdir()
    parts.parent.mkdir()
    frame.to_file(whole, driver="GeoJSON")
    monkeypatch.setattr(geo, "_NUMBERS_AT_ONCE", 50)
    written = _spy(monkeypatch)
    geo.write_geojson(frame, parts)
    assert len(written) > 5 and sum(written) == N, "it was written in several parts"
    assert parts.read_bytes() == whole.read_bytes()
    assert [p.name for p in parts.parent.iterdir()] == [parts.name], "nothing else is left there"


def _spy(monkeypatch):
    """The number of features of each write."""
    written, real = [], gpd.GeoDataFrame.to_file

    def to_file(self, *args, **kwargs):
        written.append(len(self))
        return real(self, *args, **kwargs)

    monkeypatch.setattr(gpd.GeoDataFrame, "to_file", to_file)
    return written


def test_an_index_with_a_name_is_kept_as_one_write_keeps_it(tmp_path, monkeypatch):
    frame = gpd.GeoDataFrame({"v": range(N)}, geometry=_shapes("points"), crs=4326)
    frame.index = pd.Index([f"r{i}" for i in range(N)], name="row")
    frame.to_file(tmp_path / "a.geojson", driver="GeoJSON")
    whole = (tmp_path / "a.geojson").read_bytes()
    monkeypatch.setattr(geo, "_NUMBERS_AT_ONCE", 100)
    geo.write_geojson(frame, tmp_path / "a.geojson")
    assert (tmp_path / "a.geojson").read_bytes() == whole and b'"row": "r59"' in whole


@pytest.mark.parametrize("rows", [0, 1, N])
def test_a_small_layer_is_written_at_once(tmp_path, monkeypatch, rows):
    frame = gpd.GeoDataFrame({"v": range(N)}, geometry=_shapes("polygons"), crs=4326).iloc[:rows]
    written = _spy(monkeypatch)
    geo.write_geojson(frame, tmp_path / "a.geojson")
    assert written == [rows]


def test_the_size_of_a_part_counts_coordinates_and_attributes(tmp_path, monkeypatch):
    written = _spy(monkeypatch)
    monkeypatch.setattr(geo, "_NUMBERS_AT_ONCE", 1000)
    points = gpd.GeoDataFrame({"v": range(N)}, geometry=_shapes("points"), crs=4326)
    circles = gpd.GeoDataFrame({"v": range(N)}, geometry=shapely.buffer(_shapes("points"), 1, quad_segs=30), crs=4326)
    wide = gpd.GeoDataFrame({f"v{i}": range(N) for i in range(200)}, geometry=_shapes("points"), crs=4326)
    for frame, least in ((points, N), (circles, 1), (wide, 1)):
        written.clear()
        geo.write_geojson(frame, tmp_path / "a.geojson")
        assert min(written) >= min(least, 1) and max(written) <= (N if frame is points else 5), written


def test_a_layout_that_is_not_the_expected_one_is_written_at_once(tmp_path, monkeypatch):
    """Another GDAL may end its files in another way. The parts could then not be joined."""
    frame, real = gpd.GeoDataFrame({"v": range(N)}, geometry=_shapes("points"), crs=4326), gpd.GeoDataFrame.to_file

    def other(self, path, **kwargs):
        real(self, path, **kwargs)
        Path(path).write_bytes(Path(path).read_bytes().replace(b"\n]\n}\n", b'\n],\n"last": 1\n}\n'))

    monkeypatch.setattr(gpd.GeoDataFrame, "to_file", other)
    monkeypatch.setattr(geo, "_NUMBERS_AT_ONCE", 100)
    geo.write_geojson(frame, tmp_path / "a.geojson")
    written = json.loads((tmp_path / "a.geojson").read_text())
    assert len(written["features"]) == N and written["last"] == 1
    assert [p.name for p in tmp_path.iterdir()] == ["a.geojson"]


def test_others_go_on_while_a_large_layer_is_written(tmp_path):
    rng = np.random.default_rng(1)
    circles = shapely.buffer(shapely.points(rng.random((8000, 2)) * 50), 0.01, quad_segs=16)
    frame = gpd.GeoDataFrame({"v": range(8000)}, geometry=circles, crs=4326)
    assert _longest_wait(lambda: geo.write_geojson(frame, tmp_path / "parts.geojson")) \
        < 0.6 * _longest_wait(lambda: frame.to_file(tmp_path / "whole.geojson", driver="GeoJSON"))


def _longest_wait(work) -> float:
    """How long another thread had to wait for its next turn while ``work`` ran."""
    thread = threading.Thread(target=work, daemon=True)
    longest, last = 0.0, time.monotonic()
    thread.start()
    while thread.is_alive():
        time.sleep(0.002)
        now = time.monotonic()
        longest, last = max(longest, now - last), now
    return longest


def test_every_tool_writes_its_layers_through_it():
    """A new tool that calls ``to_file`` itself would keep everybody waiting again."""
    found = {}
    for path in sorted((ROOT / "agent_runtime").rglob("*.py")):
        calls = len(re.findall(r"\.to_file\(", path.read_text(encoding="utf-8")))
        if calls:
            found[str(path.relative_to(ROOT / "agent_runtime"))] = calls
    assert found == {
        "code_execution.py": 1,             # in a comment, about the user's code
        "langchain_geo_tools.py": 3,        # the function itself, and its docstring
        "rs_embed_zonal_worker.py": 1,      # also run by itself, on the zones of one sweep
    }
