"""What runs where QGIS is: one operation, from a spec to a result, both files in the call's folder.

``rag_pipeline/qgis_job.py`` starts it, in a container of its own (stage 370) or, in local mode, as a child
of the agent. The container is sent this text, so nothing of ours may be imported here.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import time
import traceback
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Tuple


# --- qgis_process --------------------------------------------------------------------------------

#: How a script asks for an output that is not kept. What QGIS makes so ends with it.
_TEMPORARY = re.compile(r"(?i)\s*(?:temporary_outputs?|memory:(.*))\s*")


def _qgis_process(program: str, args: List[str], given: Optional[Mapping[str, Any]], deadline: float) -> Dict[str, Any]:
    """One ``qgis_process``. What it is given goes in as JSON: as ``KEY=value`` a list of layers is refused."""
    try:
        ran = subprocess.run([program, "--json", *args, *(["-"] if given is not None else [])],
                             **({"input": json.dumps(given)} if given is not None else {"stdin": subprocess.DEVNULL}),
                             text=True, capture_output=True, timeout=max(1.0, deadline - time.monotonic()))
    except subprocess.TimeoutExpired:
        return {"returncode": None, "timed_out": True, "stdout": "", "stderr": ""}
    except OSError as exc:
        return {"returncode": 127, "stdout": "", "stderr": f"{program} could not be started: {exc}"}
    return {"returncode": ran.returncode, "stdout": ran.stdout, "stderr": ran.stderr[-20000:]}


def _named(program: str, algorithm: str, inputs: Dict[str, Any], deadline: float) -> Dict[str, Any]:
    """``inputs`` with a file name for each temporary output, so that what the algorithm made is still there."""
    temporary = {name: match for name, value in inputs.items()
                 if isinstance(value, str) and (match := _TEMPORARY.fullmatch(value))}
    if not temporary:
        return inputs
    try:
        about = json.loads(_qgis_process(program, ["help", algorithm], None, deadline)["stdout"])
        parameters, provider = about["parameters"], about["provider_details"]
    except (ValueError, KeyError):
        return inputs                                    # the run itself says what is wrong
    names = {}
    for name, match in temporary.items():
        about = parameters.get(name) or {}
        kind = (about.get("type") or {}).get("id")
        if kind in ("sink", "vectorDestination"):
            ending = f".{provider['default_vector_file_extension']}"
        elif kind == "rasterDestination":
            ending = f".{provider['default_raster_file_extension']}"
        elif kind == "fileDestination":
            ending = "".join(re.findall(r"\*(\.\w+)", (about.get("raw_definition") or {}).get("file_filter") or "")[:1])
        elif kind == "folderDestination":
            ending = ""
        else:
            continue
        stem = algorithm.rpartition(":")[2] + ("" if name == "OUTPUT" else f"_{name.lower()}")
        names[name] = (re.sub(r"\W+", "_", match.group(1) or "").strip("_") or stem) + ending
    return {**inputs, **names}


def _process(spec: Mapping[str, Any]) -> Dict[str, Any]:
    """The spec's steps one after the other, until one of them fails."""
    deadline = time.monotonic() + float(spec["timeout_sec"])
    program, done = str(spec["program"]), []
    for step in spec["steps"]:
        given = step.get("given")
        if given is not None:
            given = {**given, "inputs": _named(program, step["args"][-1], given["inputs"], deadline)}
        done.append({"name": step["name"], **_qgis_process(program, list(step["args"]), given, deadline)})
        if done[-1]["returncode"] != 0:
            break
    return {"ok": done[-1]["returncode"] == 0, "steps": done}


# --- PyQGIS --------------------------------------------------------------------------------------

def _write_result(spec: Mapping[str, Any], payload: Mapping[str, Any]) -> None:
    result_path = Path(str(spec["result_path"]))
    result_path.write_text(json.dumps(payload, ensure_ascii=True, indent=2, default=str), encoding="utf-8")


def _extent_payload(extent: Any) -> Dict[str, float]:
    return {
        "xmin": float(extent.xMinimum()),
        "ymin": float(extent.yMinimum()),
        "xmax": float(extent.xMaximum()),
        "ymax": float(extent.yMaximum()),
    }


def _init_qgis():
    from qgis.core import QgsApplication

    prefix = os.getenv("QGIS_PREFIX_PATH")
    if prefix:
        QgsApplication.setPrefixPath(prefix, True)
    qgs = QgsApplication([], False)
    qgs.initQgis()
    return qgs


def _load_layer(path: str, name: Optional[str], provider: str):
    from qgis.core import QgsRasterLayer, QgsVectorLayer

    layer_name = name or Path(path).stem or "layer"
    provider_name = (provider or "ogr").strip().lower()
    if provider_name in {"gdal", "raster"}:
        return QgsRasterLayer(path, layer_name, "gdal")
    return QgsVectorLayer(path, layer_name, provider or "ogr")


def _load_tiles(basemap: Mapping[str, Any]):
    """The tiles of one zoom level, which lie in the call's folder: QGIS fetches nothing."""
    from qgis.core import QgsRasterLayer

    zoom = int(basemap["zoom"])
    return QgsRasterLayer(f"type=xyz&url={basemap['url']}&zmin={zoom}&zmax={zoom}", str(basemap["name"]), "wms")


def _geometry_type_name(layer: Any) -> Optional[str]:
    try:
        from qgis.core import QgsWkbTypes

        return QgsWkbTypes.displayString(layer.wkbType())
    except Exception:
        return None


def _style_vector_layer(layer: Any) -> None:
    try:
        from qgis.core import QgsFillSymbol, QgsLineSymbol, QgsMarkerSymbol, QgsSingleSymbolRenderer, QgsWkbTypes
    except Exception:
        return

    geometry_type = QgsWkbTypes.geometryType(layer.wkbType())
    layer_name = (layer.name() or "").lower()
    if geometry_type == QgsWkbTypes.PointGeometry:
        symbol = QgsMarkerSymbol.createSimple(
            {
                "name": "circle",
                "color": "215,25,28,255",
                "outline_color": "255,255,255,255",
                "outline_width": "0.7",
                "size": "4.0",
            }
        )
    elif geometry_type == QgsWkbTypes.LineGeometry:
        symbol = QgsLineSymbol.createSimple(
            {
                "line_color": "37,99,235,255",
                "line_width": "0.8",
            }
        )
    elif geometry_type == QgsWkbTypes.PolygonGeometry:
        if "buffer" in layer_name:
            symbol = QgsFillSymbol.createSimple(
                {
                    "color": "251,191,36,90",
                    "outline_color": "217,119,6,230",
                    "outline_width": "0.8",
                }
            )
        else:
            symbol = QgsFillSymbol.createSimple(
                {
                    "color": "59,130,246,35",
                    "outline_color": "37,99,235,220",
                    "outline_width": "0.7",
                }
            )
    else:
        return
    layer.setRenderer(QgsSingleSymbolRenderer(symbol))


def _layer_summary(spec: Mapping[str, Any]) -> Dict[str, Any]:
    layer = _load_layer(
        str(spec.get("layer_path") or ""),
        spec.get("layer_name"),
        str(spec.get("provider") or "ogr"),
    )
    if not layer.isValid():
        return {
            "ok": False,
            "error": "Layer is not valid.",
            "layer_path": spec.get("layer_path"),
            "provider": spec.get("provider"),
        }

    payload: Dict[str, Any] = {
        "ok": True,
        "layer_path": spec.get("layer_path"),
        "name": layer.name(),
        "crs": layer.crs().authid() if layer.crs().isValid() else "",
        "extent": _extent_payload(layer.extent()),
    }
    if hasattr(layer, "fields"):
        fields = layer.fields()
        payload["layer_type"] = "vector"
        payload["geometry_type"] = _geometry_type_name(layer)
        payload["feature_count"] = int(layer.featureCount())
        payload["fields"] = [
            {
                "name": field.name(),
                "type": field.typeName(),
            }
            for field in fields
        ]
        sample_limit = int(spec.get("sample_limit") or 0)
        samples = []
        for feature in layer.getFeatures():
            if len(samples) >= sample_limit:
                break
            shape = feature.geometry().asWkt(6) if feature.hasGeometry() else None
            samples.append(
                {
                    "id": int(feature.id()),
                    "attributes": dict(zip([field.name() for field in fields], feature.attributes())),
                    # Its beginning: a county's outline is tens of thousands of characters that no answer uses.
                    "geometry_wkt": f"{shape[:200]}..." if shape and len(shape) > 200 else shape,
                }
            )
        payload["sample_features"] = samples
    else:
        payload["layer_type"] = "raster"
        payload["width"] = int(layer.width())
        payload["height"] = int(layer.height())
        payload["band_count"] = int(layer.bandCount())
    return payload


def _parse_extent(raw: Optional[str]):
    if not raw:
        return None
    from qgis.core import QgsRectangle

    parsed = json.loads(raw)
    if isinstance(parsed, list) and len(parsed) == 4:
        return QgsRectangle(float(parsed[0]), float(parsed[1]), float(parsed[2]), float(parsed[3]))
    if isinstance(parsed, dict):
        return QgsRectangle(
            float(parsed["xmin"]),
            float(parsed["ymin"]),
            float(parsed["xmax"]),
            float(parsed["ymax"]),
        )
    raise ValueError("extent_json must be [xmin, ymin, xmax, ymax] or an object with xmin/ymin/xmax/ymax.")


def _transform_extent(extent: Any, source_crs: Any, target_crs: Any):
    if not source_crs or not source_crs.isValid() or not target_crs or not target_crs.isValid() or source_crs == target_crs:
        return extent
    from qgis.core import QgsCoordinateTransform, QgsProject

    transform = QgsCoordinateTransform(source_crs, target_crs, QgsProject.instance())
    return transform.transformBoundingBox(extent)


def _combine_extents(layers: Iterable[Any], target_crs: Optional[Any] = None):
    combined = None
    for layer in layers:
        extent = layer.extent()
        if target_crs is not None:
            extent = _transform_extent(extent, layer.crs(), target_crs)
        if combined is None:
            combined = extent
        else:
            combined.combineExtentWith(extent)
    return combined


def _expanded_extent(extent: Any, in_degrees: bool, factor: float = 0.20):
    if extent is None:
        return None
    width = extent.width()
    height = extent.height()
    least = 0.01 if in_degrees else 1000.0               # around a single point
    if width == 0:
        width = max(abs(extent.xMinimum()) * 0.0005, least)
    if height == 0:
        height = max(abs(extent.yMinimum()) * 0.0005, least)
    pad_x = width * factor
    pad_y = height * factor
    extent.setXMinimum(extent.xMinimum() - pad_x)
    extent.setXMaximum(extent.xMaximum() + pad_x)
    extent.setYMinimum(extent.yMinimum() - pad_y)
    extent.setYMaximum(extent.yMaximum() + pad_y)
    return extent


def _valid_layers(spec: Mapping[str, Any]) -> Tuple[List[Any], List[Dict[str, Any]]]:
    """The spec's layers that open, and what is wrong with each of the others."""
    from qgis.core import QgsProject

    data_layers = []
    invalid_layers = []
    for item in spec.get("layers") or []:
        if not isinstance(item, dict):
            invalid_layers.append({"layer": item, "error": "layer entry must be an object"})
            continue
        layer = _load_layer(
            str(item.get("path") or item.get("layer_path") or ""),
            item.get("name") or item.get("layer_name"),
            str(item.get("provider") or "ogr"),
        )
        if layer.isValid():
            if hasattr(layer, "wkbType"):
                _style_vector_layer(layer)
            QgsProject.instance().addMapLayer(layer, False)
            data_layers.append(layer)
        else:
            invalid_layers.append({"layer": item, "error": "layer is not valid"})
    return data_layers, invalid_layers


def _frame(spec: Mapping[str, Any], data_layers: List[Any]):
    """The map's settings but for its layers, its extent and its CRS: the same when the host asks which tiles
    it needs and when it is drawn."""
    from qgis.PyQt.QtCore import QSize
    from qgis.core import QgsCoordinateReferenceSystem, QgsMapSettings

    map_crs = QgsCoordinateReferenceSystem(str(spec.get("crs") or ""))
    if not map_crs.isValid():
        map_crs = data_layers[0].crs()
    settings = QgsMapSettings()
    settings.setOutputSize(QSize(int(spec.get("width") or 1200), int(spec.get("height") or 800)))
    if map_crs.isValid():
        settings.setDestinationCrs(map_crs)
    extent = _parse_extent(spec.get("extent_json")) or _combine_extents(data_layers, map_crs if map_crs.isValid() else None)
    extent = _expanded_extent(extent, map_crs.isGeographic())
    settings.setExtent(extent)
    return settings, extent, map_crs


def _map_frame(spec: Mapping[str, Any]) -> Dict[str, Any]:
    """What the picture will show, in the projection of web tiles, so that the host can fetch them."""
    from qgis.core import QgsCoordinateReferenceSystem

    data_layers, invalid_layers = _valid_layers(spec)
    if not data_layers:
        return {"ok": False, "error": "No valid layers to render.", "invalid_layers": invalid_layers}
    settings, _, map_crs = _frame(spec, data_layers)
    # The visible one: what was asked for, widened to the shape of the picture.
    shown = _transform_extent(settings.visibleExtent(), map_crs, QgsCoordinateReferenceSystem("EPSG:3857"))
    return {"ok": True, "extent_3857": _extent_payload(shown)}


def _write_credit(painter: Any, credit: str, width: int, height: int) -> None:
    """Whose tiles these are, in the lower right corner, as their licence asks."""
    from qgis.PyQt.QtCore import QRect, Qt
    from qgis.PyQt.QtGui import QColor, QFont

    font = QFont()
    font.setPixelSize(max(9, min(width, height) // 60))
    painter.setFont(font)
    metrics = painter.fontMetrics()
    box = QRect(0, 0, metrics.horizontalAdvance(credit) + 8, metrics.height() + 4)
    box.moveBottomRight(QRect(0, 0, width, height).bottomRight())
    painter.fillRect(box, QColor(255, 255, 255, 200))
    painter.setPen(QColor(60, 60, 60))
    painter.drawText(box, int(Qt.AlignCenter), credit)


def _render_map(spec: Mapping[str, Any]) -> Dict[str, Any]:
    from qgis.PyQt.QtCore import QSize
    from qgis.PyQt.QtGui import QColor, QImage, QPainter
    from qgis.core import QgsMapRendererCustomPainterJob, QgsProject

    output_path = Path(str(spec["out_dir"])) / Path(str(spec.get("output_filename") or "map.png")).name
    data_layers, invalid_layers = _valid_layers(spec)
    if not data_layers:
        return {"ok": False, "error": "No valid layers to render.", "invalid_layers": invalid_layers}

    basemap_layer = None
    basemap = spec.get("basemap") or {}
    if basemap:
        candidate = _load_tiles(basemap)
        if candidate.isValid():
            QgsProject.instance().addMapLayer(candidate, False)
            basemap_layer = candidate
        else:
            invalid_layers.append({"layer": {"basemap": basemap["name"]}, "error": "basemap layer is not valid"})

    # QgsMapSettings expects the top-most layer first. Treat layers_json order as
    # bottom-to-top for callers, and always keep the basemap at the bottom.
    render_layers = list(reversed(data_layers)) + ([basemap_layer] if basemap_layer else [])
    settings, extent, map_crs = _frame(spec, data_layers)
    settings.setLayers(render_layers)
    settings.setBackgroundColor(QColor("white"))
    width, height = settings.outputSize().width(), settings.outputSize().height()

    image = QImage(QSize(width, height), QImage.Format_ARGB32_Premultiplied)
    image.fill(QColor("white"))
    painter = QPainter(image)
    job = QgsMapRendererCustomPainterJob(settings, painter)
    job.start()
    job.waitForFinished()
    if basemap_layer and basemap.get("credit"):
        _write_credit(painter, str(basemap["credit"]), width, height)
    painter.end()
    if not image.save(str(output_path)):
        raise ValueError(f"{output_path.name} is not an image that can be written here: give it a name that ends in .png")

    return {
        "ok": output_path.exists(),
        "output_path": str(output_path),
        "width": width,
        "height": height,
        "extent": _extent_payload(extent),
        "crs": map_crs.authid() if map_crs.isValid() else "",
        "layer_count": len(render_layers),
        "data_layer_count": len(data_layers),
        "basemap": basemap_layer.name() if basemap_layer else None,
        "invalid_layers": invalid_layers,
    }


PYQGIS = {"layer_summary": _layer_summary, "map_frame": _map_frame, "render_map": _render_map}


def main(argv: list[str]) -> int:
    if len(argv) != 3:
        print("Usage: qgis_pyqgis_worker.py <process|layer_summary|map_frame|render_map> <spec.json>", file=sys.stderr)
        return 2

    operation = argv[1]
    spec_path = Path(argv[2])
    spec = json.loads(spec_path.read_text(encoding="utf-8"))
    if sys.platform.startswith("linux") and not os.getenv("XDG_RUNTIME_DIR"):
        os.environ["XDG_RUNTIME_DIR"] = tempfile.mkdtemp(prefix="runtime_")     # without one, Qt complains at each start
    qgs = None
    try:
        if operation == "process":
            payload = _process(spec)
        elif operation in PYQGIS:
            qgs = _init_qgis()
            payload = PYQGIS[operation](spec)
        else:
            payload = {"ok": False, "error": f"Unsupported operation: {operation}"}
        _write_result(spec, payload)
        return 0 if payload.get("ok") else 1
    except Exception as exc:
        _write_result(
            spec,
            {
                "ok": False,
                "error": str(exc),
                "exception_type": type(exc).__name__,
                "traceback": traceback.format_exc(),
            },
        )
        return 1
    finally:
        if qgs is not None:
            qgs.exitQgis()


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
