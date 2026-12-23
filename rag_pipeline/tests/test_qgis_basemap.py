"""The tiles under a QGIS map (architecture stage 370, ``rag_pipeline/qgis_basemap.py``): which ones a picture
needs, that they are fetched by the rules of every public download, and what a missing one means. No test here
reaches the network."""
from __future__ import annotations

import math
import threading

import pytest

from agent_runtime import public_data_tools, turn_control
from rag_pipeline import qgis_basemap as qb

HALF = math.pi * 6378137
TILES = "https://tiles.example.org/{z}/{x}/{y}.png"
#: Some 7 km around Champaign, in EPSG:3857.
TOWN = {"xmin": -9_823_000.0, "ymin": 4_880_000.0, "xmax": -9_816_000.0, "ymax": 4_885_000.0}


class Answer:
    def __init__(self, status=200, body=b"a tile", kind="image/png", headers=None):
        self.status_code, self.body, self.headers, self.closed = status, body, {"Content-Type": kind, **(headers or {})}, False

    def iter_content(self, size):
        yield self.body[:len(self.body) // 2]
        yield self.body[len(self.body) // 2:]

    def close(self):
        self.closed = True


class Server:
    """Stands where the tiles come from. ``answer(address)`` says what each request gets."""

    def __init__(self, monkeypatch, answer=lambda address: Answer()):
        self.asked, self.resolved, self.answer = [], [], answer
        monkeypatch.setattr(qb, "_KEPT", type(qb._KEPT)())
        monkeypatch.setattr(public_data_tools, "_session", lambda: self)
        monkeypatch.setattr(public_data_tools, "resolve_public", lambda host, resolver=None: self.resolved.append(host))

    def get(self, address, **given):
        assert given["allow_redirects"] is False and given["timeout"]
        self.asked.append(address)
        return self.answer(address)


@pytest.fixture
def server(monkeypatch):
    return Server(monkeypatch)


@pytest.mark.parametrize("width, height_m", [(300, 5000), (1200, 5000), (4000, 5000), (1200, 60)])
def test_the_tiles_cover_the_picture_and_are_about_as_fine(width, height_m):
    extent = {**TOWN, "ymax": TOWN["ymin"] + height_m}
    zoom, tiles = qb.tiles_for(extent, width)
    size = 2 * HALF / 2 ** zoom
    for corner in ((extent["xmin"], extent["ymin"]), (extent["xmax"], extent["ymax"]), (extent["xmin"], extent["ymax"])):
        assert (int((corner[0] + HALF) / size), int((HALF - corner[1]) / size)) in tiles
    # And none that the picture does not touch.
    assert len(tiles) <= (math.ceil(7000 / size) + 1) * (math.ceil(height_m / size) + 1)
    assert 0.7 < (size / 256) / (7000 / width) < 1.42 or len(tiles) > qb.MAX_TILES / 4


def test_a_picture_that_would_need_too_many_gets_coarser_ones():
    zoom, tiles = qb.tiles_for(TOWN, 8000)
    finer = qb.tiles_for({**TOWN, "ymax": TOWN["ymin"] + 10, "xmax": TOWN["xmin"] + 14}, 16)[0]
    assert len(tiles) <= qb.MAX_TILES and zoom < finer


def test_the_whole_world_and_beyond_it():
    world = {"xmin": -HALF * 3, "ymin": -HALF * 3, "xmax": HALF * 3, "ymax": HALF * 3}
    zoom, tiles = qb.tiles_for(world, 1200)
    assert len(tiles) <= qb.MAX_TILES and {x for x, _ in tiles} == {y for _, y in tiles} == set(range(2 ** zoom))
    assert qb.tiles_for({"xmin": 0, "ymin": 0, "xmax": 0.001, "ymax": 0.001}, 8000)[0] == qb.MAX_ZOOM
    assert qb.tiles_for(world, 1)[0] == 0


@pytest.mark.parametrize("extent", [{"xmin": 1, "xmax": 1}, {"ymin": 5, "ymax": 1}, {"xmax": math.inf}, {"ymin": math.nan}])
def test_an_extent_that_is_none(extent, server, tmp_path):
    """What QGIS answers for a layer without features, or one that web tiles cannot show."""
    with pytest.raises(ValueError, match="no place on web tiles"):
        qb.fetch(TILES, {"xmin": 0, "ymin": 0, "xmax": 100, "ymax": 100, **extent}, 100, tmp_path)
    assert server.asked == []


def test_the_tiles_lie_where_qgis_is_told_to_look(server, tmp_path):
    made = qb.fetch(TILES, TOWN, 600, tmp_path)
    zoom, tiles = qb.tiles_for(TOWN, 600)
    assert sorted(server.asked) == sorted(f"https://tiles.example.org/{zoom}/{x}/{y}.png" for x, y in tiles)
    assert made == {"url": tmp_path.as_uri() + "/{z}/{x}/{y}.png", "zoom": zoom, "missing": 0, "name": "tiles.example.org", "credit": ""}
    assert all((tmp_path / str(zoom) / str(x) / f"{y}.png").read_bytes() == b"a tile" for x, y in tiles)
    assert set(server.resolved) == {"tiles.example.org"}, "each address is checked before it is asked"


def test_rows_that_are_counted_from_the_south(server, tmp_path):
    qb.fetch("https://tiles.example.org/{z}/{x}/{-y}.png", TOWN, 600, tmp_path)
    zoom, tiles = qb.tiles_for(TOWN, 600)
    assert sorted(server.asked) == sorted(f"https://tiles.example.org/{zoom}/{x}/{2 ** zoom - 1 - y}.png" for x, y in tiles)
    assert (tmp_path / str(zoom) / str(tiles[0][0]) / f"{tiles[0][1]}.png").is_file(), "and lie as all others do"


def test_openstreetmap_is_credited(server, tmp_path):
    made = qb.fetch(qb.OSM_URL, TOWN, 100, tmp_path)
    assert made["name"] == "OpenStreetMap" and made["credit"] == "© OpenStreetMap contributors"
    assert qb.fetch("https://a.tile.openstreetmap.org/{z}/{x}/{y}.png", TOWN, 100, tmp_path)["credit"]
    assert not qb.fetch("https://notopenstreetmap.org/{z}/{x}/{y}.png", TOWN, 100, tmp_path)["credit"]


@pytest.mark.parametrize("bad, says", [
    (Answer(404, kind="text/html"), "answered HTTP 404"), (Answer(kind="text/html"), "answered HTTP 200, text/html"),
    (Answer(body=b"x" * (qb._TILE_BYTES + 2)), "too large"),
    (Answer(302, headers={"Location": "https://elsewhere.example.com/1.png"}), "not an approved source")])
def test_what_is_no_tile_leaves_a_hole(server, tmp_path, bad, says):
    """A redirect to another host is one: only the host that was named is asked."""
    zoom, tiles = qb.tiles_for(TOWN, 600)
    first = f"/{zoom}/{tiles[0][0]}/{tiles[0][1]}.png"
    server.answer = lambda address: bad if address.endswith(first) else Answer()
    made = qb.fetch(TILES, TOWN, 600, tmp_path)
    assert made["missing"] == 1 and bad.closed and not (tmp_path / first.strip("/")).exists()
    server.answer = lambda address: bad
    qb._KEPT.clear()
    with pytest.raises(ValueError, match=f"no tile could be fetched: .*{says}"):
        qb.fetch(TILES, TOWN, 600, tmp_path)
    assert not [address for address in server.asked if "elsewhere" in address]


def test_a_host_that_points_inward_is_not_asked(server, tmp_path, monkeypatch):
    def refused(host, resolver=None):
        raise public_data_tools.Refused(f"{host} resolves to a non-public address, so it is not fetched")

    monkeypatch.setattr(public_data_tools, "resolve_public", refused)
    with pytest.raises(ValueError, match="non-public address"):
        qb.fetch(TILES, TOWN, 600, tmp_path)
    assert server.asked == []


def test_a_tile_is_asked_for_once_a_week(server, tmp_path, monkeypatch):
    """OpenStreetMap asks its clients to keep tiles for seven days."""
    now = [1_000_000.0]
    monkeypatch.setattr(qb.time, "time", lambda: now[0])
    qb.fetch(TILES, TOWN, 600, tmp_path / "a")
    asked = len(server.asked)
    now[0] += 6.9 * 24 * 3600
    assert qb.fetch(TILES, TOWN, 600, tmp_path / "b")["missing"] == 0 and len(server.asked) == asked
    now[0] += 0.2 * 24 * 3600
    qb.fetch(TILES, TOWN, 600, tmp_path / "c")
    assert len(server.asked) == 2 * asked


def test_what_is_kept_has_a_limit(server, tmp_path, monkeypatch):
    server.answer = lambda address: Answer(body=address.encode().ljust(100))
    monkeypatch.setattr(qb, "_KEEP_BYTES", 350)
    made = qb.fetch(TILES, TOWN, 600, tmp_path)
    assert len(server.asked) > 3 and made["missing"] == 0
    assert len(qb._KEPT) == 3 and set(qb._KEPT) < set(server.asked)


def test_the_tiles_have_a_time_limit(server, tmp_path, monkeypatch):
    monkeypatch.setattr(qb, "_ALL_WITHIN_S", -1)
    with pytest.raises(ValueError, match="took longer than"):
        qb.fetch(TILES, TOWN, 600, tmp_path)
    assert server.asked == []


def test_stop_ends_the_fetch(server, tmp_path):
    turn = turn_control.begin("alice")
    server.answer = lambda address: (turn.event.set(), Answer())[1]
    try:
        with turn_control.bound(turn), pytest.raises(turn_control.TurnCancelled):
            qb.fetch(TILES, TOWN, 4000, tmp_path)
    finally:
        turn_control.end(turn)
    assert len(server.asked) < len(qb.tiles_for(TOWN, 4000)[1]) / 2


def test_two_at_a_time(server, tmp_path):
    at_once, most, lock = [0], [0], threading.Lock()

    def answer(address):
        with lock:
            at_once[0] += 1
            most[0] = max(most[0], at_once[0])
        threading.Event().wait(0.01)
        with lock:
            at_once[0] -= 1
        return Answer()

    server.answer = answer
    qb.fetch(TILES, TOWN, 1200, tmp_path)
    assert len(server.asked) > 4 and most[0] == 2
