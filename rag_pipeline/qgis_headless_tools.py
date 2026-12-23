"""The QGIS tools: whether they are here, what they refuse, and what they answer. Each call is a ``Job``
(``qgis_job.py``): QGIS gets copies of the files that the call names, and no network."""
from __future__ import annotations

import importlib.util
import json
import logging
import os
import re
import shutil
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional

from agent_runtime import admin_containers, code_execution, fork_safe
from rag_pipeline import qgis_basemap
from rag_pipeline.qgis_job import MAX_FILES, Job, contained, image_named, late

logger = logging.getLogger(__name__)

DEFAULT_QGIS_PROCESS_BIN = "qgis_process"
DEFAULT_QGIS_PYTHON_BIN = sys.executable


def _qgis_force_override() -> Optional[bool]:
    """``AGENT_QGIS_ENABLED`` as a tri-state: True/False to force, None to auto-detect."""
    raw = os.getenv("AGENT_QGIS_ENABLED")
    if raw is None:
        return None
    return raw.strip().lower() in ("1", "true", "yes", "on")


def qgis_process_bin() -> Optional[str]:
    """Resolved ``qgis_process`` executable, or None when QGIS is genuinely absent.

    ``QGIS_PROCESS_BIN`` is honored when it resolves, but a configured path that does NOT exist
    here falls back to the plain name on PATH — otherwise a developer .env pointing at a local
    QGIS install (e.g. a macOS /Applications path) silently disables QGIS inside the Linux
    container, where the binary is on PATH all along.
    """
    configured = (os.getenv("QGIS_PROCESS_BIN") or "").strip()
    if configured:
        resolved = shutil.which(configured)
        if resolved:
            return resolved
    return shutil.which(DEFAULT_QGIS_PROCESS_BIN)


_SAID: set = set()


def _can_work(here: bool) -> bool:
    """Whether QGIS can work for this agent, where ``here`` says that this process has it.

    It works in a container (stage 370) from this process's own image, or from the one that is named for it,
    and this process or the code execution service has to be able to start one. In local mode it is a child of
    this process, unless an image is named."""
    if not contained():
        return here
    if not (here or image_named()):
        return False
    why = admin_containers.why_not("qgis")
    if why and why not in _SAID:
        _SAID.add(why)
        logger.warning("QGIS is here, and its tools are off: %s", why)
    return not why


def qgis_process_available() -> bool:
    """Whether the ``qgis_process`` CLI (used by the processing/buffer tools) is usable."""
    forced = _qgis_force_override()
    if forced is not None:
        return forced
    return _can_work(qgis_process_bin() is not None)


_PYQGIS_PROBE_CACHE: Dict[str, bool] = {}


def qgis_python_candidates() -> List[str]:
    """Interpreters to probe for the PyQGIS bindings, in priority order.

    ``QGIS_PYTHON_BIN`` first (the image sets it to the distro python that ``python3-qgis``
    targets), then this interpreter, then the distro python — so a configured path that does
    not exist on this host (e.g. a dev machine's QGIS.app python leaking in through .env) does
    not disable PyQGIS when a working interpreter is available. Each candidate is only accepted
    if it can actually import ``qgis``.
    """
    candidates: List[str] = []
    configured = (os.getenv("QGIS_PYTHON_BIN") or "").strip()
    for candidate in (configured, sys.executable, "/usr/bin/python3"):
        if not candidate or candidate in candidates:
            continue
        if candidate == sys.executable or os.path.exists(candidate) or shutil.which(candidate):
            candidates.append(candidate)
    return candidates


def _pyqgis_here() -> bool:
    """Whether PyQGIS (render_map / layer_summary) is importable by the WORKER interpreter.

    The PyQGIS bindings live in the interpreter that runs ``qgis_pyqgis_worker.py`` —
    ``QGIS_PYTHON_BIN`` — which in the Docker image is the distro ``python3`` that
    ``apt install python3-qgis`` targets, NOT the app's interpreter. So we probe THAT
    interpreter for the ``qgis`` module (cached per interpreter), rather than the current one.
    """
    for python_bin in qgis_python_candidates():
        if python_bin in _PYQGIS_PROBE_CACHE:
            if _PYQGIS_PROBE_CACHE[python_bin]:
                return True
            continue
        ok = False
        try:
            if python_bin == sys.executable:
                ok = importlib.util.find_spec("qgis") is not None
            else:
                probe = fork_safe.run(
                    [python_bin, "-c", "import importlib.util as u, sys; sys.exit(0 if u.find_spec('qgis') else 1)"],
                    capture_output=True, timeout=15,
                )
                ok = probe.returncode == 0
        except Exception:
            ok = False
        _PYQGIS_PROBE_CACHE[python_bin] = ok
        if ok:
            return True
    return False


def pyqgis_available() -> bool:
    """Whether the tools that need PyQGIS (the map and the layer summary) are usable."""
    forced = _qgis_force_override()
    if forced is not None:
        return forced
    return _can_work(_pyqgis_here())


def qgis_python_bin() -> Optional[str]:
    """The first candidate interpreter that can import ``qgis``, or None.

    Mirrors :func:`_pyqgis_here` so DETECTION and EXECUTION always agree on the interpreter
    (a configured path that does not exist here must not be used to launch the worker).
    """
    for candidate in qgis_python_candidates():
        if candidate in _PYQGIS_PROBE_CACHE:
            if _PYQGIS_PROBE_CACHE[candidate]:
                return candidate
            continue
        if _pyqgis_here():              # populates the cache for the candidates in order
            for cached, ok in _PYQGIS_PROBE_CACHE.items():
                if ok:
                    return cached
        return None
    return None


def qgis_available() -> bool:
    """Whether ANY QGIS backend (CLI or PyQGIS) is usable.

    The agent image ships GDAL (for the geopandas-backed geo tools) but NOT QGIS, so this is
    typically False — callers then expose the geopandas tools (``render_map_image`` etc.) instead
    of QGIS tools that would only fail at call time. Forceable via ``AGENT_QGIS_ENABLED``.
    """
    return qgis_process_available() or pyqgis_available()


DEFAULT_PROCESSING_TIMEOUT_SEC = 300
DEFAULT_PYQGIS_TIMEOUT_SEC = 180
OUTPUT_PARAMETER_HINTS = {
    "DESTINATION",
    "OUTPUT",
    "OUTPUT_FILE",
    "OUTPUT_HTML_FILE",
    "OUTPUT_LAYER",
    "OUTPUT_TABLE",
}


def _json_payload(payload: Mapping[str, Any]) -> str:
    return json.dumps(payload, ensure_ascii=True, default=str)


def _parse_json_object(raw: str, *, field_name: str) -> Dict[str, Any]:
    try:
        parsed = json.loads(raw or "{}")
    except json.JSONDecodeError as exc:
        raise ValueError(f"{field_name} must be a JSON object string: {exc}") from exc
    if not isinstance(parsed, dict):
        raise ValueError(f"{field_name} must be a JSON object string.")
    return dict(parsed)


def _parse_json_array(raw: str, *, field_name: str) -> list[Any]:
    try:
        parsed = json.loads(raw or "[]")
    except json.JSONDecodeError as exc:
        raise ValueError(f"{field_name} must be a JSON array string: {exc}") from exc
    if not isinstance(parsed, list):
        raise ValueError(f"{field_name} must be a JSON array string.")
    return list(parsed)


# --- QGIS reads files, never the network (architecture stage 194) ---------------------------------
# On 2026-12-04 a turn with terrain switched off read 3DEP through `gdal:translate` on
# `/vsicurl/https://elevation.nationalmap.gov/...`: a fetch with no allowlist, no address check and
# no size cap, beside fetch_public_data, which has all three. QGIS then ran in the agent's own
# container. Now it has a container without a network (stage 370), where such an argument only fails.
# These checks are there for what they say: which tool fetches the data, so that it comes in by its
# file_id.
_NETWORK_VSI = re.compile(r"(?i)/vsi(?:curl|curl_streaming|s3|s3_streaming|gs|gs_streaming|az|"
                          r"az_streaming|adls|oss|oss_streaming|swift|swift_streaming|webhdfs|hdfs)"
                          r"(?![a-z])")
_URL = re.compile(r"(?i)(?<![a-z0-9+.-])(?!file:)[a-z][a-z0-9+.-]*://")
_CONNECTION = re.compile(r"(?i)^\s*(?:pg|postgresql|mysql|mssql|oci|odbc|mongodbv3|es|elasticsearch|"
                         r"wfs|wms|wcs|wmts|oapif|ogcapi|eeda|stacit|stacta|csw|ngw|carto|"
                         r"amigocloud|plscenes|daas|http|https|ftp)\s*:")
_NETWORK_PROVIDERS = {"postgres", "postgresql", "mssql", "oracle", "hana", "db2", "wms", "wfs",
                      "wcs", "oapif", "arcgisfeatureserver", "arcgismapserver", "mdal_network"}
_NETWORK_ALGORITHMS = ("download", "httprequest", "http_request")


class NetworkReference(ValueError):
    """A QGIS argument that would make QGIS or GDAL reach the network."""


def _network_kind(text: str) -> Optional[str]:
    if _NETWORK_VSI.search(text):
        return "a GDAL network filesystem"
    if _URL.search(text):
        return "a URL"
    if _CONNECTION.match(text):
        return "a database or web-service connection"
    return None


def refuse_network_refs(value: Any, where: str) -> None:
    """Raise ``NetworkReference`` when any string inside ``value`` reaches the network."""
    if isinstance(value, str):
        kind = _network_kind(value)
        if kind:
            raise NetworkReference(
                f"{where} reaches the network ({kind}: {value[:120]!r}), and QGIS has none here: it "
                "reads files only. "
                "Fetch the data with a tool made for it, then pass the file_id it returns: "
                "dem_for_region for USGS elevation, admin_boundary for boundaries, overpass_search "
                "for OpenStreetMap features, fetch_public_data for an approved https URL.")
    elif isinstance(value, Mapping):
        for key, item in value.items():
            refuse_network_refs(key, where)
            if str(key).lower() == "provider" and str(item).strip().lower() in _NETWORK_PROVIDERS:
                raise NetworkReference(f"{where} names the {item!r} provider, which reads from a "
                                       "server; QGIS reads files only here")
            refuse_network_refs(item, f"{where}.{key}")
    elif isinstance(value, (list, tuple)):
        for item in value:
            refuse_network_refs(item, where)


def check_basemap_url(url: Optional[str]) -> None:
    """The one thing that is fetched for QGIS is a basemap: tiles, from https on a public address only."""
    if not url:
        return
    from urllib.parse import urlsplit

    from agent_runtime.public_data_tools import Refused, resolve_public

    parts = urlsplit(str(url).strip())
    if parts.scheme != "https" or not parts.hostname or parts.username or parts.password \
            or not ("{z}" in url and "{x}" in url and ("{y}" in url or "{-y}" in url)):
        raise NetworkReference("basemap_url must be an https tile URL with a host name, such as "
                               f"{qgis_basemap.OSM_URL}")
    try:
        resolve_public(parts.hostname)
    except Refused as exc:
        raise NetworkReference(f"basemap_url is refused: {exc}") from None


def _bounded_timeout(value: Any, *, default: int, maximum: int = 1800) -> int:
    return _bounded_int(value, default=default, minimum=1, maximum=maximum)


def _bounded_int(value: Any, *, default: int, minimum: int, maximum: int) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        parsed = default
    return max(minimum, min(parsed, maximum))


def _looks_like_output_parameter(name: str) -> bool:
    upper = name.upper()
    return upper in OUTPUT_PARAMETER_HINTS or upper.startswith("OUTPUT_") or upper.endswith("_OUTPUT")


def _worker_python() -> str:
    """What runs the worker where it is a child of this process: in a container it is the image's own."""
    if contained():
        return ""
    # First candidate interpreter that can actually import qgis (config, this python, distro).
    return qgis_python_bin() or os.getenv("QGIS_PYTHON_BIN") or DEFAULT_QGIS_PYTHON_BIN


def _process(job: Job, steps: List[Dict[str, Any]], timeout: float) -> Dict[str, Any]:
    """The worker's answer to one or more ``qgis_process`` calls: what each printed, until one failed."""
    # Resolved (config first, PATH fallback) so a dev .env path that does not exist here
    # cannot break execution while detection reports QGIS available.
    program = DEFAULT_QGIS_PROCESS_BIN if contained() else \
        qgis_process_bin() or os.getenv("QGIS_PROCESS_BIN") or DEFAULT_QGIS_PROCESS_BIN
    answer = job.run("process", {"program": program, "steps": steps}, timeout, sys.executable)
    done = answer.get("steps") or []
    if done and done[-1].get("timed_out"):
        return {**late(timeout), "steps": done}
    return answer


def _step(name: str, algorithm: str, inputs: Mapping[str, Any], **settings: Any) -> Dict[str, Any]:
    return {"name": name, "args": ["run", algorithm], "given": {**settings, "inputs": dict(inputs)}}


_LONGEST = 2000


def _said(job: Job, answer: Mapping[str, Any]) -> Dict[str, Any]:
    """What the last step printed, for the model: its results on success, and else what is wrong."""
    done = (answer.get("steps") or [{}])[-1]
    try:
        printed = json.loads(done.get("stdout") or "{}")
    except ValueError:
        printed = {}
    lines = [line for line in str(job.told(done.get("stderr") or "")).splitlines() if line.strip()]
    complaint = "\n".join(dict.fromkeys(lines))[-_LONGEST:]
    log = printed.get("log")
    log = "\n".join(str(job.told(line)) for lines in log.values() for line in lines) if isinstance(log, dict) else ""
    if answer.get("ok"):
        said = {"results": {name: _shortened(job.told(value)) for name, value in (printed.get("results") or {}).items()},
                "log": log[-_LONGEST:], "warnings": complaint}
        return {key: value for key, value in said.items() if value}
    said = {key: job.told(answer[key]) for key in ("error", "timed_out", "returncode") if answer.get(key)}
    if "error" not in said:
        killed = code_execution._diagnose_abnormal_exit(done.get("returncode"), complaint, None)
        said = {"error": killed or complaint or "QGIS failed and did not say why.", "returncode": done.get("returncode"),
                **({"log": log[-_LONGEST:]} if log else {})}
    return said


def _shortened(value: Any) -> Any:
    if isinstance(value, list) and len(value) > MAX_FILES:
        return [*value[:MAX_FILES], f"and {len(value) - MAX_FILES} more"]
    return value


def _kept(job: Job, content_key: Optional[str] = None) -> Dict[str, Any]:
    """The files that QGIS made, by the names that the prompt tells the model to look for."""
    records = job.keep(content_key)
    kept: Dict[str, Any] = {}
    if len(records) == 1:
        kept = {"output_path": records[0]["file_id"], "managed_output": records[0]}
    elif records:
        kept = {"outputs": records}
    if job.pointers:
        kept["note"] = (f"{', '.join(job.pointers)} was not kept: it only points to the inputs of this call, so no later "
                        "step could open it. Write the raster itself, for instance with gdal:merge.")
    return kept


#: Types whose description says how a value is written. Of the others, a model needs no telling.
_PLAIN_TYPES = {"band", "boolean", "distance", "enum", "number", "string", "raster", "source", "vector", "layer", "multilayer",
                "mesh", "file", "sink", "vectorDestination", "rasterDestination", "fileDestination", "folderDestination"}


def _parameter_help(about: Mapping[str, Any]) -> Dict[str, Any]:
    raw, kind = about.get("raw_definition") or {}, about.get("type") or {}
    accepts = [line for line in kind.get("acceptable_values") or [] if not str(line).startswith(("field:", "expression:"))]
    least, most = (bound if isinstance(bound, (int, float)) and abs(bound) < 1e300 else None for bound in (raw.get("min"), raw.get("max")))
    told = {"description": about.get("description"), "type": kind.get("id"), "optional": about.get("optional") or None,
            "output": about.get("is_destination") or None, "default": about.get("default_value"),
            "options": about.get("available_options") or None, "several": raw.get("allow_multiple") or None,
            "min": least, "max": most,
            "of": raw.get("parent_layer") or raw.get("parent") or None,
            "accepts": accepts if accepts and kind.get("id") not in _PLAIN_TYPES else None}
    return {key: value for key, value in told.items() if value is not None}


def qgis_processing_help_tool(algorithm: str, timeout_sec: int = 60) -> str:
    """What a Processing algorithm does, and what its parameters are."""
    algorithm = str(algorithm or "").strip()
    if not algorithm:
        raise ValueError("algorithm is required, for example 'native:buffer'.")
    with Job() as job:
        answer = _process(job, [{"name": "help", "args": ["help", algorithm]}], _bounded_timeout(timeout_sec, default=60, maximum=300))
        try:
            about = json.loads(answer["steps"][0]["stdout"]) if answer.get("ok") else None
        except (KeyError, IndexError, ValueError):
            about = None
        if not isinstance(about, dict):
            return _json_payload({"ok": False, "algorithm": algorithm, **_said(job, {**answer, "ok": False})})
    details = about.get("algorithm_details") or {}
    return _json_payload({
        "ok": True, "algorithm": algorithm, "name": details.get("name"),
        **{key: details[key] for key in ("short_description", "deprecated", "has_known_issues") if details.get(key)},
        "parameters": {name: _parameter_help(one) for name, one in (about.get("parameters") or {}).items()},
        "outputs": {name: one.get("description") for name, one in (about.get("outputs") or {}).items()}})


#: Of a run and not of its algorithm: qgis_process takes them beside the parameters.
_OF_THE_RUN = ("ellipsoid", "distance_units", "area_units", "project_path")


def qgis_processing_run_tool(
    algorithm: str,
    parameters_json: str,
    timeout_sec: int = DEFAULT_PROCESSING_TIMEOUT_SEC,
) -> str:
    """Run one QGIS Processing algorithm on copies of the files that its parameters name."""
    algorithm = str(algorithm or "").strip()
    if not algorithm:
        raise ValueError("algorithm is required, for example 'native:buffer'.")

    parameters = _parse_json_object(parameters_json, field_name="parameters_json")
    if any(word in algorithm.lower() for word in _NETWORK_ALGORITHMS):
        raise NetworkReference(f"{algorithm} downloads from the network, which QGIS does not do "
                               "here; fetch_public_data downloads an approved https URL")
    refuse_network_refs(parameters, "parameters_json")
    timeout = _bounded_timeout(timeout_sec, default=DEFAULT_PROCESSING_TIMEOUT_SEC)
    with Job() as job:
        placed = {str(name): job.place_output(value) if _looks_like_output_parameter(str(name)) else job.place(value)
                  for name, value in parameters.items()}
        settings = {name.lower(): placed.pop(name) for name in list(placed) if name.lower() in _OF_THE_RUN}
        answer = _process(job, [_step("run", algorithm, placed, **settings)], timeout)
        kept = _kept(job) if answer.get("ok") else {}
        return _json_payload({"ok": bool(answer.get("ok")), "algorithm": algorithm, **_said(job, answer), **kept})


def _known_crs(named: str, which: str) -> Any:
    """QGIS takes a CRS that it does not know for none at all, and answers "ok" with a buffer in degrees."""
    from pyproj import CRS
    from pyproj.exceptions import CRSError

    try:
        return CRS.from_user_input(named)
    except CRSError:
        raise ValueError(f"{which} {named!r} is not a coordinate system that is known here. Name one such as EPSG:26916, "
                         "or leave it out.") from None


def _metric_crs(named: str, layer: str) -> str:
    """The projection that ``layer`` is buffered in: a named one in metres, or else the one that the other tools
    measure it in, which is its own where that is in metres, and its UTM zone where it is not.

    Until stage 370 it was the zone of Illinois wherever the data lay, and "ok" each time: 500 m were 445 m in
    San Francisco and 238 m in Honolulu."""
    from agent_runtime.analysis_overlay_tools import _DISTORTED_METRE_EPSG, _as_metric, _is_metre_based
    from agent_runtime.langchain_geo_tools import read_vector

    if named:
        crs = _known_crs(named, "projected_crs")
        if crs.is_geographic or not _is_metre_based(crs) or crs.to_epsg() in _DISTORTED_METRE_EPSG:
            raise ValueError(f"projected_crs {named} does not measure true metres. Leave it out: the layer's own UTM zone "
                             "is used then.")
        return named
    path, _, sublayer = layer.partition("|layername=")
    data = read_vector(path, sublayer.partition("|")[0] or None)
    if data.crs is None:
        raise ValueError("The layer names no coordinate system, so its distances mean nothing yet. Give it one with "
                         "qgis_processing_run: native:assignprojection, with INPUT, CRS (EPSG:4326 for longitude and "
                         "latitude) and OUTPUT.")
    return str(_as_metric(data)[1])


def qgis_metric_buffer_tool(
    input_layer: str,
    distance_meters: float,
    output_filename: str = "buffer.geojson",
    projected_crs: str = "",
    target_crs: str = "EPSG:4326",
    dissolve: bool = False,
    segments: int = 12,
    timeout_sec: int = DEFAULT_PROCESSING_TIMEOUT_SEC,
) -> str:
    """Create a metric buffer by reprojecting before running QGIS native:buffer."""
    refuse_network_refs([input_layer, projected_crs, target_crs, output_filename], "the buffer's arguments")
    layer = str(input_layer or "").strip()
    if not layer:
        raise ValueError("input_layer is required.")

    try:
        distance = float(distance_meters)
    except (TypeError, ValueError) as exc:
        raise ValueError("distance_meters must be a number.") from exc
    if distance <= 0:
        raise ValueError("distance_meters must be greater than zero.")

    timeout = _bounded_timeout(timeout_sec, default=DEFAULT_PROCESSING_TIMEOUT_SEC)
    segment_count = _bounded_int(segments, default=12, minimum=1, maximum=96)
    target_crs = str(target_crs or "EPSG:4326").strip()
    _known_crs(target_crs, "target_crs")
    with Job() as job:
        source = job.place(layer)
        if contained() and str(job.folder) not in source:      # the agent reads it too, for its projection
            raise ValueError(f"unknown file_id or path: {layer}")
        projected_crs = _metric_crs(str(projected_crs or "").strip(), source)
        projected, buffered = (str(job.folder / "tmp" / name) for name in ("projected.gpkg", "buffered.gpkg"))
        answer = _process(job, [
            _step("reproject_input", "native:reprojectlayer",
                  {"INPUT": source, "TARGET_CRS": projected_crs, "OUTPUT": projected}),
            _step("buffer_projected", "native:buffer",
                  {"INPUT": projected, "DISTANCE": distance, "SEGMENTS": segment_count, "DISSOLVE": bool(dissolve),
                   "OUTPUT": buffered}),
            _step("reproject_output", "native:reprojectlayer",
                  {"INPUT": buffered, "TARGET_CRS": target_crs, "OUTPUT": Path(output_filename or "buffer.geojson").name}),
        ], timeout)
        payload = {"ok": bool(answer.get("ok")), "input_layer": job.told(source), "distance_meters": distance,
                   "projected_crs": projected_crs, "target_crs": target_crs}
        if not answer.get("ok"):
            failed = (answer.get("steps") or [{}])[-1].get("name")
            return _json_payload({**payload, **({"failed_step": failed} if failed else {}), **_said(job, answer)})

        # What this buffer IS: the CONTENT of its input, the distance and the two projections.
        # Recorded on the output so that the layer drawn from it (add_map_layer, which reads it
        # back through file_content_key) is the same layer however often the step is repeated.
        # The output name and the input's file_id stay out. On 2026-10-01 a re-grounding pass
        # buffered a second, byte-identical copy of the same boundary under a new file_id.
        # Never at the buffer's expense: without a key the output is still identified by its bytes.
        key: Optional[str] = None
        try:
            from agent_runtime.langchain_geo_tools import source_content_key
            from agent_runtime.map_layers import content_key

            key = content_key("qgis_buffer", f"{distance:g}m",
                              input=source_content_key(job.told(source), source),
                              distance_m=round(distance, 3),
                              projected_crs=projected_crs.upper(),
                              target_crs=target_crs.upper(),
                              dissolve=bool(dissolve), segments=segment_count)
        except Exception:  # noqa: BLE001
            key = None
        kept = _kept(job, key)
        if "managed_output" not in kept:
            payload.update(ok=False, error="QGIS ran and wrote no buffer.")
        return _json_payload({**payload, **kept})


def pyqgis_layer_summary_tool(
    layer_path: str,
    provider: str = "ogr",
    layer_name: Optional[str] = None,
    sample_limit: int = 5,
    timeout_sec: int = DEFAULT_PYQGIS_TIMEOUT_SEC,
) -> str:
    """Inspect one vector or raster layer with a standalone headless PyQGIS process."""
    path = str(layer_path or "").strip()
    if not path:
        raise ValueError("layer_path is required.")
    refuse_network_refs({"layer_path": path, "provider": str(provider or "ogr"),
                         "layer_name": layer_name}, "the layer")
    with Job() as job:
        return _json_payload(job.told(job.run("layer_summary", {
            "layer_path": job.place(path),
            "provider": str(provider or "ogr"),
            "layer_name": layer_name,
            "sample_limit": _bounded_int(sample_limit, default=5, minimum=0, maximum=50),
        }, _bounded_timeout(timeout_sec, default=DEFAULT_PYQGIS_TIMEOUT_SEC), _worker_python())))


def _placed_layer(job: Job, item: Any) -> Any:
    if isinstance(item, str):
        return {"path": job.place(item), "provider": "ogr"}
    if isinstance(item, dict):
        return {key: job.place(value) if key in ("path", "layer_path", "INPUT", "input") else value for key, value in item.items()}
    return item


def pyqgis_render_map_tool(
    layers_json: str,
    output_filename: str = "map.png",
    width: int = 1200,
    height: int = 800,
    extent_json: Optional[str] = None,
    basemap: str = "none",
    basemap_url: Optional[str] = None,
    crs: Optional[str] = None,
    timeout_sec: int = DEFAULT_PYQGIS_TIMEOUT_SEC,
) -> str:
    """Render vector/raster layers to a PNG with a standalone headless PyQGIS process."""
    raw_layers = _parse_json_array(layers_json, field_name="layers_json")
    refuse_network_refs(raw_layers, "layers_json")
    refuse_network_refs([output_filename, extent_json, crs], "the map's arguments")
    check_basemap_url(basemap_url)
    if not raw_layers:
        raise ValueError("layers_json must contain at least one layer object.")
    until = time.monotonic() + _bounded_timeout(timeout_sec, default=DEFAULT_PYQGIS_TIMEOUT_SEC)
    with Job() as job:
        spec: Dict[str, Any] = {
            "layers": [_placed_layer(job, item) for item in raw_layers],
            "output_filename": Path(output_filename or "map.png").name,
            "width": _bounded_int(width, default=1200, minimum=1, maximum=8000),
            "height": _bounded_int(height, default=800, minimum=1, maximum=8000),
            "extent_json": extent_json,
            "crs": crs,
        }

        def worker(operation: str) -> Dict[str, Any]:
            return job.run(operation, spec, max(1.0, until - time.monotonic()), _worker_python())

        without = ""
        if str(basemap or "").strip().lower() not in ("", "none", "false", "off", "0"):
            # Over web tiles a map is in their projection, unless the caller names another.
            spec["crs"] = crs or "EPSG:3857"
            frame = worker("map_frame")
            if not frame.get("ok"):
                return _json_payload(job.told(frame))
            try:
                spec["basemap"] = qgis_basemap.fetch(basemap_url or qgis_basemap.OSM_URL, frame["extent_3857"], spec["width"],
                                                     job.mkdir(job.folder / "tiles"))
            except ValueError as exc:
                without = f"The map has no basemap: {exc}"
        result = worker("render_map")
        kept = _kept(job) if result.get("ok") else {}
        missing = (spec.get("basemap") or {}).get("missing")
        if missing:
            without = f"{missing} of the basemap's tiles did not come, so it has holes."
        return _json_payload({**job.told(result), **kept, **({"note": without} if without else {})})


__all__ = [
    "pyqgis_layer_summary_tool",
    "pyqgis_render_map_tool",
    "qgis_metric_buffer_tool",
    "qgis_processing_help_tool",
    "qgis_processing_run_tool",
]
