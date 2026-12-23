"""QGIS reads files, never the network (stage 194).

On 2026-12-04, on the prototype server, a turn with terrain switched off read USGS 3DEP through
``qgis_processing_run`` with ``gdal:translate`` on
``/vsicurl/https://elevation.nationalmap.gov/...``. GDAL in the agent's own container will open
any URL it is given, including the services beside the agent and the cloud metadata address, with
none of fetch_public_data's allowlist, address check or size cap. Since stage 370 QGIS works in a
container without a network (``test_sandbox_qgis.py``), so such an argument could only fail. It is
refused before anything is started all the same, because the refusal names the tools that fetch."""
from __future__ import annotations

import json

import pytest

from rag_pipeline import qgis_headless_tools as q
from rag_pipeline.tests.qgis_stand_in import Qgis

DEM = ("/vsicurl/https://elevation.nationalmap.gov/arcgis/rest/services/3DEPElevation/ImageServer/"
       "exportImage?bbox=-88.3,40.0,-88.1,40.2&format=tiff")


@pytest.fixture(autouse=True)
def nothing_runs(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENT_FILE_STORAGE_ROOT", str(tmp_path / "store"))
    monkeypatch.delenv("AGENT_PUBLIC_BASE_URL", raising=False)
    return Qgis(monkeypatch, tmp_path).asked


@pytest.mark.parametrize("value", [
    DEM,
    "/vsizip//vsicurl/https://example.org/x.zip/roads.shp",
    "/vsis3/bucket/key.tif",
    "https://example.org/roads.geojson",
    "http://169.254.169.254/latest/meta-data/",
    "postgres://dbname=gis host=agent-db",
    "PG:dbname=gis host=agent-db",
    "WFS:https://example.org/wfs",
    "ftp://example.org/x.tif",
])
def test_the_run_that_fetched_3dep_and_its_relatives_are_refused(value, nothing_runs):
    with pytest.raises(q.NetworkReference) as err:
        q.qgis_processing_run_tool("gdal:translate", json.dumps({"INPUT": value, "OUTPUT": "dem.tif"}))
    assert "dem_for_region" in str(err.value) and "fetch_public_data" in str(err.value)
    assert nothing_runs == [], "refused before qgis_process starts"


def test_a_network_reference_hidden_in_a_nested_or_extra_argument_is_refused():
    for params in ({"INPUT": "a.tif", "EXTRA": f"-co X=1 {DEM}"},
                   {"LAYERS": ["a.geojson", "https://example.org/b.geojson"]},
                   {"INPUT": "a.tif", "OUTPUT": "/vsis3/bucket/out.tif"}):
        with pytest.raises(q.NetworkReference):
            q.qgis_processing_run_tool("gdal:warpreproject", json.dumps(params))


def test_a_downloading_algorithm_is_refused():
    with pytest.raises(q.NetworkReference):
        q.qgis_processing_run_tool("native:filedownloader",
                                   json.dumps({"URL": "x", "OUTPUT": "x.tif"}))


def test_files_still_run(nothing_runs):
    got = json.loads(q.qgis_processing_run_tool(
        "native:buffer", json.dumps({"INPUT": "/data/roads.geojson", "DISTANCE": 100,
                                     "OUTPUT": "roads_buffer.geojson",
                                     "EXPRESSION": "\"name\" = 'Main St'"})))
    assert got["ok"] is True and len(nothing_runs) == 1
    assert q._network_kind("file:///data/points.csv?delimiter=,") is None
    assert q._network_kind("/vsizip//work/upload.zip/roads.shp") is None


def test_the_render_and_summary_tools_refuse_network_layers(nothing_runs):
    with pytest.raises(q.NetworkReference):
        q.pyqgis_render_map_tool(json.dumps([{"path": DEM, "provider": "gdal"}]))
    with pytest.raises(q.NetworkReference):
        q.pyqgis_render_map_tool(json.dumps([{"path": "dbname='gis' table=roads",
                                              "provider": "postgres"}]))
    with pytest.raises(q.NetworkReference):
        q.pyqgis_layer_summary_tool("https://example.org/roads.geojson")
    with pytest.raises(q.NetworkReference):
        q.pyqgis_layer_summary_tool("roads", provider="wfs")
    with pytest.raises(q.NetworkReference):
        q.qgis_metric_buffer_tool(DEM, 100)
    assert nothing_runs == []


def test_a_basemap_must_be_https_on_a_public_address(monkeypatch):
    import agent_runtime.public_data_tools as pdt

    seen = []

    def resolve(host, resolver=None):
        seen.append(host)
        if host == "tile.openstreetmap.org":
            return ["151.101.2.217"]
        raise pdt.Refused(f"{host} resolves to a non-public address, so it is not fetched")

    monkeypatch.setattr(pdt, "resolve_public", resolve)
    q.check_basemap_url(None)
    q.check_basemap_url("https://tile.openstreetmap.org/{z}/{x}/{y}.png")
    with pytest.raises(q.NetworkReference):
        q.check_basemap_url("http://tile.openstreetmap.org/{z}/{x}/{y}.png")
    with pytest.raises(q.NetworkReference, match="non-public"):
        q.check_basemap_url("https://agent-db.internal/{z}/{x}/{y}.png")
    assert seen == ["tile.openstreetmap.org", "agent-db.internal"]
    q.check_basemap_url("https://tile.openstreetmap.org/{z}/{x}/{-y}.png")
    # Without a place for each number, one address would be asked for every tile.
    for url in ("https://tile.openstreetmap.org/", "https://tile.openstreetmap.org/{x}/{y}.png",
                "https://tile.openstreetmap.org/{z}/{x}.png", "https://user:pw@tile.openstreetmap.org/{z}/{x}/{y}.png"):
        with pytest.raises(q.NetworkReference, match="must be an https tile URL"):
            q.check_basemap_url(url)
    with pytest.raises(q.NetworkReference):
        q.pyqgis_render_map_tool('["a.geojson"]', basemap="osm", basemap_url="https://agent-db.internal/{z}/{x}/{y}.png")
