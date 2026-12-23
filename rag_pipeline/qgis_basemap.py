"""The basemap under a QGIS map: the tiles that the picture needs, fetched by the agent (architecture stage 370).

QGIS has no network. So it says first what the picture will show, the agent fetches those tiles by the rules of
every public download (https, public addresses, each redirect checked: ``public_data_tools.open_checked``) and
puts them in the call's folder, where QGIS reads them as it would read a tile server.
"""
from __future__ import annotations

import math
import threading
import time
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor, TimeoutError as TooLate
from contextlib import suppress
from pathlib import Path
from typing import Any, Dict, List, Mapping, Tuple
from urllib.parse import urlsplit

from agent_runtime import public_data_tools, turn_control

OSM_URL = "https://tile.openstreetmap.org/{z}/{x}/{y}.png"
MAX_ZOOM = 19
MAX_TILES = 100
_AT_ONCE = 2                                       # what OpenStreetMap asks of its clients, as is keeping tiles
_ALL_WITHIN_S = 30
_TILE_BYTES = 2_000_000
_KEEP_S = 7 * 24 * 3600
_KEEP_BYTES = 32_000_000
_HALF_WORLD = math.pi * 6378137                    # in EPSG:3857, whose tiles start in the north-west

_KEPT: "OrderedDict[str, Tuple[float, bytes]]" = OrderedDict()
_KEPT_LOCK = threading.Lock()


def tiles_for(extent: Mapping[str, float], width: int) -> Tuple[int, List[Tuple[int, int]]]:
    """The zoom level whose tiles are about as fine as the picture, and the ones that cover ``extent``. Where
    they would be more than ``MAX_TILES``, a coarser level."""
    west, south, east, north = (float(extent[side]) for side in ("xmin", "ymin", "xmax", "ymax"))
    if not all(map(math.isfinite, (west, south, east, north))) or east <= west or north <= south:
        raise ValueError("the map's extent has no place on web tiles")
    zoom = min(MAX_ZOOM, max(0, round(math.log2(2 * _HALF_WORLD / 256 / ((east - west) / width)))))
    while True:
        last, size = 2 ** zoom - 1, 2 * _HALF_WORLD / 2 ** zoom
        columns, rows = ([min(last, max(0, int(side / size))) for side in sides]
                         for sides in ((west + _HALF_WORLD, east + _HALF_WORLD), (_HALF_WORLD - north, _HALF_WORLD - south)))
        tiles = [(x, y) for x in range(columns[0], columns[1] + 1) for y in range(rows[0], rows[1] + 1)]
        if len(tiles) <= MAX_TILES:
            return zoom, tiles
        zoom -= 1


def _tile(address: str, session: Any, until: float) -> bytes:
    """One tile, or ``ValueError`` with why there is none (``Refused`` is one)."""
    with _KEPT_LOCK:
        at, body = _KEPT.get(address, (0.0, b""))
        if body and time.time() - at < _KEEP_S:
            _KEPT.move_to_end(address)
            return body
    if time.monotonic() > until:
        raise ValueError(f"the tiles took longer than {_ALL_WITHIN_S} s")
    answer, _, host = public_data_tools.open_checked(address, [urlsplit(address).hostname or ""], session=session)
    try:
        if answer.status_code != 200 or not (answer.headers.get("Content-Type") or "").startswith("image/"):
            raise ValueError(f"{host} answered HTTP {answer.status_code}, {answer.headers.get('Content-Type') or 'no type'}")
        body = b""
        for part in answer.iter_content(64 * 1024):
            body += part
            if len(body) > _TILE_BYTES or time.monotonic() > until:
                raise ValueError(f"{host} sent a tile that is too large or too slow")
    finally:
        answer.close()
    with _KEPT_LOCK:
        _KEPT[address] = (time.time(), body)
        while sum(len(kept) for _, kept in _KEPT.values()) > _KEEP_BYTES:
            _KEPT.popitem(last=False)
    return body


def fetch(url: str, extent: Mapping[str, float], width: int, folder: Path) -> Dict[str, Any]:
    """The tiles for ``extent`` in ``folder``, and what the worker needs to draw them. A tile that does not
    come leaves a hole. ``ValueError`` says why, where none came."""
    zoom, tiles = tiles_for(extent, width)
    until = time.monotonic() + _ALL_WITHIN_S
    own = threading.local()

    def one(tile: Tuple[int, int]) -> Tuple[bytes, str]:
        if not hasattr(own, "session"):
            own.session = public_data_tools._session()      # no proxy and no credentials of the agent's
        address = url
        for name, value in (("{z}", zoom), ("{x}", tile[0]), ("{y}", tile[1]), ("{-y}", 2 ** zoom - 1 - tile[1])):
            address = address.replace(name, str(value))
        try:
            return _tile(address, own.session, until), ""
        except Exception as exc:  # noqa: BLE001 - a map with a hole in it is better than none
            return b"", str(exc)

    came, why = 0, ""
    pool = ThreadPoolExecutor(_AT_ONCE, thread_name_prefix="basemap")
    try:
        with suppress(TooLate):
            for (x, y), (body, problem) in zip(tiles, pool.map(one, tiles, timeout=_ALL_WITHIN_S + 5)):
                turn_control.raise_if_cancelled()
                why = why or problem
                if body:
                    there = folder / str(zoom) / str(x) / f"{y}.png"
                    there.parent.mkdir(parents=True, exist_ok=True)
                    there.write_bytes(body)
                    came += 1
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
    if not came:
        raise ValueError(f"no tile could be fetched: {why or 'the server did not answer'}")
    host = urlsplit(url).hostname or ""
    osm = host == "openstreetmap.org" or host.endswith(".openstreetmap.org")
    return {"url": folder.as_uri() + "/{z}/{x}/{y}.png", "zoom": zoom, "missing": len(tiles) - came,
            "name": "OpenStreetMap" if osm else host, "credit": "© OpenStreetMap contributors" if osm else ""}


__all__ = ["MAX_TILES", "OSM_URL", "fetch", "tiles_for"]
