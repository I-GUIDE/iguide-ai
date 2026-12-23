"""A tool opens a stored file that its caller may read, and nothing else on the disk (architecture stage 372).

37 of the 90 tools opened any path that they were given, as far as the agent's process could: add_map_layer put such a
file on the map, with a link to download the copy. The text-file tools stopped at three folders, and one of them was the
whole file store, with what it keeps of other people's conversations.

So these tests call every tool that the single loop binds, for each of its arguments that may name a file. What a caller
may not read has to be answered as a name that stands for nothing is, whatever the tool."""
from __future__ import annotations

import json
import re
import sys

import pytest

from agent_runtime import file_store, identity, plugins
from agent_runtime import langchain_geo_tools as geo
from agent_runtime.langchain_exec_tools import _build_staging
from agent_runtime.langchain_file_tools import read_text_file_tool, write_text_file_tool

LAYER = json.dumps({"type": "FeatureCollection", "features": [
    {"type": "Feature", "properties": {"note": "private"}, "geometry": {"type": "Point", "coordinates": [-88.2, 40.1]}}]})

#: Arguments that name something else.
WORKING_DIRECTORY = {
    "edit_workspace_file.path", "read_workspace_file.path", "write_workspace_file.path",
    "notebook_edit.path", "notebook_execute.path", "notebook_kernel.path", "notebook_read.path", "notebook_run.path"}
TO_BE_MADE = {"write_output_file.filename", "write_text_file.path"}
TO_BE_FETCHED = {"fetch_public_data.filename", "stage_element.filename", "stage_url.filename"}
ANOTHER = {"load_skill.resource_path", "spawn_subagent.files"}   # a file of a skill, and a line of a subagent's task
#: What a tool wants to know before it looks at its file.
FIRST = {"inundation_at_level": {"level_m": 1.0}, "regionalize": {"columns": ["note"]}, "spatial_regression": {"x_columns": ["note"]}}


class Reached(BaseException):
    """The tool is about to open a stored file. Not an Exception, which a tool would make an answer of."""


@pytest.fixture(autouse=True)
def store(tmp_path, monkeypatch):
    for name, value in {"AGENT_FILE_STORAGE_ROOT": tmp_path / "store", "AGENT_CODE_EXEC_WORK_ROOT": tmp_path / "work",
                        "AGENT_PUBLIC_BASE_URL": "", "AGENT_QGIS_ENABLED": "1", "AGENT_SUBAGENTS": "1", "AGENT_PUBLIC_FETCH": "1",
                        "RS_EMBED_URL": "http://127.0.0.1:9"}.items():
        monkeypatch.setenv(name, str(value))
    who, where = identity.set_user(identity.User(id="alice", role=4)), file_store.set_session("conv-alice")
    yield tmp_path
    file_store.reset_session(where)
    identity.reset_user(who)


def another(user, session, name, body):
    who, where = identity.set_user(identity.User(id=user, role=4)), file_store.set_session(session)
    try:
        return file_store.create_output_file(name, body)
    finally:
        file_store.reset_session(where)
        identity.reset_user(who)


def _kinds(schema):
    return {kind for part in (schema, *(schema.get("anyOf") or ())) if (kind := part.get("type"))}


def file_arguments():
    """``{name: call}`` for every argument that may name a file, where ``call(ref)`` is what the tool answers to ``ref``."""
    attached = file_store.create_output_file("attached.geojson", LAYER)["file_id"]
    context = plugins.TurnContext(peer="analyze", unified=True, thread_id="conv-alice", input_file_ids=[attached],
                                  handles={"single_loop": True})
    names = re.compile(r"file|path|layer|raster|csv|image|input|package|dataset|zones|polygon", re.I)
    calls = {}
    for tool in plugins.registry().resolve_tools(context):
        arguments = tool.args
        needed = tool.args_schema.model_json_schema().get("required") or []
        files = [name for name, schema in arguments.items() if names.search(name) and _kinds(schema) & {"string", "array"}]
        for argument in files:
            def call(ref, tool=tool, argument=argument, arguments=arguments, needed=needed, files=files):
                given = {name: _some(arguments[name]) for name in needed} | FIRST.get(tool.name, {})
                for name in {argument, *(name for name in files if name in needed)}:
                    given[name] = [ref, attached] if "array" in _kinds(arguments[name]) else ref
                if "layers_json" in given:
                    given["layers_json"] = json.dumps([{"path": given["layers_json"]}])
                try:
                    return str(tool.func(**given))
                except Exception as exc:  # noqa: BLE001 - what the model is told of it
                    return f"{type(exc).__name__}: {exc}"

            calls[f"{tool.name}.{argument}"] = call
    return calls


def _some(schema):
    kinds = _kinds(schema)
    return next((value for kind, value in (("string", "a"), ("integer", 1), ("number", 1), ("boolean", False), ("array", []))
                 if kind in kinds), {})


def test_every_argument_that_names_a_file_finds_it_in_the_store(monkeypatch):
    """A tool that fails here opens its file some other way. Or its argument names something else, and is listed above."""
    mine = file_store.create_output_file("mine.geojson", LAYER)["file_id"]
    asked, where = [], file_store._record_path

    def about_to_open(record):
        if record["file_id"] != mine or sys._getframe(1).f_code.co_name != "resolve_file_id":   # looked at, not opened
            return where(record)
        asked.append(mine)
        raise Reached

    calls = file_arguments()
    monkeypatch.setattr(file_store, "_record_path", about_to_open)
    other = WORKING_DIRECTORY | TO_BE_MADE | TO_BE_FETCHED | ANOTHER
    assert other <= set(calls)
    not_found = set()
    for name in set(calls) - other:
        asked.clear()
        try:
            calls[name](mine)
        except Reached:
            pass
        if not asked:
            not_found.add(name)
    assert not_found == set()


def test_what_the_caller_may_not_read_is_answered_as_what_is_not_there(store):
    disk = store / "disk"
    disk.mkdir()
    (disk / "private.geojson").write_text(LAYER)
    theirs = another("bob", "conv-bob", "private.geojson", LAYER)
    kept = store / "store" / "conversations"                   # what the store keeps beside the files themselves
    kept.mkdir(parents=True)
    (kept / "private.geojson").write_text(LAYER)
    pairs = [
        ("a file of the disk", str(disk / "private.geojson"), str(disk / "missing.geojson")),
        ("the store's own file", str(kept / "private.geojson"), str(kept / "missing.geojson")),
        ("the store's own file, by its place in the store", "conversations/private.geojson", "conversations/missing.geojson"),
        ("another user's id", theirs["file_id"], "file_0123456789ab"),
        ("another user's path", theirs["relative_path"], "outputs/file_0123456789ab__private.geojson"),
        ("another user's filename", "private.geojson", "missing.geojson"),
    ]
    told = {}
    for name, call in file_arguments().items():
        for what, there, missing in pairs if name not in TO_BE_FETCHED else ():
            one, other = (re.sub(r"file_[0-9a-f]{12}", "file_x", call(ref)).replace("missing", "private") for ref in (there, missing))
            if one != other:
                told[f"{name}, {what}"] = (one[:200], other[:200])
    assert told == {}
    assert [path.name for path in disk.iterdir()] == ["private.geojson"] and (disk / "private.geojson").read_text() == LAYER
    assert [path.name for path in kept.iterdir()] == ["private.geojson"] and (kept / "private.geojson").read_text() == LAYER


# --- the lookup itself ----------------------------------------------------------------------------

NAMED = {"id": lambda r: r["file_id"], "filename": lambda r: r["filename"], "path": lambda r: r["relative_path"],
         "absolute path": lambda r: str(file_store.resolve_file_id(r["file_id"])), "with spaces": lambda r: f" {r['filename']} "}


EACH_NAME = pytest.mark.parametrize("named", NAMED.values(), ids=NAMED)


@EACH_NAME
def test_a_file_is_opened_by_every_name_that_a_model_was_shown(named):
    record = file_store.create_output_file("sites.geojson", LAYER)
    ref = named(record)
    path, found = file_store.require_stored_file(ref)
    assert found["file_id"] == record["file_id"] and path == file_store.resolve_file_id(record["file_id"])
    inspect = next(tool for tool in geo.make_langchain_geo_tools() if tool.name == "inspect_vector")
    assert json.loads(inspect.func(ref))["feature_count"] == 1
    _, staged, errors, _ = _build_staging([ref])
    assert errors == [] and staged[0]["available_as"] == [record["file_id"], "sites.geojson"]
    assert json.loads(read_text_file_tool(ref))["file_id"] == record["file_id"]


@EACH_NAME
def test_a_layer_is_the_same_one_by_every_name_of_its_file(store, named):
    """So drawing it again, or a recoloured copy of it, replaces the first."""
    gpd = pytest.importorskip("geopandas")
    plain = file_store.create_output_file("plain.geojson", LAYER)
    assert file_store.file_content_key(named(plain)) == file_store.file_content_key(plain["file_id"])
    (store / "drawn.geojson").write_text(LAYER)
    drawn = file_store.create_output_file_from_path(store / "drawn.geojson", layer_source_key="the first draw")
    assert geo.layer_source_key_for(named(drawn), None, None) == ("the first draw", None)
    red = file_store.create_output_file("red.geojson", LAYER.replace('"note"', '"color": "red", "note"'))
    file_store._write_record({**red, "lineage": {"parents": [plain["file_id"]]}})
    assert geo.styling_parent(named(red), gpd.read_file(file_store.resolve_file_id(red["file_id"]))) == plain["file_id"]


def test_a_refusal_says_what_there_is_and_not_what_others_have():
    another("bob", "conv-bob", "theirs.csv", "a")
    another("alice", "conv-alice-2", "theirs.csv", "a")
    assert re.fullmatch(r"unknown file 'nowhere\.csv'\. A stored file is named by its file_id or its filename\. A file that is "
                        r"only in the working directory is opened by code\.", _refusal("nowhere.csv"))
    ids = [file_store.create_output_file(f"n{i}.csv", "a")["file_id"] for i in range(10)]
    said = _refusal("nowhere.csv")
    assert f"n9.csv ({ids[9]})" in said and said.count("file_") == 9 and "theirs" not in said   # file_id, and eight of them
    assert len(_refusal("x" * 5000)) < 700


def _refusal(ref):
    with pytest.raises(ValueError) as refused:
        file_store.require_stored_file(ref)
    return str(refused.value)


@pytest.mark.parametrize("nothing", ["", "   ", None, ".", "/", "..", "a\x00b", "~/x.csv", "x" * 5000, "a/" * 3000,
                                     "outputs/file_0123456789ab__x.csv", "outputs/x.csv", "metadata/file_0123456789ab.json"])
def test_what_names_no_file_is_no_file(nothing):
    assert file_store.stored_file(nothing) is None


def test_a_file_is_written_under_a_name_and_nowhere_else_on_the_disk(store):
    for path in (str(store / "notes.md"), "notes/notes.md", "../notes.md", "./notes.md"):
        with pytest.raises(ValueError, match="Save a file under a filename alone"):
            write_text_file_tool(path, "mine", overwrite=True)
    assert not list(store.rglob("notes*"))
    saved = json.loads(write_text_file_tool("notes.md", "one"))
    with pytest.raises(ValueError, match="already exists"):
        write_text_file_tool(saved["path"], "two")
    assert json.loads(write_text_file_tool(saved["path"], "two", overwrite=True))["file_id"] == saved["file_id"]
    assert json.loads(read_text_file_tool("notes.md"))["content"] == "two"
