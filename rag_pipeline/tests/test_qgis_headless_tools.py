"""The QGIS tools (``rag_pipeline/qgis_headless_tools.py``): what they ask of QGIS, what they answer, and when they
are offered. A stand-in takes QGIS's place (``qgis_stand_in.py``). What QGIS is given to work in is in
``test_sandbox_qgis.py``."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from agent_runtime import admin_containers, file_store
from rag_pipeline import qgis_headless_tools, qgis_job
from rag_pipeline.qgis_headless_tools import (
    pyqgis_render_map_tool,
    pyqgis_layer_summary_tool,
    qgis_metric_buffer_tool,
    qgis_processing_help_tool,
    qgis_processing_run_tool,
)
from rag_pipeline.tests.qgis_stand_in import PNG, Failed, Qgis

HELP = Path(__file__).resolve().parent / "data" / "qgis_help"


@pytest.fixture(autouse=True)
def store(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENT_FILE_STORAGE_ROOT", str(tmp_path / "store"))
    # A developer .env may set AGENT_PUBLIC_BASE_URL (loaded via load_dotenv on import) —
    # these tests assert the host-relative download_url form.
    monkeypatch.delenv("AGENT_PUBLIC_BASE_URL", raising=False)
    monkeypatch.setattr(qgis_headless_tools, "_SAID", set())
    return tmp_path / "store"


@pytest.fixture
def qgis(tmp_path, monkeypatch):
    return Qgis(monkeypatch, tmp_path)


def a_file(name="roads.geojson", body="{}"):
    return file_store.create_output_file(name, body)["file_id"]


def points(*at, crs="EPSG:4326", name="sites.geojson"):
    gpd = pytest.importorskip("geopandas")
    from shapely.geometry import Point

    return a_file(name, gpd.GeoDataFrame({"n": range(len(at))}, geometry=[Point(*xy) for xy in at], crs=crs).to_json())


def run(algorithm="native:buffer", **parameters):
    return json.loads(qgis_processing_run_tool(algorithm, json.dumps(parameters)))


# --- an algorithm ---------------------------------------------------------------------------------

def test_a_run_gets_its_parameters_as_they_are_and_its_output_is_a_stored_file(qgis, tmp_path):
    roads = a_file(body="the roads")
    said = run(INPUT=roads, DISTANCE=100, DISSOLVE=False, NOTE=None, OUTPUT="roads_buffer.geojson")

    (algorithm, inputs), = qgis.steps
    assert algorithm == "native:buffer" and Path(inputs.pop("INPUT")).name == "roads.geojson"
    # As JSON: written as KEY=value, a list of layers was refused and False was the word "False".
    assert inputs == {"DISTANCE": 100, "DISSOLVE": False, "NOTE": None, "OUTPUT": "roads_buffer.geojson"}
    kept = said["managed_output"]
    assert said["ok"] is True and said["output_path"] == said["results"]["OUTPUT"] == kept["file_id"] != roads
    assert kept["filename"] == "roads_buffer.geojson" and kept["download_url"] == f"/agent/files/{kept['file_id']}/download"
    assert file_store.resolve_file_id(kept["file_id"]).read_text() == "the roads"
    # Before stage 370 the model was sent the whole record, with the owner and the path on disk.
    assert set(kept) == {"file_id", "filename", "download_url", "size_bytes"} and str(tmp_path) not in json.dumps(said)


def test_the_next_step_reads_what_the_last_one_made_by_its_output_path(qgis):
    first = run(INPUT=a_file(body="the roads"), OUTPUT="one.gpkg")["output_path"]
    second = run(INPUT=f"{first}|layername=one", OUTPUT="two.gpkg")
    assert Path(qgis.steps[1][1]["INPUT"]).name == "one.gpkg|layername=one"
    assert second["managed_output"]["filename"] == "two.gpkg"


def test_several_layers_are_a_list(qgis):
    a, b = a_file("a.geojson", "a"), a_file("b.geojson", "b")
    qgis.algorithm = lambda name, inputs, out: {"IN": [Path(path).read_text() for path in inputs["LAYERS"]], "LAYERS": inputs["LAYERS"]}
    assert run("native:mergevectorlayers", LAYERS=[a, b])["results"] == {"IN": ["a", "b"], "LAYERS": [a, b]}


def test_what_belongs_to_the_run_goes_beside_its_parameters(qgis):
    run(INPUT=a_file(), ELLIPSOID="EPSG:7030", distance_units="meters", OUTPUT="x.gpkg")
    given = qgis.asked[0][1]["steps"][0]["given"]
    assert given["ellipsoid"] == "EPSG:7030" and given["distance_units"] == "meters" and set(given["inputs"]) == {"INPUT", "OUTPUT"}


def test_an_output_is_named_and_not_placed(qgis):
    """A code run writes into /work, and a model names a path there too."""
    for asked, name in (("/work/out/a.gpkg", "a.gpkg"), ("../../b.gpkg", "b.gpkg"), ("made/c.gpkg", "c.gpkg")):
        assert run(INPUT=a_file(), OUTPUT=asked)["managed_output"]["filename"] == name


def test_a_failure_says_what_qgis_said_once(qgis):
    def fails(name, inputs, out):
        (out / "half.gpkg").write_bytes(b"half")
        raise Failed(f"There were errors:\n\nCould not load source layer for INPUT: {inputs['INPUT']}\n"
                     f"There were errors:\nCould not load source layer for INPUT: {inputs['INPUT']}")

    qgis.algorithm = fails
    said = run(INPUT="roads.shp", OUTPUT="x.gpkg")
    assert said == {"ok": False, "algorithm": "native:buffer", "returncode": 1,
                    "error": "There were errors:\nCould not load source layer for INPUT: roads.shp"}


def test_what_qgis_says_beside_its_results(qgis, monkeypatch):
    printed = {"results": {"MEAN": 4.5, "MANY": list(range(50))}, "log": {"info": ["Read 3 features", "Wrote 1"]}}
    monkeypatch.setattr(qgis, "_process", lambda spec, out: {"ok": True, "steps": [
        {"name": "run", "returncode": 0, "stdout": json.dumps(printed), "stderr": "a warning\n\na warning\n"}]})
    said = run("qgis:basicstatisticsforfields")
    assert said["results"] == {"MEAN": 4.5, "MANY": [*range(20), "and 30 more"]}
    assert said["log"] == "Read 3 features\nWrote 1" and said["warnings"] == "a warning"
    printed["log"] = {"info": [f"feature {n} has no geometry" for n in range(9999)]}
    assert len(run()["log"]) == 2000 and run()["log"].endswith("feature 9998 has no geometry")
    assert "output_path" not in said, "there is no file to name"


@pytest.mark.parametrize("step, says", [
    ({"returncode": None, "timed_out": True}, "still at work after 300 s"),
    ({"returncode": -9, "stderr": ""}, "memory limit"), ({"returncode": 1, "stderr": ""}, "did not say why")])
def test_a_run_that_was_ended_says_so(qgis, monkeypatch, step, says):
    monkeypatch.setattr(qgis, "_process", lambda spec, out: {"ok": False, "steps": [{"name": "run", "stdout": "", **step}]})
    said = run(INPUT=a_file(), OUTPUT="x.gpkg")
    assert said["ok"] is False and says in said["error"] and said.get("timed_out") == step.get("timed_out")


def test_several_outputs_are_listed_and_one_that_only_points_is_not_kept(qgis):
    def split(name, inputs, out):
        for made in ("a.gpkg", "b.gpkg", "all.vrt"):
            (out / made).write_text(made)
        return {"OUTPUT": str(out)}

    qgis.algorithm = split
    said = run("native:splitvectorlayer", INPUT=a_file(), OUTPUT="parts")
    assert [one["filename"] for one in said["outputs"]] == ["a.gpkg", "b.gpkg"] and "output_path" not in said
    assert "all.vrt was not kept" in said["note"] and "gdal:merge" in said["note"]


def test_the_help_of_an_algorithm_is_what_a_caller_needs(qgis, monkeypatch):
    """As QGIS 3.40 prints it: 11,487 characters for the buffer, and the model was sent them twice."""
    def helped(name):
        monkeypatch.setattr(qgis, "_process", lambda spec, out: {"ok": True, "steps": [
            {"name": "help", "returncode": 0, "stdout": (HELP / f"{name}.json").read_text(encoding="utf-8"), "stderr": ""}]})
        return qgis_processing_help_tool(f" native:{name} ")

    text = helped("buffer")
    said = json.loads(text)
    assert qgis.asked[0][1]["steps"] == [{"name": "help", "args": ["help", "native:buffer"]}]
    assert len(text) < 1200 and said["name"] == "Buffer" and said["outputs"] == {"OUTPUT": "Buffered"}
    assert set(said["parameters"]) == {"DISSOLVE", "DISTANCE", "END_CAP_STYLE", "INPUT", "JOIN_STYLE", "MITER_LIMIT", "OUTPUT",
                                       "SEGMENTS", "SEPARATE_DISJOINT"}
    assert said["parameters"]["SEGMENTS"] == {"description": "Segments", "type": "number", "default": 5, "min": 1}
    assert said["parameters"]["DISTANCE"] == {"description": "Distance", "type": "distance", "default": 10, "of": "INPUT"}
    assert said["parameters"]["OUTPUT"] == {"description": "Buffered", "type": "sink", "output": True}
    zones = json.loads(helped("zonalstatisticsfb"))["parameters"]
    assert zones["STATISTICS"]["several"] is True and zones["STATISTICS"]["options"]["2"] == "Mean"
    assert zones["RASTER_BAND"]["of"] == "INPUT_RASTER"


def test_the_help_of_an_algorithm_that_is_not_there(qgis):
    def unknown(name, inputs, out):
        raise Failed(f"Algorithm {name} not found!")

    qgis.algorithm = unknown
    assert json.loads(qgis_processing_help_tool("native:bufer")) == {
        "ok": False, "algorithm": "native:bufer", "error": "Algorithm native:bufer not found!", "returncode": 1}


# --- a layer, a map -------------------------------------------------------------------------------

def test_a_layers_summary_names_the_file_as_the_caller_did(qgis, tmp_path):
    roads = a_file()
    said = json.loads(pyqgis_layer_summary_tool(roads, layer_name="r", sample_limit=99))
    (operation, spec, _), = qgis.asked
    assert operation == "layer_summary" and Path(spec["layer_path"]).name == "roads.geojson"
    assert (spec["provider"], spec["layer_name"], spec["sample_limit"]) == ("ogr", "r", 50)
    assert said == {"ok": True, "layer_path": roads, "name": "layer"}


def test_a_map_is_a_stored_file(qgis, tmp_path):
    roads, sites = a_file(), a_file("sites.geojson")
    said = json.loads(pyqgis_render_map_tool(json.dumps([roads, {"path": sites, "provider": "ogr", "name": "Sites"}]),
                                             output_filename="somewhere/roads.png", width=99999, height=0))
    (operation, spec, _), = qgis.asked                                # no basemap: QGIS is started once
    assert operation == "render_map" and (spec["width"], spec["height"], spec["crs"]) == (8000, 1, None)
    assert [Path(layer["path"]).name for layer in spec["layers"]] == ["roads.geojson", "sites.geojson"]
    assert spec["layers"][1]["name"] == "Sites" and "basemap" not in spec
    assert said["ok"] is True and said["layer_count"] == 2 and said["output_path"] == said["managed_output"]["file_id"]
    assert said["managed_output"]["filename"] == "roads.png", "the file's name, and not its id"
    assert file_store.resolve_file_id(said["output_path"]).read_bytes() == PNG and str(tmp_path) not in json.dumps(said)


def test_the_basemap_is_fetched_for_what_the_map_shows(qgis, monkeypatch):
    asked = []

    def fetched(url, extent, width, folder):
        assert folder.is_dir()
        asked.append((url, extent, width))
        return {"url": folder.as_uri() + "/{z}/{x}/{y}.png", "zoom": 3, "missing": 2, "name": "OpenStreetMap", "credit": "©"}

    monkeypatch.setattr(qgis_headless_tools.qgis_basemap, "fetch", fetched)
    said = json.loads(pyqgis_render_map_tool(json.dumps([a_file()]), width=400, basemap="osm"))
    assert [operation for operation, *_ in qgis.asked] == ["map_frame", "render_map"]
    assert asked == [(qgis_headless_tools.qgis_basemap.OSM_URL, {"xmin": 0, "ymin": 0, "xmax": 1000, "ymax": 1000}, 400)]
    drawn = qgis.asked[1][1]
    assert drawn["crs"] == "EPSG:3857" and drawn["basemap"]["zoom"] == 3 and drawn["basemap"]["url"].startswith("file:///")
    assert drawn["timeout_sec"] < qgis.asked[0][1]["timeout_sec"] <= 180, "one time limit for both"
    assert said["ok"] is True and "2 of the basemap's tiles did not come" in said["note"]
    json.loads(pyqgis_render_map_tool(json.dumps([a_file()]), basemap="osm", crs="EPSG:26916"))
    assert qgis.asked[-1][1]["crs"] == "EPSG:26916"


def test_a_map_without_its_basemap_is_still_a_map(qgis, monkeypatch):
    def none(*a):
        raise ValueError("no tile could be fetched: the server did not answer")

    monkeypatch.setattr(qgis_headless_tools.qgis_basemap, "fetch", none)
    said = json.loads(pyqgis_render_map_tool(json.dumps([a_file()]), basemap="osm"))
    assert said["ok"] is True and said["output_path"] and "The map has no basemap: no tile could be fetched" in said["note"]
    qgis.worker["map_frame"] = lambda spec, out: {"ok": False, "error": "No valid layers to render."}
    assert json.loads(pyqgis_render_map_tool(json.dumps(["x.shp"]), basemap="osm")) == {"ok": False, "error": "No valid layers to render."}
    assert qgis.asked[-1][0] == "map_frame", "nothing is drawn where there is nothing to draw"


# --- a buffer in metres ---------------------------------------------------------------------------

def test_a_metric_buffer_is_made_in_a_projection_in_metres(qgis):
    sites = points((-88.2, 40.1))
    said = json.loads(qgis_metric_buffer_tool(sites, distance_meters=500, output_filename="sites_buffer.geojson"))
    assert len(qgis.asked) == 1, "its three steps are one start of QGIS"
    (first, inputs), (second, buffered), (third, back) = qgis.steps
    assert [first, second, third] == ["native:reprojectlayer", "native:buffer", "native:reprojectlayer"]
    assert Path(inputs["INPUT"]).name == "sites.geojson" and inputs["TARGET_CRS"] == "EPSG:32616"
    assert buffered["INPUT"] == inputs["OUTPUT"] and (buffered["DISTANCE"], buffered["SEGMENTS"], buffered["DISSOLVE"]) == (500, 12, False)
    assert back == {"INPUT": buffered["OUTPUT"], "TARGET_CRS": "EPSG:4326", "OUTPUT": "sites_buffer.geojson"}
    assert said["ok"] is True and said["input_layer"] == sites and said["projected_crs"] == "EPSG:32616"
    assert said["managed_output"]["filename"] == "sites_buffer.geojson" and said["output_path"] == said["managed_output"]["file_id"]


@pytest.mark.parametrize("at, crs, zone", [
    ((-122.45, 37.76), "EPSG:4326", "EPSG:32610"), ((36.82, -1.29), "EPSG:4326", "EPSG:32737"),
    ((-157.86, 21.3), "EPSG:4326", "EPSG:32604"),
    ((447000, 4428000), "EPSG:26916", "EPSG:26916"),                  # already in metres: its own
    ((-9817000, 4866000), "EPSG:3857", "EPSG:32616")])                # in metres that are not metres
def test_the_projection_is_the_layers_own_zone(qgis, at, crs, zone):
    """It was the zone of Illinois wherever the data lay, and 500 m were 445 m in San Francisco."""
    pytest.importorskip("geopandas")
    said = json.loads(qgis_metric_buffer_tool(points(at, crs=crs, name="sites.gpkg") if crs == "EPSG:4326" else in_crs(at, crs), 500))
    assert said["projected_crs"] == zone == qgis.steps[0][1]["TARGET_CRS"]


def in_crs(at, crs):
    """GeoJSON is always read as longitude and latitude, so other coordinates go in a GeoPackage."""
    import geopandas as gpd
    from shapely.geometry import Point

    path = file_store.storage_root().parent / "sites.gpkg"
    gpd.GeoDataFrame({"n": [1]}, geometry=[Point(*at)], crs=crs).to_file(path)
    return file_store.create_output_file_from_path(path)["file_id"]


@pytest.mark.parametrize("named, says", [
    ("EPSG:nothing", "not a coordinate system that is known"), ("EPSG:4326", "does not measure true metres"),
    ("EPSG:3857", "does not measure true metres"), ("EPSG:2272", "does not measure true metres")])   # degrees, web tiles, feet
def test_a_named_projection_has_to_measure_metres(qgis, named, says):
    """QGIS took "EPSG:nothing" for none at all, and answered "ok" with a buffer of 500 degrees."""
    with pytest.raises(ValueError, match=says):
        qgis_metric_buffer_tool(points((-88.2, 40.1)), 500, projected_crs=named)
    assert qgis.asked == []


def test_a_named_projection_is_used(qgis):
    said = json.loads(qgis_metric_buffer_tool(a_file(body="not read then"), 500, projected_crs="EPSG:26916"))
    assert said["projected_crs"] == "EPSG:26916" == qgis.steps[0][1]["TARGET_CRS"]
    with pytest.raises(ValueError, match="target_crs 'EPSG:nothing' is not a coordinate system"):
        qgis_metric_buffer_tool(a_file(), 500, projected_crs="EPSG:26916", target_crs="EPSG:nothing")


def test_a_layer_that_is_no_stored_file_is_not_looked_at(qgis, tmp_path, monkeypatch):
    """The agent reads the layer too, to find its projection, and a path would be one of the agent's own disk."""
    layer = tmp_path / "sites.geojson"
    layer.write_bytes(file_store.resolve_file_id(points((-88.2, 40.1))).read_bytes())
    for name in (str(layer), f"{layer}|layername=sites", "nowhere.geojson", "file_000000000000"):
        with pytest.raises(ValueError, match="unknown file_id or path"):
            qgis_metric_buffer_tool(name, 500)
    assert qgis.asked == []
    monkeypatch.setenv("AGENT_MODE", "local")                    # one's own machine, and one's own QGIS on it
    assert json.loads(qgis_metric_buffer_tool(str(layer), 500))["projected_crs"] == "EPSG:32616"


def test_a_layer_without_a_projection_is_told_how_to_get_one(qgis, tmp_path):
    gpd = pytest.importorskip("geopandas")
    from shapely.geometry import Point

    path = tmp_path / "bare.gpkg"
    gpd.GeoDataFrame({"n": [1]}, geometry=[Point(-88.2, 40.1)]).to_file(path)
    with pytest.raises(ValueError, match="native:assignprojection"):
        qgis_metric_buffer_tool(file_store.create_output_file_from_path(path)["file_id"], 500)


def test_a_buffer_that_failed_names_its_step(qgis):
    def fails(name, inputs, out):
        if name == "native:buffer":
            raise Failed("not enough memory")
        return {"OUTPUT": inputs["OUTPUT"]}

    qgis.algorithm = fails
    said = json.loads(qgis_metric_buffer_tool(points((-88.2, 40.1)), 500))
    assert said["ok"] is False and said["failed_step"] == "buffer_projected" and said["error"] == "not enough memory"
    qgis.algorithm = lambda name, inputs, out: {"OUTPUT": inputs["OUTPUT"]}        # and one that wrote nothing
    said = json.loads(qgis_metric_buffer_tool(points((-88.2, 40.1)), 500))
    assert said["ok"] is False and said["error"] == "QGIS ran and wrote no buffer."


# --- availability probes + tool gating -------------------------------------

def test_qgis_probes_force_override(monkeypatch):
    from rag_pipeline.qgis_headless_tools import (
        qgis_available, qgis_process_available, pyqgis_available,
    )
    monkeypatch.setenv("AGENT_QGIS_ENABLED", "0")
    assert qgis_process_available() is False and pyqgis_available() is False
    assert qgis_available() is False
    monkeypatch.setenv("AGENT_QGIS_ENABLED", "1")
    assert qgis_process_available() is True and pyqgis_available() is True
    assert qgis_available() is True


@pytest.fixture
def at_home(monkeypatch):
    """Local mode, where QGIS is the developer's own and a child of the agent."""
    monkeypatch.setenv("AGENT_MODE", "local")
    for name in ("AGENT_QGIS_ENABLED", "AGENT_QGIS_IMAGE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(qgis_headless_tools, "_PYQGIS_PROBE_CACHE", {})


@pytest.fixture
def deployed(monkeypatch):
    """A deployment, where QGIS works in a container (stage 370). ``why`` is why none can be started."""
    for name in ("AGENT_MODE", "AGENT_QGIS_ENABLED", "AGENT_QGIS_IMAGE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(qgis_headless_tools, "_PYQGIS_PROBE_CACHE", {})
    said = {"why": ""}
    monkeypatch.setattr(admin_containers, "why_not", lambda kind: said["why"] if kind == "qgis" else "")
    return said


def with_qgis(monkeypatch, here):
    monkeypatch.setattr(qgis_headless_tools.shutil, "which", lambda name: "/usr/bin/qgis_process" if here and name == "qgis_process" else None)
    monkeypatch.setattr(qgis_headless_tools, "_pyqgis_here", lambda: here)


def test_the_tools_are_offered_where_qgis_can_be_put_in_a_container(deployed, monkeypatch, caplog):
    q = qgis_headless_tools
    with_qgis(monkeypatch, True)                                   # the agent's own image has QGIS
    assert q.qgis_process_available() and q.pyqgis_available()
    deployed["why"] = "Docker is not available where the agent runs."
    assert not q.qgis_process_available() and not q.pyqgis_available() and not q.qgis_available()
    assert [r.message for r in caplog.records if "its tools are off" in r.message] == [
        "QGIS is here, and its tools are off: Docker is not available where the agent runs."], "said once, and not each turn"
    deployed["why"] = ""
    with_qgis(monkeypatch, False)
    assert not q.qgis_available(), "nothing here says that the image has QGIS"
    monkeypatch.setenv("AGENT_QGIS_IMAGE", "qgis:1")               # an image that is named for it does
    assert q.qgis_process_available() and q.pyqgis_available()
    monkeypatch.setenv("AGENT_QGIS_ENABLED", "0")
    assert not q.qgis_available()


def test_a_developers_own_qgis_needs_no_container(at_home, monkeypatch):
    q = qgis_headless_tools
    monkeypatch.setattr(admin_containers, "why_not", lambda kind: "Docker is not available where the agent runs.")
    with_qgis(monkeypatch, True)
    assert q.qgis_process_available() and q.pyqgis_available() and not qgis_job.contained()
    with_qgis(monkeypatch, False)
    assert not q.qgis_available()
    monkeypatch.setenv("AGENT_QGIS_IMAGE", "qgis:1")               # asked for: then it is a container here too
    assert qgis_job.contained() and not q.qgis_available()


def test_qgis_cli_probe_uses_path(at_home, monkeypatch):
    """A configured binary that does not resolve falls back to the plain name on PATH; QGIS is
    reported unavailable only when nothing resolves at all (host-independent via which stub)."""
    from rag_pipeline import qgis_headless_tools as q
    monkeypatch.setenv("QGIS_PROCESS_BIN", "qgis_process_definitely_absent_zzz")
    monkeypatch.setattr(q.shutil, "which", lambda p: None)
    assert q.qgis_process_available() is False        # nothing on PATH either
    monkeypatch.setattr(q.shutil, "which",
                        lambda p: "/usr/bin/qgis_process" if p == "qgis_process" else None)
    assert q.qgis_process_available() is True         # falls back to the PATH binary


def test_qgis_tools_gated_out_when_unavailable(monkeypatch):
    """When neither backend is present, the QGIS tool set is empty so the agent falls
    back to the geopandas geo tools (render_map_image) instead of failing on QGIS."""
    import agent_runtime.langchain_granular_tools as g
    # patch the probes as bound in the granular-tools module (where make_* reads them)
    monkeypatch.setattr(g, "qgis_process_available", lambda: False)
    monkeypatch.setattr(g, "pyqgis_available", lambda: False)
    assert g.make_langchain_qgis_tools() == []


def test_qgis_tools_split_by_backend(monkeypatch):
    """CLI-only deployment exposes processing tools but NOT the PyQGIS render/summary tools
    (the exact 'can't plot' case); PyQGIS-only exposes only render/summary."""
    import agent_runtime.langchain_granular_tools as g
    monkeypatch.delenv("AGENT_QGIS_ENABLED", raising=False)

    monkeypatch.setattr(g, "qgis_process_available", lambda: True)
    monkeypatch.setattr(g, "pyqgis_available", lambda: False)
    names = {t.name for t in g.make_langchain_qgis_tools()}
    assert names == {"qgis_processing_help", "qgis_processing_run", "qgis_metric_buffer"}
    assert "qgis_map_image" not in names  # plotting needs PyQGIS, which is absent

    monkeypatch.setattr(g, "qgis_process_available", lambda: False)
    monkeypatch.setattr(g, "pyqgis_available", lambda: True)
    names = {t.name for t in g.make_langchain_qgis_tools()}
    assert names == {"pyqgis_layer_summary", "qgis_map_image"}


def test_pyqgis_available_probes_worker_python(at_home, monkeypatch):
    """A worker interpreter that cannot import qgis means no PyQGIS, unless overridden.

    The candidate list is pinned, not just ``QGIS_PYTHON_BIN``. ``qgis_python_candidates`` falls
    back to this interpreter and then /usr/bin/python3 on purpose, and in the agent image that
    distro python HAS the bindings, so a nonexistent ``QGIS_PYTHON_BIN`` alone left PyQGIS
    available there. The test passed only on machines without QGIS.
    """
    monkeypatch.setattr(qgis_headless_tools, "qgis_python_candidates",
                        lambda: ["/nonexistent/python_zzz"])            # cannot import qgis
    assert qgis_headless_tools.pyqgis_available() is False
    monkeypatch.setenv("AGENT_QGIS_ENABLED", "1")                      # override wins
    assert qgis_headless_tools.pyqgis_available() is True
    monkeypatch.setenv("AGENT_QGIS_ENABLED", "0")
    assert qgis_headless_tools.pyqgis_available() is False


# --- detection robustness: a dev .env path must not disable QGIS in the container -----

def test_qgis_process_bin_falls_back_to_path_when_configured_path_is_absent(at_home, monkeypatch):
    """The live deployment bug: .env set QGIS_PROCESS_BIN to a macOS /Applications path, which
    doesn't exist in the Linux container, so detection returned False even though
    /usr/bin/qgis_process was on PATH."""
    import rag_pipeline.qgis_headless_tools as q
    monkeypatch.setenv("QGIS_PROCESS_BIN", "/Applications/QGIS-LTR.app/Contents/MacOS/bin/qgis_process")
    monkeypatch.setattr(q.shutil, "which",
                        lambda p: "/usr/bin/qgis_process" if p == "qgis_process" else None)
    assert q.qgis_process_bin() == "/usr/bin/qgis_process"     # fell back to PATH
    assert q.qgis_process_available() is True

    # genuinely absent -> still False (no false positive)
    monkeypatch.setattr(q.shutil, "which", lambda p: None)
    assert q.qgis_process_bin() is None
    assert q.qgis_process_available() is False


def test_configured_qgis_process_bin_is_preferred_when_it_resolves(monkeypatch):
    import rag_pipeline.qgis_headless_tools as q
    monkeypatch.delenv("AGENT_QGIS_ENABLED", raising=False)
    monkeypatch.setenv("QGIS_PROCESS_BIN", "/opt/qgis/bin/qgis_process")
    monkeypatch.setattr(q.shutil, "which", lambda p: p if p.startswith("/opt/qgis") else "/usr/bin/qgis_process")
    assert q.qgis_process_bin() == "/opt/qgis/bin/qgis_process"


def test_pyqgis_candidates_skip_nonexistent_configured_interpreter(monkeypatch):
    import sys
    import rag_pipeline.qgis_headless_tools as q
    monkeypatch.setenv("QGIS_PYTHON_BIN", "/Applications/QGIS-LTR.app/Contents/MacOS/bin/python3")
    monkeypatch.setattr(q.os.path, "exists", lambda p: p == "/usr/bin/python3")
    monkeypatch.setattr(q.shutil, "which", lambda p: None)
    cands = q.qgis_python_candidates()
    assert "/Applications/QGIS-LTR.app/Contents/MacOS/bin/python3" not in cands  # absent -> skipped
    assert sys.executable in cands and "/usr/bin/python3" in cands               # workable ones kept


def test_pyqgis_available_accepts_a_working_fallback_interpreter(at_home, monkeypatch):
    import rag_pipeline.qgis_headless_tools as q
    monkeypatch.setattr(q, "qgis_python_candidates", lambda: ["/nope/python3", "/usr/bin/python3"])

    class _Probe:
        def __init__(self, rc): self.returncode = rc

    def fake_run(argv, **kwargs):
        return _Probe(0 if argv[0] == "/usr/bin/python3" else 1)
    monkeypatch.setattr(q.fork_safe, "run", fake_run)
    assert q.pyqgis_available() is True          # first candidate fails, second imports qgis
    assert q.qgis_python_bin() == "/usr/bin/python3"     # execution picks the working interpreter


def test_execution_uses_the_resolved_binary_not_the_raw_env(at_home, qgis, monkeypatch):
    """The deployed failure: detection fell back to the PATH binary and reported QGIS available,
    but the buffer tool still launched the configured (nonexistent) macOS path and failed with
    'qgis_process not found'. Detection and execution must agree."""
    import rag_pipeline.qgis_headless_tools as q
    monkeypatch.setenv("QGIS_PROCESS_BIN", "/Applications/QGIS-LTR.app/Contents/MacOS/bin/qgis_process")
    monkeypatch.setattr(q.shutil, "which",
                        lambda p: "/usr/bin/qgis_process" if p == "qgis_process" else None)
    assert q.qgis_process_available() is True
    run(INPUT=a_file(), OUTPUT="x.gpkg")
    # the executed command must be the RESOLVED binary, never the unusable configured path
    assert qgis.asked[-1][1]["program"] == "/usr/bin/qgis_process"
    monkeypatch.setenv("AGENT_MODE", "dev")
    run(INPUT=a_file(), OUTPUT="x.gpkg")
    assert qgis.asked[-1][1]["program"] == "qgis_process", "in a container it is the image's own"
