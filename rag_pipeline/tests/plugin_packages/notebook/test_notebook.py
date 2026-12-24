"""The notebook plugin (stage 192): read a notebook's cells, edit one cell, and run the code cells
in the sandbox through execute_code, with the outputs written back into the notebook.

Runs go through ``LocalSubprocessExecutor`` here (no Docker in the test environment); the plugin
hands the executor an entrypoint, as for any sandbox run."""
from __future__ import annotations

import json

import pytest

from agent_runtime import file_store, identity, plugins
from agent_runtime.code_execution import ExecResult, LocalSubprocessExecutor
from agent_runtime.plugins.packages import notebook as nbp

SESSION = "conv-nb"


@pytest.fixture(autouse=True)
def store(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENT_FILE_STORAGE_ROOT", str(tmp_path / "store"))
    monkeypatch.setenv("AGENT_CODE_EXEC_WORK_ROOT", str(tmp_path / "work"))
    monkeypatch.setenv("AGENT_PUBLIC_BASE_URL", "")
    user = identity.set_user(identity.User(id="alice", role=4))
    session = file_store.set_session(SESSION)
    yield tmp_path
    file_store.reset_session(session)
    identity.reset_user(user)


def tools(executor=None, files=None):
    return {t.name: t for t in nbp.make_notebook_tools(SESSION, files,
                                                       executor=executor or LocalSubprocessExecutor())}


def call(tool, **args):
    return json.loads(tool.invoke(args))


def build(t, cells):
    for kind, src in cells:
        assert call(t["notebook_edit"], path="analysis.ipynb", action="insert", cell_type=kind,
                    source=src)["ok"]


def test_insert_creates_the_notebook_and_read_lists_its_cells():
    t = tools()
    build(t, [("markdown", "# Title"), ("code", "x = 2\nx * 21")])
    got = call(t["notebook_read"], path="analysis.ipynb")
    assert got["cells_total"] == 2
    assert [c["type"] for c in got["cells"]] == ["markdown", "code"]
    assert got["cells"][1]["source"] == "x = 2\nx * 21" and got["cells"][1]["outputs"] == []


def test_run_writes_outputs_back_and_reports_each_cell():
    t = tools()
    build(t, [("code", "import math\nprint('hello')"), ("markdown", "text"),
              ("code", "y = math.sqrt(16)\ny"), ("code", "display({'a': 1})")])
    got = call(t["notebook_run"], path="analysis.ipynb")
    assert got["ok"], got
    assert [c["index"] for c in got["ran"]] == [0, 2, 3]
    assert got["ran"][0]["outputs"] == [{"type": "stdout", "text": "hello\n"}]
    assert got["ran"][1]["outputs"][0] == {"type": "execute_result", "text": "4.0"}
    assert got["ran"][2]["outputs"][0]["type"] == "display_data"
    saved = call(t["notebook_read"], path="analysis.ipynb")
    assert saved["cells"][2]["execution_count"] == 2 and saved["cells"][2]["outputs"]
    assert got["notebook"]["filename"] == "analysis.ipynb" and got["notebook"]["file_id"]
    raw = json.loads((nbp_workspace() / "analysis.ipynb").read_text())
    assert all("iguide_run" not in c["metadata"] for c in raw["cells"]), "the run's marks go"


def nbp_workspace():
    from agent_runtime.code_execution import session_workspace_dir

    return session_workspace_dir(SESSION)


def test_the_first_error_stops_the_run_and_names_its_cell_and_line():
    t = tools()
    build(t, [("code", "a = 1"), ("code", "b = a +\n1"), ("code", "print('never')")])
    call(t["notebook_edit"], path="analysis.ipynb", action="replace", index=1, source="b = 1\nc = b / 0")
    got = call(t["notebook_run"], path="analysis.ipynb")
    assert not got["ok"] and got["error"]["cell"] == 1 and got["error"]["ename"] == "ZeroDivisionError"
    assert "<cell 1>" in got["error"]["traceback"] and "line 2" in got["error"]["traceback"]
    assert [c["index"] for c in got["ran"]] == [0, 1], "cell 2 did not run"


def test_patch_replaces_an_exact_snippet_and_clears_stale_outputs():
    t = tools()
    build(t, [("code", "print('one')"), ("code", "total = 1 + 1\nprint(total)")])
    call(t["notebook_run"], path="analysis.ipynb")
    got = call(t["notebook_edit"], path="analysis.ipynb", action="patch",
               old_text="1 + 1", new_text="1 + 2")
    assert got["ok"] and got["edited"]["index"] == 1 and got["edited"]["outputs"] == []
    assert got["edited"]["source"] == "total = 1 + 2\nprint(total)"
    missing = call(t["notebook_edit"], path="analysis.ipynb", action="patch", index=1,
                   old_text="nothing like this", new_text="x")
    assert not missing["ok"] and "copy the text exactly" in missing["error"]
    ran = call(t["notebook_run"], path="analysis.ipynb")
    assert ran["ran"][1]["outputs"][0]["text"] == "3\n"


def test_run_up_to_a_cell_and_magics_are_reported_not_run():
    t = tools()
    build(t, [("code", "%matplotlib inline\nv = 5"), ("code", "print(v)"), ("code", "print('later')")])
    got = call(t["notebook_run"], path="analysis.ipynb", upto=1)
    assert got["ok"], got
    assert [c["index"] for c in got["ran"]] == [0, 1]
    assert got["ran"][0]["not_run"]["lines"] == ["%matplotlib inline"]


def test_delete_and_errors_name_what_to_do():
    t = tools()
    build(t, [("code", "a = 1"), ("code", "b = 2")])
    assert call(t["notebook_edit"], path="analysis.ipynb", action="delete", index=0)["cells_total"] == 1
    bad = call(t["notebook_edit"], path="analysis.ipynb", action="replace", index=5, source="x")
    assert not bad["ok"] and "0 to 0" in bad["error"]
    assert "creates a new one" in call(t["notebook_read"], path="other.ipynb")["error"]
    assert "outside the working directory" in call(t["notebook_read"], path="../x.ipynb")["error"]


def test_move_puts_a_cell_at_its_new_index_and_names_the_range_when_out_of_it():
    # The pane's Move up and Move down (stage 327).
    t = tools()
    build(t, [("code", "a = 1"), ("code", "b = 2"), ("code", "c = 3")])
    got = call(t["notebook_edit"], path="analysis.ipynb", action="move", index=0, to=2)
    assert got["ok"] and got["moved"] == 0 and got["to"] == 2
    assert [c["source"] for c in call(t["notebook_read"], path="analysis.ipynb")["cells"]] == ["b = 2", "c = 3", "a = 1"]
    assert "0 to 2" in call(t["notebook_edit"], path="analysis.ipynb", action="move", index=0, to=3)["error"]
    assert "move needs to" in call(t["notebook_edit"], path="analysis.ipynb", action="move", index=0)["error"]


def test_an_attached_notebook_is_copied_in_by_filename():
    nb = {"cells": [{"cell_type": "code", "id": "a1", "metadata": {}, "outputs": [],
                     "execution_count": None, "source": ["print(6 * 7)"]}],
          "metadata": {}, "nbformat": 4, "nbformat_minor": 5}
    rec = file_store.create_output_file("uploaded.ipynb", json.dumps(nb))
    t = tools(files=[rec["file_id"]])
    got = call(t["notebook_read"], path="uploaded.ipynb")
    assert got["ok"] and got["cells"][0]["source"] == "print(6 * 7)"
    assert call(t["notebook_run"], path="uploaded.ipynb")["ran"][0]["outputs"][0]["text"] == "42\n"
    by_id = call(t["notebook_read"], path=rec["file_id"])
    assert by_id["ok"] and by_id["path"] == "uploaded.ipynb"


def test_the_cells_imports_and_pip_lines_reach_the_run_as_dependencies():
    seen = {}

    class Capture:
        def execute(self, code, language="python", timeout=None, dependencies=None,
                    input_files=None, **kw):
            seen.update(deps=dependencies, entrypoint=kw.get("entrypoint"))
            return ExecResult(exit_code=0, stdout="", stderr="", backend="stub")

    t = tools(executor=Capture())
    build(t, [("code", "!pip install rich==13.7\nimport seaborn as sns")])
    call(t["notebook_run"], path="analysis.ipynb")
    assert seen["entrypoint"] == nbp.RUNNER
    assert "rich==13.7" in seen["deps"] and "seaborn" in seen["deps"]


class InDocker(LocalSubprocessExecutor):
    """Runs here, and says what the sandbox's executor says."""

    backend = "docker"


def test_a_run_whose_cell_looked_for_a_network_says_that_there_is_none():
    """The cell's error is in the notebook's outputs and not in the run's own (stage 368)."""
    from agent_runtime.code_execution import NO_NETWORK, went_without

    t = tools(executor=InDocker())
    build(t, [("code", "import socket"), ("code", "raise socket.gaierror(-3, 'Temporary failure in name resolution')")])
    got = call(t["notebook_run"], path="analysis.ipynb")
    assert got["ok"] is False and got["error"]["ename"] == "gaierror"
    assert got["no_network"] is True and got["note"].startswith(NO_NETWORK)
    assert went_without({"content": json.dumps(got)}) == "network"
    call(t["notebook_edit"], path="analysis.ipynb", action="replace", index=1, source="1 / 0")
    got = call(t["notebook_run"], path="analysis.ipynb")
    assert got["error"]["ename"] == "ZeroDivisionError" and "no_network" not in got and NO_NETWORK not in got["note"]


def test_a_kernels_packages_that_could_not_be_installed_say_why_first():
    """Only the end of pip's words was kept, and the reason is put before them (stage 368)."""
    from agent_runtime.code_execution import INSTALL_FAILED, went_without

    class NoSuchPackage(LocalSubprocessExecutor):
        def execute(self, code, **kw):
            return ExecResult(exit_code=None, stderr="[richdem: there is none]\n" + "pip said this. " * 400, error=INSTALL_FAILED)

    t = tools(executor=NoSuchPackage())
    build(t, [("code", "1")])
    got = call(t["notebook_execute"], path="analysis.ipynb", dependencies=["richdem"])
    assert got["ok"] is False and f"{INSTALL_FAILED}. [richdem: there is none]" in got["error"]
    assert len(got["error"]) < 2000 and went_without({"content": json.dumps(got)}) == "package"


def test_the_plugin_binds_in_the_single_loop_only(monkeypatch):
    monkeypatch.setenv("AGENT_CODE_EXEC", "1")
    plugins.reset_registry()
    try:
        reg = plugins.registry()
        single = plugins.TurnContext(peer="analyze", thread_id="t", code_exec=True)
        single.handles["single_loop"] = True
        names = {t.name for t in reg.resolve_tools(single)}
        assert {"notebook_read", "notebook_edit", "notebook_run"} <= names
        peers = plugins.TurnContext(peer="analyze", thread_id="t", code_exec=True)
        assert "notebook_run" not in {t.name for t in reg.resolve_tools(peers)}
        off = plugins.TurnContext(peer="analyze", thread_id="t", code_exec=False)
        off.handles["single_loop"] = True
        assert "notebook_run" not in {t.name for t in reg.resolve_tools(off)}
    finally:
        plugins.reset_registry()
