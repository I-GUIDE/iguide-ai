"""What QGIS is given to work in, and what comes out of it (architecture stage 370, ``rag_pipeline/qgis_job.py``).

Some of its algorithms run Python or make web requests, and its expressions read the environment. So a call gets
a folder with copies of the files that it names, in a container that has this folder and no network. Under test:
that container, or in local mode the child and its settings; which files go in, and as copies; what is kept of
what QGIS leaves; and that the folder goes, however the call ends."""
from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import time
import zipfile
from contextlib import contextmanager
from pathlib import Path

import pytest

from agent_runtime import admin_containers as ac
from agent_runtime import code_execution as ce
from agent_runtime import file_store, gdal_formats, identity
from rag_pipeline import qgis_job
from rag_pipeline.qgis_headless_tools import qgis_processing_run_tool
from rag_pipeline.qgis_job import Job
from rag_pipeline.tests.qgis_stand_in import Failed, Qgis, program


@pytest.fixture(autouse=True)
def store(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENT_FILE_STORAGE_ROOT", str(tmp_path / "store"))
    monkeypatch.setenv(ce.WORK_ROOT_ENV, str(tmp_path / "work"))
    for name in ("AGENT_PUBLIC_BASE_URL", "AGENT_MODE", "AGENT_QGIS_IMAGE", ce.SERVICE_ENV):
        monkeypatch.delenv(name, raising=False)
    return tmp_path / "store"


@pytest.fixture
def qgis(tmp_path, monkeypatch):
    return Qgis(monkeypatch, tmp_path)


@contextmanager
def caller(user, session):
    who = identity.set_user(identity.User(id=user, role=4) if user else None)
    where = file_store.set_session(session)
    try:
        yield
    finally:
        file_store.reset_session(where)
        identity.reset_user(who)


def a_file(name="roads.geojson", body="the roads"):
    return file_store.create_output_file(name, body)["file_id"]


def body_of(file_id):
    return file_store.resolve_file_id(file_id).read_text()


def run(**parameters):
    return json.loads(qgis_processing_run_tool("native:buffer", json.dumps(parameters)))


# --- where it works -------------------------------------------------------------------------------

def test_its_container_has_the_calls_folder_and_nothing_of_the_agents(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENT_QGIS_IMAGE", "qgis:1")
    monkeypatch.setenv("LUMEN_API_KEY", "sk-not-for-qgis")
    asked = {}
    monkeypatch.setattr(ac, "run", lambda kind, timeout, **given: asked.update(kind=kind, timeout=timeout, **given) or (0, "", ""))
    with Job() as job:
        job.run("process", {"program": "qgis_process", "steps": []}, 60, "")
        assert asked == {"kind": "qgis", "timeout": 60 + qgis_job._START_S, "job": job.folder, "operation": "process"}
        argv = ac.argv("qgis", "n", job=job.folder, operation="process")
    after = argv.index("--entrypoint")
    assert [there for flag, there in zip(argv, argv[1:]) if flag in ("-v", "--mount")] == [f"{job.folder}:{job.folder}:rw"]
    assert [there.partition("=")[0] for flag, there in zip(argv, argv[1:]) if flag in ("-e", "--env")] == ["HOME", "TMPDIR", "QT_QPA_PLATFORM"]
    assert "--env-file" not in argv and argv[argv.index("--network") + 1] == "none" and "sk-not" not in " ".join(argv[:after])
    # What runs there is sent along, so the image needs nothing but QGIS.
    assert argv[after + 1:] == ["/usr/bin/python3", "qgis:1", "-c", ac.QGIS_WORKER.read_text(encoding="utf-8"), "process",
                                f"{job.folder}/spec.json"]


@pytest.mark.parametrize("mode, image, contained", [
    ("", "", True), ("dev", "", True), ("token", "", True), ("demo", "", True), ("dev", "local", True),
    ("local", "", False), ("local", "local", False), ("local", "qgis:1", True)])
def test_only_a_developers_own_qgis_is_a_child_of_the_agent(monkeypatch, mode, image, contained):
    monkeypatch.setenv("AGENT_MODE", mode)
    monkeypatch.setenv("AGENT_QGIS_IMAGE", image)
    assert qgis_job.contained() is contained


@pytest.fixture
def at_home(tmp_path, monkeypatch):
    """Local mode, with a stand-in for the program: the worker is the real one, and a child of this process."""
    monkeypatch.setenv("AGENT_MODE", "local")
    monkeypatch.setenv("QGIS_PROCESS_BIN", str(program(tmp_path)))


def test_a_child_is_given_what_qgis_reads_and_no_setting_of_the_agents(at_home, monkeypatch):
    for name in ("LUMEN_API_KEY", "AGENT_CHAT_API_KEY", "OPENSEARCH_PASSWORD", "HTTPS_PROXY", "CLAUDE_CODE_OAUTH_TOKEN"):
        monkeypatch.setenv(name, "not for QGIS")
    monkeypatch.setenv("GDAL_DATA", "/somewhere")
    monkeypatch.setenv("QGIS_PREFIX_PATH", "/usr")
    seen = set(run(INPUT=a_file(), OUTPUT="x.gpkg")["results"]["ENVIRONMENT"])
    assert {"PATH", "GDAL_DATA", "QGIS_PREFIX_PATH", "QT_QPA_PLATFORM", "TMPDIR"} <= seen
    assert not {name for name in seen if name.startswith(("AGENT", "LUMEN", "OPENSEARCH", "CLAUDE", "HTTP"))}, seen
    assert set(gdal_formats.SETTINGS) <= set(os.environ) and not set(gdal_formats.SETTINGS) & seen, "what this process may open"
    # Python's own switches come along, for the developer whose QGIS needs them.
    assert not {name for name in seen if not qgis_job._QGIS_READS.fullmatch(name)
                and name not in ("TMPDIR", "TEMP", "TMP", "XDG_RUNTIME_DIR", "__CF_USER_TEXT_ENCODING")}, seen


def test_the_worker_names_a_temporary_output_so_that_it_is_kept(at_home):
    """QGIS puts one in a folder of its own and removes it when it ends, and the caller was told "ok"."""
    made = run(INPUT=a_file(), OUTPUT="TEMPORARY_OUTPUT", RASTER="memory:", REPORT="temporary_output", EXPRESSION="memory:x")
    assert [one["filename"] for one in made["outputs"]] == ["buffer.gpkg", "buffer_raster.tif", "buffer_report.html"]
    given = json.loads(body_of(made["outputs"][0]["file_id"]))["inputs"]
    assert given["EXPRESSION"] == "memory:x", "only what is an output"
    assert run(INPUT=a_file(), OUTPUT="memory:My roads")["managed_output"]["filename"] == "My_roads.gpkg"
    assert run(INPUT=a_file(), OUTPUT="named.shp.gpkg")["managed_output"]["filename"] == "named.shp.gpkg"


def steps_of(*algorithms, timeout=60):
    with Job() as job:
        answer = job.run("process", {"program": os.environ["QGIS_PROCESS_BIN"], "steps": [
            {"name": name, "args": ["run", name], "given": {"inputs": {}}} for name in algorithms]}, timeout, sys.executable)
        ran = job.folder / "ran"
        return answer, ran.read_text().split() if ran.exists() else []


def test_the_worker_stops_at_the_first_step_that_fails(at_home, tmp_path, monkeypatch):
    answer, ran = steps_of("test:one", "test:fails", "test:three")
    assert ran == ["test:one", "test:fails"] and answer["ok"] is False
    assert [(step["name"], step["returncode"]) for step in answer["steps"]] == [("test:one", 0), ("test:fails", 1)]
    assert answer["steps"][1]["stderr"].strip() == "it cannot be done"
    monkeypatch.setenv("QGIS_PROCESS_BIN", str(tmp_path / "nowhere"))
    assert "could not be started" in steps_of("test:one")[0]["steps"][0]["stderr"]


def test_the_time_limit_is_one_for_all_the_steps(at_home):
    began = time.monotonic()
    answer, ran = steps_of("test:one", "test:slow", "test:three", timeout=2)
    assert answer["ok"] is False and answer["steps"][-1]["timed_out"] is True and ran == ["test:one", "test:slow"]
    assert time.monotonic() - began < 30


@pytest.fixture
def strict():
    """An agent whose files are its own alone, unless it says otherwise."""
    was = os.umask(0o077)
    yield
    os.umask(was)


def test_the_folder_can_be_used_by_a_user_that_is_not_the_agents(strict, qgis):
    """An agent that is root runs QGIS as somebody else (``admin_containers._user``)."""
    with Job() as job:
        copy = Path(job.place(a_file()))
        job.place_output("sub/x.gpkg")
        job.run("process", {"program": "qgis_process", "steps": [
            {"name": "run", "args": ["run", "native:buffer"], "given": {"inputs": {"INPUT": str(copy), "OUTPUT": "sub/x.gpkg"}}}]}, 5, "")
        folders = [there for there in [job.folder, *job.folder.rglob("*")] if there.is_dir()]
        assert {there.name for there in folders} >= {job.folder.name, "in", "0", "out", "sub", "tmp"}
        assert all(there.stat().st_mode & 0o777 == 0o777 for there in folders)
        assert copy.stat().st_mode & 0o777 == 0o666 and (job.folder / "spec.json").stat().st_mode & 0o777 == 0o644


# --- the image ------------------------------------------------------------------------------------

@pytest.fixture
def in_a_container(monkeypatch):
    """This process runs in a container of Docker's, and Docker says which image that is."""
    asked = []

    def inspect(argv, **kw):
        asked.append(argv)
        return subprocess.CompletedProcess(argv, 0, "sha256:abc\n", "")

    monkeypatch.setattr(ac.socket, "gethostname", lambda: "0123456789ab")
    monkeypatch.setattr(ac.shutil, "which", lambda name: "/usr/bin/docker")
    monkeypatch.setattr(ac.fork_safe, "run", inspect)
    monkeypatch.setattr(ac, "_OWN", {})
    return asked


def test_the_image_is_the_agents_own_unless_another_is_named(in_a_container, monkeypatch):
    assert ac.image("qgis") == ac.image("qgis") == "sha256:abc" and ac.missing("qgis") == ""
    assert in_a_container == [["docker", "inspect", "--type", "container", "--format", "{{.Image}}", "0123456789ab"]], "asked once"
    assert ac.image("browser") == "", "of the others, none is in the agent's image"
    monkeypatch.setenv("AGENT_QGIS_IMAGE", "qgis:1")
    assert ac.image("qgis") == "qgis:1"


def test_a_name_that_is_not_a_containers_is_not_asked_about(in_a_container, monkeypatch):
    """Somebody may have called another container by this machine's name."""
    monkeypatch.setattr(ac.socket, "gethostname", lambda: "laptop")
    assert ac.image("qgis") == "" and in_a_container == []
    assert ac.missing("qgis") == "AGENT_QGIS_IMAGE names no image"


def test_a_docker_that_does_not_know_is_asked_again_later(in_a_container, monkeypatch):
    answers = [subprocess.CompletedProcess([], 1, "", "no such container"), subprocess.CompletedProcess([], 0, "sha256:abc\n", "")]
    monkeypatch.setattr(ac.fork_safe, "run", lambda argv, **kw: answers.pop(0))
    now = [1000.0]
    monkeypatch.setattr(ac.time, "monotonic", lambda: now[0])
    assert ac.image("qgis") == ac.image("qgis") == "" and len(answers) == 1, "not at every look"
    now[0] += 31
    assert ac.image("qgis") == "sha256:abc"


# --- what goes in ---------------------------------------------------------------------------------

def test_the_folder_holds_what_the_call_names_and_nothing_else(qgis):
    with caller("alice", "conv"):
        roads, other = a_file(), a_file("other.geojson", "not named")
        said = run(INPUT=roads, OUTLINE="other.geojson.bak", OUTPUT="x.gpkg")
    _, _, there = qgis.asked[0]
    assert {name: body for name, body in there.items() if name != "spec.json"} == {"in/0/roads.geojson": b"the roads"}
    assert said["ok"] and other not in there["spec.json"].decode()


def the_id(record):
    return record["file_id"]


def in_the_store(record):
    return str(file_store.resolve_file_id(record["file_id"]))


@pytest.mark.parametrize("named", [
    the_id, in_the_store, lambda r: r["relative_path"], lambda r: r["filename"],
    lambda r: f" {r['file_id']} ", lambda r: f"{r['file_id']}|layername=roads|subset=\"a\" = 1", lambda r: f"{r['filename']}|layerid=0",
    lambda r: f"NETCDF:{r['file_id']}:depth", lambda r: f"--layer {r['file_id']} --flat"])
def test_a_file_can_be_named_in_every_way_that_a_model_was_shown(named):
    with caller("alice", "conv"), Job() as job:
        record = file_store.create_output_file("roads.geojson", "the roads")
        text = named(record)
        placed = job.place(text)
        copy = str(job.folder / "in" / "0" / "roads.geojson")
        assert Path(copy).read_text() == "the roads" and placed.count(copy) == 1, placed
        rest = text.strip()
        for name in (in_the_store(record), record["relative_path"], record["file_id"], record["filename"]):
            rest = rest.replace(name, "*")
        assert placed == rest.replace("*", copy), "what is around the name stays"
        assert job.told(placed).count(str(job.folder)) == 0


def test_a_file_named_twice_is_one_copy_and_two_of_one_name_are_two(qgis):
    a, b = a_file(body="a"), a_file(body="b")
    with Job() as job:
        first, second, third = job.place([a, {"path": b}, f"{a}|layername=x"])
        assert first == third.partition("|")[0] != second["path"]
        assert [Path(first).read_text(), Path(second["path"]).read_text()] == ["a", "b"]
        assert job.told([first, second]) == [a, {"path": b}]


def test_another_persons_file_stays_out():
    """An id that is not the caller's is a text like any other, as a typo would be. So is a path."""
    with caller("alice", "conv-a"):
        hers = file_store.create_output_file("salaries.csv", "private")
        paths = [hers["file_id"], in_the_store(hers), hers["relative_path"], "salaries.csv", f"NETCDF:{hers['file_id']}:x"]
    with caller("bob", "conv-b"), Job() as job:
        assert [job.place(path) for path in paths] == paths
        assert not list((job.folder / "in").iterdir())
    with caller("alice", "conv-2"), Job() as job:
        assert job.place("salaries.csv") == "salaries.csv", "a name means a file of its own conversation"
        assert job.place(hers["file_id"]) != hers["file_id"]


def test_what_is_no_file_of_the_store_is_passed_on_as_it_was_written(tmp_path):
    (tmp_path / "secret.txt").write_text("the host's own")
    same = [str(tmp_path / "secret.txt"), "../secret.txt", "EPSG:4326", '"name" = \'Main St.\'', "", "a\0b/c", 5, None, True, 0.5,
            "file_000000000000", "xfile_0123456789ab", "[% 1 %]", "n" * 5000 + "/x"]
    with Job() as job:
        assert job.place(same) == same
        assert not list((job.folder / "in").iterdir())


def upload(name, body):
    from werkzeug.datastructures import FileStorage

    return file_store.save_uploaded_file(FileStorage(stream=io.BytesIO(body), filename=name))["file_id"]


@pytest.fixture
def shapefile(tmp_path):
    """Its parts uploaded one by one, as a browser sends them, and the same in a zip. ``{ending: file_id}``"""
    gpd = pytest.importorskip("geopandas")
    from shapely.geometry import Point

    work = tmp_path / "shp"
    work.mkdir()
    gpd.GeoDataFrame({"v": [1, 2, 3]}, geometry=[Point(-88.2, 40.1), Point(-88.1, 40.2), Point(-88.0, 40.0)],
                     crs="EPSG:4326").to_file(work / "pts.shp")
    parts = sorted(work.glob("pts.*"))
    with zipfile.ZipFile(work / "whole.zip", "w") as archive:
        for part in parts:
            archive.write(part, part.name)
    return {part.suffix: upload(part.name, part.read_bytes()) for part in [*parts, work / "whole.zip"]}


@pytest.mark.parametrize("ending", [".shp", ".dbf", ".zip"])
def test_a_shapefile_is_whole_whichever_part_is_named(shapefile, ending):
    import geopandas as gpd

    with Job() as job:
        placed = job.place(shapefile[ending])
        read = gpd.read_file(placed)                      # opens only where the parts lie together
        assert len(read) == 3 and list(read["v"]) == [1, 2, 3] and read.crs.to_epsg() == 4326
        assert placed.startswith("/vsizip/") is (ending == ".zip") and job.told(placed) == shapefile[ending]
        assert job.place(f"/vsizip/{shapefile['.zip']}/pts.shp").count("/vsizip/") == 1, "the model may write it too"


def test_what_a_call_read_is_on_record(qgis, monkeypatch):
    read = []
    monkeypatch.setattr(qgis_job.lineage, "record_read", lambda file_id, **kw: read.append((file_id, kw)))
    roads = a_file()
    run(INPUT=roads, OVERLAY=roads, OUTPUT="x.gpkg")
    assert read == [(roads, {"via": "staged", "filename": "roads.geojson"})]


# --- what comes out -------------------------------------------------------------------------------

def making(qgis, make):
    """``make(out, inputs)`` is what the algorithm does."""
    qgis.algorithm = lambda name, inputs, out: make(out, inputs) or {}


def files_of(said):
    return {one["filename"]: one["file_id"] for one in said.get("outputs") or [said["managed_output"]]}


def test_an_edit_in_place_is_a_new_file_and_the_original_stays(qgis):
    """Assigning a projection changed the user's upload itself: the algorithm wrote to the stored file."""
    roads, seen = a_file(), a_file("seen.geojson", "only read")
    making(qgis, lambda out, inputs: Path(inputs["INPUT"]).write_text("the roads, changed") and None)
    said = run(INPUT=roads, OVERLAY=seen)
    assert said["output_path"] not in (roads, seen) and said["managed_output"]["filename"] == "roads.geojson"
    assert body_of(said["output_path"]) == "the roads, changed" and body_of(roads) == "the roads"
    # A file that was opened for writing and holds what it held is no output.
    making(qgis, lambda out, inputs: (time.sleep(0.02), Path(inputs["INPUT"]).write_text("the roads")) and None)
    assert "output_path" not in run(INPUT=roads)


def test_what_is_kept_is_the_callers_and_never_replaces_what_was_there(qgis):
    with caller("alice", "conv"):
        first, second = (run(INPUT=a_file(), OUTPUT="x.gpkg")["output_path"] for _ in range(2))
        record = file_store.get_file_record(first)
        assert first != second and (record["owner_id"], record["session"]) == ("alice", "conv")
    with caller("bob", "conv-b"):
        assert file_store.get_file_record(first) is None


def test_the_files_that_belong_to_another_one_are_not_outputs(qgis):
    def make(out, inputs):
        for name in ("x.tif", "x.tif.aux.xml", "x.qmd", "x.gpkg", "x.gpkg-wal", "x.gpkg-shm", "x.gpkg-journal"):
            (out / name).write_text(name)
        (out / "empty").mkdir()

    making(qgis, make)
    assert sorted(files_of(run())) == ["x.gpkg", "x.tif"]


def test_a_shapefile_comes_out_as_one_zip(qgis):
    def make(out, inputs):
        for name in ("a.shp", "a.shx", "a.dbf", "a.prj", "a.shp.aux.xml", "b.dbf", "notes.txt"):
            (out / name).write_text(name)

    making(qgis, make)
    kept = files_of(run())
    assert sorted(kept) == ["a.zip", "b.dbf", "notes.txt"], "a table that is no part of one is itself"
    with zipfile.ZipFile(file_store.resolve_file_id(kept["a.zip"])) as archive:
        assert sorted(archive.namelist()) == ["a.dbf", "a.prj", "a.shp", "a.shx"]


@pytest.mark.parametrize("many", [qgis_job.MAX_FILES, qgis_job.MAX_FILES + 1])
def test_more_files_than_an_answer_lists_are_one_zip(qgis, many):
    def make(out, inputs):
        (out / "parts").mkdir()
        for n in range(many):
            (out / "parts" / f"{n}.gpkg").write_text(str(n))

    making(qgis, make)
    said = run()
    if many <= qgis_job.MAX_FILES:
        assert len(said["outputs"]) == many
        return
    assert said["managed_output"]["filename"] == "outputs.zip"
    with zipfile.ZipFile(file_store.resolve_file_id(said["output_path"])) as archive:
        assert sorted(archive.namelist()) == sorted(f"parts/{n}.gpkg" for n in range(many))


def test_a_link_that_leads_out_of_the_folder_is_not_followed(qgis, tmp_path, monkeypatch):
    """The host reads the folder as itself, once QGIS has written in it (stage 352)."""
    (tmp_path / "host.txt").write_text("the host's own")

    def make(out, inputs):
        (out / "x.gpkg").write_text("made")
        (out / "y.gpkg").symlink_to(tmp_path / "host.txt")
        (out / "folder").symlink_to(tmp_path)
        Path(inputs["INPUT"]).unlink()
        Path(inputs["INPUT"]).symlink_to(tmp_path / "host.txt")

    making(qgis, make)
    said = run(INPUT=a_file())
    assert files_of(said).keys() == {"x.gpkg"} and body_of(said["output_path"]) == "made"

    (tmp_path / "answer.json").write_text('{"ok": true}')
    ends(monkeypatch, lambda folder: ((folder / "result.json").symlink_to(tmp_path / "answer.json"), (0, "", ""))[1])
    with Job() as job:
        assert job.run("process", {}, 5, "")["ok"] is False


# --- how a call ends ------------------------------------------------------------------------------

def ends(monkeypatch, does):
    """``does(folder)`` is the whole of a start, which returns ``(returncode, stdout, stderr)``."""
    monkeypatch.setattr(qgis_job, "start", lambda operation, folder, timeout, python: does(folder))


def raises(exc):
    def does(folder):
        raise exc
    return does


def answers(text, code=0):
    def does(folder):
        (folder / "result.json").write_text(text)
        return code, "", ""
    return does


@pytest.mark.parametrize("does, says", [
    (raises(ac.NoContainer("No such image: qgis:1")), "could not be started here: No such image"),
    (raises(FileNotFoundError("python9")), "could not be started here"),
    (raises(subprocess.TimeoutExpired("qgis", 5)), "still at work after 5 s"),
    (lambda folder: (137, "", ""), "memory limit"),
    (lambda folder: (1, "", "Traceback…\nImportError: no QGIS"), "ImportError: no QGIS"),
    (lambda folder: (0, "", ""), "ended without an answer"),
    (answers("half an ans"), "ended without an answer"), (answers("[1]"), "ended without an answer"),
    (answers('{"ok": true, "a": "' + "a" * qgis_job._RESULT_BYTES + '"}'), "ended without an answer")])
def test_a_call_that_did_not_work_says_why(monkeypatch, does, says):
    ends(monkeypatch, does)
    with Job() as job:
        answer = job.run("process", {"steps": []}, 5, "")
    assert answer["ok"] is False and says in answer["error"], answer


def test_an_answer_of_the_last_start_is_not_taken_for_this_ones(monkeypatch):
    ends(monkeypatch, answers('{"ok": true}'))
    with Job() as job:
        assert job.run("map_frame", {}, 5, "")["ok"] is True
        ends(monkeypatch, lambda folder: (1, "", "crashed"))
        assert job.run("render_map", {}, 5, "") == {"ok": False, "returncode": 1, "error": "crashed"}


def test_where_the_worker_failed_is_for_the_log(monkeypatch, caplog):
    ends(monkeypatch, answers('{"ok": false, "error": "bad extent", "traceback": "File worker.py, line 7"}', code=1))
    with Job() as job:
        assert job.run("render_map", {}, 5, "") == {"ok": False, "error": "bad extent"}
    assert "line 7" in caplog.text


def test_the_folder_goes_however_the_call_ends(qgis, monkeypatch):
    def fails(name, inputs, out):
        raise Failed("no")

    assert run(INPUT=a_file(), OUTPUT="x.gpkg")["ok"] is True and qgis.left() == []
    qgis.algorithm = fails
    assert run(INPUT=a_file())["ok"] is False and qgis.left() == []
    ends(monkeypatch, raises(KeyboardInterrupt()))                                     # as Stop is: no Exception
    with pytest.raises(KeyboardInterrupt):
        run(INPUT=a_file())
    assert qgis.left() == []


def test_what_a_killed_agent_left_is_removed_a_day_later(qgis):
    for name, hours in (("qgis_old", 25), ("qgis_young", 23), ("other", 25)):
        (qgis.jobs / name / "in").mkdir(parents=True)
        os.utime(qgis.jobs / name, (time.time() - hours * 3600,) * 2)
    run(INPUT=a_file(), OUTPUT="x.gpkg")
    assert sorted(qgis.left()) == ["other", "qgis_young"]
