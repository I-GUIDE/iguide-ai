"""A tool bridge for sandboxed code: agent capabilities as Python functions, no network.

The code sandbox runs ``--network none``. Code that needs public data used to have one way to
get it: ask the peer to fetch a file first, then read it as an input. The bridge lets the code
ask for itself, mid-run, without giving the container a network interface:

    from iguide_bridge import fetch_public_data, overpass_search, overpass_query, admin_boundary, dem_for_region
    tracts = admin_boundary("Champaign County", state="IL", subdivide="tracts")
    gdf = geopandas.read_file(tracts["path"])

How a call travels. Two host directories are mounted into the run container: ``/bridge/in``
read-write and ``/bridge/out`` READ-ONLY. The client (``iguide_bridge.py``, written into
``out``) drops a JSON request into ``in`` and waits. A thread on the host, started for the
length of the run, reads the request, runs the capability AGENT-SIDE with the agent's own
policy, writes any data file into ``out/data`` and the answer into ``out/resp``. No socket, no
DNS, no route: the container's only channel is two directories, and the one it can write holds
nothing but requests.

What the host enforces, per call:

* only the five functions below, with JSON arguments under ``MAX_REQUEST_BYTES``, and of those only
  the ones whose tools the caller has: not what the deployment leaves out or the user switched off;
* the guards that a tool call of the model's is put to (``executor_factory.refusal``). A call that
  needs the user's approval does not run, because nobody can be asked while code runs;
* ``overpass_query`` sends the code's own Overpass QL to the configured mirrors only, with JSON
  output, ``[timeout:]``/``[maxsize:]`` capped and the text capped at
  ``OVERPASS_RAW_MAX_CHARS`` (the text reaches a public server); per-run cap
  ``AGENT_CODE_BRIDGE_MAX_RAW_QUERIES``. Overpass cannot write, so the risks are cost and
  leakage, and these caps are what bound them;
* ``fetch_public_data`` goes through ``public_data_tools.fetch``: HTTPS GET to an allowlisted
  host (``bridge_hosts``), every resolved address public, redirects re-checked, a size cap, no
  proxy or ``.netrc``; URLs longer than ``MAX_URL_CHARS`` are refused (a long query string is
  the channel data would leave by);
* caps on calls, fetches and bytes per run;
* every call is recorded as a TOOL CALL of the turn (``turn_log``) and streamed like one, with
  its arguments and result, so the fact set, the verifier and the Sources line see where the
  data came from. The run's own result lists them under ``bridge_calls`` too.

Credentials never enter the container: the capabilities run in the agent process, and the
container sees only their results.

Off unless ``AGENT_CODE_BRIDGE=1``, and then only for a run that asks for it, which is
``execute_code``'s. A user's tool, its tests and its guard reach what their package declares and
nothing else. Design note and threat model: docs/agent-architecture-
changes.md, "Three ways to reach public data".
"""
from __future__ import annotations

import contextvars
import inspect
import json
import logging
import os
import re
import shutil
import stat
import tempfile
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from agent_runtime import scratch

logger = logging.getLogger(__name__)

ENABLE_ENV = "AGENT_CODE_BRIDGE"
CLIENT_MODULE = "iguide_bridge"
# Where the two directories appear inside the run container.
CONTAINER_ROOT = "/bridge"

MAX_REQUEST_BYTES = 64 * 1024
MAX_URL_CHARS = 2048
_POLL_S = 0.05
_RID_RE = re.compile(r"^[0-9a-f]{32}$")


def _int_env(name: str, default: int) -> int:
    try:
        return max(1, int(os.getenv(name) or default))
    except ValueError:
        return default


def enabled() -> bool:
    from agent_runtime.capability_registry import flag_on

    return flag_on(ENABLE_ENV)


# --------------------------------------------------------------------------- the client

# Runs INSIDE the sandbox: standard library only. Writes a request atomically (write, then
# rename), and polls for the answer. A refusal or failure raises, so code never carries on with
# data it did not get.
CLIENT_SOURCE = r'''"""I-GUIDE tool bridge: agent capabilities callable from sandboxed code.

Each call is answered by the agent, which fetches on the code's behalf under its own policy and
records the call. The sandbox itself has no network. Every function returns a dict; a refusal
or failure raises BridgeError with the reason.
"""
import json
import os
import time
import uuid

_ROOT = os.environ.get("IGUIDE_BRIDGE", "/bridge")
_TIMEOUT = float(os.environ.get("IGUIDE_BRIDGE_TIMEOUT", "600"))


class BridgeError(RuntimeError):
    """The agent refused or could not complete the call. The message says why."""


def _call(name, **args):
    rid = uuid.uuid4().hex
    inbox = os.path.join(_ROOT, "in")
    tmp = os.path.join(inbox, "." + rid + ".tmp")
    with open(tmp, "w") as fh:
        json.dump({"id": rid, "name": name, "args": args}, fh)
    os.rename(tmp, os.path.join(inbox, rid + ".req"))
    answer = os.path.join(_ROOT, "out", "resp", rid + ".json")
    deadline = time.monotonic() + _TIMEOUT
    delay = 0.02
    while time.monotonic() < deadline:
        try:
            with open(answer) as fh:
                body = json.load(fh)
        except (OSError, ValueError):
            time.sleep(delay)
            delay = min(delay * 1.5, 0.25)
            continue
        if not body.get("ok"):
            raise BridgeError("%s: %s" % (name, body.get("error")))
        return body["result"]
    raise BridgeError("%s: no answer from the agent within %.0f s" % (name, _TIMEOUT))


def fetch_public_data(url, filename=None):
    """HTTPS GET from an approved public data host. Returns {path, source, size_bytes, shape, ...};
    the file is at result["path"]."""
    return _call("fetch_public_data", url=url, filename=filename)


def overpass_search(feature, place=None, bbox=None, max_features=20000, debug=False):
    """Every OpenStreetMap feature of a kind (e.g. "building", "highway=primary", "amenity=school")
    or with a name (e.g. "1st District of Palawan") in a place or bbox [minlon, minlat, maxlon,
    maxlat], PAGED past Overpass's 500-per-query cap by splitting the box. Boundaries come back
    as named polygons; "road network" is every drivable road (motorway to residential, with
    ramps; oneway and maxspeed are in each way's properties). Returns {path (GeoJSON), count,
    complete, tiles, diagnostics, ...};
    debug=True adds the Overpass queries sent, each mirror's answer, and the raw response start.
    When every mirror is down, a kept copy of the same query's earlier answer comes back with
    cached=True and cached_at (UTC): say the OSM data is a cached copy from that time."""
    return _call("overpass_search", feature=feature, place=place, bbox=bbox,
                 max_features=max_features, debug=debug)


def overpass_query(query):
    """Run YOUR OWN Overpass QL query (read-only) when overpass_search does not ask what you
    need, or to check what it returned. Output is JSON; [timeout:] and [maxsize:] are capped and
    the text is limited in length. Returns {path (the raw Overpass JSON), elements,
    elements_by_type, remark, endpoint, attempts, query (as sent)}, plus cached=True and
    cached_at when every mirror failed and this is the kept copy of an earlier answer."""
    return _call("overpass_query", query=query)


def admin_boundary(area, state=None, level="county", subdivide=None):
    """A US state, county or city boundary from Census TIGERweb; subdivide="tracts" or
    "block_groups" for the zones inside a county. Returns {path (GeoJSON), feature_count, ...}."""
    return _call("admin_boundary", area=area, state=state, level=level, subdivide=subdivide)


def dem_for_region(bbox=None, lon=None, lat=None, buffer_m=2500.0, size=512):
    """USGS 3DEP elevation (metres, EPSG:4326 GeoTIFF) for a bbox or a point and buffer.
    `size` is pixels per side (max 1536). Returns {path (GeoTIFF), region_bbox, min, max, ...}."""
    return _call("dem_for_region", bbox=bbox, lon=lon, lat=lat, buffer_m=buffer_m, size=size)
'''


def _lineage() -> Any:
    """agent_runtime.lineage (stage 56, PR #115), or None on a tree without it: every hook
    below is then a no-op."""
    try:
        from agent_runtime import lineage
    except ImportError:
        return None
    return lineage


#: Each function: the plugin it is part of, and the tool that a guard knows it by. The raw Overpass
#: query is no tool of its own, so what is said about overpass_search holds for it.
BELONGS_TO: Dict[str, Tuple[str, str]] = {
    "fetch_public_data": ("public_data", "fetch_public_data"),
    "overpass_search": ("osm", "overpass_search"),
    "overpass_query": ("osm", "overpass_search"),
    "admin_boundary": ("admin_boundary", "admin_boundary"),
    "dem_for_region": ("terrain", "dem_for_region"),
}


def offered() -> List[str]:
    """The functions the caller's code may call: not one of a plugin that the deployment leaves out
    or the caller switched off."""
    from agent_runtime import plugins
    from agent_runtime.plugin_prefs import off_for_turn

    on = {plugin.id for plugin in plugins.registry().plugins()} - off_for_turn()
    return [name for name, (plugin, _) in BELONGS_TO.items() if plugin in on]


def model_note() -> str:
    """What execute_code's description and the code peer's prompt say while the bridge is on, about the
    functions this caller has. Nothing, when they have none."""
    from agent_runtime.public_data_tools import BRIDGE_HOST_NOTES, bridge_hosts

    names = offered()
    if not names:
        return ""
    hosts = bridge_hosts()
    # Every execute_code call is shown these notes, so its lineage cites them (stage 56): a rule
    # the code applies from one (the Sentinel-2 offset) is then supported by that note.
    lin = _lineage()
    if lin is not None:
        lin.register_tool_notes("execute_code", {f"bridge:{h}": f"{h}: {BRIDGE_HOST_NOTES[h]}"
                                                 for h in hosts if BRIDGE_HOST_NOTES.get(h)})
    listed = "; ".join(f"{h} ({BRIDGE_HOST_NOTES.get(h, '')})".replace(" ()", "")
                       for h in hosts)
    says = {
        "fetch_public_data":
            "fetch_public_data(url) = HTTPS GET from an approved host only: " + listed + ". ",
        "overpass_search":
            "overpass_search(feature, place=None, bbox=None) returns EVERY OSM feature, paged past "
            "the 500-per-query cap (check `complete`), named boundaries as polygons, "
            "feature='road network' for every drivable road (routing), and "
            "`diagnostics` (how many features are named, warnings); debug=True adds the queries sent "
            "and the raw Overpass response. ",
        "overpass_query":
            "overpass_query(ql) runs YOUR OWN read-only Overpass QL "
            "when overpass_search does not ask what you need or its result looks wrong: compare the "
            "two before trusting either. ",
        "admin_boundary":
            "admin_boundary(area, state, level, subdivide) = Census TIGERweb boundaries/tracts. ",
        "dem_for_region":
            "dem_for_region(bbox or lon/lat, size<=1536) = USGS 3DEP elevation. ",
    }
    return (
        "TOOL BRIDGE (this deployment): the sandbox still has NO network, but code can call "
        "agent capabilities as Python functions, answered by the agent mid-run: "
        f"`from iguide_bridge import {', '.join(names)}`. Each returns a dict whose `path` is a local file the code reads "
        "(GeoJSON, GeoTIFF, JSON, CSV); a refusal raises iguide_bridge.BridgeError. "
        + "".join(says[name] for name in names) +
        "Each call is logged and named as the data's source, "
        "so get data THROUGH the bridge rather than typing figures into code. Bridge calls "
        "count against the run's timeout: pass timeout_seconds (e.g. 600) to execute_code for "
        f"runs that fetch. Limits per run: {_int_env('AGENT_CODE_BRIDGE_MAX_CALLS', 30)} calls, "
        f"{_int_env('AGENT_CODE_BRIDGE_MAX_FETCHES', 15)} fetches, "
        f"{_int_env('AGENT_CODE_BRIDGE_MAX_RAW_QUERIES', 10)} raw Overpass queries. "
    )




# --------------------------------------------------------------------------- handlers

class Refused(ValueError):
    """The bridge refused the call; the message is returned to the code."""


def _file_ids(node: Any, out: List[str], depth: int = 0) -> None:
    if depth > 6:
        return
    if isinstance(node, dict):
        fid = node.get("file_id")
        if isinstance(fid, str) and fid and fid not in out:
            out.append(fid)
        for v in node.values():
            _file_ids(v, out, depth + 1)
    elif isinstance(node, list):
        for v in node[:50]:
            _file_ids(v, out, depth + 1)


def _as_dict(raw: Any) -> Dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    try:
        body = json.loads(raw)
    except (TypeError, ValueError):
        return {"ok": False, "error": str(raw)[:500]}
    return body if isinstance(body, dict) else {"ok": True, "value": body}


def _tool(factory: Callable[[], List[Any]], name: str) -> Callable[..., Any]:
    for t in factory():
        if getattr(t, "name", "") == name:
            return t.func
    raise Refused(f"{name} is not available in this deployment")


def _fetch_handler(url: str, filename: Optional[str] = None) -> Dict[str, Any]:
    from agent_runtime import public_data_tools as pdt

    if len(str(url or "")) > MAX_URL_CHARS:
        raise Refused(f"the URL is over {MAX_URL_CHARS} characters; ask the service for less")
    try:
        return pdt.fetch(url, filename=filename, hosts=pdt.bridge_hosts())
    except pdt.Refused as exc:
        raise Refused(str(exc)) from None


# Features asked for per Overpass query. overpass_search caps its own answers at 500 (a model
# reads them); the bridge writes them to a file, so it asks for far more per query. Measured
# 2026-10-09 ("Three ways to reach public data"): paging at 500 needed ~16 queries for Piatt County's 4,159 buildings and
# failed twice on mirror 504s; one query answers all of them.
_OVERPASS_PAGE = 5000
# A tile whose query failed on every mirror is retried once after this pause, then split in four:
# a smaller query is likelier to finish inside a busy server's timeout.
_OVERPASS_RETRY_S = 5.0


def fetch_osm_features(feature: str, place: Optional[str] = None, bbox: Any = None,
                       max_features: int = 20000, debug: bool = False) -> Dict[str, Any]:
    """Every feature in the region: a box that comes back full is split in four and re-asked.

    Overpass has no offset, so "page" here means "tile". A way crossing two tiles comes back
    from both and is kept once (by OSM type and id). Returns ``{"region", "features",
    "osm_filter", "complete", "tiles", "splits", "retries", "debug_tiles"}``, plus the cache
    marks (``cached``, ``cached_tiles``, ``cached_at``, ``cache_note``, ...) when any tile was
    the kept copy of an earlier answer (stage 70); raises Refused rather than return part of an
    area. The bridge's overpass_search writes the features to a
    file; so does the model's overpass_search for a road network (stage 69).
    """
    from rag_pipeline.search import overpass as ov

    region = ov._resolve_bbox(place, bbox)
    if region is None:
        raise Refused("give a place (e.g. 'Piatt County, Illinois') or a bbox "
                      "[minlon, minlat, maxlon, maxlat]")
    cap = max(1, min(int(max_features or 20000), _int_env("AGENT_CODE_BRIDGE_OSM_MAX", 50000)))
    max_tiles = _int_env("AGENT_CODE_BRIDGE_OSM_TILES", 96)
    pending: List[Tuple[Tuple[float, float, float, float], int]] = [(tuple(region), 0)]
    seen: Dict[Tuple[str, Any], Dict[str, Any]] = {}
    tiles = splits = retries = 0
    filt = None
    debug_tiles: List[Dict[str, Any]] = []
    cached: List[Dict[str, Any]] = []       # tiles answered from the kept copy (stage 70)
    while pending and tiles < max_tiles and len(seen) < cap:
        box, failures = pending.pop(0)
        res = ov.overpass_search(feature, bbox=list(box), limit=_OVERPASS_PAGE,
                                 max_limit=_OVERPASS_PAGE, **({"debug": True} if debug else {}))
        tiles += 1
        if debug and res.get("debug") and len(debug_tiles) < 3:
            debug_tiles.append({"bbox": list(box), **res["debug"]})
        if res.get("error"):
            if res.get("error") == "no_location" or failures >= 2:
                seen_by = ""
                if res.get("debug"):
                    # With debug on, the refusal carries what each mirror said, so the code
                    # can tell an outage (every mirror 5xx) from a query Overpass rejected.
                    tried = [(str(a.get("endpoint", "")).split("/")[2:3] or ["?"])[0] + " "
                             + str(a.get("status") or a.get("remark") or a.get("error", ""))[:60]
                             for e in res["debug"].get("exchanges", []) for a in e.get("attempts", [])]
                    seen_by = "; mirrors: " + "; ".join(tried)[:700]
                raise Refused(f"Overpass failed on tile {tiles} ({res.get('error')}: "
                              f"{str(res.get('message'))[:200]}); no partial result is returned"
                              + seen_by)
            retries += 1
            if failures == 0:
                time.sleep(_OVERPASS_RETRY_S)
                pending.insert(0, (box, 1))
            else:
                w, s, e, n = box
                mx, my = (w + e) / 2, (s + n) / 2
                pending[:0] = [((w, s, mx, my), 2), ((mx, s, e, my), 2),
                               ((w, my, mx, n), 2), ((mx, my, e, n), 2)]
                splits += 1
            continue
        filt = (res.get("query") or {}).get("osm_filter")
        if res.get("cached"):
            cached.append(res)
        for f in res.get("features") or []:
            seen.setdefault((str(f.get("osm_type")), f.get("osm_id")), f)
        if int(res.get("count") or 0) >= _OVERPASS_PAGE:
            w, s, e, n = box
            mx, my = (w + e) / 2, (s + n) / 2
            pending += [((w, s, mx, my), 0), ((mx, s, e, my), 0), ((w, my, mx, n), 0),
                        ((mx, my, e, n), 0)]
            splits += 1
    out = {"region": list(region), "features": list(seen.values())[:cap], "osm_filter": filt,
           "complete": not pending and len(seen) < cap, "tiles": tiles, "splits": splits,
           "retries": retries, "debug_tiles": debug_tiles}
    if cached:
        oldest = min(cached, key=lambda r: str(r.get("cached_at")))
        out.update({"cached": True, "cached_tiles": len(cached), "cached_at": oldest["cached_at"],
                    "cache_age_s": oldest.get("cache_age_s"),
                    "cache_reason": oldest.get("cache_reason"),
                    "cache_note": oldest.get("cache_note") + (
                        f" ({len(cached)} of {tiles} tiles came from the cache; the oldest "
                        "time is given.)" if tiles > 1 else "")})
    return out


def cache_fields(got: Dict[str, Any]) -> Dict[str, Any]:
    """The stage-70 cache marks of a fetch, to copy into what a tool returns."""
    return {k: got[k] for k in ("cached", "cached_tiles", "cached_at", "cache_age_s",
                                "cache_reason", "cache_note") if k in got}


def _overpass_handler(feature: str, place: Optional[str] = None, bbox: Any = None,
                      max_features: int = 20000, debug: bool = False) -> Dict[str, Any]:
    """fetch_osm_features, written to a GeoJSON file the code reads by path."""
    from agent_runtime.file_store import create_output_file_from_path
    from rag_pipeline.search import overpass as ov

    got = fetch_osm_features(feature, place=place, bbox=bbox, max_features=max_features,
                             debug=debug)
    region, feats, filt, complete = got["region"], got["features"], got["osm_filter"], got["complete"]
    tiles, splits, retries, debug_tiles = (got["tiles"], got["splits"], got["retries"],
                                           got["debug_tiles"])
    fc = {"type": "FeatureCollection", "features": [
        {"type": "Feature", "geometry": f.get("geometry"),
         "properties": {"osm_type": f.get("osm_type"), "osm_id": f.get("osm_id"),
                        "name": f.get("name"), "feature_type": f.get("feature_type"),
                        **{k: v for k, v in (f.get("tags") or {}).items()
                           if isinstance(v, (str, int, float))}}}
        for f in feats if f.get("geometry")]}
    slug = re.sub(r"[^A-Za-z0-9]+", "_", str(feature)).strip("_")[:40] or "features"
    tmp = Path(tempfile.mkdtemp(prefix="bridge_osm_")) / f"osm_{slug}.geojson"
    try:
        tmp.write_text(json.dumps(fc), encoding="utf-8")
        rec = create_output_file_from_path(str(tmp), filename=tmp.name)
    finally:
        shutil.rmtree(tmp.parent, ignore_errors=True)
    out = {"ok": True, "source": "OpenStreetMap (via Overpass)", "feature": feature,
           "osm_filter": filt, "bbox": list(region), "count": len(fc["features"]),
           "complete": complete, "tiles": tiles, "splits": splits, "retries": retries,
           "file_id": rec.get("file_id"), "filename": rec.get("filename")}
    if not complete:
        out["warning"] = (f"NOT every feature: stopped at {len(feats)} features / {tiles} tiles "
                          "(caps). Narrow the area or say the count is a lower bound.")
    out["diagnostics"] = ov._diagnostics(None, feats, filt, feature)
    out["diagnostics"].pop("elements_by_type", None)
    if got.get("cached"):
        out.update(cache_fields(got))
        out["diagnostics"].setdefault("warnings", []).insert(0, got["cache_note"])
    if debug:
        out["debug"] = {"tiles_shown": len(debug_tiles), "tiles": debug_tiles}
    return out


# Raw Overpass queries per run, and the size of one answer. A raw query is the code's own
# experiment channel: it can ask what overpass_search does not, or check what it returned.
_RAW_MAX_MB = 50


def _overpass_query_handler(query: str) -> Dict[str, Any]:
    """The code's own Overpass QL, sent by the agent to the configured mirrors only.

    Overpass cannot write, so the rules are about cost and leakage (rag_pipeline.search.overpass
    .prepare_raw_query): JSON output, capped timeout and memory, and a length cap on the text,
    which reaches a public server. The raw answer goes to a file the code reads; what the run
    sees in the result is the evidence: which mirror answered, which failed and why.
    """
    from agent_runtime.file_store import create_output_file_from_path
    from rag_pipeline.search import overpass as ov

    try:
        ex = ov.raw_query(query, max_bytes=_int_env("AGENT_CODE_BRIDGE_RAW_MAX_MB", _RAW_MAX_MB)
                          * 1024 * 1024)
    except ov.RawQueryRefused as exc:
        raise Refused(str(exc)) from None
    attempts = ex.get("attempts") or []
    if ex.get("data") is None:
        raise Refused(f"no mirror answered: {str(ex.get('error'))[:300]}; attempts: "
                      + json.dumps(attempts, default=str)[:900])
    data = ex["data"]
    elements = data.get("elements") or []
    by_type: Dict[str, int] = {}
    for el in elements:
        by_type[str(el.get("type"))] = by_type.get(str(el.get("type")), 0) + 1
    tmp = Path(tempfile.mkdtemp(prefix="bridge_overpass_q_")) / "overpass_query.json"
    try:
        tmp.write_text(json.dumps(data), encoding="utf-8")
        rec = create_output_file_from_path(str(tmp), filename=tmp.name)
    finally:
        shutil.rmtree(tmp.parent, ignore_errors=True)
    out = {"ok": True, "source": "OpenStreetMap (via Overpass)", "query": ex["query"],
           "endpoint": ex.get("endpoint"), "attempts": attempts, "elements": len(elements),
           "elements_by_type": by_type, "size_bytes": ex.get("bytes"),
           "file_id": rec.get("file_id"), "filename": rec.get("filename")}
    if data.get("remark"):
        out["remark"] = str(data["remark"])[:300]
    if ex.get("cached"):
        out.update({k: ex[k] for k in ("cached", "cached_at", "cache_age_s", "cache_reason",
                                       "cache_note")})
    return out


def _admin_handler(area: str, state: Optional[str] = None, level: str = "county",
                   subdivide: Optional[str] = None) -> Dict[str, Any]:
    from agent_runtime.admin_boundary_tools import make_admin_boundary_tools

    fn = _tool(make_admin_boundary_tools, "admin_boundary")
    return _as_dict(fn(area=area, state=state, level=level, subdivide=subdivide))


def _dem_handler(bbox: Any = None, lon: Optional[float] = None, lat: Optional[float] = None,
                 buffer_m: float = 2500.0, size: int = 512) -> Dict[str, Any]:
    from agent_runtime.terrain_tools import make_terrain_tools

    fn = _tool(lambda: make_terrain_tools(default_input_file_ids=None), "dem_for_region")
    return _as_dict(fn(bbox=bbox, lon=lon, lat=lat, buffer_m=buffer_m, size=size))


DEFAULT_HANDLERS: Dict[str, Callable[..., Dict[str, Any]]] = {
    "fetch_public_data": _fetch_handler,
    "overpass_search": _overpass_handler,
    "overpass_query": _overpass_query_handler,
    "admin_boundary": _admin_handler,
    "dem_for_region": _dem_handler,
}


# --------------------------------------------------------------------------- the server

def _resolve_file(file_id: str) -> Tuple[Optional[Path], Optional[str]]:
    from agent_runtime.file_store import get_file_record, resolve_file_id

    try:
        rec = get_file_record(file_id) or {}
        return resolve_file_id(file_id), rec.get("filename")
    except Exception:  # noqa: BLE001 - a file the store cannot resolve is simply not copied
        return None, None


# Answers already given in a conversation, so code re-run after a fix does not fetch again.
# Measured 2026-10-09 ("Three ways to reach public data", T08L): 33 of 70 bridge calls in one turn repeated an earlier one
# exactly. Keyed by conversation, function and arguments; an answer is reused for MEMO_TTL_S.
_MEMO: "Dict[Tuple[str, str], Tuple[float, Dict[str, Any]]]" = {}
_MEMO_LOCK = threading.Lock()
MEMO_TTL_S = 1800.0
_MEMO_MAX = 512


def _memo_key(session: Optional[str], fname: str, args: Dict[str, Any]) -> Optional[Tuple[str, str]]:
    if not session:
        return None
    return (session, fname + "\x00" + json.dumps(args, sort_keys=True, default=str))


class BridgeServer:
    """Answers one run's bridge calls. ``start()`` before the container, ``stop()`` after."""

    def __init__(self, root: Path, *, container_root: str = CONTAINER_ROOT,
                 handlers: Optional[Dict[str, Callable[..., Dict[str, Any]]]] = None,
                 resolve_file: Callable[[str], Tuple[Optional[Path], Optional[str]]] = _resolve_file,
                 record: bool = True, session: Optional[str] = None) -> None:
        self.root = Path(root)
        self.session = session
        self.inbox = self.root / "in"
        self.out = self.root / "out"
        self.container_root = container_root.rstrip("/")
        self.handlers = dict(handlers if handlers is not None else DEFAULT_HANDLERS)
        self.resolve_file = resolve_file
        self.record = record
        self.calls: List[Dict[str, Any]] = []
        self.max_calls = _int_env("AGENT_CODE_BRIDGE_MAX_CALLS", 30)
        self.max_fetches = _int_env("AGENT_CODE_BRIDGE_MAX_FETCHES", 15)
        self.max_raw_queries = _int_env("AGENT_CODE_BRIDGE_MAX_RAW_QUERIES", 10)
        self.max_bytes = _int_env("AGENT_CODE_BRIDGE_MAX_MB", 500) * 1024 * 1024
        self._bytes = 0
        # The execute_code call this run is (its lineage, stage 56): every bridge call is
        # recorded within it, and the run reads what each call hands back.
        lin = _lineage()
        self.run_call = lin.current_call() if lin is not None else None
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None

    # -- setup --------------------------------------------------------------------------

    def prepare(self) -> None:
        for d in (self.inbox, self.out / "resp", self.out / "data"):
            d.mkdir(parents=True, exist_ok=True)
        # The container user writes requests; nothing else in the tree is writable to it (the
        # `out` mount is read-only), so a symlink planted to redirect a host write cannot exist.
        os.chmod(self.inbox, 0o777)
        (self.out / f"{CLIENT_MODULE}.py").write_text(CLIENT_SOURCE, encoding="utf-8")

    def start(self) -> "BridgeServer":
        self.prepare()
        ctx = contextvars.copy_context()   # the turn log, trace stream and file-store user
        self._thread = threading.Thread(target=ctx.run, args=(self._loop,),
                                        name="code-bridge", daemon=True)
        self._thread.start()
        return self

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=30)

    def cleanup(self) -> None:
        shutil.rmtree(self.root, ignore_errors=True)

    def container_path(self, host_path: Path) -> str:
        return f"{self.container_root}/{host_path.relative_to(self.root).as_posix()}"

    # -- loop ---------------------------------------------------------------------------

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                names = sorted(n for n in os.listdir(self.inbox) if n.endswith(".req"))
            except OSError:
                names = []
            for name in names:
                self._serve(name)
            if not names:
                self._stop.wait(_POLL_S)

    def serve_pending(self) -> int:
        """Answer every request waiting now (tests drive the server without its thread)."""
        names = sorted(n for n in os.listdir(self.inbox) if n.endswith(".req"))
        for name in names:
            self._serve(name)
        return len(names)

    def _read_request(self, name: str) -> Dict[str, Any]:
        path = self.inbox / name
        # O_NOFOLLOW + fstat: the container controls this directory, so the "request" may be a
        # symlink to a host file or a FIFO. Neither is read.
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
        try:
            st = os.fstat(fd)
            if not stat.S_ISREG(st.st_mode):
                raise Refused("a request must be a regular file")
            if st.st_size > MAX_REQUEST_BYTES:
                raise Refused(f"a request is limited to {MAX_REQUEST_BYTES} bytes")
            raw = os.read(fd, MAX_REQUEST_BYTES + 1)
        finally:
            os.close(fd)
        body = json.loads(raw.decode("utf-8"))
        if not isinstance(body, dict) or not isinstance(body.get("args"), dict):
            raise Refused("malformed request")
        return body

    def _serve(self, name: str) -> None:
        rid = name[:-len(".req")]
        try:
            body = self._read_request(name)
        except Exception as exc:  # noqa: BLE001
            body = {"id": rid, "error": str(exc) if isinstance(exc, Refused) else "unreadable request"}
        finally:
            try:
                os.unlink(self.inbox / name)
            except OSError:
                pass
        if not _RID_RE.match(rid) or body.get("id") not in (None, rid):
            logger.warning("code bridge: ignored a request with a malformed id %r", rid[:40])
            return
        fname = str(body.get("name") or "")
        args = {k: v for k, v in (body.get("args") or {}).items() if v is not None}
        started = time.monotonic()
        call_id = f"bridge_{len(self.calls) + 1}_{rid[:8]}"
        self._emit_call(fname, args, call_id)
        try:
            if body.get("error"):
                raise Refused(body["error"])
            lin = _lineage()
            if lin is not None and self.run_call:
                # The handler's own lineage hooks (the fetch's host, the file it writes) record
                # against this bridge call, which sits within the run.
                with lin.calling(call_id, fname, args, parent=self.run_call):
                    result = self._dispatch(fname, args, call_id)
            else:
                result = self._dispatch(fname, args, call_id)
            answer = {"ok": True, "result": result}
            record = {"ok": True, **result}
        except Refused as exc:
            answer = record = {"ok": False, "error": str(exc)}
        except Exception as exc:  # noqa: BLE001 - a failure is an answer, never a crash
            logger.warning("code bridge: %s failed: %s", fname, exc, exc_info=True)
            answer = record = {"ok": False, "error": f"{type(exc).__name__}: {str(exc)[:300]}"}
        entry = {"call_id": call_id, "name": fname, "args": args, "ok": answer["ok"],
                 "seconds": round(time.monotonic() - started, 2),
                 "result": _summary(record)}
        self.calls.append(entry)
        self._record(fname, args, call_id, record)
        self._respond(rid, answer)

    def _dispatch(self, fname: str, args: Dict[str, Any], call_id: Optional[str] = None) -> Dict[str, Any]:
        handler = self.handlers.get(fname)
        if handler is None:
            raise Refused(f"unknown function {fname!r}; the bridge offers "
                          f"{', '.join(sorted(self.handlers))}")
        there = offered()
        if fname in BELONGS_TO and fname not in there:
            raise Refused(f"{fname} is switched off here, with the agent's tools for it. The code can call: "
                          f"{', '.join(there) or 'nothing'}")
        if len(self.calls) >= self.max_calls:
            raise Refused(f"at most {self.max_calls} bridge calls per run")
        if fname == "fetch_public_data" and sum(
                1 for c in self.calls if c["name"] == "fetch_public_data") >= self.max_fetches:
            raise Refused(f"at most {self.max_fetches} fetches per run; work with the files "
                          "already fetched")
        if fname == "overpass_query" and sum(
                1 for c in self.calls if c["name"] == "overpass_query") >= self.max_raw_queries:
            raise Refused(f"at most {self.max_raw_queries} raw Overpass queries per run")
        params = inspect.signature(handler).parameters
        unknown = sorted(k for k in args if k not in params)
        if unknown:
            raise Refused(f"{fname} takes no argument(s) {unknown}")
        from agent_runtime import turn_log
        from agent_runtime.executor_factory import refusal

        said = refusal(turn_log.active(), turn_log.active_peer() or "code",
                       BELONGS_TO.get(fname, ("", fname))[1], args, call_id, from_code=True)
        if said:
            raise Refused(said)
        key = _memo_key(self.session, fname, args)
        with _MEMO_LOCK:
            hit = _MEMO.get(key) if key else None
        if hit is not None and time.monotonic() - hit[0] < MEMO_TTL_S:
            # The same answer, not a new fetch: the files are copied in again for this run.
            return self._materialise({**hit[1], "repeat_of_earlier_call": True})
        with scratch.cleared():
            result = handler(**args)
        if not isinstance(result, dict):
            result = _as_dict(result)
        if result.get("ok") is False or (result.get("error") and result.get("ok") is not True):
            raise Refused(str(result.get("error") or "failed") + (
                f" (hint: {result['hint']})" if result.get("hint") else ""))
        if key:
            with _MEMO_LOCK:
                _MEMO[key] = (time.monotonic(), result)
                while len(_MEMO) > _MEMO_MAX:
                    _MEMO.pop(next(iter(_MEMO)))
        return self._materialise(result)

    def _materialise(self, result: Dict[str, Any]) -> Dict[str, Any]:
        """Copy every file the result names into ``out/data`` and say where the code finds it."""
        ids: List[str] = []
        _file_ids(result, ids)
        local: Dict[str, str] = {}
        for fid in ids:
            src, filename = self.resolve_file(fid)
            if src is None or not Path(src).is_file():
                continue
            size = Path(src).stat().st_size
            if self._bytes + size > self.max_bytes:
                raise Refused(f"the run's bridge data would exceed "
                              f"{self.max_bytes // (1024 * 1024)} MB")
            self._bytes += size
            safe = re.sub(r"[^A-Za-z0-9_.-]", "_", filename or Path(src).name)[:120] or fid
            dest = self.out / "data" / f"{len(self.calls) + 1:02d}_{safe}"
            shutil.copyfile(src, dest)
            local[fid] = self.container_path(dest)
            lin = _lineage()
            if lin is not None and self.run_call:
                lin.record_read(fid, via="bridge", filename=filename, call_id=self.run_call)
        out = dict(result)
        if local:
            out["local_files"] = local
            out["path"] = local[ids[0]] if ids[0] in local else next(iter(local.values()))
        return out

    def _respond(self, rid: str, answer: Dict[str, Any]) -> None:
        resp = self.out / "resp"
        fd, tmp = tempfile.mkstemp(dir=resp, prefix=".", suffix=".tmp")
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(answer, fh, default=str)
        os.chmod(tmp, 0o644)
        os.replace(tmp, resp / f"{rid}.json")

    # -- recording ----------------------------------------------------------------------

    def _emit_call(self, fname: str, args: Dict[str, Any], call_id: str) -> None:
        if not self.record:
            return
        try:
            from agent_runtime.streaming_trace import emit_trace_event

            emit_trace_event("tool_call", {
                "kind": "llm_tool_decision", "label": "Tool started (from code)",
                "name": fname, "args": args, "via": "code_bridge", "call_id": call_id,
                "tool_calls": [{"name": fname, "args": args}],
                "message": f"{fname}({json.dumps(args, ensure_ascii=True, default=str)}) [from code]"})
        except Exception:  # noqa: BLE001 - tracing never costs the call
            pass

    def _record(self, fname: str, args: Dict[str, Any], call_id: str,
                record: Dict[str, Any]) -> None:
        if not self.record:
            return
        content = json.dumps(record, ensure_ascii=True, default=str)
        try:
            from agent_runtime import turn_log

            log = turn_log.active()
            if log is not None:
                peer, run = turn_log.active_peer() or "code", turn_log.active_run()
                log.record_call(peer=peer, run=run, name=fname, args=args, call_id=call_id)
                log.record_result(peer=peer, run=run, name=fname, args=args, call_id=call_id,
                                  content=content)
        except Exception:  # noqa: BLE001 - a broken log never costs the call
            logger.debug("code bridge: turn log record failed", exc_info=True)
        try:
            from agent_runtime.streaming_trace import emit_trace_event

            emit_trace_event("tool_result", {
                "kind": "tool_result", "label": f"Tool result {fname} (from code)",
                "tool_name": fname, "name": fname, "via": "code_bridge", "call_id": call_id,
                "content": content[:4000], "message": content[:4000],
                "outcome": "ok" if record.get("ok") else f"failed — {record.get('error')}"})
        except Exception:  # noqa: BLE001
            pass


def _summary(record: Dict[str, Any]) -> Dict[str, Any]:
    """What a run's result carries about one call: enough to name the source and the data."""
    keep = ("ok", "error", "source", "file_id", "filename", "path", "size_bytes", "count",
            "complete", "tiles", "feature_count", "region_bbox", "min", "max", "mean",
            "ground_resolution_m", "warning", "truncated", "shape", "content_type",
            "elements", "elements_by_type", "remark", "endpoint", "diagnostics")
    return {k: record[k] for k in keep if k in record}


def bridge_root_for(work: Path) -> Path:
    """The run's bridge directory, beside its work dir (same root, so Docker can mount it)."""
    return work.parent / f"{work.name}_bridge"


__all__ = ["BridgeServer", "CLIENT_SOURCE", "CONTAINER_ROOT", "DEFAULT_HANDLERS", "ENABLE_ENV",
           "Refused", "bridge_root_for", "enabled", "model_note"]
