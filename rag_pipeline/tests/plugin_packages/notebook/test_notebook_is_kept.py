"""What a user and the agent changed in a notebook outlives the conversation's working folder, which goes after three
days without use (stage 398)."""
import io
import json
import os
import shutil

import pytest
from werkzeug.datastructures import FileStorage

from agent_runtime import file_store
from agent_runtime.code_execution import session_workspace_dir

from .test_notebook import SESSION, build, call, store, tools  # noqa: F401 - the fixture is used by its name


def books():
    return file_store.find_files(suffix=".ipynb", session=SESSION)


def expire():
    """The working folder goes, as the sweep takes it."""
    shutil.rmtree(session_workspace_dir(SESSION))


def sources(t, path="analysis.ipynb"):
    return [c["source"] for c in call(t["notebook_read"], path=path)["cells"]]


def attach(source):
    made = json.dumps({"nbformat": 4, "nbformat_minor": 5, "metadata": {}, "cells": [
        {"cell_type": "code", "id": "a", "metadata": {}, "source": source, "outputs": [], "execution_count": None}]})
    return file_store.save_uploaded_file(FileStorage(io.BytesIO(made.encode()), "analysis.ipynb"))["file_id"]


def test_a_notebook_is_there_after_its_working_folder_went():
    t = tools()
    build(t, [("code", "x = 1"), ("code", "x + 1")])
    call(t["notebook_edit"], path="analysis.ipynb", action="replace", index=0, source="x = 41")
    expire()
    assert call(t["notebook_read"])["notebooks"][0]["path"] == "analysis.ipynb"
    assert sources(t) == ["x = 41", "x + 1"]
    assert len(books()) == 1, "one copy, not one for each edit"


@pytest.mark.parametrize("run", ["notebook_run", "notebook_execute"])
def test_its_outputs_are_kept_too(monkeypatch, run):
    from agent_runtime import live_kernels

    monkeypatch.setenv("AGENT_MODE", "local")
    t = tools()
    path = "week 1/six.ipynb"
    assert call(t["notebook_edit"], path=path, action="insert", cell_type="code", source="print(6 * 7)")["ok"]
    try:
        assert call(t[run], path=path)["ok"]
    finally:
        live_kernels.shutdown_all()
    expire()
    assert call(t["notebook_read"], path=path)["cells"][0]["outputs"][0]["text"] == "42\n"


@pytest.mark.parametrize("by_id", [False, True])
def test_an_attached_notebook_comes_back_as_it_was_changed(by_id):
    original = attach("x = 1")
    t = tools(files=[original])
    named = original if by_id else "analysis.ipynb"
    assert call(t["notebook_edit"], path=named, action="replace", index=0, source="x = 2")["ok"]
    expire()
    assert sources(t, named) == ["x = 2"]


def test_the_file_that_was_attached_is_left_as_it_was():
    original = attach("x = 1")
    t = tools(files=[original])
    assert call(t["notebook_edit"], path="analysis.ipynb", action="replace", index=0, source="x = 2")["ok"]
    assert "x = 1" in file_store.resolve_file_id(original).read_text()


def test_a_notebook_that_was_offered_as_a_download_is_left_as_it_was():
    cell = {"cell_type": "code", "id": "a", "metadata": {}, "source": "x = 1", "outputs": [], "execution_count": None}
    offered = file_store.create_output_file("analysis.ipynb", json.dumps(
        {"nbformat": 4, "nbformat_minor": 5, "metadata": {}, "cells": [cell]}))["file_id"]
    t = tools()
    for source in ("x = 2", "x = 3"):
        assert call(t["notebook_edit"], path="analysis.ipynb", action="replace", index=0, source=source)["ok"]
    assert "x = 1" in file_store.resolve_file_id(offered).read_text(), "its link serves what it served"
    expire()
    assert sources(t) == ["x = 3"]
    assert len(books()) == 2


def test_a_notebook_in_a_folder_goes_back_to_its_folder():
    t = tools()
    assert call(t["notebook_edit"], path="week 1/a b.ipynb", action="insert", cell_type="code", source="x")["ok"]
    assert [b["path"] for b in call(t["notebook_read"])["notebooks"]] == ["week 1/a b.ipynb"], "listed once"
    expire()
    assert [b["path"] for b in call(t["notebook_read"])["notebooks"]] == ["week 1/a b.ipynb"]
    assert sources(t, "week 1/a b.ipynb") == ["x"]
    assert (session_workspace_dir(SESSION) / "week 1/a b.ipynb").is_file()


def test_a_file_attached_later_is_the_newer_one():
    t = tools()
    build(t, [("code", "x = 1")])
    expire()
    later = attach("x = 3")
    path = file_store.resolve_file_id(later)
    os.utime(path, (path.stat().st_mtime + 5,) * 2)
    assert sources(t) == ["x = 3"]


def test_an_edit_that_there_is_no_room_to_keep_is_still_made(monkeypatch):
    t = tools()
    build(t, [("code", "x = 1")])

    def full(adding):
        raise file_store.StoreFull("your files take up all of your 2,000 MB")

    monkeypatch.setattr(file_store, "require_room", full)
    got = call(t["notebook_edit"], path="analysis.ipynb", action="replace", index=0, source="x = 2")
    assert got["ok"] and "2,000 MB" in got["not_kept"]
    assert sources(t) == ["x = 2"]


def test_nothing_is_kept_where_no_conversation_would_find_it():
    token = file_store.set_session(None)
    try:
        build(tools(), [("code", "x = 1")])
        assert not file_store.find_files(suffix=".ipynb", session=None)
    finally:
        file_store.reset_session(token)
