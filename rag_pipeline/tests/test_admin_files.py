"""What an admin attaches to a request (architecture stage 358, ``agent_runtime/admin_files.py``).

The engine is the real one with a scripted model, as in test_admin_ask. Under test: that a file goes with the
message it came with and is kept as long as the run is, that the engine reads it whatever kind it is, that it
gets into the change only when the engine puts it there and is then named to whoever proposes the change, and
that a file of data beside a change's tests is there for those tests and for no other.
"""
# ruff: noqa: F811 (a test names the fixture it takes)
from __future__ import annotations

import io
import json

import pytest
from werkzeug.datastructures import FileStorage

from agent_runtime import admin_engine as ae, admin_files, admin_gate, admin_run as ar
from rag_pipeline.tests import test_admin_gate as gating
from rag_pipeline.tests.test_admin_ask import a_run, an_engine, last, of, the_changed_agent  # noqa: F401
from rag_pipeline.tests.test_admin_engine import ENTRY
from rag_pipeline.tests.test_admin_run import PKG, PKG_TESTS, git
from rag_pipeline.tests.test_admin_try import source  # noqa: F401

CODES = b"code,name\n11,Open Water\n21,Developed\n"
BYTES = len(CODES)
COVERS = f"{PKG}/covers"
READS = '''import csv
from pathlib import Path


def cover(code):
    with (Path(__file__).parent / "codes.csv").open() as fh:
        return {row["code"]: row["name"] for row in csv.DictReader(fh)}[str(code)]
'''
WRITES = [
    ("write_file", {"path": f"{COVERS}/__init__.py", "content": READS}),
    ("write_file", {"path": f"{PKG_TESTS}/covers/__init__.py", "content": ""}),
    ("write_file", {"path": f"{PKG_TESTS}/covers/test_covers.py", "content":
        "from agent_runtime.plugins.packages.covers import cover\n\n\ndef test_cover():\n    assert cover(11) == 'Open Water'\n"}),
    ("add_architecture_entry", {"text": ENTRY}),
]


def sent(name, data=CODES):
    return FileStorage(io.BytesIO(data), filename=name)


# --- from the message to the change --------------------------------------------------------------

def test_an_attached_file_is_read_and_put_into_the_change_by_a_step_of_its_own(source, monkeypatch):
    import api.server as server

    found = []

    def then(step):
        def see(messages):
            found.append(last(messages))
            return step
        return see

    engine = an_engine(
        ("read_repo_file", {"path": "attached/codes.csv"}),
        then(("search_repo", {"pattern": "Water", "directory": "attached"})),
        then(("list_repo_files", {"directory": "attached"})),
        then(("write_file", {"path": "attached/codes.csv", "content": "x"})),
        then(("copy_attached", {"name": "attached/codes.csv", "path": f"{COVERS}/codes.csv"})),
        then(WRITES[0]), *WRITES[1:],
        ("try_change", {"message": "what is this?", "attach": ["attached/codes.csv"]}),
        then("Named the covers."))
    monkeypatch.setattr(ar, "default_engine", lambda: engine)
    monkeypatch.setattr(ar, "_in_thread", lambda _background, run, *args, **kwargs: run(*args, **kwargs))
    client = server.app.test_client()
    job = client.post("/agent/admin/changes", data={
        "task": "Name the land cover codes", "dryRun": "true",
        "files": [(io.BytesIO(CODES), "codes.csv"), (io.BytesIO(b"not needed"), "notes.txt")]}).get_json()
    assert job["state"] == "graded" and job["dry_run"], job["error"]
    assert job["task"] == f"Name the land cover codes\n\nAttached: codes.csv ({BYTES} bytes), notes.txt (10 bytes)"
    assert job["task"] in engine.prompts[0] and "attached/" in engine.sent[0][0].content

    read, search, listed, refused, put, tried = found
    assert read["text"].splitlines()[1].split() == ["2", "11,Open", "Water"] and read["total_lines"] == 3
    assert search["matches"] == ["attached/codes.csv:2: 11,Open Water"]
    assert listed["files"] == ["attached/codes.csv", "attached/notes.txt"]
    assert "no part of the change" in refused["error"] and "copy_attached" in refused["error"]
    assert put == {"ok": True, "path": f"{COVERS}/codes.csv", "bytes": BYTES}
    assert f"/codes.csv/{BYTES}" in tried["answer"], "the changed agent was sent the file itself"

    paths = [row["path"] for row in job["report"]["changed"]]
    assert f"{COVERS}/codes.csv" in paths and not [p for p in paths if "attached" in p or "notes" in p]
    note = f"{COVERS}/codes.csv: the file codes.csv that came with the request; whoever reads the repository can read it"
    assert job["report"]["review"] == [note] and f"- {note}" in job["pr_preview"]
    assert client.delete(f"/agent/admin/changes/{job['id']}").status_code == 200
    assert not admin_files.folder(job["id"]).exists()


def test_a_message_brings_files_to_a_run_that_works_and_to_one_that_ended(source):
    def says(messages):
        ar.follow_up(ar.current_job().id, "admin-1", "Name these", files=[sent("codes.csv")])
        return ("list_repo_files", {"directory": "attached"})

    def reads(messages):
        heard = last(messages)
        assert heard["admin_message"] == f"Name these\n\nAttached: codes.csv ({BYTES} bytes)" and heard["files"] == ["attached/codes.csv"]
        return ("copy_attached", {"name": "codes.csv", "path": f"{COVERS}/codes.csv"})

    job = a_run(an_engine(says, reads, *WRITES, "Done."))
    assert job["state"] == "graded", job["error"]

    again = an_engine(("read_repo_file", {"path": "attached/codes-2.csv"}), "Done.")
    job = ar.follow_up(job["id"], "admin-1", "x" * 3000, files=[sent("codes.csv", b"code\n12\n")], engine=again, background=False)
    assert job["messages"][1].endswith("\n\nAttached: codes-2.csv (8 bytes)"), "one of that name was there"
    assert "Attached so far: codes-2.csv, codes.csv\n" in again.prompts[0], "whatever is cut of an earlier message"
    assert last(again.sent[1])["text"].split() == ["1", "code", "2", "12"]


@pytest.mark.parametrize("files, why", [
    ([sent(f"{n}.csv") for n in range(11)], "at most 10 files"),
    ([sent("a.csv", b"x" * 60), sent("b.csv", b"x" * 60)], "together"),
])
def test_what_cannot_go_along_is_refused_before_anything_is_kept(source, monkeypatch, files, why):
    monkeypatch.setattr(admin_files, "MAX_BYTES", 100)
    with pytest.raises(ar.AdminRunError, match=why):
        ar.start("Do it", "admin-1", files=files, dry_run=True, background=False)
    assert not ar.list_jobs("admin-1")


def test_the_files_of_a_change_are_limited_together(source, monkeypatch):
    monkeypatch.setattr(admin_files, "MAX_BYTES", 100)
    job = ar.start("Do it", "admin-1", files=[sent("a.csv", b"x" * 60)], dry_run=True, background=False, engine=an_engine("What?"))
    with pytest.raises(ar.AdminRunError, match="together"):
        ar.follow_up(job["id"], "admin-1", "This too", files=[sent("b.csv", b"x" * 60)], background=False)
    assert admin_files.names(job["id"]) == ["a.csv"] and not ar.get(job["id"])["messages"]


def test_a_file_is_kept_in_the_run_s_folder_whatever_it_is_called(tmp_path, monkeypatch):
    monkeypatch.setattr(ar, "_jobs_dir", lambda: tmp_path)
    files = [sent(name) for name in ("../../up.csv", "a b;c.csv", ".hidden", "", "straße.csv", "ß" * 300 + ".csv", "a." + "x" * 300, "up.csv")]
    said = admin_files.keep("abc", "Look", files)
    names = admin_files.names("abc")
    assert sorted(["up.csv", "a_b_c.csv", "hidden", "file", "straße.csv", "ß" * 100 + ".csv", "a." + "x" * 19, "up-2.csv"]) == names
    assert all(name in said for name in names) and [p.name for p in tmp_path.iterdir()] == ["abc.attached"]
    assert admin_files.keep("abc", "Look", []) == "Look"


# --- what a file holds ---------------------------------------------------------------------------

def _pdf(words):
    stream = f"BT /F1 12 Tf 72 720 Td ({words}) Tj ET".encode()
    parts = [b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
             b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
             b"<< /Length %d >>\nstream\n%s\nendstream" % (len(stream), stream),
             b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    out, starts = b"%PDF-1.4\n", []
    for n, part in enumerate(parts, 1):
        starts.append(len(out))
        out += b"%d 0 obj\n%s\nendobj\n" % (n, part)
    table = b"".join(b"%010d 00000 n \n" % at for at in starts)
    return out + b"xref\n0 6\n0000000000 65535 f \n" + table + b"trailer << /Size 6 /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF" % len(out)


def _make(path, kind):
    import geopandas as gpd
    import numpy as np
    import pandas as pd
    import rasterio
    from shapely.geometry import Point

    points = gpd.GeoDataFrame({"name": ["Urbana"]}, geometry=[Point(-88.2, 40.1)], crs=4326)
    if kind == "docx":
        import docx

        paper = docx.Document()
        paper.add_paragraph("Slope in percent")
        paper.save(path)
    elif kind == "pdf":
        path.write_bytes(_pdf("Slope in percent"))
    elif kind == "xlsx":
        with pd.ExcelWriter(path) as book:
            pd.DataFrame({"code": range(9)}).to_excel(book, sheet_name="Codes", index=False)
            pd.DataFrame({"name": ["Water"]}).to_excel(book, sheet_name="Names", index=False)
    elif kind == "gpkg":
        points.to_file(path, layer="towns")
        points.to_file(path, layer="cities")
    elif kind == "parquet":
        points.to_parquet(path)
    elif kind in ("tif", "png"):
        profile = {"crs": 32616, "transform": rasterio.transform.from_origin(0, 30, 10, 10)} if kind == "tif" else {}
        with rasterio.open(path, "w", width=4, height=3, count=1, dtype="uint8", **profile) as raster:
            raster.write(np.zeros((1, 3, 4), "uint8"))
    else:
        path.write_bytes({"csv": "\ufeffStraße,1\n".encode(), "old": "Straße,1\n".encode("cp1252"), "bin": bytes(99)}[kind])


@pytest.mark.parametrize("kind, holds", [
    ("csv", ["Straße,1\n"]), ("old", ["Stra", "e,1\n"]), ("pdf", ["Slope in percent"]), ("docx", ["Slope in percent"]),
    ("xlsx", ["sheet Codes: 9 rows\ncolumns: code (int64)\nfirst rows:\ncode\n0\n1\n2\n3\n4\n", "sheet Names: 1 rows", "Water"]),
    ("gpkg", ["map layer towns: 1 features, Point, EPSG:4326", "map layer cities", "Urbana,POINT (-88.2 40.1)"]),
    ("parquet", ["map layer: 1 features, EPSG:4326", "Urbana,POINT (-88.2 40.1)"]),
    ("tif", ["raster: 4 x 3 pixels, 1 band(s) of uint8, EPSG:32616, bounds (0.0, 0.0, 40.0, 30.0)"]),
    ("png", ["raster: 4 x 3 pixels", "A picture cannot be seen here"]),
])
@pytest.mark.filterwarnings("ignore")
def test_what_a_file_holds_is_read_whatever_kind_it_is(tmp_path, kind, holds):
    path = tmp_path / f"it.{kind}"
    _make(path, kind)
    text = admin_files.text(path)
    assert not [part for part in holds if part not in text], text
    assert not text.startswith("\ufeff")


def test_a_file_that_nothing_reads_says_so(source, tmp_path):
    held = tmp_path / "held"
    held.mkdir()
    _make(held / "it.bin", "bin")
    (held / "scan.pdf").write_bytes(_pdf(""))
    repo = ae.RepoTools(source[0], scope="core", attached=held)
    tools = {tool.name: tool for tool in repo.tools()}
    for name, why in (("it.bin", "neither text, a document, a table nor a map layer"), ("scan.pdf", "no text to read")):
        said = json.loads(tools["read_repo_file"].invoke({"path": f"attached/{name}"}))
        assert not said["ok"] and why in said["error"], said
    missed = json.loads(tools["read_repo_file"].invoke({"path": "it.bin"}))
    assert missed["did_you_mean"] == ["attached/it.bin"]
    wrong = json.loads(tools["copy_attached"].invoke({"name": "it.csv", "path": f"{COVERS}/it.csv"}))
    assert wrong["error"].endswith("no file attached/it.csv; attached: attached/it.bin, attached/scan.pdf"), wrong


# --- into the change -----------------------------------------------------------------------------

@pytest.mark.parametrize("scope, path, why", [
    ("core", "agent_runtime/identity.py", "outside what this change may touch"),
    ("core", "attached/more.csv", "no part of the change"),
    ("core", f"{COVERS}/a_results_1.json", ".gitignore"),
    ("plugin", f"{COVERS}/a_results_1.json", ".gitignore"),
    ("plugin", "agent_runtime/data.csv", "outside what this change may touch"),
    ("core", "../data.csv", "not a path inside the repository"),
])
def test_an_attached_file_goes_only_where_the_change_may_write(source, tmp_path, scope, path, why):
    (source[0] / ".gitignore").write_text("*_results_*.json\n")
    held = tmp_path / "held"
    held.mkdir()
    (held / "codes.csv").write_bytes(CODES)
    repo = ae.RepoTools(source[0], scope=scope, attached=held)
    tools = {tool.name: tool for tool in repo.tools()}
    before = git(source[0], "status", "--porcelain")
    said = json.loads(tools["copy_attached"].invoke({"name": "codes.csv", "path": path}))
    assert not said["ok"] and why in said["error"], said
    assert git(source[0], "status", "--porcelain") == before and not repo.written


def test_an_attached_file_that_is_large_stays_out_of_the_change(source, tmp_path, monkeypatch):
    held = tmp_path / "held"
    held.mkdir()
    (held / "codes.csv").write_bytes(CODES)
    repo = ae.RepoTools(source[0], scope="plugin", attached=held)
    monkeypatch.setattr(ae, "MAX_COPIED_BYTES", BYTES - 1)
    assert f"at most {BYTES - 1}" in repo.copy_attached("codes.csv", f"{COVERS}/codes.csv")["error"]
    monkeypatch.setattr(ae, "MAX_COPIED_BYTES", BYTES)
    assert repo.copy_attached("codes.csv", f"{COVERS}/codes.csv")["ok"]
    assert repo.package == "covers" and repo.written == [f"{COVERS}/codes.csv"]


# --- data beside the tests -----------------------------------------------------------------------

def test_new_data_beside_the_tests_is_there_for_the_change_s_own_tests_alone(tmp_path):
    """The base's test counts what is in the folder; the change adds to it."""
    root = tmp_path / "repo"
    root.mkdir()
    git(root, "init", "-q", "-b", "main")
    git(root, "config", "user.email", "t@example.org")
    git(root, "config", "user.name", "T")
    data = "rag_pipeline/tests/data"
    gating.write(root, {**gating.BASE, f"{data}/one.json": "1", "rag_pipeline/tests/test_core.py":
                        "from pathlib import Path\n\n\ndef test_the_data():\n"
                        "    assert [p.name for p in (Path(__file__).parent / 'data').iterdir()] == ['one.json']\n"})
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "base")
    base, head = gating.change(root, {f"{data}/two.json": "2", "rag_pipeline/tests/test_two.py":
                                      "from pathlib import Path\n\nfrom agent_runtime import core\n\n\ndef test_two():\n"
                                      "    assert (Path(__file__).parent / 'data' / 'two.json').read_text() == '2' and core.TWO\n",
                                      "agent_runtime/core.py": "ANSWER = 42\nTWO = 2\n"})
    report = admin_gate.gate(root, base, head, scope="core", targets=gating.TARGETS)
    assert report["verdict"] == "pass", report["reasons"]
    assert report["tests"]["base_suite"]["passed"] == 1 and report["tests"]["own_tests"]["passed"] == 1
    on_base = report["tests"]["own_tests_on_base"]
    assert on_base["failed"] == 1 and on_base["fails_without_the_change"], "for want of the code, not of the data"


def test_data_that_was_there_shapes_the_tests_that_use_it_and_stays():
    for status, path, refused in (("A", "rag_pipeline/tests/data/two.json", False), ("M", "rag_pipeline/tests/data/one.json", True),
                                  ("D", "rag_pipeline/tests/data/one.json", True), ("A", "rag_pipeline/tests/helpers.py", True),
                                  ("A", "rag_pipeline/tests/pytest.ini", True)):
        assert bool(admin_gate.core_path_reason(path, status)) is refused, path
