"""Cell ranges are refused past the end, and a run names its cells both ways (stage 322.1).

On the prototype (2026-12-09), deepseek-v4-flash passed ``cells='1-3'`` for the three cells of a
three-cell notebook, counting from 1 as the steps and the pane do. The range was clamped to indexes
1 and 2, the first cell never ran, and the call failed on a NameError; the model repeated it. In a
second turn it passed ``cells='1'`` four times, meaning cells 1 to 4."""
from __future__ import annotations

import json

import pytest

from agent_runtime import file_store, identity
from agent_runtime.code_execution import LocalSubprocessExecutor
from agent_runtime.plugins.packages import notebook as nbp

SESSION = "conv-ranges"


@pytest.fixture(autouse=True)
def store(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENT_FILE_STORAGE_ROOT", str(tmp_path / "store"))
    monkeypatch.setenv("AGENT_CODE_EXEC_WORK_ROOT", str(tmp_path / "work"))
    monkeypatch.setenv("AGENT_PUBLIC_BASE_URL", "")
    monkeypatch.delenv("UPLOAD_FOLDER", raising=False)
    user = identity.set_user(identity.User(id="alice", role=4))
    session = file_store.set_session(SESSION)
    yield tmp_path
    file_store.reset_session(session)
    identity.reset_user(user)


def tools():
    return {t.name: t for t in nbp.make_notebook_tools(SESSION, None, executor=LocalSubprocessExecutor())}


def call(tool, **args):
    return json.loads(tool.invoke(args))


def three_cells(t):
    for src in ["import math", "r = math.sqrt(16)", "r * 2"]:
        assert call(t["notebook_edit"], path="a.ipynb", action="insert", source=src)["ok"]


def test_a_range_past_the_last_cell_is_refused_and_says_how_cells_count():
    t = tools()
    three_cells(t)
    got = call(t["notebook_execute"], path="a.ipynb", cells="1-3")
    assert got["ok"] is False
    assert "index 3" in got["error"] and "indexes 0 to 2" in got["error"]
    assert "counts from 0" in got["error"] and "cells='' or '0-2'" in got["error"], got["error"]
    assert call(t["notebook_read"], path="a.ipynb", cells="3")["ok"] is False


def test_a_reversed_range_is_refused():
    t = tools()
    three_cells(t)
    assert "asks for index 2" in call(t["notebook_read"], path="a.ipynb", cells="2-1")["error"]


def test_ranges_inside_the_notebook_still_work():
    t = tools()
    three_cells(t)
    assert [c["index"] for c in call(t["notebook_read"], path="a.ipynb", cells="0-2")["cells"]] == [0, 1, 2]
    assert [c["index"] for c in call(t["notebook_read"], path="a.ipynb", cells="2")["cells"]] == [2]
    assert len(call(t["notebook_read"], path="a.ipynb")["cells"]) == 3


def test_the_descriptions_say_cells_count_from_0():
    t = tools()
    assert "counted from 0" in t["notebook_execute"].description
    assert "counted from 0" in t["notebook_read"].description


def test_cells_are_named_as_the_user_counts_them_and_as_the_tool_does():
    assert nbp.cells_named([1], 3) == "cell 2 of 3 (index 1)"
    assert nbp.cells_named([0, 1, 2], 3) == "cells 1 to 3 of 3 (indexes 0 to 2)"
    assert nbp.cells_named([0, 2], 3) == "cells 1, 3 of 3 (indexes 0, 2)"
    assert nbp.cells_named([], 3) == "none"


@pytest.mark.skipif(not __import__("importlib").util.find_spec("ipykernel"),
                    reason="ipykernel is not installed")
def test_a_run_says_which_cells_it_ran():
    t = tools()
    three_cells(t)
    try:
        got = call(t["notebook_execute"], path="a.ipynb", cells="1")
        assert got["ran_cells"] == "cell 2 of 3 (index 1)"
    finally:
        from agent_runtime import live_kernels
        live_kernels.shutdown_all()


def test_a_range_open_at_the_end_runs_to_the_last_cell():
    """Stage 328: going on from a cell just fixed, without counting the cells after it."""
    assert list(nbp._range("4-", 7)) == [4, 5, 6]
    assert list(nbp._range("6-", 7)) == [6]
    with pytest.raises(nbp.NotebookError, match="asks for index 7"):
        nbp._range("7-", 7)
